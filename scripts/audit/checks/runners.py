"""The criteria about where a workflow runs.

Which runners a job asks for, whether the labels it names are static
enough to schedule against, whether a VM job declares a size, and
whether a job that builds a nested cloud declares one of the sizes
reserved for that.
"""

import re

from audit.check import Check
from audit.text.workflows import (
    BIND_PREFIX, BOUND_PREFIX, GITHUB_HOSTED_LABEL_RE, JOB_USES_RE, RUNNER_EXCEPTION_RE, RUNS_ON_RE,
    STATIC_ALLOWED_LABELS, is_runner_label_value, literal_runner_labels, parse_runner_labels,
    split_runner_labels, strip_yaml_comments, workflow_job_blocks, workflow_job_key_lines,
)


# The runner sizes the CI conductor knows about. A "vm" job which
# names none of these has not chosen a size: the conductor matches the
# size out of the labels and falls back to the first entry in its
# CI_SIZES table when it finds none, which is "xs" -- one vCPU and
# 2048 MB -- so the omission is a silent downgrade to the smallest
# runner rather than a job left free to take any runner.
#
# The source of truth is CI_SIZES in shakenfist/private-ci's
# conductor/provisioner.py, which this repository cannot see. A size
# added there and not added here turns every job which correctly names
# it into a finding on the next scheduled run, so the two move
# together -- test_the_size_vocabulary_matches_the_specification keeps
# this list and the spec page in step, but nothing can reach across to
# the conductor.
#
# 's-cloud' and 's-cluster' mirror the two CI_SIZES entries for jobs
# which build a nested test cloud from a small runner. They have the
# same footprint as 's' (2 vCPU, 4096 MB): 's-cloud' is for a nested
# cloud on one node and 's-cluster' for a multi-node cluster.
VM_SIZE_LABELS = frozenset({
    'xs', 's', 'm', 'l', 'xl', 'm-bigdisk', 'xl-bigdisk',
    's-cloud', 's-cluster',
})


# Marker acknowledging a deliberate exception, placed on the offending
# line or the line immediately above it. The escape hatch exists
# because the fleet's other runner checks have one and a repository
# with a real reason needs an answer other than "edit the workflow";
# it is not a way to keep an unsized job, since writing "xs" costs one
# word and states the same decision honestly.
VM_SIZE_EXCEPTION_RE = re.compile(r'audit-ok:\s*vm-runner-size')


# The two sizes reserved for a runner that builds a nested test cloud.
# They are a subset of VM_SIZE_LABELS -- the vocabulary is one list --
# and a job which builds a cloud has to name one of them rather than
# the plain size with the same footprint.
CLOUD_SIZE_LABELS = frozenset({'s-cloud', 's-cluster'})


# What a cloud-building job calls: the reusable workflow which deploys
# a smoke cluster, and the composite actions which deploy a cloud or
# the environment one is built in. A job is recognised by what it
# calls rather than by what it does, which is coarse -- a caller that
# only lints the composite's YAML would count -- but cannot mistake a
# lint job for a cloud build, and a false positive is the failure that
# would make this criterion noise.
#
# The names are matched as the last element of a `uses:` path, so each
# covers every spelling of the same callee: the fleet's
# `shakenfist/actions/build-smoke-cluster@main`, a relative
# `./deploy-proxmox-on-shakenfist`, and a pin to a sha or a tag. The
# source of truth is shakenfist/actions, which this repository cannot
# see; `deploy-kerbside-on-shakenfist` is named by the plan this
# criterion comes from and does not exist there yet, so it is listed
# ahead of its arrival rather than added later by whoever remembers.
CLOUD_BUILDING_CALLEES = frozenset({
    'smoke-cluster.yml',
    'build-smoke-cluster',
    'setup-kerbside-environment',
    'deploy-kolla-ansible',
    'deploy-proxmox-on-shakenfist',
    'deploy-kerbside-on-shakenfist',
})


# Marker acknowledging a cloud-building job which genuinely needs a
# runner larger than the cloud sizes -- kerbside's Kolla all-in-one on
# "m", say. Its own name, not vm-runner-size's: the two criteria ask
# different questions of the same line, and one marker excusing both
# would let "the size comes from an expression" also excuse "the size
# is not a cloud token". Placed on the `runs-on:` itself or the line
# immediately above it, as its sibling's is.
CLOUD_SIZE_EXCEPTION_RE = re.compile(r'audit-ok:\s*cloud-runner-size')


# The labels a bound job may name besides its bound- and bind-
# elements. Anything else -- vm, a plain image or size, an expression
# that could evaluate to one -- would let an unbound job take the
# runner started for it, because GitHub hands a job to any runner whose
# labels are a superset of the job's.
BOUND_ALLOWED_LABELS = frozenset({'self-hosted'})

# What _bound_form_problem() returns for the one bound problem the
# audit-ok marker may excuse: a size arriving through an expression.
BOUND_UNSIZED = 'unsized'

# The bind- token must vary per run and per attempt, or a run, or a
# re-run of it, could take a runner started for another.
BIND_RUN_ID_RE = re.compile(r'\$\{\{[^}]*\bgithub\.run_id\b')
BIND_RUN_ATTEMPT_RE = re.compile(r'\$\{\{[^}]*\bgithub\.run_attempt\b')


def _bound_form_problem(raw_labels):
    """Judge a runs-on that uses the bound form.

    Returns None when `raw_labels` does not use it at all, '' when it
    uses it correctly, and otherwise a short reason it does not.
    BOUND_UNSIZED is returned for the one problem the audit-ok marker may
    excuse: a size which could only arrive through an expression.
    """
    bound = [x for x in raw_labels if x.startswith(BOUND_PREFIX)]
    bind = [x for x in raw_labels if x.startswith(BIND_PREFIX)]
    if not bound and not bind:
        return None

    others = [
        x for x in raw_labels
        if x not in bound and x not in bind
        and x not in BOUND_ALLOWED_LABELS
    ]
    if others:
        return (
            'names %s beside the bound form; a bound job names no '
            'plain image, size or "vm" label, or an unbound job could '
            'take its runner' % ', '.join(others))
    if not bind:
        return (
            'has a bound- label but no "bind-<token>" element; a '
            'binding needs its token')
    if len(bind) > 1:
        return 'has more than one "bind-" element'
    if not (BIND_RUN_ID_RE.search(bind[0])
            and BIND_RUN_ATTEMPT_RE.search(bind[0])):
        return (
            'has a "bind-" token without ${{ github.run_id }} and '
            '${{ github.run_attempt }}; a token that is the same in '
            'every run or attempt lets one take another\'s runner')
    if 'self-hosted' not in raw_labels:
        return 'names no "self-hosted" label'
    if len(bound) != 2:
        return (
            'names %d bound- label(s); a bound job names exactly one '
            '"bound-<image>" and one "bound-<size>"' % len(bound))

    sizes = [
        x for x in bound
        if '${{' not in x and x[len(BOUND_PREFIX):] in VM_SIZE_LABELS
    ]
    if len(sizes) > 1:
        return 'names two bound sizes (%s)' % ', '.join(sizes)
    if sizes:
        return ''
    if any('${{' in x for x in bound):
        return BOUND_UNSIZED
    return 'names no "bound-<size>" with a size from the vocabulary'


def _cloud_building_callees(body):
    """The cloud-building workflows and actions a job body calls.

    Returns the names in the order they are first called, so a finding
    can say which call put the job in scope. Both a job-level `uses:`
    (a reusable workflow) and a step's (a composite action) count: the
    question is what the job pulls in, and the two are the same kind of
    answer.

    Comments are stripped, trailing ones included, because a `uses:`
    written inside a comment calls nothing -- the one place in this
    module that needs the comments is the audit-ok marker, which is
    read from the raw lines instead.
    """
    found = []
    for line in strip_yaml_comments(body, trailing=True).splitlines():
        match = JOB_USES_RE.search(line)
        if not match:
            continue
        callee = match.group(1).split('@')[0].rstrip('/').rsplit('/', 1)[-1]
        if callee in CLOUD_BUILDING_CALLEES and callee not in found:
            found.append(callee)
    return found


def _vm_sizes_and_marker(body, key_line=''):
    """The literal sizes a job's "vm" `runs-on` names, and its marker.

    The marker is this criterion's own, CLOUD_SIZE_EXCEPTION_RE, which
    is why this reader lives beside the cloud constants rather than
    with the general runner-label helpers.

    Returns (sizes, excused), or None for a job with no `vm` runs-on
    this module can read: a job which calls a reusable workflow and so
    has no runs-on at all, a bound job, a static job, a GitHub-hosted
    one, or a runs-on written as a block sequence (RUNS_ON_RE needs a
    value on the same line, which the sibling runner checks also
    require).

    `sizes` holds the labels written literally, so it is empty for a
    size which could only arrive through an expression. Dropping the
    expression rather than giving up on the line follows
    literal_runner_labels(): the fleet writes a size literally even
    where the image comes from a matrix.

    `key_line` is the job's own `jobs:` key line, which is not part of
    the body workflow_job_blocks() returns. It stands in as the line
    above a `runs-on:` which opens the body, because that is where the
    line above actually is -- vm-runner-size, which scans raw workflow
    lines, reads a marker there, and the specification promises the
    placement for this criterion too.
    """
    lines = body.splitlines()
    for i, line in enumerate(lines):
        match = RUNS_ON_RE.match(line)
        if not match:
            continue
        labels = literal_runner_labels(match.group(1))
        if 'vm' not in labels:
            continue
        above = lines[i - 1] if i > 0 else key_line
        excused = bool(
            CLOUD_SIZE_EXCEPTION_RE.search(line)
            or CLOUD_SIZE_EXCEPTION_RE.search(above))
        return [x for x in labels if x in VM_SIZE_LABELS], excused
    return None


class SelfHostedRunners(Check):
    id = 'self-hosted-runners'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (self-hosted runners)'
    column = 'Runners'

    def run(self, repo):
        """Check workflows use self-hosted runners.

        GitHub-provided runner minutes are limited per month, so jobs
        must run on self-hosted runners except under exceptional
        circumstances (e.g. Windows or macOS builds needing hardware we
        don't own). Exceptions are marked with an
        'audit-ok: github-hosted-runner' comment on the offending line
        or the line immediately above it.

        We scan every workflow line for GitHub-hosted runner labels
        rather than just runs-on lines, so matrix values that feed
        'runs-on: ${{ matrix.os }}' are caught too.
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        offenders = []
        for wf in sorted(workflows):
            lines = repo.workflow(wf).splitlines()

            for i, line in enumerate(lines):
                match = GITHUB_HOSTED_LABEL_RE.search(line)
                if not match:
                    continue
                if 'self-hosted' in line:
                    continue
                if not is_runner_label_value(line, match.start(), match.end()):
                    continue
                if RUNNER_EXCEPTION_RE.search(line):
                    continue
                if i > 0 and RUNNER_EXCEPTION_RE.search(lines[i - 1]):
                    continue
                offenders.append(f'{wf}:{i + 1} ({match.group(0)})')

        if offenders:
            return self.fail(
                f'{len(offenders)} unmarked GitHub-hosted runner '
                f'reference(s): {", ".join(offenders)}. Move to a '
                f'self-hosted runner, or mark deliberate exceptions '
                f'with an "audit-ok: github-hosted-runner" comment')
        return self.ok(
            f'No unmarked GitHub-hosted runner references in '
            f'{len(workflows)} workflow(s)')


class StaticRunnerTags(Check):
    id = 'static-runner-tags'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (static runner tags)'
    column = 'Static tags'

    def run(self, repo):
        """Check that static-runner jobs request only the static labels.

        A static runner advertises 'self-hosted' and 'static', and the
        pool's persistent VMs also advertise 'persistent'. Adding a size
        (e.g. 's'), 'vm', or an operating system label (e.g.
        'debian-12') alongside 'static' asks for a runner that does not
        exist, so the job waits forever without being scheduled.
        STATIC_ALLOWED_LABELS is the set; docs/audits/workflow-standards.md
        says why 'persistent' is in it.

        We scan every 'runs-on:' line, so both the job-level and
        matrix-expansion forms are covered; unresolvable '${{ ... }}'
        expressions are skipped.
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        offenders = []
        for wf in sorted(workflows):
            lines = repo.workflow(wf).splitlines()

            for i, line in enumerate(lines):
                match = RUNS_ON_RE.match(line)
                if not match:
                    continue
                labels = parse_runner_labels(match.group(1))
                if labels is None or 'static' not in labels:
                    continue
                extras = [
                    label for label in labels
                    if label not in STATIC_ALLOWED_LABELS
                ]
                if extras:
                    offenders.append(
                        f'{wf}:{i + 1} ({", ".join(extras)})'
                    )

        if offenders:
            return self.fail(
                f'{len(offenders)} static runner job(s) requesting '
                f'impossible extra label(s): {", ".join(offenders)}. '
                f'A static runner advertises the "self-hosted" and '
                f'"static" labels, and "persistent" on the persistent '
                f'VMs, so requiring a size, "vm", or an operating '
                f'system label alongside "static" means the job will '
                f'never be scheduled. Use "[self-hosted, static]", or '
                f'"[self-hosted, static, persistent]" for a job which '
                f'cannot run on a runner pod')
        return self.ok(
            f'No static runner jobs request impossible labels in '
            f'{len(workflows)} workflow(s)')


class VmRunnerSize(Check):
    id = 'vm-runner-size'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (vm runner size)'
    column = 'VM size'

    def run(self, repo):
        """Check that every 'vm' runner job names a size.

        This is the complement of StaticRunnerTags: a static job must
        name *no* size because the static pool advertises none, and a vm
        job must name *one* because the conductor otherwise picks for
        it. The two failures look nothing alike -- an over-labelled static
        job is never scheduled and is noticed within one run, whereas an
        under-labelled vm job runs perfectly well on a machine nobody
        chose, and shakenfist/shakenfist#3696 went months that way.

        'xs' counts as naming a size. The rule is that the size is a
        decision, not that it is a large one, so a job which genuinely
        wants the smallest runner says so and passes.

        We scan every 'runs-on:' line and read the labels which are
        statically known, so a line pairing a matrix expression with a
        literal size passes. A line whose size could only arrive through
        an expression is a finding: the fleet writes the size literally
        even when the operating system comes from the matrix. A job which
        genuinely cannot name a size marks the line 'audit-ok:
        vm-runner-size'.

        Only the inline-list and scalar forms of 'runs-on:' are examined,
        because RUNS_ON_RE needs a value on the same line; a block
        sequence spread over the following lines is invisible here. No
        repository in scope writes one, and the sibling runner checks have
        the same blind spot, so this is recorded rather than handled.

        A job bound to its own runner has no 'vm' label, so it is
        recognised by any 'bound-' or 'bind-' element instead. It
        passes when it names 'self-hosted', exactly one 'bind-' element
        (always an expression, so never needing a marker), exactly one
        'bound-<image>' and exactly one literal 'bound-<size>', and
        nothing else; anything else using those prefixes is a finding.
        A 'bound-<size>' which is itself an expression is treated like
        an expression size above, and is the only bound finding the
        marker excuses.
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        offenders = []
        bound_offenders = []
        for wf in sorted(workflows):
            lines = repo.workflow(wf).splitlines()

            for i, line in enumerate(lines):
                match = RUNS_ON_RE.match(line)
                if not match:
                    continue
                labels = literal_runner_labels(match.group(1))
                excused = bool(
                    VM_SIZE_EXCEPTION_RE.search(line)
                    or (i > 0 and VM_SIZE_EXCEPTION_RE.search(lines[i - 1])))
                problem = _bound_form_problem(
                    split_runner_labels(match.group(1)))
                if problem is not None:
                    # A bound job has no 'vm' label, so it is picked
                    # out by its bound- / bind- elements instead. The
                    # bind- element is always an expression, so it is
                    # read from the raw labels, and needs no marker.
                    # Only a size arriving through an expression may
                    # be excused; a malformed binding never is.
                    if problem == BOUND_UNSIZED:
                        if excused:
                            continue
                        problem = (
                            'names no literal "bound-<size>" with a '
                            'size from the vocabulary')
                    if problem:
                        bound_offenders.append(
                            f'{wf}:{i + 1} ({problem})')
                    continue
                if 'vm' not in labels:
                    continue
                if any(label in VM_SIZE_LABELS for label in labels):
                    continue
                if excused:
                    continue
                offenders.append(f'{wf}:{i + 1} ({", ".join(labels)})')

        if bound_offenders:
            bound_text = (
                f'{len(bound_offenders)} malformed bound runner '
                f'job(s): {", ".join(bound_offenders)}. A bound job '
                f'is "[self-hosted, bound-<image>, bound-<size>, '
                f'bind-<token>]" with no plain image, size or "vm" '
                f'label (see "Binding a job to its runner" in '
                f'shakenfist/private-ci docs/capacity-claims.md)')
        else:
            bound_text = ''
        if offenders and bound_offenders:
            return self.fail(
                self._unsized_text(offenders) + '. ' + bound_text)
        if bound_offenders:
            return self.fail(bound_text)
        if offenders:
            return self.fail(self._unsized_text(offenders))
        return self.ok(
            f'All "vm" runner jobs name a size in '
            f'{len(workflows)} workflow file(s)')

    @staticmethod
    def _unsized_text(offenders):
        return (
            f'{len(offenders)} "vm" runner job(s) naming no size: '
            f'{", ".join(offenders)}. The conductor takes the '
            f'runner size from the labels and falls back to the '
            f'first CI_SIZES entry -- "xs", one vCPU and 2048 MB '
            f'-- when it finds none, so an omitted size is a '
            f'silent downgrade to the smallest runner rather than '
            f'a free choice. Add the size the job actually wants '
            f'(xs/s/m/l/xl; m-bigdisk/xl-bigdisk when the job '
            f'needs the disk; s-cloud/s-cluster when it builds a '
            f'nested cloud or cluster); "xs" is a valid answer '
            f'stated explicitly. A job which genuinely cannot name '
            f'one marks the line "audit-ok: vm-runner-size" with the '
            f'reason')


class CloudRunnerSize(Check):
    id = 'cloud-runner-size'
    spec = 'docs/audits/cloud-runner-size.md'
    template = None
    issue_title = 'Cloud-building runner size'

    def run(self, repo):
        """Check that cloud-building "vm" jobs name a cloud size.

        A runner is claimed for the per-dimension maximum of every job
        pending in its (label, size) combination, so a job which builds
        a nested cloud and shares a combination with lint jobs sets
        every lint runner's claim -- and a large claim is refused on
        capacity far more often than a small one. `s-cloud` and
        `s-cluster` have the same footprint as `s` and exist only to
        give those jobs a combination of their own, so what this
        criterion measures is which pool the job joins rather than how
        big its runner is.

        A job is cloud-building if it calls one of
        CLOUD_BUILDING_CALLEES. Detection is by callee rather than by
        anything the job does, deliberately: it cannot mistake a lint
        job for a cloud build, and a criterion that files findings
        against jobs which build nothing is a criterion nobody reads.

        Only a job which names a `vm` label and a literal size is
        judged, which leaves three shapes out on purpose. A job with
        no literal size is `vm-runner-size`'s finding, not this one's
        -- two issues for one edit would be worse than one -- and that
        covers both the sizeless job and the one whose size arrives
        through an expression, which is how `smoke-cluster.yml` writes
        its own. A job bound to a runner of its own names no `vm`
        label and is out of scope for the reason the criterion exists:
        its combination key carries its own token, so it shares a
        claim with nothing. And a `runs-on:` written as a block
        sequence is invisible here, as it is to every other check in
        this module.

        One shape is measured by neither criterion: a `runs-on:` whose
        `vm` label arrives through an expression while its size is
        literal. It is out of scope here because the `vm` label is
        what puts a job in a shared combination, and `vm-runner-size`
        passes it because it already names a size. Judging a literal
        plain size without a literal `vm` would mean filing findings
        against jobs this module cannot tell are `vm` jobs at all,
        which is the false positive the design trades coverage for.
        No workflow in the fleet writes it.

        Detection reads workflow files only, so a cloud builder
        reached through a repository-local composite action is not
        seen: a job whose `uses:` names `./.github/actions/deploy`
        calls nothing this check recognises, even where that
        composite's own action.yml calls a builder. Indirection
        through a local reusable workflow is covered instead, because
        the callee's own job is scanned in its own file.

        A cloud-building job whose runner genuinely needs more than
        the cloud sizes offer marks the line
        'audit-ok: cloud-runner-size' with the reason, on the
        `runs-on:` itself or the line immediately above it -- the job
        key line included, where the `runs-on:` is the job's first.
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        cloud_jobs = []
        judged = 0
        excused_count = 0
        findings = []
        for wf in sorted(workflows):
            content = repo.workflow(wf)
            key_lines = workflow_job_key_lines(content)
            for job, body in workflow_job_blocks(content):
                callees = _cloud_building_callees(body)
                if not callees:
                    continue
                cloud_jobs.append(f'{wf}:{job}')
                runs_on = _vm_sizes_and_marker(body, key_lines.get(job, ''))
                if runs_on is None:
                    continue
                sizes, excused = runs_on
                if not sizes:
                    continue
                judged += 1
                if any(size in CLOUD_SIZE_LABELS for size in sizes):
                    continue
                if excused:
                    excused_count += 1
                    continue
                findings.append(
                    f'{wf}:{job} (calls {", ".join(callees)} on '
                    f'"{", ".join(sizes)}")')

        if not cloud_jobs:
            return self.skip(
                f'No job in {len(workflows)} workflow(s) calls a '
                f'cloud-building workflow or composite action')
        if not judged:
            return self.skip(
                f'{len(cloud_jobs)} job(s) build a test cloud, none of '
                f'which names a literal size on a "vm" runner: '
                f'{", ".join(cloud_jobs)}')
        if findings:
            return self.fail(
                f'{len(findings)} cloud-building job(s) on a plain '
                f'runner size: {", ".join(findings)}. A runner is '
                f'claimed for the largest job pending in its '
                f'(label, size) combination, so a job which builds a '
                f'nested cloud sets the claim of every small job '
                f'sharing its combination, and a large claim is '
                f'refused on capacity far more often than a small '
                f'one. Use "s-cloud" for a cloud on one node and '
                f'"s-cluster" for a multi-node cluster; both have the '
                f'same footprint as "s", so this changes which pool '
                f'the job joins rather than the runner it gets. A job '
                f'whose runner genuinely needs more marks the line '
                f'"audit-ok: cloud-runner-size" with the reason',
                findings=findings)
        if excused_count:
            # The pass detail is the only record of what was measured
            # in the results JSON, so it says that some of these jobs
            # pass by marker rather than by naming a cloud size --
            # which is precisely what an excused job does not do.
            return self.ok(
                f'All {judged} cloud-building "vm" job(s) name a '
                f'cloud runner size ({excused_count} marked as '
                f'deliberate exceptions instead) in '
                f'{len(workflows)} workflow(s)')
        return self.ok(
            f'All {judged} cloud-building "vm" job(s) name a cloud '
            f'runner size in {len(workflows)} workflow(s)')
