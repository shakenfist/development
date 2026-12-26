"""The criteria about what CI does and how it is wired.

Permissions, linting, path filters on the expensive lanes, merge group
cancellation, the review automation, secret scanning, the devpi
fallback the self-hosted runners depend on, and whether a workflow that
fires unattended has ever actually worked.

These are the criteria most often about a workflow's shape rather than
its content: which jobs a trigger reaches, what a concurrency key is
keyed on, whether a lane that costs a VM is filtered.
"""

import base64
import json
import os
import re
import urllib.parse

from audit.check import Check, ToolFailure
from audit.github import GhCli
from audit.files import (
    WALK_SKIP, check_file_contains, file_mentions, workflow_has_permissions,
    workflows_inheriting_secrets_into,
)
from audit.text.markdown import iter_markdown_headings, normalise_heading
from audit.text.pre_commit import item_value, scan_pre_commit_yaml
from audit.text.workflows import (
    CANCEL_IN_PROGRESS_RE, EVENT_NAME_EQUALITY_RE, GITHUB_HOSTED_LABEL_RE, MERGE_GROUP_FLOW_RE,
    MERGE_GROUP_TRIGGER_RE, RUNS_ON_RE, SCHEDULE_TRIGGER_RE, STATIC_ALLOWED_LABELS, WORKFLOW_CALL_FLOW_RE,
    WORKFLOW_CALL_TRIGGER_RE, concurrency_block, flow_trigger_re, indented_block, is_bound_runner_value,
    job_is_push_guarded, job_is_tag_guarded, job_level_keys, job_needs, job_outputs, job_with_inputs,
    jobs_inheriting_secrets, mapping_entries, parse_runner_labels, scalar_trigger_re, step_action, step_keys,
    step_with_inputs, strip_yaml_comments, trigger_re, workflow_header, workflow_job_blocks,
    workflow_job_key_lines, workflow_step_blocks,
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


# Except where they are a composite action's own source. shakenfist/actions
# is in the audit matrix and is the canonical home of
# review-pr-with-claude/render-review.py and its schema -- the copies every
# project's reviewer actually runs, and the ones this retirement points
# projects at instead of their own. Searching by bare filename cannot tell
# those from a deployed leftover, and the finding tells the maintainer to
# remove the whole chain in one commit, so acting on it would delete the
# renderer out from under the reviewer in every repository at once. An
# action manifest beside the file is what distinguishes the two: it means
# the directory is the action, not a copy of somebody else's. Both
# spellings, because Actions accepts both and the cost of missing one is
# the false finding this exists to prevent.
COMPOSITE_ACTION_MANIFESTS = ('action.yml', 'action.yaml')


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
        # See COMPOSITE_ACTION_MANIFESTS: the action's own source is not
        # a deployed copy of the retired chain.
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


# The four things CiReviewAutomation can name in a finding beyond a
# missing file. A maintainer following an audit issue has to
# land on a spec page that states the thing they are being measured
# against, and a rewrite of that page dropped the shared action while
# the check went on filing it -- so the names live here and
# CiReviewAutomationSpecTest asserts the page carries every one.
#
# pr-retest.yml is retired: neither its absence nor a copy still waiting
# to be deleted is a finding. A copy which has lost its fork gate is; see
# CI_REVIEW_FORK_GATED_WORKFLOWS.
CI_REVIEW_DEVELOPER_WORKFLOWS = ('pr-re-review.yml',)


CI_REVIEW_SHARED_ACTION = 'review-pr-with-claude@main'


CI_REVIEW_REUSABLE_WORKFLOW = (
    'shakenfist/actions/.github/workflows/pr-auto-review.yml@main')


def automated_reviewer_workflows(repo):
    """The workflows which review pull requests through the shared action.

    Either reference counts: the reusable pr-auto-review.yml reaches
    review-pr-with-claude itself, so a caller of it never names the
    action, while a hand-written reviewer job names the action directly.

    The developer workflow is not a candidate. pr-re-review.yml names
    the action because a maintainer can ask it for another review, so
    while it counted, every repository carrying it passed this
    requirement whatever its automatic reviewer was -- or with no
    automatic reviewer at all (shakenfist/development#233).

    A reference in a full-line comment does not count, so a
    commented-out reviewer job is not a reviewer.

    Returns the matching workflow file names, sorted.
    """
    return sorted(
        wf for wf in repo.workflows()
        if wf not in CI_REVIEW_DEVELOPER_WORKFLOWS
        and any(
            file_mentions(repo, f'.github/workflows/{wf}', needle)
            for needle in (CI_REVIEW_SHARED_ACTION,
                           CI_REVIEW_REUSABLE_WORKFLOW)))


CI_REVIEW_TRIGGER_ACTION = 'shakenfist/actions/pr-bot-trigger@main'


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


# The trigger events that run a workflow on proposed changes:
# pull_request on the PR itself and merge_group in the merge queue.
# Anchored to line start so expression contexts like
# "github.event_name == 'pull_request'" do not match, and the colon
# requirement keeps pull_request_target (a different event with
# different security properties) out of scope. The flow form catches
# "on: [push, pull_request]" style triggers.
PR_TRIGGER_RE = re.compile(
    r'^\s*(pull_request|merge_group):', re.MULTILINE
)


PR_TRIGGER_FLOW_RE = re.compile(
    r'^on:\s*\[[^\]]*\b(pull_request|merge_group)\b', re.MULTILINE
)


# Marks a deliberate exception to the expensive-lane path filter
# check: a lane that must run even when only docs or review marks
# changed. Anywhere in the workflow file, ideally with a reason.
PATH_FILTER_EXCEPTION_RE = re.compile(r'audit-ok:\s*no-path-filter')


def pull_request_path_filters(code):
    """The pull_request trigger's `paths-ignore` and `paths` blocks.

    Returns a pair, each the block's text or None where the trigger
    has no such key -- including where there is no block-form
    pull_request trigger at all, as with `on: [pull_request]`, which
    cannot carry a filter. `code` has had its comments stripped.
    """
    on = indented_block(workflow_header(code), 'on')
    trigger = indented_block(on, 'pull_request') if on is not None else None
    if trigger is None:
        return None, None
    # A list is written inline (`paths-ignore: ['docs/**']`) as often as
    # below its key, and the inline value is all there is of the first.
    keys = job_level_keys(trigger)
    return tuple(
        (keys[key] or indented_block(trigger, key) or '') if key in keys else None
        for key in ('paths-ignore', 'paths'))


def is_dedicated_scanner_workflow(content):
    """Does this workflow do nothing but scan content?

    The exemption from path filtering exists because a scanner has
    to read the human-written text a filter would skip -- a secret,
    or an instruction aimed at an agent, lands in docs or review
    notes as easily as in code. That is an argument about the
    scanner job, not about the file it happens to live in, so it
    only carries the whole workflow when the whole workflow is
    scanners.

    Asking merely whether a scanner is mentioned anywhere gave
    shakenfist/actions a pass for a ci.yml that ran lint, unit
    tests and the LLM reviewer on ephemeral VMs for every
    documentation typo, on the strength of the gitleaks job sitting
    beside them.
    """
    jobs = workflow_job_blocks(content)
    if not jobs:
        return False
    return all(
        job_runs_a_scanner(body) for _name, body in jobs
    )


def job_runs_a_scanner(body):
    """Does a job body invoke a content scanner, outside comments?

    CONTENT_SCANNERS rather than SECRET_SCANNERS: what earns the
    exemption is that the job has to read the text a path filter
    would skip, which is as true of the agent-context linter as it
    is of the credential scanner. CONTENT_SCANNERS is defined next
    to SECRET_SCANNERS further down this file, and is read at call
    time rather than at import.

    Full-line comments do not count, for the reason file_mentions()
    gives: a job routinely names a tool in a header comment
    explaining that something else runs it, and matching those would
    let one such comment in an unrelated lane make a whole workflow
    look like a dedicated scanner. actions/ci.yml has exactly that
    shape -- a comment in its lint job mentioning gitleaks-scan.sh.
    """
    for line in body.splitlines():
        if line.lstrip().startswith('#'):
            continue
        if any(scanner in line for scanner in CONTENT_SCANNERS):
            return True
    return False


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


# The local devpi PyPI cache. A job that points pip at it via
# PIP_INDEX_URL must also set PIP_EXTRA_INDEX_URL (pypi) as a fallback:
# devpi's root/pypi mirror serves an empty index the first time it is
# asked for a package it has not cached, so without a fallback pip
# reports "from versions: none" and the job fails on that cold-cache
# miss. Matches both the LAN address and the TLS hostname.
DEVPI_INDEX_RE = re.compile(
    r'PIP_INDEX_URL\s*:\s*\S*'
    r'(?:192\.168\.1\.15:3141|devpi\.home\.stillhq\.com)'
)


PIP_EXTRA_INDEX_RE = re.compile(r'PIP_EXTRA_INDEX_URL\s*:')


# The devpi PyPI cache moved to 192.168.1.15 some time ago; the old
# 192.168.1.4 address no longer resolves to a running server, so any
# workflow still pointing pip at it fails every install. The negative
# lookahead stops 192.168.1.4 from also matching 192.168.1.40 through
# 192.168.1.49.
DEVPI_STALE_IP_RE = re.compile(r'192\.168\.1\.4(?!\d)')


DEVPI_CURRENT_IP = '192.168.1.15'


def env_mapping_has_sibling(lines, idx, pattern):
    """Whether a sibling key in the same YAML mapping matches pattern.

    `lines[idx]` is a mapping key (e.g. PIP_INDEX_URL). We scan the
    contiguous run of lines belonging to the same mapping -- those
    indented at least as far as `lines[idx]`, with blank lines treated
    as continuation -- and return True if any line at exactly that
    key's indentation matches `pattern`. Scoping to a single env block
    means an unrelated job elsewhere in the same workflow file cannot
    mask a missing fallback.
    """
    def indent_of(s):
        return len(s) - len(s.lstrip())

    indent = indent_of(lines[idx])

    start = idx
    while start > 0:
        prev = lines[start - 1]
        if prev.strip() == '' or indent_of(prev) >= indent:
            start -= 1
        else:
            break
    end = idx
    while end + 1 < len(lines):
        nxt = lines[end + 1]
        if nxt.strip() == '' or indent_of(nxt) >= indent:
            end += 1
        else:
            break

    for j in range(start, end + 1):
        line = lines[j]
        if (line.strip() and indent_of(line) == indent
                and pattern.search(line)):
            return True
    return False


# Scanners we accept, by the name they are invoked under. gitleaks
# is the reference implementation; the others are equivalent enough
# that requiring a specific one would be churn for no gain.
SECRET_SCANNERS = ['gitleaks', 'trufflehog', 'detect-secrets']


# Tools whose job is reading the repository's own human-written
# content for something dangerous, used by the path-filter exemption
# in ExpensiveLanePathFilter. A superset of SECRET_SCANNERS, because
# the exemption's argument is not specific to credentials: skillsaw
# lints the agent context for instructions smuggled into text an agent
# will load, and a prompt aimed at an agent lands in a document at
# least as readily as a key does.
#
# Kept separate from SECRET_SCANNERS so the two questions stay
# separate. SecretScanningCi asks whether this repository scans for
# credentials at all, and skillsaw is not an answer to that.
CONTENT_SCANNERS = SECRET_SCANNERS + ['skillsaw']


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


class WorkflowPermissions(Check):
    id = 'workflow-permissions'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards'
    column = 'Permissions'

    def run(self, repo):
        """Check all workflows have top-level permissions blocks."""
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        missing = [
            wf for wf in workflows
            if not workflow_has_permissions(repo, wf)
        ]

        if missing:
            return self.fail(
                f'{len(missing)} workflow(s) missing top-level '
                f'permissions: {", ".join(sorted(missing))}', missing=sorted(missing))
        return self.ok(
            f'All {len(workflows)} workflows have '
            f'top-level permissions')


class PreCommitConfig(Check):
    id = 'pre-commit-config'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (linting)'
    column = 'Linting'

    def run(self, repo):
        """Check for .pre-commit-config.yaml."""
        if not repo.exists('.pre-commit-config.yaml'):
            return self.fail('Missing .pre-commit-config.yaml')
        return self.ok('.pre-commit-config.yaml exists')


class DevpiFallback(Check):
    id = 'devpi-fallback'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (devpi cache fallback)'
    column = 'devpi fallback'

    def run(self, repo):
        """Check devpi-backed jobs set a pypi fallback index.

        A job that points pip at the local devpi cache via PIP_INDEX_URL
        must also set PIP_EXTRA_INDEX_URL in the same env block so a devpi
        cold-cache miss (an empty index for a first-touch package) falls
        back to pypi instead of failing the job with "from versions:
        none".
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        devpi_seen = False
        offenders = []
        for wf in sorted(repo.workflows()):
            lines = repo.workflow(wf).splitlines()

            for i, line in enumerate(lines):
                if not DEVPI_INDEX_RE.search(line):
                    continue
                devpi_seen = True
                if not env_mapping_has_sibling(
                    lines, i, PIP_EXTRA_INDEX_RE
                ):
                    offenders.append(f'{wf}:{i + 1}')

        if not devpi_seen:
            return self.skip('No jobs use the local devpi cache')
        if offenders:
            return self.fail(
                f'{len(offenders)} devpi-backed env block(s) missing '
                f'a PIP_EXTRA_INDEX_URL pypi fallback: '
                f'{", ".join(offenders)}. Add '
                f'"PIP_EXTRA_INDEX_URL: https://pypi.org/simple/" '
                f'alongside PIP_INDEX_URL so a devpi cold-cache miss '
                f'(empty index for a first-touch package) falls back '
                f'to pypi instead of failing with '
                f'"from versions: none"')
        return self.ok('All devpi-backed jobs set a PIP_EXTRA_INDEX_URL fallback')


class DevpiStaleIp(Check):
    id = 'devpi-stale-ip'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (devpi cache address)'
    column = 'devpi IP'

    def run(self, repo):
        """Check workflows do not reference the retired devpi address.

        The devpi PyPI cache moved to 192.168.1.15; the old 192.168.1.4
        host no longer exists, so a job still pointing pip at it (via
        PIP_INDEX_URL, PIP_TRUSTED_HOST, or anywhere else) fails every
        install. Flag any workflow line referencing the retired address.
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        offenders = []
        for wf in sorted(repo.workflows()):
            lines = repo.workflow(wf).splitlines()

            for i, line in enumerate(lines):
                if DEVPI_STALE_IP_RE.search(line):
                    offenders.append(f'{wf}:{i + 1}')

        if offenders:
            return self.fail(
                f'{len(offenders)} reference(s) to the retired devpi '
                f'address 192.168.1.4: {", ".join(offenders)}. The '
                f'devpi PyPI cache now lives at {DEVPI_CURRENT_IP}; '
                f'point PIP_INDEX_URL/PIP_TRUSTED_HOST there instead '
                f'(192.168.1.4 no longer exists, so pip fails every '
                f'install against it)')
        return self.ok('No references to the retired devpi address')


class ExpensiveLanePathFilter(Check):
    id = 'expensive-lane-path-filter'
    spec = 'docs/audits/expensive-lane-path-filter.md'
    template = None
    issue_title = 'Expensive lane path filtering'

    def run(self, repo):
        """Check expensive PR lanes are path-filtered.

        Ephemeral VM runners (the 'vm' label) are the expensive pool:
        the lanes on them build clouds or boot guests, and a run costs
        tens of minutes to hours. A pull request or merge queue entry
        touching only content no lane exercises -- docs/ and the
        review-tracking state -- should not pay for them, so every
        workflow running vm jobs on pull_request or merge_group must be
        path-filtered, and the filter must exclude the repository's
        non-code content: docs/** where a docs/ directory exists, and
        REVIEWS.md where review tracking is deployed.

        Two mechanisms count. A workflow backing no required status
        check may use trigger-level paths/paths-ignore. A workflow
        backing a required check must use a filter job instead (e.g.
        dorny/paths-filter feeding job-level ifs, as kerbside's
        check_paths jobs do): a required check in a paths-ignore'd
        workflow never reports on a filtered PR, and a required check
        that never reports blocks the merge forever, while a skipped
        one satisfies it. An inclusion-style trigger filter (paths:
        listing what the lane exercises, as rust workflows do) excludes
        everything else by construction, so it passes without pattern
        checks. Deliberate exceptions are marked with an
        'audit-ok: no-path-filter' comment in the workflow file.

        Dedicated content-scanner workflows -- detected as an
        unfiltered workflow all of whose jobs invoke a CONTENT_SCANNERS
        tool -- are exempt: their whole point is to read the
        human-written text a filter would skip, since a secret, or an
        instruction smuggled into an agent's context, lands in docs or
        review marks as easily as in code. That is the same reasoning that keeps
        content scanners out of paths-ignore in the review-tracking
        adoption procedure (see workflow-standards.md). A workflow that
        mixes scanner jobs with expensive lanes and already carries a
        filter is still held to the exclusion requirements; its scanner
        jobs should simply not consume the filter's output.

        Repositories with neither a docs/ directory nor review tracking
        have nothing for a filter to exclude and are not applicable.
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        excludables = []
        if os.path.isdir(os.path.join(repo.path, 'docs')):
            excludables.append(('docs/', 'docs/**'))
        if repo.exists('.vscode/review-scope.toml'):
            excludables.append(('review marks', 'REVIEWS.md'))
        if not excludables:
            return self.skip(
                'No docs/ directory and no review tracking, so '
                'there is no non-code content for a filter to '
                'exclude')

        offenders = []
        expensive = 0
        for wf in sorted(workflows):
            content = repo.workflow(wf)

            if not (PR_TRIGGER_RE.search(content)
                    or PR_TRIGGER_FLOW_RE.search(content)):
                continue

            has_vm = False
            for line in content.splitlines():
                match = RUNS_ON_RE.match(line)
                if not match:
                    continue
                labels = parse_runner_labels(match.group(1))
                if labels and 'vm' in labels:
                    has_vm = True
                    break
                # A job bound to its own runner is a VM job with no
                # 'vm' label, and its bind- element is always an
                # expression, so parse_runner_labels() cannot see it.
                if is_bound_runner_value(match.group(1)):
                    has_vm = True
                    break
            if not has_vm:
                continue
            expensive += 1

            if PATH_FILTER_EXCEPTION_RE.search(content):
                continue

            # Comments are dropped before anything below is matched: a
            # "# TODO: also ignore docs/**" is not an exclusion. And the
            # trigger-level filters are read from the pull_request
            # trigger alone, since a push trigger's paths: does nothing
            # for a pull request (merge_group takes no path filters).
            code = strip_yaml_comments(content, trailing=True)
            pr_ignore, pr_include = pull_request_path_filters(code)
            has_ignore = pr_ignore is not None
            has_include = pr_include is not None
            has_filter_job = 'paths-filter' in code

            if not (has_ignore or has_include or has_filter_job):
                # A workflow that is nothing but content scanning is
                # exempt by design: scanning the text a filter would
                # skip is the whole job. A workflow that merely
                # contains a scanner is not -- see
                # is_dedicated_scanner_workflow. The exemption does not
                # extend to workflows that carry a filter either: a
                # monolithic workflow mixing scanner jobs with
                # expensive lanes (ryll's ci.yml) is held to the
                # exclusion requirements below, and its scanner jobs
                # should simply not consume the filter's output.
                if is_dedicated_scanner_workflow(content):
                    continue
                if any(s in content for s in CONTENT_SCANNERS):
                    offenders.append(
                        f'{wf} (no path filtering; a scanner job does '
                        f'not exempt the expensive jobs beside it -- '
                        f'filter the workflow and leave the scanner job '
                        f'off the filter)'
                    )
                    continue
                offenders.append(f'{wf} (no path filtering)')
                continue

            if has_include and not (has_ignore or has_filter_job):
                # An inclusion list runs the lane only when the listed
                # paths change, so docs and review marks are excluded
                # by construction.
                continue

            # Trigger-level exclusion is judged by the paths-ignore list
            # itself; a filter job's patterns live in its own config,
            # which is somewhere in the file.
            searched = code if has_filter_job else pr_ignore
            missing = [
                name for name, pattern in excludables
                if pattern not in searched
            ]
            if missing:
                offenders.append(
                    f'{wf} (filter does not exclude '
                    f'{", ".join(missing)})'
                )

        if offenders:
            return self.fail(
                f'{len(offenders)} expensive lane(s) triggered by '
                f'pull_request or merge_group without adequate path '
                f'filtering: {", ".join(offenders)}. Add a '
                f'check_paths filter job (see kerbside '
                f'functional-tests.yml) or, only for workflows '
                f'backing no required status check, trigger-level '
                f'paths-ignore, excluding docs/** and the '
                f'review-tracking files; mark deliberate exceptions '
                f'with an "audit-ok: no-path-filter" comment')
        if expensive == 0:
            return self.ok(
                f'No pull_request or merge_group workflow runs '
                f'vm-runner jobs in {len(workflows)} workflow(s)')
        return self.ok(
            f'{expensive} expensive PR lane(s) are path-filtered '
            f'or exempt (content scanners, marked exceptions)')


REVIEW_SCOPE_PATH = '.vscode/review-scope.toml'

# A list item in a workflow: `- 'docs/**'`, quoted either way or not.
PATH_LIST_ITEM_RE = re.compile(r"""^\s*-\s+(['"]?)(.+?)\1\s*$""")


def path_filter_entries(block):
    """The patterns a paths or paths-ignore value lists, in order.

    `block` is what pull_request_path_filters() returns for one key:
    the indented list below it, or the inline value, which is a flow
    sequence (`['docs/**', 'REVIEWS.md']`).
    """
    block = block.strip()
    if block.startswith('['):
        return [item.strip().strip('\'"')
                for item in block.strip('[]').split(',') if item.strip()]
    return [match.group(2) for match in map(PATH_LIST_ITEM_RE.match, block.splitlines())
            if match]


def path_pattern_matches(pattern, path):
    """Does a workflow path filter pattern match path?

    GitHub's filter patterns and dorny/paths-filter's picomatch agree
    on the parts the fleet writes: `**` crosses directories, `*` does
    not, and `**/` may match nothing. Anything else, `?` and character
    classes included, is taken literally, which only ever makes a
    pattern match less.
    """
    regex, i = [], 0
    while i < len(pattern):
        if pattern.startswith('**/', i):
            regex.append('(?:.*/)?')
            i += 3
        elif pattern.startswith('**', i):
            regex.append('.*')
            i += 2
        elif pattern[i] == '*':
            regex.append('[^/]*')
            i += 1
        else:
            regex.append(re.escape(pattern[i]))
            i += 1
    return re.fullmatch(''.join(regex), path) is not None


def path_filter_lists(entries, path):
    """Does a paths or paths-ignore list, read as GitHub reads it, name path?

    The last matching pattern wins, and a `!` pattern takes back what
    an earlier one named, in either list. So `['**',
    '!.vscode/review-scope.toml']` names everything but the scope
    config, and a later `.vscode/**` names it again.
    """
    listed = False
    for entry in entries:
        negated = entry.startswith('!')
        if path_pattern_matches(entry[1:] if negated else entry, path):
            listed = not negated
    return listed


# A pull_request trigger, in block, flow or scalar form. Not merge_group,
# which PR_TRIGGER_RE also matches, and not pull_request_target.
PULL_REQUEST_TRIGGER_RE = re.compile(
    r'^\s*pull_request:|^on:\s*(?:\[[^\]]*\bpull_request\b|pull_request\s*$)',
    re.MULTILINE)


def reviewer_pull_request_workflows(repo):
    """The workflows a pull request starts to reach the automated reviewer.

    A reviewer workflow that is only called (on: workflow_call) is
    started by whatever calls it, so its own triggers say nothing. That
    is the shape of shakenfist/actions, whose ci.yml calls its own
    pr-auto-review.yml by a local path. The callers count instead, and
    a workflow with no pull_request trigger is left out: one that runs
    on merge_group alone reviews nothing before the queue.

    Returns the workflow file names, sorted.
    """
    reviewers = automated_reviewer_workflows(repo)
    callers = [
        wf for wf in repo.workflows()
        if wf not in CI_REVIEW_DEVELOPER_WORKFLOWS
        and any(file_mentions(repo, f'.github/workflows/{wf}', f'./.github/workflows/{reviewer}')
                for reviewer in reviewers)]
    return sorted(
        wf for wf in set(reviewers) | set(callers)
        if PULL_REQUEST_TRIGGER_RE.search(
            workflow_header(strip_yaml_comments(repo.workflow(wf) or '', trailing=True))))


class ReviewScopeCi(Check):
    id = 'review-scope-ci'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (review scope)'
    column = 'Review scope'

    def run(self, repo):
        """Check a change to the review scope reaches the automated reviewer.

        The scope config is policy, not review state: it decides which
        files are subject to human review at all. So a pull request
        that only narrows it must still be linted and reviewed, unlike
        one that only moves review marks. Measured on the workflows
        that run the automated reviewer, where lint runs too across the
        fleet, by three ways a pull request can skip them (see
        reviewer_pull_request_workflows for which workflows those are,
        and path_filter_lists for how a list names a file):

        - the pull_request trigger's paths-ignore names the file;
        - its paths list does not;
        - a dorny/paths-filter job in the workflow excludes it with a
          `!` pattern, which is how a workflow backing a required check
          skips at the job level.

        The last is read from every `!` list item in the file rather
        than from the filter's own block, so it does not see an
        inclusion-style filter (one listing `src/**` and nothing to
        exclude), and would read a `!` re-inclusion in the trigger's
        paths-ignore as an exclusion. Neither shape is in the fleet.

        Repositories without review tracking, or with no automated
        reviewer, are not applicable; ci-review-automation reports the
        second.
        """
        if not repo.exists(REVIEW_SCOPE_PATH):
            return self.skip(
                f'Human review tracking not deployed (no {REVIEW_SCOPE_PATH})')
        reviewers = reviewer_pull_request_workflows(repo)
        if not reviewers:
            return self.skip('No automated reviewer workflow runs on pull_request')

        offenders = []
        for wf in reviewers:
            code = strip_yaml_comments(repo.workflow(wf) or '', trailing=True)
            pr_ignore, pr_include = pull_request_path_filters(code)
            if pr_ignore is not None and path_filter_lists(path_filter_entries(pr_ignore), REVIEW_SCOPE_PATH):
                offenders.append(f'{wf} (pull_request paths-ignore skips it)')
            elif pr_include is not None and not path_filter_lists(path_filter_entries(pr_include),
                                                                  REVIEW_SCOPE_PATH):
                offenders.append(f'{wf} (pull_request paths does not include it)')
            elif 'paths-filter' in code and any(
                    entry.startswith('!') and path_pattern_matches(entry[1:], REVIEW_SCOPE_PATH)
                    for entry in path_filter_entries(code)):
                offenders.append(f'{wf} (its paths-filter excludes it)')

        if offenders:
            return self.fail(
                f'A pull request changing only {REVIEW_SCOPE_PATH} skips '
                f'the automated reviewer: {", ".join(offenders)}. The scope '
                f'config decides what is reviewed at all, so it is not '
                f'review state; filter only REVIEWS.md, .vscode/*.weaudit '
                f'and .vscode/*.weaudit-shas.json')
        return self.ok(
            f'Changes to {REVIEW_SCOPE_PATH} reach the automated reviewer '
            f'in {", ".join(reviewers)}')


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


class SecretScanningCi(Check):
    id = 'secret-scanning-ci'
    spec = 'docs/audits/secret-handling.md'
    template = None
    issue_title = 'Secret scanning in CI'

    def run(self, repo):
        """Check a repository secret scanner runs in CI.

        Any of the scanners in SECRET_SCANNERS, invoked from any
        workflow, satisfies this. We deliberately do not check how it
        is invoked or on which triggers -- a scanner running at all is
        the step change, and pinning the invocation would make the
        check brittle against reasonable variation.

        Note this covers only the scanner. The credential handling
        patterns in docs/audits/secret-handling.md are review criteria; a
        pass here does not mean a project keeps credentials out of its
        logs.
        """
        if repo.props['is_docs_only']:
            return self.skip('Documentation-only repository')

        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        for workflow in workflows:
            content = repo.workflow(workflow)

            # Full-line comments do not count. Workflows routinely mention
            # a scanner in a header comment explaining that some other
            # workflow runs it, and matching those would report a project
            # as compliant for describing the thing it does not do.
            content = '\n'.join(
                line for line in content.splitlines()
                if not line.lstrip().startswith('#')
            )

            for scanner in SECRET_SCANNERS:
                if scanner in content:
                    return self.ok(f'{scanner} runs in {workflow}')

        return self.fail(
            f'No secret scanner in CI; expected one of '
            f'{", ".join(SECRET_SCANNERS)} in a workflow')


# cargo-fuzz's layout is a `fuzz_targets/` directory inside the fuzz
# crate. Found by walking rather than at a fixed path because projects
# put that crate wherever their workspace wants it: instar has
# src/fuzz/, ryll has shakenfist-spice-protocol/fuzz/.
FUZZ_TARGET_DIR = 'fuzz_targets'


# Build output, vendored trees and virtualenvs are large, and a
# fuzz_targets/ inside one belongs to a dependency rather than to the
# repository being audited -- `target` is the realistic case, since a
# cargo-fuzz corpus lands there. The set is shared with the criteria
# that walk for other things; see WALK_SKIP in audit/files.py.
FUZZ_WALK_SKIP = WALK_SKIP


# What running the targets looks like in a workflow: a cargo-fuzz
# subcommand, or a make target named for fuzzing. The subcommand is
# required because the bare crate name also appears in `cargo install
# cargo-fuzz`, a toolchain setup step that would otherwise pull a
# repository with no fuzzing at all into scope and fail it. `build`
# stays in the list deliberately -- a lane that only compiles the
# targets is still a lane the merge queue pays for. The make arm ends
# the word, so `make fuzzy-logic-tests` is not fuzzing. Matched
# against the file with its comments stripped, trailing ones
# included, so neither a header explaining that fuzzing moved
# elsewhere nor a `# replaces the old make fuzz-all target` beside a
# build step counts as running it. Being wrong here pulls a
# repository that has never fuzzed anything into scope and fails it.
FUZZ_SUBCOMMANDS = 'run|build|coverage|cmin|tmin|list|fmt'
FUZZ_INVOCATION_RE = re.compile(
    r'cargo(?:\s+\+\S+)?[\s-]+fuzz\s+(?:' + FUZZ_SUBCOMMANDS + r')\b'
    r'|\bmake\s+[\w./-]*\bfuzz(?![A-Za-z])[\w./-]*')


# The permission that lets a scheduled run tell somebody, matched
# anywhere in the file. GitHub replaces the workflow-level block
# wholesale when a job declares its own rather than merging the two, so
# a fuzz job carrying `permissions: contents: read` cannot file an
# issue even where the workflow level grants it -- which this
# deliberately does not model. The error is in the permissive
# direction: a workflow that would fail at runtime passes, rather than
# a working one being failed.
ISSUES_WRITE_RE = re.compile(r'^\s*issues:\s*write\s*$', re.MULTILINE)


# Filing the issue. `gh issue create` is what the fleet uses, but the
# criterion is that the run reaches a human, not that it spells the
# call one particular way, so a REST call to the issues endpoint, the
# two common action forms and the two Python client spellings count as
# well. `gh api .../issues` also matches a workflow that only *reads*
# the endpoint -- again the permissive direction, and the same shape a
# dedup step has.
#
# The separator between the `gh` sub-commands is `\W{1,4}` rather than
# whitespace so that the argv form a Python reporter writes them in,
# `['gh', 'issue', 'create', ...]`, is the same call. A reporter in a
# script is the shape this criterion recommends, and .py is one of the
# two extensions it will follow; recognising only the shell spelling
# fails a repository that took the advice.
#
# A shell variable standing in for the command counts too. A reporter
# script that takes `gh` from the environment -- `GH="${GH:-gh}"`, then
# `"${GH}" issue create` -- is doing it so its tests can stub the call,
# which is the same reason this criterion wants the reporter in a script
# at all. Requiring the literal `gh` there would fail a repository
# precisely for making its reporter testable.
#
# What that alternative holds is that the expansion and the sub-commands
# share a line: `[ \t]` rather than `\s`, and the default inside
# `${...}` stops at a newline as well as at the closing brace, so a
# variable ending one line and the words `issue create` beginning the
# next -- a usage heredoc, say -- does not read as a call. It does not
# hold that the expansion is the command: any expansion will do, so a
# same-line usage message naming its own program through a variable,
# `echo "usage: $PROG issue create <title>"`, is read as one. That is
# the permissive direction the rest of this module takes, and for the
# same reason ISSUES_WRITE_RE gives.
#
# The braces are a single alternation rather than two independent
# options so that `${GH issue create` and `$GH} issue create`, neither
# of which is shell, are not matched. Shell is all it is written for:
# the Actions expression form, `${{ env.GH }} issue create`, is not
# matched, because the seam this exists for lives in the reporter
# script rather than in the YAML that calls it.
FILES_AN_ISSUE_RE = re.compile(
    r'gh\W{1,4}issue\W{1,4}create\b'
    r'|\$(?:\{[A-Za-z_]\w*(?::[-=?+][^}\n]*)?\}|[A-Za-z_]\w*)'
    r'["\']?[ \t]+issue[ \t]+create\b'
    r'|gh\s+api\b[^\n]*/issues\b'
    r'|issues\.create\b'
    r'|create_issue\b'
    r'|create-issue-from-file@')


# Scripts a workflow hands the reporting to. The reporter is supposed
# to live in a script rather than inline in YAML, so the workflow
# itself will not contain `gh issue create`.
REFERENCED_SCRIPT_RE = re.compile(r'[\w./-]+\.(?:sh|py)\b')


# How many scripts deep to follow, counting from the workflow. One was
# not enough: a reporter large enough to be worth testing tends to
# split, and the shape it splits into is a walker that decides what
# gets reported calling a filer that decides what an issue says --
# ryll's tools/report-fuzz-run.sh and tools/report-fuzz-failure.sh,
# which is two scripts from the workflow. That is a better structure
# than one script, not a worse one, and it was failing this check.
#
# Bounded rather than unbounded because the paths come out of an
# audited repository's own files. What bounds the reading is the
# visited set and Repo.read's cache, which together cost one read per
# distinct candidate path; the depth bounds how far a chain of
# scripts can lead the walk, not how many files a single level can
# touch. Three leaves a level of headroom over the deepest split in
# the fleet.
MAX_SCRIPT_DEPTH = 3


# A deliberate exception, ideally with a reason beside it.
FUZZ_MERGE_QUEUE_EXCEPTION_RE = re.compile(
    r'audit-ok:\s*fuzz-in-merge-queue')


def scheduling_caller(repo, name, content):
    """The workflow that runs this reusable one nightly, if there is one.

    A repository may put the schedule on a caller and the targets in a
    `workflow_call` callee, which is scheduled fuzzing however it is
    split across files. Returns the caller's text rather than a
    boolean because a called workflow takes its permissions from the
    calling job, so `issues: write` can legitimately sit on either
    side of the call.
    """
    return triggering_caller(
        repo, name, content,
        lambda header: SCHEDULE_TRIGGER_RE.search(header))


def queue_caller(repo, name, content):
    """The merge_group workflow that runs this reusable one, if any.

    The queue side of scheduling_caller(): a callee inherits its
    caller's event, so fuzz targets in a `workflow_call` callee are on
    the merge queue's clock whenever a `merge_group` workflow invokes
    it, though the callee's own header names no such trigger.
    """
    return triggering_caller(
        repo, name, content,
        lambda header: (MERGE_GROUP_TRIGGER_RE.search(header)
                        or MERGE_GROUP_FLOW_RE.search(header)))


def triggering_caller(repo, name, content, triggered):
    """Another workflow whose header satisfies `triggered` and calls this.

    Returns that caller's text, or None if this workflow is not
    reusable or nothing so triggered invokes it.

    The invocation has to name this repository's own copy. `uses:`
    takes `./.github/workflows/x.yml` for a local callee and
    `owner/repo/.github/workflows/x.yml@ref` for somebody else's, and
    a pattern loose enough to accept both would credit a caller that
    runs a *different* project's workflow of the same name.
    """
    header = workflow_header(content)
    if not (WORKFLOW_CALL_TRIGGER_RE.search(header)
            or WORKFLOW_CALL_FLOW_RE.search(header)):
        return None

    invocation = re.compile(
        r'uses:[ \t]*(?:\./|%s/%s/)\.github/workflows/%s\b'
        % (re.escape(repo.org), re.escape(repo.name), re.escape(name)))
    for other in sorted(repo.workflows()):
        if other == name:
            continue
        text = repo.workflow(other)
        if not text:
            continue
        if (triggered(workflow_header(text))
                and invocation.search(
                    strip_yaml_comments(text, trailing=True))):
            return text
    return None


def repo_fuzz_target_dirs(repo_path):
    """Where the repository keeps cargo-fuzz targets, if anywhere."""
    found = []
    for root, dirs, _files in os.walk(repo_path):
        dirs[:] = [d for d in dirs if d not in FUZZ_WALK_SKIP]
        if os.path.basename(root) == FUZZ_TARGET_DIR:
            found.append(os.path.relpath(root, repo_path))
            # Nothing below a target directory is another one.
            dirs[:] = []
    return sorted(found)


def workflow_runs_fuzz_targets(content):
    """Does this workflow actually invoke the fuzz targets?"""
    return bool(FUZZ_INVOCATION_RE.search(
        strip_yaml_comments(content, trailing=True)))


def fuzz_workflows(repo):
    """Every workflow that runs the fuzz targets, as (name, content)."""
    found = []
    for name in sorted(repo.workflows()):
        content = repo.workflow(name)
        if content and workflow_runs_fuzz_targets(content):
            found.append((name, content))
    return found


def referenced_scripts(text, base):
    """The in-repository scripts this text names, as safe paths.

    `base` is the directory the reference is written relative to: the
    repository root for a workflow, whose `run:` blocks start there,
    and the referring script's own directory for a script. A sibling
    named without a path is the common shape and is how a script
    reaches its helper -- ryll's report-fuzz-run.sh defaults its
    reporter to `${SCRIPT_DIR}/report-fuzz-failure.sh`, whose only
    literal text is the bare file name -- so both readings are
    offered, the one relative to `base` first. A path rooted in a
    variable keeps whatever directories follow the variable as well,
    since `${{ github.workspace }}/tools/ci/x.sh` names a path and not
    a sibling.

    Yields repo-relative paths only. The names come out of an audited
    repository's own files and are joined onto its checkout root, so a
    leading `/` or a `..` segment would walk the audit out of the clone
    it is reading and is dropped here rather than at each caller.
    """
    for match in REFERENCED_SCRIPT_RE.finditer(text):
        named = match.group(0)
        # Quotes come off before the preceding character is read. The
        # expansion is as often quoted with the rest of the path left
        # outside it -- `"${SCRIPT_DIR}"/helper.sh`, or the `"$(dirname
        # "$0")"/helper.sh` that computes the same thing inline -- as it
        # is written bare, and the spellings mean the same thing.
        #
        # None rather than '' when there is nothing before them: the
        # empty string is a member of every string, so `'' in '}$)'`
        # would take a reference with nothing before it for one rooted
        # in a variable.
        start = match.start()
        while start and text[start - 1] in '"\'':
            start -= 1
        preceding = text[start - 1] if start else None
        # `${SCRIPT_DIR}/report-fuzz-failure.sh`, `$DIR/x.sh`, or
        # `${{ github.workspace }}/tools/ci/x.sh`. The head of the path
        # is computed, so the literal text the pattern can see is its
        # tail -- after a `}` or a `)` that tail begins with a `/`,
        # which the guard below would otherwise read as an absolute
        # path and refuse, and after a bare `$` the variable's own name
        # is inside the match instead and has to come off. The
        # preceding character is what separates all of this from a
        # genuine `/etc/x.sh`, which must still be refused.
        #
        # The tail is offered against the referring file's directory and
        # against the repository root, so that a workflow naming its
        # reporter under a workspace variable finds tools/ci/x.sh rather
        # than looking for x.sh at the root.
        #
        # Only where the tail names no directory of its own is the
        # basename offered as well, and there it is the same path as the
        # tail against the base -- it is there for `$x.sh`, where the
        # variable's own name is the whole match and the tail comes out
        # empty. A tail that does name directories means them:
        # `${TOOLS}/../shared/report.sh` and `${DIR}/sub/report.sh` both
        # point somewhere other than beside the referring file, so a
        # sibling report.sh is a file the reference never named, and
        # reading one would let an unrelated file of the right name
        # answer for the reporter. Order decides only which read happens
        # first; the caller searches every candidate it can read.
        if preceding and preceding in '}$)':
            tail = (named.partition('/')[2] if preceding == '$'
                    else named.lstrip('/'))
            candidates = []
            if '/' not in tail:
                candidates.append(
                    os.path.join(base, os.path.basename(named)))
            if tail:
                candidates.append(os.path.join(base, tail) if base else tail)
                candidates.append(tail)
        else:
            candidates = [named]
            if base:
                candidates.insert(0, os.path.join(base, named))
        for candidate in dict.fromkeys(candidates):
            # normpath rather than lstrip('./'): lstrip takes a
            # character set, so it turns `../../x.sh` into `x.sh` and
            # the guard below never sees the escape it was written
            # for. normpath('./x.sh') is already 'x.sh'.
            path = os.path.normpath(candidate)
            if os.path.isabs(path) or path.split(os.sep)[0] == os.pardir:
                continue
            yield path


def reaches_issue_filing(repo, content):
    """Can this workflow tell a human, without a red check to do it?

    True when the workflow files an issue, or hands off to a script in
    the repository that does -- directly, or through another script it
    hands off to in turn, up to MAX_SCRIPT_DEPTH. The indirection is
    the documented shape rather than an accident -- the reporting logic
    belongs in something testable -- so a check that only read the YAML
    would fail exactly the repositories that got it right, and one that
    stopped at the first script would fail the ones that got it right
    twice.

    Comments are stripped from every file read, for the reason
    strip_yaml_comments exists at all: `# TODO: gh issue create`
    describes reporting rather than doing it. Trailing comments go too
    -- the TODO is at least as likely to sit on the end of the line it
    is about, and this is the requirement that is easiest to skip.
    Shell and Python spell a comment the way YAML does, so the same
    stripper serves for the scripts.

    The walk is breadth-first so that the common case, a reporter the
    workflow names directly, is still answered by one read. The
    visited set and Repo.read's cache hold the cost to one read per
    distinct candidate path.
    """
    def files(frontier):
        return any(FILES_AN_ISSUE_RE.search(text) for _, text in frontier)

    # (directory the file's references are relative to, its text).
    frontier = [('', strip_yaml_comments(content, trailing=True))]
    seen = set()

    # MAX_SCRIPT_DEPTH generations are followed, starting from the
    # workflow, and the last of them is searched after the loop rather
    # than followed in turn -- so the deepest script the walk reads is
    # read for what it says, not for what it names.
    for _ in range(MAX_SCRIPT_DEPTH):
        if files(frontier):
            return True

        following = []
        for base, text in frontier:
            for path in referenced_scripts(text, base):
                if path in seen:
                    continue
                seen.add(path)
                script = repo.read(path)
                if script:
                    following.append(
                        (os.path.dirname(path),
                         strip_yaml_comments(script, trailing=True)))
        if not following:
            return False
        frontier = following

    return files(frontier)


def lane_can_report(repo, content, caller):
    """Can this scheduled lane get a crash in front of a person?

    `caller` is the text of the workflow that runs this one on a
    schedule, or '' when the schedule is on this one. Both sides are
    looked at: a callee that fuzzes and uploads while the caller
    inspects what it uploaded and files the issue is as good a split
    as the reverse, and either side may hold the permission.
    """
    if not ISSUES_WRITE_RE.search(content + '\n' + caller):
        return False
    return bool(reaches_issue_filing(repo, content)
                or (caller and reaches_issue_filing(repo, caller)))


class FuzzNightlyReporting(Check):
    id = 'fuzz-nightly-reporting'
    spec = 'docs/audits/fuzz-nightly-reporting.md'
    template = None
    issue_title = 'Fuzz nightly reporting'

    def applies(self, repo):
        """Is there fuzzing here to measure?

        The workflow question is asked first because it is the cheap
        one -- `repo.workflows()` and every read under it are cached,
        while the target search walks the whole checkout, which is
        100ms on ryll. Asking it first means the repositories that do
        fuzz never walk at all: they are recognised by the lane that
        runs the targets, which `run()` needs anyway.

        A missing workflows directory is not a reason to skip: fuzz
        targets nothing runs are the finding, whether the directory is
        absent or empty, and `repo.workflows()` is empty either way.
        """
        if fuzz_workflows(repo) or repo_fuzz_target_dirs(repo.path):
            return None
        return 'No fuzz targets'

    def run(self, repo):
        """Check fuzzing runs nightly, reports issues, and is off the queue.

        Fuzzing has no natural end: a target runs until you stop it,
        and what it produces is a crash nobody knew about. That makes
        it the wrong shape for a merge gate and the right shape for a
        nightly, which in turn makes reporting the whole problem --
        nobody reads a scheduled workflow's result, and GitHub's only
        notification for one is an email to whoever pushed last.

        So: a schedule trigger on a workflow that runs the targets,
        issues: write plus something that files an issue on that
        workflow, and no merge_group trigger on any of them. A short
        build-and-smoke on pull_request or push is not what the last
        one forbids -- charging the fuzz lane's cost against the merge
        queue's 360-minute timeout is (shakenfist/ryll#329). Building
        the targets rather than running them does not exempt a lane
        from that: what the queue pays for is runners held while its
        clock runs, and the lane that evicted ryll's pull requests was
        a build-and-smoke matrix.
        """
        workflows = fuzz_workflows(repo)

        if not workflows:
            # The only branch that needs to name where the targets
            # are, and so the only one that pays for the walk.
            return self.fail(
                'fuzz targets in %s, but no workflow runs them'
                % ', '.join(repo_fuzz_target_dirs(repo.path)))

        # A callee is gated by the queue its caller is triggered from,
        # so either file may carry the marked exception.
        queue_gated = []
        for name, content in workflows:
            if FUZZ_MERGE_QUEUE_EXCEPTION_RE.search(content):
                continue
            header = workflow_header(content)
            if (MERGE_GROUP_TRIGGER_RE.search(header)
                    or MERGE_GROUP_FLOW_RE.search(header)):
                queue_gated.append(name)
                continue
            caller = queue_caller(repo, name, content)
            if (caller is not None
                    and not FUZZ_MERGE_QUEUE_EXCEPTION_RE.search(caller)):
                queue_gated.append(f'{name} (called from a merge_group workflow)')

        # The caller's text rides along: where the schedule is on a
        # caller, the permission to file may be there too.
        scheduled = []
        for name, content in workflows:
            if SCHEDULE_TRIGGER_RE.search(workflow_header(content)):
                scheduled.append((name, content, ''))
                continue
            caller = scheduling_caller(repo, name, content)
            if caller is not None:
                scheduled.append((name, content, caller))

        # Every scheduled lane must be able to report, not just one
        # of them: a second campaign that crashes silently is the
        # failure this criterion is about, and nothing in the file
        # distinguishes it from a corpus-minimisation lane that has
        # nothing to say.
        unreported = [
            name for name, content, caller in scheduled
            if not lane_can_report(repo, content, caller)
        ]

        problems = []
        if queue_gated:
            problems.append(
                'runs fuzz targets on merge_group in %s, where the cost '
                'is charged against the queue timeout'
                % ', '.join(queue_gated))
        if not scheduled:
            problems.append(
                'no schedule trigger on %s, so the targets only run when '
                'somebody dispatches them'
                % ' or '.join(name for name, _ in workflows))
        elif unreported:
            problems.append(
                '%s runs on a schedule but cannot file an issue for what '
                'it finds (needs issues: write and a `gh issue create` or '
                'equivalent, directly or through a script)'
                % ', '.join(unreported))

        if problems:
            return self.fail('; '.join(problems))

        return self.ok(
            '%s fuzzes on a schedule and files issues for crashes'
            % ', '.join(name for name, _, _ in scheduled))


# The events that fire with nobody watching. A pull_request or
# merge_group run fails in front of whoever opened the pull request,
# and a workflow_dispatch run in front of whoever started it; a
# scheduled run, or one fired by a push to the default branch, fails in
# front of nobody. Those are the ones that can sit broken for a week.
UNWATCHED_EVENTS = frozenset({'schedule', 'push'})


# The conclusions that mean the workflow ran and did not work.
# `cancelled` is left out because concurrency groups cancel superseded
# runs as a matter of course, and `skipped` because a run whose jobs
# were all guarded off -- the review automation on a comment that was
# not a command, say -- is a workflow deciding not to act, not one
# failing to.
FAILED_CONCLUSIONS = frozenset({'failure', 'startup_failure', 'timed_out'})


# How many unwatched failures, with no success ever, make a finding.
# One failure is a workflow installed an hour ago whose first run hit a
# flake; three is a pattern. An hourly workflow reaches it within the
# day it was installed and a daily one within three days, but the
# finding only appears at the next scheduled audit, which runs weekly:
# up to about ten days for a daily workflow, and three weeks or more
# for a weekly one.
NEVER_SUCCEEDED_MIN_FAILURES = 3


class ScheduledWorkflowHealth(Check):
    id = 'scheduled-workflow-health'
    spec = 'docs/audits/scheduled-workflow-health.md'
    template = None
    issue_title = 'Scheduled workflow health'

    def applies(self, repo):
        if not repo.props['has_workflows_dir']:
            return 'No .github/workflows/ directory'
        if not repo.workflows():
            return 'No workflow files found'
        return None

    def run(self, repo):
        """Check no unwatched workflow has failed and never succeeded.

        A scheduled workflow that has never worked is indistinguishable,
        from outside, from one nobody has needed yet: both are silent
        (shakenfist/development#165). Every other criterion that looks
        at a workflow looks at its shape, and a workflow missing the
        secret it needs has a perfect shape.

        Only a workflow that has *never* succeeded on the default
        branch is a finding. One that worked for months and broke
        yesterday is a different defect with a different fix, and
        reporting it here would make the criterion noisy enough to be
        ignored. A success from any event counts -- a manual dispatch
        that worked proves the installation was finished -- while only
        unwatched failures count towards the threshold, and a workflow
        that has never fired at all (release.yml before the first
        release) has no failures to count.

        The finding does not diagnose. The reason is in the run's log,
        which needs more access than the audit has, and "this has never
        worked" is what the reader needs to know to go and look.
        """
        client = repo.github
        base = f'repos/{repo.org}/{repo.name}'
        result = client.api_answer(base, 'the default branch', jq='.default_branch')
        branch = result.stdout.strip()

        result = client.api_answer(f'{base}/actions/workflows?per_page=100', 'workflows')
        try:
            registered = json.loads(result.stdout)['workflows']
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            raise ToolFailure(f'Could not parse the workflows response: {e!r}') from e
        if not isinstance(registered, list) or not all(
                isinstance(w, dict) and 'id' in w for w in registered):
            raise ToolFailure('Could not parse the workflows response: expected a list of workflows')

        # GitHub keeps a workflow registered after its file is
        # deleted, and lists dynamic ones (Pages, Dependabot) that
        # have no file at all. Only the files in the checkout are
        # this repository's to fix.
        present = set(repo.workflows())
        examined = 0
        findings = []
        for workflow in sorted(registered, key=lambda w: w.get('path', '')):
            path = workflow.get('path', '')
            name = os.path.basename(path)
            if path != f'.github/workflows/{name}' or name not in present:
                continue
            if workflow.get('state') != 'active':
                continue
            examined += 1

            runs = f'{base}/actions/workflows/{workflow["id"]}/runs?branch={branch}'
            result = client.api_answer(
                f'{runs}&status=success&per_page=1', f'the runs of {name}', jq='.total_count')
            if result.stdout.strip() != '0':
                continue

            result = client.api_answer(
                f'{runs}&per_page=100', f'the runs of {name}',
                jq='[.workflow_runs[] | {event, conclusion, created_at, html_url}]')
            try:
                history = json.loads(result.stdout)
            except json.JSONDecodeError as e:
                raise ToolFailure(f'Could not parse the runs of {name}: {e}') from e
            if not isinstance(history, list) or not all(isinstance(run, dict) for run in history):
                raise ToolFailure(f'Could not parse the runs of {name}: expected a list of runs')

            failed = [
                run for run in history
                if run.get('event') in UNWATCHED_EVENTS
                and run.get('conclusion') in FAILED_CONCLUSIONS
            ]
            if len(failed) < NEVER_SUCCEEDED_MIN_FAILURES:
                continue
            latest = failed[0]
            events = '/'.join(sorted({run['event'] for run in failed}))
            findings.append(
                f'{name}: {len(failed)} {events} run(s) on {branch} '
                f'failed and none has ever succeeded; most recent '
                f'{latest.get("created_at", "")[:10]} '
                f'{latest.get("html_url", "")}'.rstrip())

        if findings:
            return self.fail(
                f'{len(findings)} workflow(s) that fire unattended have '
                f'failed on {branch} at least '
                f'{NEVER_SUCCEEDED_MIN_FAILURES} times and never once '
                f'succeeded, so whatever they are meant to do has never '
                f'happened. The usual cause is an installation that was '
                f'not finished -- a missing secret, or an organisation '
                f'secret not granted to this repository -- and the '
                f'reason is in the log of the linked run',
                findings=findings)
        return self.ok(
            f'No unattended workflow among {examined} has failed '
            f'without ever succeeding')


# Callees whose "secrets: inherit" is already a finding under their own
# criterion, with an explanation specific to that workflow. Reporting
# them here as well would file two issues for one line.
SECRETS_INHERIT_OWNED_ELSEWHERE = {
    'export-repo-config.yml': 'export-repo-config',
    'pr-auto-review.yml': 'ci-review-automation',
}


class ReusableWorkflowSecrets(Check):
    id = 'reusable-workflow-secrets'
    spec = 'docs/audits/reusable-workflow-secrets.md'
    template = None
    issue_title = 'Reusable workflow secrets'

    def applies(self, repo):
        if not repo.props['has_workflows_dir']:
            return 'No .github/workflows/ directory'
        if not repo.workflows():
            return 'No workflow files found'
        return None

    def run(self, repo):
        """Check no job calls a reusable workflow with "secrets: inherit".

        "secrets: inherit" hands the callee every secret the calling
        job can see, and most of the fleet's callees live in
        shakenfist/actions and are called at @main, so what can read
        them is whatever that branch holds at the time rather than
        anything reviewed in the calling repository
        (shakenfist/development#153). The fleet convention is instead
        that a reusable workflow declares each secret it reads under
        on.workflow_call.secrets and the caller passes it by name. A
        callee that reads none is passed nothing. Which callees read
        what is not this check's business: it reports the inherit, and
        the spec records what the fleet's callees were found to read.

        Local callees ("uses: ./.github/workflows/...") are measured
        too. The moving-ref half does not apply to them, but a declared
        list is still what makes a secret being read visible in review,
        and one rule is easier to hold than one with an exception.

        The two callees with criteria of their own are left to those
        criteria (SECRETS_INHERIT_OWNED_ELSEWHERE).
        """
        findings = []
        for wf in sorted(repo.workflows()):
            content = repo.read(os.path.join('.github', 'workflows', wf))
            if content is None:
                continue
            for job, callee in jobs_inheriting_secrets(content):
                name = callee.split('@')[0].rsplit('/', 1)[-1]
                if name in SECRETS_INHERIT_OWNED_ELSEWHERE:
                    continue
                findings.append(f'{wf}: job {job} calls {callee}')

        if findings:
            return self.fail(
                f'{len(findings)} job(s) pass "secrets: inherit" to a '
                f'reusable workflow, handing it every secret this '
                f'repository holds. Declare the secrets the called '
                f'workflow reads under on.workflow_call.secrets and pass '
                f'those by name; if it reads none, delete the line',
                findings=findings)
        return self.ok('No job passes "secrets: inherit" to a reusable workflow')


# The Node versions that send nodeenv to the newest release on
# nodejs.org. `default` is pre-commit's own value when nothing pins one:
# it uses a system Node where `node` and `npm` are on the PATH, and
# otherwise downloads, which is the case on a runner without Node.
# `latest` always downloads. The newest release can be one nodeenv cannot
# parse -- `v27.0.0-alpha.0.0.0` stopped every such runner before any
# hook ran -- and it moves under the repository whatever it pins.
UNPINNED_NODE_VERSIONS = ('default', 'latest')


# A hook repository pre-commit would clone from GitHub, in the spellings
# a config uses for one. Only these can be read through the API.
GITHUB_HOOK_REPO_RE = re.compile(
    r'^(?:https?://|ssh://git@|git@)github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$')


def hook_manifest(client, owner, name, rev):
    """The hooks a GitHub repository's .pre-commit-hooks.yaml declares at rev.

    Returns {hook id: (language, language_version)}, with None for a
    key the manifest does not set or leaves empty. GitHub not answering, and a rev or
    manifest that does not exist, both raise ToolFailure: pre-commit
    could not install from that rev either, and which language the hook
    would have used is not something the audit can guess.
    """
    ref = urllib.parse.quote(rev, safe='')
    path = f'repos/{owner}/{name}/contents/.pre-commit-hooks.yaml?ref={ref}'
    what = f'the hook manifest of {owner}/{name} at {rev}'
    result = client.api_answer(path, what, jq='.content')
    try:
        text = base64.b64decode(result.stdout).decode('utf-8', errors='replace')
    except ValueError as e:
        raise ToolFailure(f'Could not decode {what}: {e}') from e
    return {item_value(hook, 'id'): (item_value(hook, 'language') or None,
                                     item_value(hook, 'language_version') or None)
            for hook in scan_pre_commit_yaml(text).hooks()}


class PreCommitNodeVersion(Check):
    id = 'pre-commit-node-version'
    spec = 'docs/audits/pre-commit-node-version.md'
    template = None
    issue_title = 'Pre-commit Node version'

    def applies(self, repo):
        if not repo.isfile('.pre-commit-config.yaml'):
            return 'No .pre-commit-config.yaml'
        return None

    def run(self, repo):
        """Check every pre-commit hook built with nodeenv pins its Node.

        A hook is built with nodeenv when its language is `node`. A
        local hook states its language in the config. A remote hook's
        comes from the hook repository's .pre-commit-hooks.yaml at the
        pinned rev, unless the config overrides it, so the manifest is
        fetched for every remote hook whose language or Node version
        the config alone does not settle.

        The effective version follows pre-commit's own precedence: the
        hook's `language_version` in the config, then the manifest's,
        then `default_language_version.node`, then `default`. Only
        `default` and `latest` fail; `lts`, an explicit version and
        `system` all name what will run.

        A `default_language_version` the scanner cannot read as a
        mapping is an error rather than a verdict: read as absent, it
        would fail a repository that may well pin Node there.
        """
        config = scan_pre_commit_yaml(repo.read('.pre-commit-config.yaml') or '')
        defaults = config.top.get('default_language_version', [])
        if defaults and defaults[-1] and 'default_language_version' not in config.sections:
            raise ToolFailure(f'Could not read default_language_version: {defaults[-1]} '
                              f'as a mapping in .pre-commit-config.yaml')
        default_node = config.sections.get('default_language_version', {}).get('node')
        manifests = {}
        pinned = []
        unpinned = []
        unmeasured = []
        for hook in config.hooks():
            hook_id = item_value(hook, 'id')
            entry = hook['parent']
            source = item_value(entry, 'repo') if entry is not None else None
            # An empty value is YAML's null: the key is as good as unset.
            language = item_value(hook, 'language') or None
            version = item_value(hook, 'language_version') or None

            remote = source not in (None, 'local', 'meta')
            if remote and (language is None or (language == 'node' and version is None)):
                found = GITHUB_HOOK_REPO_RE.match(source)
                rev = item_value(entry, 'rev')
                if not found or not rev:
                    unmeasured.append(f'{hook_id} ({source})')
                    continue
                key = (found.group(1), found.group(2), rev)
                if key not in manifests:
                    manifests[key] = hook_manifest(repo.github, *key)
                if hook_id not in manifests[key]:
                    unmeasured.append(f'{hook_id} (not in {source} at {rev})')
                    continue
                manifest_language, manifest_version = manifests[key][hook_id]
                language = language or manifest_language
                version = version if version is not None else manifest_version

            if language != 'node':
                continue
            if version in (None, 'default'):
                version = default_node or 'default'
            (unpinned if version in UNPINNED_NODE_VERSIONS else pinned).append(f'{hook_id} ({version})')

        note = f'; not measured: {", ".join(unmeasured)}' if unmeasured else ''
        if unpinned:
            return self.fail(
                f'{", ".join(unpinned)} build(s) Node with nodeenv from the newest '
                f'release on nodejs.org; set language_version: lts on the hook, or '
                f'default_language_version: node: lts{note}',
                findings=unpinned)
        if not pinned:
            return self.skip(f'No pre-commit hook is built with Node{note}')
        return self.ok(f'Node is pinned for {", ".join(pinned)}{note}')


#: Where a repository declares how it handles fork pull requests.
FORK_POSTURE_FILE = '.github/fork-posture.json'


#: The postures a declaration may state: `guards` refuses forks job by
#: job, `approval` holds every external contributor's run for a
#: maintainer, `both` does each. A value outside these three is a typo
#: rather than a fourth posture, and is reported as one.
FORK_POSTURES = ('guards', 'approval', 'both')


#: The two events a fork's pull request arrives on. `pull_request`
#: runs the fork's own workflow file without secrets;
#: `pull_request_target` runs the base branch's with them, against a
#: head the fork chose, so both put a fork in front of a runner. Each
#: is read with all three spellings of a trigger, and separately:
#: `pull_request_target` is a different key rather than a longer
#: spelling of `pull_request`, which is why PR_TRIGGER_RE above -- which
#: excludes it deliberately -- cannot stand in here.
#: A workflow that writes `on: {pull_request: {}}`, or quotes the `"on":`
#: key, matches none of the readers and reads as having no fork trigger,
#: which makes the repository `not_applicable`. See fork_triggers() in
#: tools/fork-lane-survey.py, which shares both blind spots.
FORK_TRIGGER_EVENTS = ('pull_request', 'pull_request_target')


#: The events a job's `if:` can confine it to that a fork's pull
#: request does not raise. A job pinned to these cannot run in a fork
#: lane whatever its runner.
FORK_PINNING_EVENTS = frozenset({'schedule', 'merge_group', 'push', 'workflow_dispatch'})


#: The fork guard, in both operand orders, because a contributor writes
#: the comparison whichever way reads better and GitHub evaluates them
#: the same.
FORK_GUARD_RE = re.compile(
    r'github\.event\.pull_request\.head\.repo\.full_name\s*==\s*github\.repository'
    r'|github\.repository\s*==\s*github\.event\.pull_request\.head\.repo\.full_name'
)


# A `!` or `!(` directly before an event-name equality negates it, and a
# negated event test confines the job to everything else -- the fork lane
# included.
FORK_NEGATED_EVENT_TEST_RE = re.compile(r"!\s*\(*\s*github\.event_name\s*==")


# A ref or tag test the condition negates. job_is_tag_guarded() matches
# the test alone, so a negated one reads as a tag pin although it holds
# on every pull request.
FORK_NEGATED_REF_TEST_RE = re.compile(
    r"!\s*startsWith\(\s*github\.ref\s*,\s*'refs/"
    r"|github\.ref_type\s*!=\s*'tag'"
)


# Marks a self-hosted fork-reachable job left deliberately unguarded,
# on its `runs-on:` or the line immediately above it. The weakest form
# of the argument: it states the exemption without stating what the job
# does with a fork's content.
FORK_GUARD_EXCEPTION_RE = re.compile(r'audit-ok:\s*fork-guards')


#: A reference to the pull request's own head, in any of the spellings
#: that resolve to the fork's commit. Matched in a checkout step's
#: inputs and environment, in the inputs a job passes to a reusable
#: workflow, and in a `run:` script.
FORK_HEAD_REFERENCE_RE = re.compile(
    r'github\.event\.pull_request\.head\.'
    r'|github\.event\.pull_request\.merge_commit_sha'
    r'|github\.event\.pull_request\.number'
    r'|github\.head_ref'
    r'|refs/pull/'
    r'|FETCH_HEAD'
)


#: Moving the working tree onto a ref, as a script rather than as an
#: action. A bare `git fetch` is excluded on purpose: fetch-then-`git
#: log`, `git diff` or a scanner reading `--log-opts` is the data-only
#: shape a fork-safe lane is made of, and refusing it refuses the lane.
#: The verb and the head reference must share one `run:` step: a head fetched
#: into a local ref in one step and checked out in a later one, or checked
#: out by a non-`actions/checkout` action, reads as data-only.
#: Everything here puts the ref's content somewhere the job will run it
#: -- including the five that reach the tree without the word
#: "checkout" in them.
FORK_CHECKOUT_VERB_RE = re.compile(
    r'git\s+(?:checkout|switch|merge|rebase|cherry-pick|reset)\b'
    r'|git\s+stash\s+pop'
    r'|git\s+worktree\s+add\b'
    r'|git\s+read-tree\b'
    r'|git\s+restore\b'
    r'|git\s+(?:am|apply)\b'
)


#: A command that names the pull request itself, so the head reference
#: a script would otherwise have to carry is the command's own
#: argument: `gh pr checkout 123` checks out a fork's head without any
#: of the spellings in FORK_HEAD_REFERENCE_RE appearing beside it.
FORK_HEAD_COMMAND_RE = re.compile(r'gh\s+pr\s+checkout\b')


CHECKOUT_ACTION = 'actions/checkout'


#: One item of a `runs-on:` written as a block sequence.
RUNS_ON_ITEM_RE = re.compile(r'^\s*-\s*(.+?)\s*$')


#: The `runs-on:` key itself, with or without a value on its line, for
#: the marker scan. RUNS_ON_RE needs a value and so misses the line a
#: block sequence hangs below.
RUNS_ON_KEY_RE = re.compile(r'^\s*runs-on:')


def fork_trigger_events(content):
    """The fork-driven events a workflow declares, in three spellings."""
    header = strip_yaml_comments(workflow_header(content))
    return [event for event in FORK_TRIGGER_EVENTS
            if (trigger_re(event).search(header)
                or flow_trigger_re(event).search(header)
                or scalar_trigger_re(event).search(header))]


def fork_lane_runs_on(body):
    """A job's `runs-on:` as one value string, or None when it has none.

    The block-sequence spelling folds into the flow form the rest of
    audit.text.workflows reads, because job_level_keys() reports a key
    that opens a block as the empty string -- and the fleet writes its
    bound runners that way, so a job pinned to its own machine would
    otherwise read as a job with no labels at all. A `runs-on:` mapping
    (`group:`, `labels:`) folds to the empty string and stays
    unresolved: its labels are not these lines. The flow spelling
    (`runs-on: {group: fleet}`) folds the same way.
    """
    keys = job_level_keys(body)
    if 'runs-on' not in keys:
        return None
    if keys['runs-on']:
        return '' if keys['runs-on'].startswith('{') else keys['runs-on']
    items = []
    for line in (indented_block(body, 'runs-on') or '').splitlines():
        if not line.strip():
            continue
        match = RUNS_ON_ITEM_RE.match(line)
        if match is None:
            return ''
        items.append(match.group(1))
    return f'[{", ".join(items)}]' if items else ''


def fork_lane_self_hosted(body):
    """A job's `runs-on:` value, and whether it names a fleet runner.

    The complement test: the labels resolved, and not one of them is a
    GitHub-hosted image name. `fullmatch` rather than `search`, because
    that pattern finds `ubuntu-22` inside `ubuntu-22-04`, and
    `ubuntu-22-04` is a fleet self-hosted label -- a job on one would
    read as GitHub-hosted and leave the measured population, which is
    the permissive direction. Every real image name still matches
    whole: GitHub spells a minor version with a dot, never a second
    hyphen.

    None, not False, where the value cannot be resolved -- an
    expression, a mapping, no labels -- so an unjudgeable runner stays
    in the population rather than being assumed either way. None also
    for a job with no `runs-on:`, which has no runner of its own: it
    calls a reusable workflow, whose jobs are measured where they are
    written. The two are told apart by the raw value, which is None
    only in the second case.
    """
    value = fork_lane_runs_on(body)
    if value is None:
        return value, None
    # A bound job writes 'bound-<image>', 'bound-<size>' and a
    # 'bind-<token>' element, and that last is always an expression, so
    # its labels never resolve. It is self-hosted by construction: the
    # fleet has no bound GitHub-hosted pool.
    if is_bound_runner_value(value):
        return value, True
    labels = parse_runner_labels(value)
    if not labels:
        return value, None
    return value, not any(GITHUB_HOSTED_LABEL_RE.fullmatch(label) for label in labels)


def fork_event_pin(body):
    """The event a job's `if:` confines it to that a fork cannot raise.

    Returns the condition, or None where the job is not pinned. A job
    whose condition names `pull_request` anywhere is never pinned: a
    context path such as `github.event.pull_request.draft` defeats the
    pin, and being over-inclusive costs a verdict while being
    under-inclusive loses a lane a human would otherwise read.
    """
    condition = job_level_keys(body).get('if') or ''
    if not condition:
        return None
    events = set(EVENT_NAME_EQUALITY_RE.findall(condition))
    if FORK_NEGATED_EVENT_TEST_RE.search(condition):
        return None
    if events - FORK_PINNING_EVENTS or 'pull_request' in condition:
        return None
    # A pin is only a pin when no alternative of the condition can hold
    # on a fork's pull request: `github.event_name == 'push' ||
    # inputs.dry_run == false` holds whenever `inputs` is unset, a pull
    # request included, because an absent input compares equal to false.
    if '||' in condition and not all(
            EVENT_NAME_EQUALITY_RE.search(part) for part in condition.split('||')):
        return None
    negated = FORK_NEGATED_REF_TEST_RE.search(condition)
    if not negated and (job_is_push_guarded(body) or job_is_tag_guarded(body)):
        return condition
    return condition if events else None


def fork_guard_allowlisted(body, key_line=''):
    """Is the job's `runs-on:` marked as a deliberate exception?

    The marker sits on the `runs-on:` line or the line immediately
    above it, which is the placement the runner criteria already read.
    The key is matched without its value, so the block-sequence
    spelling carries a marker as the inline one does. `key_line` is
    the job's own key line, which is not part of `body` and is the
    line above a `runs-on:` that opens it.
    """
    lines = body.splitlines()
    for position, line in enumerate(lines):
        if not RUNS_ON_KEY_RE.match(line):
            continue
        if FORK_GUARD_EXCEPTION_RE.search(line):
            return True
        above = lines[position - 1] if position else key_line
        if FORK_GUARD_EXCEPTION_RE.search(above):
            return True
    return False


def flow_with_text(block):
    """The `with: {...}` flow-mapping lines of a step or job, which step_with_inputs() cannot read."""
    return '\n'.join(re.findall(r'(?m)^\s*(?:-\s+)?with:\s*\{.*$', block))


def job_runs_head_content(body):
    """Does the job put the pull request's own commit in its working tree?

    The question that decides whether a `pull_request_target` job is a
    finding, because the trigger carries the base repository's secrets
    and no guard makes it skip. A job that reads the head as data while
    running tooling from the base branch is the fork-safe lane the
    fleet wants, so the test is what the job checks out rather than
    which trigger it is on.

    Three places are read: a checkout action's inputs and environment
    (a head reference in a flow-mapping `with:` counts too), the inputs
    a job hands a reusable workflow (likewise), and a `run:` script --
    the last only where a head reference meets a verb that moves the
    working tree, since fetching a ref and then reading it is the
    data-only shape.
    """
    if job_level_keys(body).get('uses') and (
            any(FORK_HEAD_REFERENCE_RE.search(value) for value in job_with_inputs(body).values())
            or FORK_HEAD_REFERENCE_RE.search(flow_with_text(strip_yaml_comments(body)))):
        return True
    for step in workflow_step_blocks(body):
        code = strip_yaml_comments(step)
        if step_action(step) == CHECKOUT_ACTION:
            values = list(step_with_inputs(step).values())
            values += list(mapping_entries(indented_block(step, 'env')).values())
            if (any(FORK_HEAD_REFERENCE_RE.search(value) for value in values)
                    or FORK_HEAD_REFERENCE_RE.search(flow_with_text(code))):
                return True
        elif FORK_HEAD_COMMAND_RE.search(code) or (
                FORK_HEAD_REFERENCE_RE.search(code)
                and FORK_CHECKOUT_VERB_RE.search(code)):
            return True
    return False


def fork_lane_jobs(repo):
    """Every job a fork's pull request reaches, with what decides its verdict.

    Reachability is re-derived here rather than read from a survey
    file: the audit runs against one repository's checkout, so no
    cross-repository reading of the question is present or
    authoritative. A workflow is reachable when it declares a fork
    event, or when a job in a reachable workflow calls it locally and
    that calling job is itself neither guarded nor pinned to another
    event; a callee reached only through guarded or pinned callers
    inherits nothing.

    Returns a record per job of a reachable workflow, pinned jobs
    excluded, each carrying the events that reach it, whether its
    runner is self-hosted (None where the value does not resolve),
    whether a guard makes it skip for a fork, whether its `runs-on:`
    carries the allowlist marker, and whether it runs head content.
    """
    contents = {name: repo.workflow(name) for name in sorted(repo.workflows())}
    jobs = {name: workflow_job_blocks(content)
            for name, content in contents.items() if content is not None}
    key_lines = {name: workflow_job_key_lines(contents[name]) for name in jobs}

    events = {name: set(fork_trigger_events(contents[name])) for name in jobs}
    events = {name: found for name, found in events.items() if found}
    changed = True
    while changed:
        changed = False
        for name, blocks in jobs.items():
            inherited = events.get(name)
            if not inherited:
                continue
            for _job, body in blocks:
                uses = (job_level_keys(body).get('uses') or '').strip().strip('"').strip("'")
                if not uses.startswith('./'):
                    continue
                callee = os.path.basename(uses.split('@', 1)[0])
                if callee not in jobs:
                    continue
                if FORK_GUARD_RE.search(job_level_keys(body).get('if') or ''):
                    continue
                if fork_event_pin(body):
                    continue
                target = events.setdefault(callee, set())
                if not inherited <= target:
                    target |= inherited
                    changed = True

    records = []
    for name in sorted(jobs):
        for job, body in jobs[name]:
            reached = sorted(events.get(name, ()))
            if not reached or fork_event_pin(body):
                continue
            value, self_hosted = fork_lane_self_hosted(body)
            records.append({
                'workflow': name,
                'job': job,
                'events': reached,
                'runs_on': value,
                'self_hosted': self_hosted,
                'guarded': bool(FORK_GUARD_RE.search(job_level_keys(body).get('if') or '')),
                'allowlisted': fork_guard_allowlisted(body, key_lines[name].get(job, '')),
                'uses': (job_level_keys(body).get('uses') or '').strip(),
                'head_content': job_runs_head_content(body),
            })
    return records


def repository_has_self_hosted_job(repo):
    """Is there a self-hosted job anywhere, whatever reaches it?

    What separates the two reasons a repository is out of scope: no
    fleet runner is used at all, or one is and no fork event reaches
    it. They read the same on a compliance page unless the skip says
    which.
    """
    for name in sorted(repo.workflows()):
        content = repo.workflow(name)
        if content is None:
            continue
        for _job, body in workflow_job_blocks(content):
            value, self_hosted = fork_lane_self_hosted(body)
            if value is not None and self_hosted is not False:
                return True
    return False


def fork_lane_runner_text(job):
    """How a finding names a job's runner, hedged where the runner is not resolved."""
    if job['self_hosted'] is None:
        if job['runs_on']:
            return f'a runner this check cannot resolve ({job["runs_on"]})'
        return 'a runner this check cannot resolve (a runs-on mapping or no labels)'
    return job['runs_on']


def runner_of_head_job(job):
    """The runner a head-content finding names: the callee's when the job has none of its own."""
    if job['runs_on'] is None:
        return 'the runner of ' + job['uses']
    return fork_lane_runner_text(job)


def fork_posture_value(repo):
    """The declared posture and the declaration it came from, or a reason it is not readable.

    Returns (posture, declaration, None) or (None, None, reason). The
    posture alone, for a criterion gated on it; a missing documentation
    pointer is `fork-guards`' finding, not a reason to stop reading it.
    """
    content = repo.read(FORK_POSTURE_FILE)
    if content is None:
        if repo.exists(FORK_POSTURE_FILE):
            return None, None, (
                f'{FORK_POSTURE_FILE} exists but cannot be read: it is a directory, a symlink '
                f'out of the repository, or larger than the audit reads')
        return None, None, f'there is no {FORK_POSTURE_FILE}'
    try:
        declared = json.loads(content)
    except ValueError as e:
        return None, None, f'{FORK_POSTURE_FILE} does not parse as JSON: {e}'
    if not isinstance(declared, dict):
        return None, None, (
            f'{FORK_POSTURE_FILE} holds a {type(declared).__name__} rather than an '
            f'object with "posture" and "documented" keys')

    posture = declared.get('posture')
    if not isinstance(posture, str):
        return None, None, (
            f'{FORK_POSTURE_FILE} declares no "posture" string; it is required, and '
            f'is one of {", ".join(FORK_POSTURES)}')
    if posture not in FORK_POSTURES:
        return None, None, (
            f'{FORK_POSTURE_FILE} declares posture "{posture}", which is none of '
            f'{", ".join(FORK_POSTURES)}')
    return posture, declared, None


def fork_posture_declaration(repo):
    """The declared posture and documentation pointer, or a reason it is not readable.

    Returns (posture, documented, None) for a declaration this check
    can act on, and (None, None, reason) for every way the file can
    fail to say what it has to. Each reason is the whole of a finding:
    the file is the audited repository's own, a pull request can fix
    any of these, and a check error would park that in a column nobody
    sweeps.
    """
    posture, declared, problem = fork_posture_value(repo)
    if problem is not None:
        return None, None, problem

    documented = declared.get('documented')
    if not isinstance(documented, str) or not documented.strip():
        return None, None, (
            f'{FORK_POSTURE_FILE} declares no "documented" string; it is required, and '
            f'names the repository-relative path to the prose that states the posture, '
            f'with an optional #anchor')

    path, _, anchor = documented.strip().partition('#')
    prose = repo.read(path) if path else None
    if prose is None:
        return None, None, (
            f'{FORK_POSTURE_FILE} points "documented" at {documented}, and {path or documented} '
            f'is not a file in this repository')
    if anchor:
        headings = {normalise_heading(text) for _level, text, _line
                    in iter_markdown_headings(prose, levels=range(1, 7))}
        if normalise_heading(anchor) not in headings:
            return None, None, (
                f'{FORK_POSTURE_FILE} points "documented" at {documented}, and {path} has no '
                f'heading matching the anchor #{anchor}')
    return posture, documented, None


class ForkGuards(Check):
    id = 'fork-guards'
    spec = 'docs/audits/fork-guards.md'
    template = None
    issue_title = 'Fork guards'

    def applies(self, repo):
        if not repo.props['has_workflows_dir']:
            return 'No .github/workflows/ directory'
        if not repo.workflows():
            return 'No workflow files found'
        return None

    def run(self, repo):
        """Check the repository declares a fork posture its jobs match.

        What is measured is the posture rather than the guard. Refusing
        forks job by job and holding every external contributor's run
        for a maintainer are both careful, and a criterion requiring
        one would fail a repository that chose the other. What fails is
        a repository that has not decided, has decided and not written
        it down, or has written one thing down and does another.

        The population is the self-hosted jobs a fork's pull request
        reaches, plus any `pull_request_target` job running the head
        whatever its runner, because the secrets that trigger carries
        do not depend on the runner. Guard coverage is scoped to the
        self-hosted jobs, because this fleet's runners hold the key that reaches
        every node in the CI mesh while a GitHub-hosted runner carries
        none of the fleet's credentials and is destroyed after the job.
        A repository with no such job is `not_applicable`, and the
        reason says which of the two reasons it is.

        The coverage a `guards` posture promises is read against the
        `pull_request` lanes, the ones a guard can make skip. A
        `pull_request_target` lane is judged by what it checks out
        instead: the trigger carries the base repository's secrets with
        no approval prompt, and a job reading the head as data while
        running base-branch tooling is the fork-safe lane that gives a
        fork a CI signal at all, so requiring a guard there would
        forbid the arrangement the posture depends on.

        Whether `fork-pr-contributor-approval` really is
        `all_external_contributors` is the fact an `approval` verdict
        rests on, and the audit's token cannot read it. The
        specification carries it as a line a reviewer confirms, which
        is weaker than a check and is named as such there.
        """
        # A job calling a reusable workflow has no runner of its own and
        # stays in the population only for what it hands the callee.
        # A head-content `pull_request_target` job stays in whatever its
        # runner: the base repository's secrets reach fork code there too.
        lanes = [job for job in fork_lane_jobs(repo)
                 if (job['self_hosted'] is not False and (job['runs_on'] is not None or job['head_content']))
                 or (job['head_content'] and 'pull_request_target' in job['events'])]
        if not lanes:
            if repository_has_self_hosted_job(repo):
                return self.skip(
                    'No self-hosted job a fork pull request reaches: every self-hosted job '
                    'is pinned to an event a fork cannot raise, or sits in a workflow no '
                    'fork event reaches and no unguarded caller calls')
            return self.skip('No self-hosted job in any workflow')

        where = f'{len(lanes)} fork-reachable job(s) this criterion measures'
        posture, documented, problem = fork_posture_declaration(repo)
        if problem is not None:
            return self.fail(
                f'This repository has {where} and no readable statement of how it handles '
                f'fork pull requests: {problem}. Declare posture "guards", "approval" or '
                f'"both" in {FORK_POSTURE_FILE}, pointing "documented" at the prose that '
                f'says so for a contributor',
                findings=[f'{job["workflow"]}: job {job["job"]}' for job in lanes])

        findings = []
        if posture in ('guards', 'both'):
            findings += [
                f'{job["workflow"]}: job {job["job"]} runs on {fork_lane_runner_text(job)} for a '
                f'fork pull request with no guard and no "audit-ok: fork-guards" marker'
                for job in lanes
                if job['self_hosted'] is not False
                and job['runs_on'] is not None and 'pull_request' in job['events']
                and not job['guarded'] and not job['allowlisted']]
        findings += [
            f'{job["workflow"]}: job {job["job"]} runs on pull_request_target and checks '
            f'out the pull request\'s own head, so a fork\'s code runs on '
            f'{runner_of_head_job(job)} '
            f'with this repository\'s secrets and nothing holds it'
            for job in lanes
            if 'pull_request_target' in job['events'] and job['head_content']
            and not job['guarded']]

        if findings:
            return self.fail(
                f'{FORK_POSTURE_FILE} declares posture "{posture}", documented at '
                f'{documented}, and {len(findings)} finding(s) across its {where} do not match it',
                findings=findings)
        return self.ok(
            f'Posture "{posture}" is declared in {FORK_POSTURE_FILE}, documented at '
            f'{documented}, and {where} match it')


#: Where a repository inventories the self-hosted jobs a fork can reach.
FORK_EXPOSURE_FILE = '.github/fork-exposure.json'


#: The levels an entry's `exposure` may take. The same five, in the same
#: spelling, as `EXPOSURES` in tools/fork-lane-survey.py: a test holds
#: the two equal, so a level added to one fails on the other.
FORK_EXPOSURES = ('RUNS_PR_CODE', 'READS_PR_CODE', 'NO_CHECKOUT', 'ELSEWHERE', 'UNREACHABLE')


class ForkInventory(Check):
    id = 'fork-inventory'
    spec = 'docs/audits/fork-inventory.md'
    template = None
    issue_title = 'Fork inventory'

    def applies(self, repo):
        """Ask only of a repository that declares it relies on approval.

        Cheap and local, so it is answered here: one file read, with
        the reason naming `fork-guards` wherever that criterion is the
        one that owns the finding.
        """
        posture, _declared, problem = fork_posture_value(repo)
        if problem is not None:
            if not repo.exists(FORK_POSTURE_FILE):
                return (f'No posture declared, so fork-guards has the open finding where it has a fork-reachable job: '
                        f'there is no {FORK_POSTURE_FILE}')
            return (f'The posture declaration is unreadable, which fork-guards reports where it has '
                    f'a fork-reachable job: {problem}')
        if posture == 'guards':
            return (f'Posture "guards" in {FORK_POSTURE_FILE}: a guard on every job is the '
                    f'same assurance by another route, and fork-guards measures it')
        return None

    def run(self, repo):
        """Check each self-hosted job a fork can reach has a written entry.

        The entries are read, never evaluated: a complete inventory is
        not a safe one, and the specification says so where a reader of
        the compliance page will find it. The one exception is an
        entry saying a `pull_request_target` job runs the pull
        request's code, which the trigger alone makes a finding.

        The population is `fork-guards`' lane list, and a job is in it
        for the same reasons, but it is built from every job a fork
        event reaches rather than from its measured subset: that check
        also measures a GitHub-hosted head-content job, which this one
        does not ask about, and a job with no runner of its own stays
        out here because its callee's jobs are asked about where they
        are written.

        Every way the declaration can be wrong is a `fail` with a
        reason. The file is the audited repository's own and a pull
        request can fix any of them, so none is a check error parked
        where nobody looks.
        """
        posture = fork_posture_value(repo)[0]

        reached = fork_lane_jobs(repo)
        asked = sorted(
            (job['workflow'], job['job']) for job in reached
            if job['self_hosted'] is not False and job['runs_on'] is not None)
        if not asked:
            return self.skip(
                f'Posture "{posture}", and nothing to describe: no self-hosted job '
                f'a fork pull request reaches')
        needed = [f'{workflow}:{job}' for workflow, job in asked]
        where = f'{len(needed)} self-hosted job(s) a fork pull request reaches'

        content = repo.read(FORK_EXPOSURE_FILE)
        if content is None:
            if repo.exists(FORK_EXPOSURE_FILE):
                reason = (f'{FORK_EXPOSURE_FILE} exists but cannot be read: it is a directory, a '
                          f'symlink out of the repository, or larger than the audit reads')
            else:
                reason = f'there is no {FORK_EXPOSURE_FILE}'
            return self.fail(
                f'Posture "{posture}" needs an entry for each of {where}, and {reason}',
                findings=needed)
        try:
            entries = json.loads(content)
        except ValueError as e:
            return self.fail(
                f'{FORK_EXPOSURE_FILE} does not parse as JSON: {e}. It needs an entry '
                f'for each of {where}',
                findings=needed)
        if not isinstance(entries, dict):
            return self.fail(
                f'{FORK_EXPOSURE_FILE} holds a {type(entries).__name__} rather than an object '
                f'keyed by "<workflow file>:<job id>". It needs an entry for each of {where}',
                findings=needed)

        levels = ', '.join(FORK_EXPOSURES)
        findings = []
        for key, entry in entries.items():
            workflow, _, job = key.partition(':')
            if not workflow or not job or '/' in workflow:
                findings.append(
                    f'{key}: not a job key; write it as <workflow file>:<job id>, with the '
                    f'file name alone and no directory')
            if not isinstance(entry, dict):
                findings.append(f'{key}: the entry is a {type(entry).__name__}, not an object '
                                f'with "exposure" and "reason"')
                continue
            exposure = entry.get('exposure')
            if not isinstance(exposure, str):
                findings.append(f'{key}: "exposure" is missing or not a string; it is one of {levels}')
            elif exposure not in FORK_EXPOSURES:
                findings.append(f'{key}: exposure "{exposure}" is none of {levels}')
            reason = entry.get('reason')
            if not isinstance(reason, str) or not reason.strip():
                findings.append(f'{key}: "reason" is required, and is a non-empty string')

        findings += [f'{key}: no entry for this job' for key in needed if key not in entries]

        # Whatever the runner and whatever the guard: the entry is the
        # maintainer's own statement that the job executes a fork's code
        # under the one trigger no approval gate stands in front of.
        for job in reached:
            key = f'{job["workflow"]}:{job["job"]}'
            entry = entries.get(key)
            if ('pull_request_target' in job['events'] and isinstance(entry, dict)
                    and entry.get('exposure') == 'RUNS_PR_CODE'):
                findings.append(
                    f'{key}: entered as RUNS_PR_CODE but reached by pull_request_target, which '
                    f'runs with this repository\'s secrets and no approval gate; either the '
                    f'entry or the job is wrong, and both are worth reading')

        if findings:
            return self.fail(
                f'Posture "{posture}" needs {FORK_EXPOSURE_FILE} to describe {where}, and it '
                f'has {len(findings)} problem(s)',
                findings=findings)
        return self.ok(
            f'{FORK_EXPOSURE_FILE} has a well-formed entry for each of {where}. That the '
            f'inventory is complete says nothing of whether any entry is true of its job')
