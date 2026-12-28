"""The criterion about superseded merge queue runs.

What a concurrency key is keyed on, for a workflow that runs in the
merge queue and holds a scarce runner while it does.
"""

import json
import re

from audit.check import Check, ToolFailure
from audit.github import GhCli
from audit.text.workflows import (
    CANCEL_IN_PROGRESS_RE, EVENT_NAME_EQUALITY_RE, MERGE_GROUP_FLOW_RE, MERGE_GROUP_TRIGGER_RE,
    RUNS_ON_RE, STATIC_ALLOWED_LABELS, WORKFLOW_CALL_FLOW_RE, WORKFLOW_CALL_TRIGGER_RE,
    concurrency_block, indented_block, is_bound_runner_value, job_with_inputs, parse_runner_labels,
    strip_yaml_comments, workflow_header, workflow_job_blocks,
)


# A deliberate exception, ideally with a reason beside it.
MERGE_GROUP_CANCEL_EXCEPTION_RE = re.compile(
    r'audit-ok:\s*merge-group-cancellation'
)


# The queue ref, and the contexts that resolve to something GitHub
# mints afresh on every rebuild of a merge group. Any of these in a
# concurrency group makes the group unique per rebuild, so the
# superseding group never joins it. These are substring tests, so
# 'github.ref' also covers github.ref_name and github.ref_type (the
# same queue branch without the refs/heads/ prefix), and
# 'github.event.merge_group.head_commit' covers its .id.
#
# github.sha is here because on merge_group it is the SHA of the
# per-attempt merge commit, not of the pull request head: it is as
# unique per rebuild as the queue branch, and it is the key somebody
# reaches for when they notice github.ref is wrong.
QUEUE_REF_CONTEXTS = (
    'github.ref',
    'github.sha',
    'github.run_id',
    'github.run_number',
    'github.run_attempt',
    'github.event.merge_group.head_ref',
    'github.event.merge_group.head_sha',
    'github.event.merge_group.head_commit',
)


# The branch that makes a github.ref-based key safe: the expression
# picks a different key when the event is a merge group.
MERGE_GROUP_BRANCH_RE = re.compile(
    r"github\.event_name\s*[=!]=\s*'merge_group'"
)


# The key that has to vary between the lanes of one matrix, and
# between two jobs that call the same reusable workflow. Without a
# matrix context in the group, a matrix's own lanes share a group and
# cancel each other -- which is not a wasted run but a cancelled
# required check, and a cancelled required check ejects the pull
# request from the queue.
MATRIX_CONTEXT_RE = re.compile(r'\bmatrix\.[A-Za-z_]')


INPUTS_CONTEXT_RE = re.compile(r'\binputs\.[A-Za-z_]')


# The fleet convention for telling one invocation of a reusable
# workflow from another on the same ref. A callee cannot see its
# caller's job name, so the caller has to say which invocation it is;
# shakenfist/actions' smoke-cluster.yml declares this input for
# exactly that reason. Required only where a callee is invoked more
# than once per ref, which is the only time invocations can collide.
CONCURRENCY_KEY_INPUT = 'concurrency_key'


# Callees this audit can actually see. An in-repo callee is read from
# the clone; a shakenfist/ callee is a fleet repository the audit runs
# against in its own right. Anything else is a concurrency group
# nobody here has checked, and the caller cannot fix it.
AUDITED_CALLEE_PREFIXES = ('./', 'shakenfist/')


USES_WORKFLOW_RE = re.compile(
    r'^\s*uses:\s*(\S+\.github/workflows/\S+)\s*$'
)


def cancels_superseded_merge_groups(block):
    """Does a concurrency block cancel a superseded merge group?

    Two requirements: cancel-in-progress must be on, and the group
    must not be keyed on anything the queue mints afresh per rebuild
    unless the expression compares the event name with 'merge_group'.
    What the merge_group branch then keys on is not read: a branch
    that picks github.sha there still passes, so this catches the
    common mistake of no branch at all rather than proving the key
    stable.
    """
    if block is None:
        return False, 'no concurrency block'
    if not CANCEL_IN_PROGRESS_RE.search(block):
        return False, 'cancel-in-progress is not true'
    if not any(ctx in block for ctx in QUEUE_REF_CONTEXTS):
        return True, None
    if MERGE_GROUP_BRANCH_RE.search(block):
        return True, None
    return False, 'group is keyed on the per-attempt queue ref'


def job_excluded_from_merge_group(body):
    """Does a job's `if:` keep it off merge_group events?

    Two forms count, and both appear in the fleet:

    * an inequality against 'merge_group' -- ryll's smoke tier, and
      kerbside's whole-lane skip, are written this way;
    * a condition that names one or more events by equality, none of
      which is 'merge_group' -- instar's ci-tooling is
      `github.event_name == 'pull_request' && ...`.

    A job whose condition cannot be read either way is treated as
    reachable, which errs toward auditing it. The second form is read
    as constraining the whole condition, so a job would be wrongly
    exempted by an `if:` that ORs an event equality with a term that
    does not mention the event at all. Nothing in the fleet is
    written that way, and the alternative -- parsing the boolean
    structure of a GitHub expression -- buys accuracy that is not
    yet needed.
    """
    body = strip_yaml_comments(body)
    if re.search(r"github\.event_name\s*!=\s*'merge_group'", body):
        return True
    events = EVENT_NAME_EQUALITY_RE.findall(body)
    return bool(events) and 'merge_group' not in events


def job_uses_workflow(body):
    """The reusable workflow a job delegates to, or None.

    Such a job has no runner of its own; the concurrency group that
    matters lives in the callee, which this audit checks where it is
    defined. What is checked here instead is that two invocations of
    one callee can be told apart.
    """
    for line in strip_yaml_comments(body).splitlines():
        match = USES_WORKFLOW_RE.match(line)
        if match:
            return match.group(1)
    return None


def job_matrix_block(body):
    """The `matrix:` mapping of a job, or None when it has none."""
    strategy = indented_block(body, 'strategy')
    if strategy is None:
        return None
    return indented_block(strategy, 'matrix')


def job_runs_on_scarce_runner(body):
    """Does a job hold a scarce self-hosted runner while it runs?

    Every self-hosted pool except `static` qualifies. The path-filter
    audit uses the narrower 'vm' label, which is right for the
    question it asks -- 'vm' marks the lanes that build clouds -- but
    wrong for this one: instar's ephemeral runners are tagged
    [self-hosted, debian-12, xl] with no 'vm' label at all, and an
    abandoned merge group holds one of those just as firmly. The
    static pool -- STATIC_ALLOWED_LABELS, 'persistent' included -- is
    the exception: always-on, shared, and its jobs are seconds long.

    A `runs-on:` that is an expression is resolved as far as the
    matrix it reads: `runs-on: ${{ matrix.os }}` over a matrix whose
    values are self-hosted label lists is a scarce job, and reading
    it as unresolvable -- which is what parse_runner_labels alone
    does -- would drop a whole matrix of cloud builds out of the
    audit. An expression over a matrix with no self-hosted value in
    it, ryll's GitHub-hosted Windows and macOS builds, stays out of
    scope: there is no fleet runner to starve.
    """
    matrix = job_matrix_block(body)
    for line in strip_yaml_comments(body).splitlines():
        match = RUNS_ON_RE.match(line)
        if not match:
            continue
        # A job bound to its own runner holds an ephemeral VM, but its
        # bind- element is always an expression, so it is read from
        # the raw elements before the matrix resolution below.
        if is_bound_runner_value(match.group(1)):
            return True
        labels = parse_runner_labels(match.group(1))
        if labels is None:
            # An expression. It can only be scarce if the matrix it
            # reads names a self-hosted pool other than static.
            if matrix is None or 'self-hosted' not in matrix:
                continue
            # Innermost lists only. A matrix writes its lanes as a
            # nested list, and an outer-bracket pattern matches from
            # the outer '[', so the first lane arrived as
            # '[[self-hosted, ...' and parse_runner_labels read
            # '[self-hosted' as a label. 'self-hosted' was then absent
            # and the lane skipped, which dropped a one-lane matrix
            # out of this audit entirely, and with it any matrix whose
            # only scarce lane is first.
            for value in re.findall(r'\[[^\[\]]*\]', matrix):
                resolved = parse_runner_labels(value)
                if not resolved or 'self-hosted' not in resolved:
                    continue
                if set(resolved) - STATIC_ALLOWED_LABELS:
                    return True
            continue
        if 'self-hosted' not in labels:
            continue
        if set(labels) - STATIC_ALLOWED_LABELS:
            return True
    return False


def workflow_declares_inputs(content):
    """Does a reusable workflow declare any `workflow_call` inputs?"""
    call = indented_block(workflow_header(content), 'workflow_call')
    if call is None:
        return False
    return indented_block(call, 'inputs') is not None


def lane_key_is_distinct(block, has_matrix):
    """Does a matrix job's concurrency group vary between its lanes?

    A matrix whose lanes share one group is not a wasted run: the
    lanes cancel each other, the queue sees a cancelled required
    check, and the pull request is ejected. Which makes this the more
    expensive half of getting concurrency wrong, and the half a group
    keyed on github.ref accidentally got right.
    """
    if not has_matrix or block is None:
        return True
    return bool(MATRIX_CONTEXT_RE.search(block))


def reusable_invocation_offenders(wf, invocations):
    """Check that two invocations of one callee can be told apart.

    A job that calls a reusable workflow has no concurrency group of
    its own -- the callee's group is the one that matters, and this
    audit checks it where the callee is defined. What cannot be seen
    from there is how many times one ref invokes it. shakenfist's
    merge tier calls smoke-cluster.yml five times, four of them the
    lanes of one matrix, and every one of those invocations lands in
    the callee's group; they are distinct only because the caller
    passes a per-invocation concurrency_key. Drop it and the lanes
    cancel each other, which ejects the pull request from the queue.

    So the requirement lands on the caller, and only where
    invocations can collide: a callee invoked once per ref, with no
    matrix behind it, has nothing to be distinct from.
    """
    problems = []
    for callee, calls in sorted(invocations.items()):
        if not callee.startswith(AUDITED_CALLEE_PREFIXES):
            names = ', '.join(sorted(name for name, _, _ in calls))
            problems.append(
                f'{wf}:{names} (calls {callee}, whose concurrency '
                f'group is outside the audited fleet)'
            )
            continue
        if len(calls) == 1 and not calls[0][2]:
            continue
        seen = {}
        for name, inputs, has_matrix in sorted(calls):
            key = inputs.get(CONCURRENCY_KEY_INPUT)
            if key is None:
                problems.append(
                    f'{wf}:{name} (invokes {callee} more than once '
                    f'per ref with no {CONCURRENCY_KEY_INPUT} input '
                    f'to tell the invocations apart)'
                )
                continue
            if has_matrix and not MATRIX_CONTEXT_RE.search(key):
                problems.append(
                    f'{wf}:{name} ({CONCURRENCY_KEY_INPUT} is the '
                    f'same for every matrix lane)'
                )
                continue
            if key in seen:
                problems.append(
                    f'{wf}:{name} (passes the same '
                    f'{CONCURRENCY_KEY_INPUT} as {seen[key]})'
                )
                continue
            seen[key] = name
    return problems


def merge_queue_is_serial(repo_name, org, github=None):
    """Is the default branch's merge queue building one entry at a time?

    Returns True, False, or None when the branch has no merge queue.
    The base_ref key this audit requires aliases every live entry in a
    queue, which is safe only while the queue builds one at a time --
    with speculative stacking, entry N+1's run would be cancelled by
    entry N's, and a cancelled required check ejects it. The
    merge-queue-config audit is what holds the fleet to
    max_entries_to_build: 1.

    GitHub not answering raises ToolFailure rather than returning
    None, which would read as "no queue" and pass a group this audit
    could not judge.
    """
    client = github if github is not None else GhCli()
    branch = client.api_answer(
        f'repos/{org}/{repo_name}', 'the default branch',
        jq='.default_branch')
    rules = client.api_answer(
        f'repos/{org}/{repo_name}/rules/branches/'
        f'{branch.stdout.strip()}', 'branch rules')
    try:
        parsed = json.loads(rules.stdout)
    except json.JSONDecodeError as e:
        raise ToolFailure(
            f'Could not parse the branch rules response: {e}') from e
    if not isinstance(parsed, list) or not all(isinstance(r, dict) for r in parsed):
        raise ToolFailure(
            'Could not parse the branch rules response: expected a list of rules')

    entries = [
        (r.get('parameters') or {}).get('max_entries_to_build')
        for r in parsed if r.get('type') == 'merge_queue'
    ]
    if not entries:
        return None
    return all(e == 1 for e in entries)


class MergeGroupCancellation(Check):
    id = 'merge-group-cancellation'
    spec = 'docs/audits/merge-group-cancellation.md'
    template = None
    issue_title = 'Merge group run cancellation'

    def run(self, repo):
        """Check merge group runs cancel exactly what they should.

        A job reachable on a merge_group event that holds a scarce
        self-hosted runner must be in a concurrency group that a
        superseding merge group joins, and that its own siblings do not.
        Both halves have teeth, and they pull in opposite directions.

        Cancelling too little is what this audit was written for.
        github.ref does not group a job with its successor: on
        merge_group it is the per-attempt queue branch
        gh-readonly-queue/<base>/pr-<N>-<SHA>, GitHub mints a fresh SHA
        on every rebuild of the group, and so every rebuild lands in a
        group of its own and nothing is ever cancelled. The superseded
        runs build complete clouds against a queue branch GitHub has
        already abandoned, on an under-cloud shared with every other
        repository in the fleet. github.sha, github.run_id and the
        merge_group head contexts are the same mistake wearing a
        different name.

        Cancelling too much is worse, and is what the rest of the checks
        are for. Two lanes of one matrix, or two jobs invoking one
        reusable workflow, that share a concurrency group cancel each
        other inside a single run -- and a cancelled required check does
        not merely waste a runner, it ejects the pull request from the
        queue. So a matrix job's group must carry a matrix context, and
        a caller that invokes one reusable workflow more than once per
        ref must pass a per-invocation concurrency_key.

        Reusable (workflow_call) workflows are in scope, and
        unconditionally: they inherit the caller's event, so a callee
        keyed on github.ref carries the defect on behalf of every caller,
        and a callee published for the fleet cannot know what event it
        will see. Inferring reachability from in-repo callers was tried
        and is wrong -- it exempted shakenfist/actions' smoke-cluster.yml,
        which every shakenfist merge group runs four nested clusters
        through, on the strength of a scheduled canary calling it too. A
        callee that declares inputs must also key its group on one of
        them, because a group made only of caller contexts is the same
        group for every invocation on a ref.

        The cost of that conservatism is reusable workflows that really
        cannot see a merge group -- one called only on issue_comment,
        say -- which carry the audit-ok marker with that as the stated
        reason. The marker is
        read per job, and only exempts a whole file when it appears above
        the jobs: key: a workflow file here runs to eight hundred lines
        and fifteen jobs, and one job's stated exception should not
        quietly stop the other fourteen being measured.

        Cancelling is only safe at all because the merge-queue-config
        audit holds the fleet to max_entries_to_build: 1, which makes any
        other in-flight merge_group run superseded by definition. Where
        that is not true, the base_ref key this audit asks for would
        alias two live entries, so the precondition is checked here
        rather than left as a note in the specification.
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        offenders = []
        audited = 0
        saw_merge_group = False
        keyed_on_base_ref = False
        for wf in sorted(workflows):
            content = repo.workflow(wf)

            # Triggers are read from the header alone, and in both
            # spellings: `on: [workflow_call]` is as reusable as the
            # block form, and a key below jobs: is never a trigger.
            header = workflow_header(content)
            triggered = bool(
                MERGE_GROUP_TRIGGER_RE.search(header)
                or MERGE_GROUP_FLOW_RE.search(header)
            )
            reusable = bool(
                WORKFLOW_CALL_TRIGGER_RE.search(header)
                or WORKFLOW_CALL_FLOW_RE.search(header)
            )
            if not (triggered or reusable):
                continue
            saw_merge_group = True

            if MERGE_GROUP_CANCEL_EXCEPTION_RE.search(header):
                continue

            workflow_block = concurrency_block(header)
            needs_input_key = reusable and workflow_declares_inputs(content)
            invocations = {}
            for name, body in workflow_job_blocks(content):
                if MERGE_GROUP_CANCEL_EXCEPTION_RE.search(body):
                    continue
                if triggered and job_excluded_from_merge_group(body):
                    continue

                callee = job_uses_workflow(body)
                if callee:
                    invocations.setdefault(callee, []).append((
                        name,
                        job_with_inputs(body),
                        job_matrix_block(body) is not None,
                    ))
                    continue

                if not job_runs_on_scarce_runner(body):
                    continue
                audited += 1

                block = concurrency_block(body)
                if block is None:
                    block = workflow_block
                ok, reason = cancels_superseded_merge_groups(block)
                if not ok:
                    offenders.append(f'{wf}:{name} ({reason})')
                    continue
                if MERGE_GROUP_BRANCH_RE.search(block):
                    keyed_on_base_ref = True
                if not lane_key_is_distinct(
                        block, job_matrix_block(body) is not None):
                    offenders.append(
                        f'{wf}:{name} (every matrix lane shares one '
                        f'concurrency group, so the lanes cancel each '
                        f'other)'
                    )
                    continue
                if needs_input_key and not INPUTS_CONTEXT_RE.search(block):
                    offenders.append(
                        f'{wf}:{name} (a reusable workflow group made '
                        f'only of caller contexts is the same group for '
                        f'every invocation on a ref)'
                    )

            offenders.extend(
                reusable_invocation_offenders(wf, invocations)
            )
            audited += sum(len(c) for c in invocations.values())

        if not saw_merge_group:
            return self.skip(
                f'No merge_group or reusable workflow among '
                f'{len(workflows)} workflow(s)')

        if keyed_on_base_ref:
            # GitHub not answering costs this check its verdict only
            # when the workflow files have not already given one. A
            # fail resting on what is on disk is a finding whatever the
            # queue is set to, and merge-queue-config reports the same
            # API failure for itself, so it is not lost.
            try:
                serial = merge_queue_is_serial(repo.name, repo.org, repo.github)
            except ToolFailure:
                if not offenders:
                    raise
                serial = None
            if serial is False:
                offenders.append(
                    'the merge queue on the default branch builds more than '
                    'one entry at a time, so a group keyed on '
                    'merge_group.base_ref aliases live entries and would '
                    'cancel one of them (see docs/audits/merge-queue-config.md)'
                )

        if offenders:
            return self.fail(
                f'{len(offenders)} problem(s) with merge_group '
                f'cancellation: {", ".join(offenders)}. A group must '
                f'be shared with the run that supersedes it -- key it '
                f'on github.event.merge_group.base_ref rather than '
                f'anything minted per rebuild -- and not shared with '
                f'anything running beside it. See '
                f'docs/audits/merge-group-cancellation.md, or mark a '
                f'deliberate exception with an "audit-ok: '
                f'merge-group-cancellation" comment')

        return self.ok(
            f'{audited} job(s) reachable on merge_group cancel '
            f'superseded queue entries without cancelling each other')
