"""The criterion about how pull requests are reviewed automatically.

A repository reaches the shared reviewer from its own CI, lets a
maintainer ask for another review, and carries nothing left over from
the comment addresser that was retired. A comment can start one of those
workflows, so their fork gates are measured here too.
"""

import os
import re

from audit.check import Check
from audit.files import (
    CI_REVIEW_DEVELOPER_WORKFLOWS, CI_REVIEW_REUSABLE_WORKFLOW, CI_REVIEW_SHARED_ACTION,
    CI_REVIEW_TRIGGER_ACTION, COMPOSITE_ACTION_MANIFESTS, WALK_SKIP, automated_reviewer_workflows,
    check_file_contains, workflows_inheriting_secrets_into,
)
from audit.text.workflows import (
    job_level_keys, job_needs, job_outputs, step_action, step_keys, step_with_inputs,
    strip_yaml_comments, workflow_job_blocks, workflow_step_blocks,
)


# The comment addresser was retired in August 2026. It answered
# "@shakenfist-bot please address comments" by handing the review's items
# to Claude Code and pushing a commit per item, which nobody used: fixes
# are worked through interactively with the reviewer instead, and a bot
# authoring commits from a review no human had read was the part that
# stopped it being used. What it leaves behind is not inert. The workflow
# runs on issue_comment, so it holds contents: write against the pull
# request branch, and it is the last consumer of a project's own copies
# of render-review.py and review-schema.json -- which is why those are no
# longer audited for either. Reap the whole chain rather than the trigger
# alone.
RETIRED_ADDRESSER_WORKFLOW = '.github/workflows/pr-address-comments.yml'


RETIRED_ADDRESSER_SCRIPTS = (
    'address-comments-with-claude.sh',
    'render-review.py',
    'review-schema.json',
)


# The whole chain, matched by name anywhere in the tree rather than only
# under tools/ and .github/workflows/. Those are the canonical homes, but
# deployments put them elsewhere -- the check this replaced found a
# contrib/ copy, and a template directory carries the copy of the
# workflow the next project installs -- and a dead file is dead wherever
# it sits. Every copy is named because the remediation is to remove
# everything the finding names in one commit: naming only the installed
# workflow would leave the template behind, after which the repository
# passes forever while still handing the chain to the next project. The
# workflow's basename comes off the path above so the two cannot drift.
RETIRED_ADDRESSER_FILES = (
    os.path.basename(RETIRED_ADDRESSER_WORKFLOW),
) + RETIRED_ADDRESSER_SCRIPTS


ADDRESSER_RETIRED_PREFIX = (
    'the retired comment addresser is still deployed (%s); it is unused, '
)


# Two tails, because the finding is the entire content of an auto-filed
# issue on another repository and the maintainer goes looking for what it
# names. A copy at .github/workflows/pr-address-comments.yml is a live
# workflow holding contents: write on the pull request branch, which is
# the urgent case. Anything else -- leftover scripts, a template copy of
# the workflow -- does not run, and asserting a privileged workflow there
# sends the maintainer hunting for one that was already deleted.
ADDRESSER_RETIRED_LIVE_TAIL = (
    'and its workflow holds contents: write on the pull request branch'
)


ADDRESSER_RETIRED_LEFTOVER_TAIL = (
    'and these are dead weight the next project copies'
)


def addresser_retired_detail(deployed):
    """Render the finding naming the retired addresser files found."""
    if RETIRED_ADDRESSER_WORKFLOW in deployed:
        tail = ADDRESSER_RETIRED_LIVE_TAIL
    else:
        tail = ADDRESSER_RETIRED_LEFTOVER_TAIL
    return (ADDRESSER_RETIRED_PREFIX % ', '.join(deployed)) + tail


def carries_retired_comment_addresser(repo_path):
    """Return the retired addresser's files which are still deployed.

    Reported as one finding naming every file found, not one finding per
    file: they are a single chain, they are removed in a single commit,
    and a repository which deletes the workflow but keeps the scripts has
    not finished the job.

    All four names are matched by basename anywhere in the tree. A
    workflow only runs from .github/workflows/, so a copy elsewhere is
    inert -- but a template directory's copy is what the next project
    installs, and the finding has to name it or the maintainer removes
    the scripts, leaves the template, and passes the audit thereafter.
    Which of the two the finding is about is what
    addresser_retired_detail() decides.
    """
    found = []
    for dirpath, dirnames, filenames in os.walk(repo_path):
        # WALK_SKIP rather than .git alone: .git holds whatever another
        # branch left behind, and the rest hold other people's trees. A
        # kerbside clone's .cargo-cache carried a checkout of ryll from
        # before ryll removed the addresser, and was reported as
        # kerbside's own deployment.
        dirnames[:] = [d for d in dirnames if d not in WALK_SKIP]
        # Not where they are a composite action's own source.
        # shakenfist/actions is the canonical home of
        # review-pr-with-claude/render-review.py and its schema, the
        # copies every project's reviewer runs. A bare filename cannot
        # tell those from a deployed leftover, and the finding says to
        # remove the whole chain in one commit, so acting on it would
        # delete the renderer out from under every repository's reviewer
        # at once. A manifest beside the file means the directory is the
        # action, not a copy of somebody else's.
        if any(m in filenames for m in COMPOSITE_ACTION_MANIFESTS):
            continue
        for name in RETIRED_ADDRESSER_FILES:
            if name in filenames:
                found.append(
                    os.path.relpath(
                        os.path.join(dirpath, name), repo_path
                    )
                )
    return sorted(found)


def pr_re_review_open_codes_the_trigger(repo):
    """True when pr-re-review.yml hand-rolls what pr-bot-trigger does.

    An earlier version of the template open-coded the trigger handling --
    the phrase match, the permission lookup, the reaction and the
    refusal reply -- in about thirty lines of inline shell. That copy
    then missed every fix made to the shared action, and the one that
    matters is a security fix.

    pr-bot-trigger refuses pull requests from forks. Its pr-ref output is
    .head.ref, the branch name in the *head* repository, with nothing to
    say which repository that is; callers check that name out and push to
    it in their own repository. A fork pull request opened from the
    fork's default branch names "main", so the checkout succeeds against
    the target's main and the push lands unreviewed bot commits there. No
    malice is needed -- a maintainer typing the trigger phrase on a fork
    pull request is enough.

    A caller of the action inherits that guard at @main without
    changing. A hand-rolled pr-re-review.yml does not, and cannot,
    until it is replaced.

    Returns False when the workflow is absent: its absence is already
    reported separately, and saying both would be two findings for one
    missing file.
    """
    path = '.github/workflows/pr-re-review.yml'
    if not repo.isfile(path):
        return False
    return not check_file_contains(
        repo, path, re.escape(CI_REVIEW_TRIGGER_ACTION.split('/')[-1]))


def pr_auto_review_callers_inheriting_secrets(repo):
    """Find reviewer jobs which hand the shared workflow every secret.

    pr-auto-review.yml declares no secrets and reads none: it and
    review-pr-with-claude authenticate with github.token, which comes
    from the calling job's permissions: block. "secrets: inherit" on
    that job therefore buys the caller nothing, while passing every
    secret the repository holds -- publishing tokens included -- to a
    workflow which lives in another repository. The exposure is latent
    rather than active, but it means a bad change landing in
    shakenfist/actions would already have those secrets within reach,
    which is the situation to avoid rather than to detect afterwards.

    The shared workflow's own header tells callers not to do this. An
    earlier version of templates/ci-review-automation/README.md told
    them to, which is how nine repositories came to, so this is checked
    rather than left to the template being right from here on. Which
    repositories still do is the ci-review-automation section of
    docs/audits/compliance.md, which regenerates weekly.

    Returns the workflow files whose reviewer job still inherits.
    """
    return workflows_inheriting_secrets_into(repo, 'pr-auto-review.yml')


# The workflows whose work job must repeat pr-bot-trigger's fork guard.
# Each puts a pull request's code, or a dispatch against its ref, next to
# a write-scoped token (shakenfist/development#174). The retired
# pr-retest.yml stays until no repository carries a copy, because an
# undeleted copy still runs.
CI_REVIEW_FORK_GATED_WORKFLOWS = ('pr-re-review.yml', 'pr-retest.yml')


def fork_gate_findings(wf, content):
    """Findings for a work job which does not require same_repo itself.

    pr-bot-trigger folds its fork check into `authorized`, so requiring
    `same-repo` again on the work job is redundant, and required anyway:
    a regression in the shared action, which callers take at @main,
    cannot then quietly widen what runs. The gate has two halves, and
    either alone is no gate. The trigger job has to export the action's
    `same-repo` output, and the work job's `if:` has to require that
    export to be 'true'. Delete the export and the `if:` reads an empty
    string, so the job never runs -- silently, after the rocket
    reaction. Both halves are measured, and the link between them is
    followed by name rather than assumed.

    Jobs are found by what they do rather than what the template calls
    them: the trigger job is the one with a pr-bot-trigger step, and the
    work jobs are the ones which need it. A workflow with no such step
    has no fork guard at all, and says so.
    """
    action = CI_REVIEW_TRIGGER_ACTION.split('@')[0]
    jobs = workflow_job_blocks(content)
    for trigger, body in jobs:
        steps = [step for step in workflow_step_blocks(body)
                 if step_action(step) == action]
        if steps:
            break
    else:
        return [f'{wf} has no {CI_REVIEW_TRIGGER_ACTION} step, so '
                f'nothing refuses fork pull requests before it runs']

    step_id = step_keys(steps[0]).get('id')
    if not step_id:
        return [f'{wf}: the {CI_REVIEW_TRIGGER_ACTION} step in job '
                f'{trigger} has no id:, so no job output can read its '
                f'same-repo output']
    source = f'steps.{step_id}.outputs.same-repo'
    exported = [name for name, value in job_outputs(body).items()
                if source in value]
    if not exported:
        return [f"{wf}: job {trigger} does not export pr-bot-trigger's "
                f'same-repo output, so the job that needs it cannot '
                f'require a same-repository pull request']

    findings = []
    dependants = 0
    for name, work in jobs:
        if trigger not in job_needs(work):
            continue
        dependants += 1
        gate = job_level_keys(work).get('if', '')
        if not any(re.search(
                r'needs\.' + re.escape(trigger) + r'\.outputs\.'
                + re.escape(output) + r"\s*==\s*'true'", gate)
                for output in exported):
            required = ' or '.join(
                f'needs.{trigger}.outputs.{output}' for output in exported)
            findings.append(
                f"{wf}: job {name} does not require "
                f"{required} to be 'true', "
                f'so it relies on pr-bot-trigger alone to keep fork pull '
                f'requests away from a write-scoped token')
    if not dependants:
        # Otherwise a workflow whose work has come loose from its
        # trigger -- run in the trigger job itself, or in a job which
        # no longer needs it -- would pass with nothing gated at all.
        findings.append(
            f'{wf}: no job needs {trigger}, so none is gated on the '
            f'same-repo output it exports')
    return findings


# `git rev-parse HEAD` and nothing after it: the head path of the
# confirm step. HEAD^2 is the merge path, and is matched separately.
REV_PARSE_HEAD_RE = re.compile(r'rev-parse\s+HEAD(?![\^~\w])')


# The shared action the template resolves and confirms its checkout
# through, and the mode that confirms. Its logic lives in
# shakenfist/actions as tools/pr-review-ref.sh, whose tests run every
# path against a stub gh and real git repositories, so a step calling
# it is a confirm step without this check reading any shell.
CI_REVIEW_REF_ACTION = 'shakenfist/actions/pr-review-ref@main'


def calls_shared_ref_action(step, mode):
    """True when a step calls pr-review-ref in the given mode."""
    if step_action(step) != CI_REVIEW_REF_ACTION.split('@')[0]:
        return False
    return step_with_inputs(step).get('mode', '').strip('\'"') == mode


def calls_shared_confirm(step):
    """True when a step confirms its checkout through pr-review-ref."""
    return calls_shared_ref_action(step, 'confirm')


# What a confirm step's inputs must be: an expression reading the named
# output of one step, and nothing else.
SHARED_CONFIRM_INPUT_RE = r'^\$\{\{\s*steps\.([\w-]+)\.outputs\.%s\s*\}\}$'


def shared_confirm_input_findings(wf, steps, confirm):
    """Findings for a shared confirm step not fed by a shared resolve.

    The confirm call compares the checkout against its head-sha and
    merged inputs, so it is only as good as what it is handed. Each must
    read the output of that name from a step in the same job calling
    pr-review-ref with `mode: resolve`. The case that matters is a copy
    re-synced by hand from the inline shape, whose resolve step wrote
    head_sha: against the action that output is empty, and the confirm
    step then fails every run.
    """
    resolvers = {step_keys(step).get('id') for step in steps
                 if calls_shared_ref_action(step, 'resolve')}
    inputs = step_with_inputs(confirm)
    for name in ('head-sha', 'merged'):
        value = inputs.get(name, '').strip('\'"')
        match = re.match(SHARED_CONFIRM_INPUT_RE % re.escape(name), value)
        if not match or match.group(1) not in resolvers:
            return [
                f'{wf}: the confirm step\'s {name} input is '
                f'{value or "not set"}, not the {name} output of a '
                f'{CI_REVIEW_REF_ACTION} step with mode: resolve, so it '
                f'has nothing valid to confirm against']
    return []


# The outputs pr-review-ref declares in resolve mode, as its action.yml
# in shakenfist/actions names them. They are hyphenated where the
# inline resolve step's were not (head_sha), which is the misname a
# hand re-sync makes.
CI_REVIEW_RESOLVE_OUTPUTS = ('ref', 'head-sha', 'merged', 'reason')


STEP_OUTPUT_RE = re.compile(r'steps\.([\w-]+)\.outputs\.([\w-]+)')


def shared_resolve_output_findings(wf, steps):
    """Findings for a step reading an output pr-review-ref never sets.

    An undeclared output reads as empty rather than failing, so a copy
    half re-synced from the inline shape, in either direction, runs
    with nothing in it: a confirm step fed an empty head sha fails
    every run, and an inline one compares the checkout against the
    empty string and reports every push as having moved. Reading every
    step, rather than the confirm step's inputs alone, also covers the
    checkout's ref and the fallback notice's reason.
    """
    resolvers = {step_keys(step).get('id') for step in steps
                 if calls_shared_ref_action(step, 'resolve')}
    for step in steps:
        for match in STEP_OUTPUT_RE.finditer(strip_yaml_comments(step)):
            step_id, output = match.groups()
            if step_id in resolvers and output not in CI_REVIEW_RESOLVE_OUTPUTS:
                return [
                    f'{wf} reads steps.{step_id}.outputs.{output}, which '
                    f'{CI_REVIEW_REF_ACTION} does not set in resolve mode, '
                    f'so the step reading it is handed an empty value']
    return []


def confirm_step_findings(wf, content):
    """Findings for a re-review that does not confirm what it checked out.

    The resolve step validates a sha, then the checkout names a ref, and
    a push between the two moves what the ref reaches. The confirm step
    closes that on both paths: HEAD^2 against the validated head on the
    merge path, HEAD itself on the head fallback path. An earlier
    template ran it on the merge path only, behind an `if:`, so a
    fallback review could be of a commit nobody validated
    (shakenfist/development#172).

    Two shapes are confirm steps. The template calls
    CI_REVIEW_REF_ACTION with `mode: confirm`, and that is accepted
    when it is unconditional and fed by the action's resolve mode: the
    comparison is the action's, and is tested there. Copies made before
    the logic moved into the action carry it as inline shell, and those
    are read from the step's shell rather than its name, since the shell
    is what does the confirming: a step which compares HEAD^2 is the
    confirm step, whatever it is called. Both pass, so a repository that
    has not re-synced is not filed against for a copy that works. A mix
    of the two, half re-synced, passes only if no step reads an output
    the action does not set.

    For the inline shape this measures the step's shape, not its
    semantics: a step which names both revisions but no longer compares
    them, or no longer fails when they differ, still passes. The failure
    it is built to catch is a stale verbatim copy of the earlier
    template, which it does; a pass is not evidence that a rewritten
    step still works.
    """
    for _, body in workflow_job_blocks(content):
        steps = workflow_step_blocks(body)
        for step in steps:
            shared = calls_shared_confirm(step)
            script = strip_yaml_comments(step)
            if not shared and 'rev-parse HEAD^2' not in script:
                continue
            condition = step_keys(step).get('if')
            if condition:
                return [
                    f'{wf}: the confirm step is conditional (if: '
                    f'{condition}), so at least one checkout path goes '
                    f'unconfirmed']
            if not shared and not REV_PARSE_HEAD_RE.search(script):
                return [
                    f'{wf} confirms the checkout on the merge path only, '
                    f'so a review of the head fallback can be of a '
                    f'commit the resolve step never validated']
            misread = shared_resolve_output_findings(wf, steps)
            if misread:
                return misread
            if shared:
                return shared_confirm_input_findings(wf, steps, step)
            return []
    return [f'{wf} does not confirm that the tree it checked out is the '
            f'commit it resolved, so a push between the two is reviewed '
            f'with no warning']


def fork_gate_and_confirm_issues(repo):
    """The fork gate and confirm step findings for a repository.

    Absent workflows are skipped: a missing pr-re-review.yml is already a
    finding, and a missing pr-retest.yml is what is wanted.
    """
    findings = []
    for wf in CI_REVIEW_FORK_GATED_WORKFLOWS:
        content = repo.workflow(wf)
        if content is None:
            continue
        if wf == 'pr-re-review.yml':
            # A hand-rolled trigger is already a finding of its own (see
            # pr_re_review_open_codes_the_trigger()), and a second one
            # saying the same thing about the same file would be noise.
            if not pr_re_review_open_codes_the_trigger(repo):
                findings.extend(fork_gate_findings(wf, content))
            findings.extend(confirm_step_findings(wf, content))
        else:
            findings.extend(fork_gate_findings(wf, content))
    return findings


def secrets_inherit_issues(repo):
    """Findings for reviewer jobs which inherit secrets needlessly."""
    return [
        f'{wf} passes "secrets: inherit" to pr-auto-review.yml, which '
        'reads no secrets and authenticates with github.token, so '
        'every secret this repository holds is handed to a workflow '
        'in another repository for no benefit'
        for wf in pr_auto_review_callers_inheriting_secrets(repo)
    ]


class CiReviewAutomation(Check):
    id = 'ci-review-automation'
    spec = 'docs/audits/ci-review-automation.md'
    template = 'templates/ci-review-automation/'
    issue_title = 'CI review automation'

    def run(self, repo):
        """Check for automated review and developer automation workflows."""
        if repo.props['is_docs_only']:
            # cloudgood: only pr-re-review is expected. Every finding is
            # reported, in the order the main branch below reports them,
            # so that a repository is not told about one per run.
            missing = []
            if not repo.isfile('.github/workflows/pr-re-review.yml'):
                missing.append('pr-re-review.yml')
            issues = []
            if missing:
                issues.append(f'Missing workflows: {", ".join(missing)}')
            if pr_re_review_open_codes_the_trigger(repo):
                issues.append(
                    f'pr-re-review.yml does not use {CI_REVIEW_TRIGGER_ACTION}, '
                    f'so it hand-rolls the trigger handling and does not '
                    f"inherit the action's fork pull request guard")
            issues.extend(secrets_inherit_issues(repo))
            issues.extend(fork_gate_and_confirm_issues(repo))
            deployed = carries_retired_comment_addresser(repo.path)
            if deployed:
                issues.append(addresser_retired_detail(deployed))
            if issues and missing:
                return self.fail('; '.join(issues), missing=missing)
            if issues:
                return self.fail('; '.join(issues))
            return self.ok('Developer automation workflows exist')

        issues = []
        # Check developer automation workflows
        for wf in CI_REVIEW_DEVELOPER_WORKFLOWS:
            if not repo.isfile(f'.github/workflows/{wf}'):
                issues.append(f'Missing {wf}')

        # The automatic reviewer reaches the shared review action. See
        # the helper's docstring.
        if not automated_reviewer_workflows(repo):
            issues.append(
                f'No automated reviewer: no workflow other than '
                f'{" or ".join(CI_REVIEW_DEVELOPER_WORKFLOWS)} calls '
                f'{CI_REVIEW_REUSABLE_WORKFLOW} or uses shared action '
                f'{CI_REVIEW_SHARED_ACTION}'
            )

        # A hand-rolled pr-re-review.yml misses the shared action's fork
        # guard. See the helper's docstring.
        if pr_re_review_open_codes_the_trigger(repo):
            issues.append(
                f'pr-re-review.yml does not use {CI_REVIEW_TRIGGER_ACTION}, '
                f'so it hand-rolls the trigger handling and does not '
                f"inherit the action's fork pull request guard"
            )

        # "secrets: inherit" on the reviewer job hands every secret this
        # repository holds to a workflow in another one, for a workflow
        # which reads none. See the helper's docstring.
        issues.extend(secrets_inherit_issues(repo))

        # The fork gate on the work jobs, and the re-review's check that
        # it reviews the commit it validated. See the helpers'
        # docstrings.
        issues.extend(fork_gate_and_confirm_issues(repo))

        # The comment addresser is retired. See the helper's docstring.
        deployed = carries_retired_comment_addresser(repo.path)
        if deployed:
            issues.append(addresser_retired_detail(deployed))

        if issues:
            return self.fail('; '.join(issues))
        return self.ok(
            'Automated review and developer automation '
            'workflows are compliant')
