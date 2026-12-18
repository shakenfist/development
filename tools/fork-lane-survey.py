#!/usr/bin/env python3

"""Which jobs a fork's pull request can reach on a self-hosted runner.

One record per job in every workflow of every repository the
consistency audit measures in full, read from a checkout of that
repository's default branch. The survey is evidence rather than a
verdict: it says what a job is and how a fork reaches it, and leaves
what to do about it to the verdict file beside it.

Scope. The repositories are the audit's own matrix, read from
`.github/workflows/consistency-audit.yml` through `audit.scope`, less
every repository whose `REPO_OVERRIDES` entry carries `only_checks` --
those are measured for a named subset of criteria, so no criterion
here would ever read them. Both readings are in the output, under
`matrix_source`, so a run says where its scope came from.

The ref. Every record carries the branch and commit it was read at,
because `Repo.read()` reads the working tree: a checkout sitting on a
feature branch answers confidently about the wrong code. So a checkout
is refused unless its HEAD is the tip of `refs/remotes/origin/<default
branch>` and its working tree is clean. The default branch comes from
`origin/HEAD` where the clone has it resolved, and from GitHub where it
does not.

Reachability. A workflow is fork-reachable when it declares
`pull_request` or `pull_request_target` as a block key, a flow sequence
or a bare scalar, or when a job in a fork-reachable workflow calls it
with a local `uses:` and that calling job is itself neither fork-guarded
nor pinned to another event. A callee reached only through guarded
callers is not reachable, and every caller edge is recorded either way,
so the reason is in the record. A job is fork-reachable when its
workflow is, and the job itself is neither guarded nor pinned.

The parse. Everything about a workflow is read with
`audit.text.workflows`, the same line-based parse the criteria use, so
a check written later can share it. Nothing here parses YAML, and
nothing here defines a runner label set.

Shape. Every record carries every key, including `error`, so a consumer
never branches on shape. A workflow that cannot be read, or that the
parse finds no jobs in, contributes one record carrying `error` and the
defaults.

Run with:

    python3 -I tools/fork-lane-survey.py --clones DIRECTORY_OF_CHECKOUTS

`-I` keeps the interpreter's implicit paths, `tools/` included, off
`sys.path`, so a module planted beside this one cannot shadow the
standard library. `scripts/` is added explicitly and is trusted
repository content like any other import in this tree. The checkouts
hold other repositories' content, so the survey reads them with `git`,
which still honours each clone's own configuration (the `status` call
evaluates its clean filters), so the checkouts must be ones the
operator prepared from fleet repositories. Nothing else here runs a
script out of one.

Checking. `--check` re-runs the survey and holds its in-scope job set
against `tools/fork-lane-verdicts.json`: it exits non-zero if any job
lacks a verdict, if any verdict names a job the survey does not find,
or if a clone it was asked to read is absent or is not at its default
branch tip. It therefore needs the same `--clones` layout as a survey
run: one checkout per repository in scope, each named for its
repository, each detached at the tip of its default branch with a clean
working tree. `--check-snapshot` makes the same comparison against
`tools/fork-lane-snapshot.json` and reads no clone at all, which is why
it is the only form the pre-commit hook runs. Both also refuse a
verdict whose level or remedy is outside the rubric's classes, whose
reason is empty, or which records executing branch content while
failing none of the four parts. `--write-snapshot` refreshes the
snapshot from a live survey, and wants `--check` run after it.
`--tally` prints the exposure and remedy counts the plan's "What the
survey found" table states, from the verdict file alone.
"""

import argparse
import json
import os
import re
import subprocess
import sys

TOOL_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
REPOSITORY_ROOT = os.path.dirname(TOOL_DIRECTORY)
sys.path.insert(0, os.path.join(REPOSITORY_ROOT, 'scripts'))

from audit.check import ToolFailure  # noqa: E402
from audit.repo import REPO_OVERRIDES, Repo  # noqa: E402
from audit.scope import MATRIX_WORKFLOW, ScopeParseError, matrix_repos  # noqa: E402
from audit.text.workflows import (  # noqa: E402
    EVENT_NAME_EQUALITY_RE, GITHUB_HOSTED_LABEL_RE, flow_trigger_re, indented_block,
    is_bound_runner_value, has_workflow_dispatch, job_is_push_guarded, job_is_tag_guarded,
    job_level_keys, parse_runner_labels, scalar_trigger_re, step_action, step_keys,
    step_with_inputs, strip_yaml_comments, trigger_re, workflow_header, workflow_job_blocks,
    workflow_step_blocks,
)


#: The two events a fork's pull request arrives on. `issue_comment`
#: and `workflow_run` lanes are out of scope on purpose: they run the
#: base branch's workflow and the control is the commenter's or the
#: triggering run's standing, not a fork guard. `pull_request` runs
#: the fork's workflow file without secrets; `pull_request_target` runs
#: the base branch's with them, against a head the fork chose. Both put
#: a fork in front of a runner, so both are surveyed: a tool that reads
#: only the first says nothing about the class with the credentials.
FORK_EVENTS = ('pull_request', 'pull_request_target')


#: The events a job's `if:` can be confined to that a fork's pull
#: request does not raise. A job pinned to these cannot run in a fork
#: lane whatever its runner, so it leaves the inventory -- with the
#: condition that pinned it, so the exclusion is auditable from the
#: record.
PINNING_EVENTS = frozenset({'schedule', 'merge_group', 'push', 'workflow_dispatch'})

# A `!` or `!(` directly before an event-name equality negates it.
NEGATED_EVENT_TEST_RE = re.compile(r"!\s*\(*\s*github\.event_name\s*==")

# A ref or tag test the condition negates. `job_is_tag_guarded` matches
# the test alone, so a negated one reads as a tag pin although it is
# true on every pull request. The shared helper is left as it is: 38
# readers depend on it and its own criteria mean the unnegated form, so
# the negation is tested here, where the answer decides whether a lane
# leaves the survey.
NEGATED_REF_TEST_RE = re.compile(
    r"!\s*startsWith\(\s*github\.ref\s*,\s*'refs/"
    r"|github\.ref_type\s*!=\s*'tag'"
)


#: The fork guard, in both operand orders, because a contributor writes
#: the comparison whichever way reads better and GitHub evaluates them
#: the same. The reference implementation accepting both is ryll's
#: tools/check-fork-guards.py.
GUARD_RE = re.compile(
    r'github\.event\.pull_request\.head\.repo\.full_name\s*==\s*github\.repository'
    r'|github\.repository\s*==\s*github\.event\.pull_request\.head\.repo\.full_name'
)


#: A checkout written as a script rather than as an action: the two
#: forms the fleet uses to fetch a pull request's head by hand.
CHECKOUT_RUN_RE = re.compile(r'gh pr checkout|git fetch\b[^\n]*\bpull/|\bFETCH_HEAD\b')

CHECKOUT_ACTION = 'actions/checkout'


#: Seconds for one git plumbing invocation. The clones are another
#: repository's content, so a read that never returns is theirs to
#: cause and this tool's to bound.
GIT_TIMEOUT = 60


#: The verdict file the check modes hold the survey against, and the
#: committed job set `--check-snapshot` reads in place of the clones.
VERDICTS_FILE = os.path.join(TOOL_DIRECTORY, 'fork-lane-verdicts.json')
SNAPSHOT_FILE = os.path.join(TOOL_DIRECTORY, 'fork-lane-snapshot.json')


#: The values a verdict may carry. A level or a remedy outside these is
#: a typo that would otherwise read as a new class to every later phase.
EXPOSURES = ('RUNS_PR_CODE', 'READS_PR_CODE', 'NO_CHECKOUT', 'ELSEWHERE', 'UNREACHABLE')
REMEDIES = ('guard', 'treat', 'allowlist', 'documented-exposure')
PARTS = ('a', 'b', 'c', 'd')


class SurveyError(Exception):
    """The survey cannot be trusted, so it is not produced.

    Every one of these is a question about the input rather than about
    a workflow: a checkout that is not there, not a git repository, not
    on its default branch, or not clean. A wrong answer about which
    branch was read is the failure this tool exists to remove, so it is
    raised rather than recorded.
    """


def full_scope_repositories(root):
    """The repositories the audit measures against every criterion.

    The matrix is read rather than listed, through the one parse of it
    that exists, and the partially scoped repositories are the ones
    `REPO_OVERRIDES` gives an `only_checks` list. Both readings are
    reported with the output.
    """
    return [name for name in matrix_repos(root)
            if not REPO_OVERRIDES.get(name, {}).get('only_checks')]


def git(path, *args):
    """Read-only git plumbing in a checkout: stdout, or None if it failed.

    `--no-optional-locks` so that asking a checkout what state it is in
    does not write its index. Nothing here may change a clone it reads,
    and the two `-c` options close the two commands a read would run
    unasked, `core.fsmonitor` and `core.pager`. `filter.*.clean` still
    runs during `status`, which is why the checkouts must be prepared
    by the operator.
    """
    try:
        result = subprocess.run(
            ['git', '--no-optional-locks', '-c', 'core.fsmonitor=', '-c', 'core.pager=cat', '-C', path]
            + list(args),
            capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SurveyError(f'git failed in {path}: {e}') from e
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def github_default_branch(repo):
    """Ask GitHub which branch is the default, for a clone without origin/HEAD.

    A clone cloned with a branch named rather than fetched from scratch
    has no `refs/remotes/origin/HEAD` to resolve, and guessing from the
    local refs would accept whatever branch the clone happened to be
    on, which is the answer this tool must never give.
    """
    try:
        result = repo.github.api_answer(
            f'repos/{repo.org}/{repo.name}', 'the default branch',
            jq='.default_branch')
    except ToolFailure as e:
        raise SurveyError(
            f'{repo.name}: {repo.path} has no resolved origin/HEAD and GitHub '
            f'could not be asked which branch is the default: {e}') from e
    branch = result.stdout.strip()
    if not branch:
        raise SurveyError(
            f'{repo.name}: GitHub named no default branch for {repo.org}/{repo.name}')
    return branch


def resolve_checkout(repo):
    """The branch and commit of a checkout, refusing anything but its default branch.

    Returns (branch, sha). Raises SurveyError for every state in which
    the files on disk are not that repository's default branch as
    `origin` has it: not a checkout, no default branch to compare
    against, a HEAD somewhere else, or a working tree carrying changes
    of its own.
    """
    head = git(repo.path, 'rev-parse', 'HEAD')
    if head is None:
        raise SurveyError(f'{repo.name}: {repo.path} is not a git checkout')

    branch = git(repo.path, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD')
    if branch is None:
        branch = github_default_branch(repo)
    elif branch.startswith('origin/'):
        branch = branch[len('origin/'):]

    tip = git(repo.path, 'rev-parse', '--verify', f'refs/remotes/origin/{branch}^{{commit}}')
    if tip is None:
        raise SurveyError(
            f'{repo.name}: {repo.path} has no refs/remotes/origin/{branch}, so there is '
            f'nothing to check its HEAD against')
    if tip != head:
        raise SurveyError(
            f'{repo.name}: {repo.path} is at {head}, not the tip of its default branch '
            f'{branch} ({tip}), and the survey reads the working tree')

    changes = git(repo.path, 'status', '--porcelain')
    if changes is None:
        raise SurveyError(f'{repo.name}: git could not report the state of {repo.path}')
    if changes:
        raise SurveyError(
            f'{repo.name}: {repo.path} has {len(changes.splitlines())} uncommitted or '
            f'untracked path(s), so its files are not {branch} at {head}')

    return branch, head


def workflow_names(repo):
    """Every workflow file name in the checkout, readable or not.

    `Repo.workflows()` lists only the ones it will read, which is right
    for a criterion and wrong here: a workflow that is a link out of the
    clone, a directory or an oversize file is a job set this tool cannot
    see, and silence about it is the worst of the three answers.
    """
    directory = repo.join('.github', 'workflows')
    if not (os.path.isdir(directory) and repo.contains(directory)):
        return []
    return sorted(name for name in os.listdir(directory)
                  if name.endswith(('.yml', '.yaml')))


def fork_triggers(content):
    """The fork-driven events a workflow declares, in three spellings.

    Block key, flow sequence and bare scalar, each event read with all
    three: `trigger_re` matches only the block form, and
    `pull_request_target` is a different key from `pull_request` rather
    than a longer spelling of it, so a tool testing one with one reader
    misses two classes at once. A flow mapping -- `pull_request: {}`, or
    `on: {pull_request: null}` -- matches none of the three and so reads
    as no trigger at all. A quoted `"on":` key defeats the flow and
    scalar readers, which anchor on `^on:`, but not the block reader,
    which anchors on the event line and so never reads the `on:` key at
    all. Both blind spots under-report: the workflow reads as
    unreachable and its jobs leave the inventory without a verdict.
    Nothing in the fleet writes either, and they are named here rather
    than closed, as the unresolved `runs-on:` mapping is in
    `runs_on_value`. The shared readers' side of the quoted key is
    noted on `flow_trigger_re` in scripts/audit/text/workflows.py.
    """
    header = strip_yaml_comments(workflow_header(content))
    return [event for event in FORK_EVENTS
            if (trigger_re(event).search(header)
                or flow_trigger_re(event).search(header)
                or scalar_trigger_re(event).search(header))]


#: One item of a `runs-on:` written as a block sequence.
RUNS_ON_ITEM_RE = re.compile(r'^\s*-\s*(.+?)\s*$')


def runs_on_value(body):
    """The job's `runs-on:` as one value string, or None when it has none.

    The block-sequence spelling is folded into the flow form the rest of
    `audit.text.workflows` reads, because `job_level_keys` reports a key
    that introduces a block as the empty string -- and the fleet writes
    its bound runners that way, so a job pinned to its own machine would
    otherwise read as a job with no labels at all. A `runs-on:` mapping
    (`group:`, `labels:`) folds to the empty string and stays unresolved:
    its labels are not these lines. The flow spelling folds the same way.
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


def runner(body):
    """What the job's `runs-on:` says: (raw value, labels, self-hosted, form).

    Self-hosted is the complement test: the labels resolved, and not one
    of them is a GitHub-hosted image name. `fullmatch` rather than
    `search`, because that pattern finds `ubuntu-22` inside
    `ubuntu-22-04`, and `ubuntu-22-04` and `ubuntu-24-04` are fleet
    self-hosted labels -- a job on one would read as GitHub-hosted and
    leave the inventory, which is the permissive direction. Every real
    image name still matches whole, because GitHub spells a minor
    version with a dot and never a second hyphen.

    Self-hosted is None, not False, when the value cannot be resolved:
    an expression, a mapping, or no labels at all. Assuming either way
    is what a survey is for and a guess is not.
    """
    value = runs_on_value(body)
    if value is None:
        return None, None, None, 'no-runner'
    # A bound job writes 'bound-<image>', 'bound-<size>' and a
    # 'bind-<token>' element, and that last one is always an expression,
    # so the labels never resolve. It is a self-hosted runner by
    # construction: the fleet has no bound GitHub-hosted pool.
    if is_bound_runner_value(value):
        return value, None, True, 'bound'
    labels = parse_runner_labels(value)
    if labels is None:
        return value, None, None, 'expression'
    if not labels:
        return value, [], None, 'empty'
    # No label set here, deliberately. Three copies of one already
    # exist and they disagree: ryll's tools/check-fork-guards.py, ryll's
    # .github/actionlint.yaml, which a check in that script holds the
    # first to, and shakenfist/shakenfist's tools/fork-exposure.py.
    # Which labels the pool really answers to is private-ci's to say and
    # no repository here can read it, so this asks the question that
    # needs no list. STATIC_ALLOWED_LABELS in audit.text.workflows is
    # not a fourth: it lists only what may accompany 'static'.
    hosted = any(GITHUB_HOSTED_LABEL_RE.fullmatch(label) for label in labels)
    return value, labels, not hosted, 'labels'


def disjunction_is_confined(condition):
    """Does every `||` alternative of a condition name an event?

    A pin is only a pin when no alternative can hold on a fork's pull
    request. `github.event_name == 'push' || inputs.dry_run == false`
    names one pinning event and nothing a reader would call a second
    trigger, yet the other alternative holds whenever `inputs` is unset,
    a pull request included: an absent input compares equal to false.
    Reading that as a pin drops the lane from the survey, and a lane
    dropped is the one direction a fork survey must never fail in.

    A condition with no `||` is left to the tag and push tests below,
    which confine a job by its ref rather than by an event name.

    Alternatives are split on `||` without parsing the parentheses,
    which is sound for the purpose: a group that still holds an event
    test keeps its alternative confined, and one that does not leaves
    the whole condition unpinned. That answer is conservative by
    choice -- `github.ref` never matches a branch on a pull request, so
    a ref alternative does confine the job in fact -- because the cost
    of the two mistakes is not symmetric. An unpinned lane is read by a
    human; a pinned one is not read at all.
    """
    if '||' not in condition:
        return True
    return all(EVENT_NAME_EQUALITY_RE.search(part) for part in condition.split('||'))


def event_pin(body):
    """The events a job is confined to that a fork cannot raise: (reason, condition).

    (None, '') when the job is not pinned. The condition comes back
    verbatim as `job_level_keys` gathers it -- a folded or wrapped
    scalar joined into one line -- so the exclusion can be read from the
    record without opening the workflow again.

    A negated test (`github.event_name != 'push'`, `!(github.event_name
    == 'push')`) is not a pin and is not read as one: it confines the job to everything else, which
    includes the fork lane.
    """
    condition = job_level_keys(body).get('if') or ''
    if not condition:
        return None, ''
    events = set(EVENT_NAME_EQUALITY_RE.findall(condition))
    if NEGATED_EVENT_TEST_RE.search(condition):
        return None, ''
    if events - PINNING_EVENTS or 'pull_request' in condition:
        # A tag test beside a fork event does not confine the job: the
        # other arm of the `||` is the fork lane. The bare `pull_request`
        # substring is deliberate too: a context path such as
        # `github.event.pull_request.draft` defeats the pin, because being
        # over-inclusive costs a verdict and under-inclusive loses a lane.
        return None, ''
    if not disjunction_is_confined(condition):
        return None, ''
    negated = NEGATED_REF_TEST_RE.search(condition)
    if job_is_push_guarded(body) and not negated:
        return 'tag-push', condition
    if job_is_tag_guarded(body) and not negated:
        return 'tag', condition
    if events:
        return ','.join(sorted(events)), condition
    return None, ''


def job_uses(body):
    """The reusable workflow a job calls, as written, or None."""
    return (job_level_keys(body).get('uses') or '').strip().strip('"').strip("'") or None


def local_callee(body):
    """The workflow file a job's `uses:` names, when it is one in this repository.

    GitHub accepts a called workflow in the same repository only as a
    path from the repository root, so a reference that does not start
    `./` names another repository's. Those are recorded as the `uses:`
    they are and followed no further: their jobs are in a repository
    this survey is not reading, and a caller's own runner labels say
    nothing about theirs.
    """
    uses = job_uses(body)
    if uses is None or not uses.startswith('./'):
        return None
    return os.path.basename(uses.split('@', 1)[0])


def job_checkout(body):
    """Whether the job checks out, and with what: (checkout, ref, step condition).

    The ref and the step's own `if:` are recorded because they are what
    separates a `pull_request_target` job reading the base branch from
    one checking out `github.event.pull_request.head.sha`, and a
    checkout every run from one a condition turns off. A job-level
    `checkout: true` on its own cannot tell those apart. A job with
    several checkouts reports the first unconditional one, or else the
    first.
    """
    found = []
    for step in workflow_step_blocks(body):
        condition = step_keys(step).get('if') or ''
        if step_action(step) == CHECKOUT_ACTION:
            found.append((True, step_with_inputs(step).get('ref'), condition))
        elif CHECKOUT_RUN_RE.search(strip_yaml_comments(step)):
            found.append((True, None, condition))
    # An unconditional checkout is the one that always happens, so it
    # is the record; a conditioned one earlier does not hide it.
    for entry in found:
        if not entry[2]:
            return entry
    return found[0] if found else (False, None, '')


#: Every key a record carries, with the value that means "this question
#: does not arise here". A consumer reads the same keys off a job on a
#: GitHub-hosted runner, a job in a workflow nothing could read, and a
#: job a fork runs code on.
RECORD_DEFAULTS = {
    'repository': None,
    'ref': None,
    'sha': None,
    'workflow': None,
    'job': None,
    'runs_on': None,
    'labels': None,
    'self_hosted': None,
    'runner_form': None,
    'fork_events': [],
    'reached_by': 'none',
    'reached_via': [],
    'uses': None,
    'calls': None,
    'guarded': False,
    'guard_if': '',
    'event_pinned': None,
    'pinned_if': '',
    'workflow_dispatch': False,
    'checkout': False,
    'checkout_ref': None,
    'checkout_if': '',
    'fork_reachable': False,
    'error': None,
}


def record(**fields):
    """One survey record, with every key present whatever the answer."""
    unknown = set(fields) - set(RECORD_DEFAULTS)
    if unknown:
        raise SurveyError(f'record() given keys no consumer expects: {sorted(unknown)}')
    row = {key: list(value) if isinstance(value, list) else value
           for key, value in RECORD_DEFAULTS.items()}
    row.update({key: list(value) if isinstance(value, list) else value
                for key, value in fields.items()})
    return row


def read_workflows(repo, ref, sha):
    """Every workflow's jobs, and a record for each one that yielded none.

    Returns ({workflow: [(job, body)]}, {workflow: content}, [error record]).
    """
    jobs = {}
    contents = {}
    errors = []
    for name in workflow_names(repo):
        content = repo.workflow(name)
        if content is None:
            errors.append(record(
                repository=repo.name, ref=ref, sha=sha, workflow=name,
                error='not a readable file inside the checkout'))
            continue
        blocks = workflow_job_blocks(content)
        if not blocks:
            errors.append(record(
                repository=repo.name, ref=ref, sha=sha, workflow=name,
                error='no jobs could be read from this workflow'))
            continue
        contents[name] = content
        jobs[name] = blocks
    return jobs, contents, errors


def call_edges(jobs):
    """Every local `workflow_call` edge, with the calling job's guard state."""
    edges = []
    for caller, blocks in sorted(jobs.items()):
        for job, body in blocks:
            callee = local_callee(body)
            if callee is None:
                continue
            condition = job_level_keys(body).get('if') or ''
            pinned, _ = event_pin(body)
            edges.append({
                'workflow': caller,
                'job': job,
                'callee': callee,
                'guarded': bool(GUARD_RE.search(condition)),
                'if': condition,
                'event_pinned': pinned,
            })
    return edges


def reachable_workflows(jobs, contents, edges):
    """Which workflows a fork's pull request reaches, and on which events.

    Returns ({workflow: sorted events}, {callee: [caller edge]},
    {workflow: directly declared events}). A
    callee inherits the events of every caller that is itself reachable
    and neither guarded nor pinned; one reached only through guarded or
    pinned callers inherits none, and so is not fork-reachable. The
    caller edges are returned whether they are open or shut, because
    "reached only through a guarded caller" is the answer a reader of
    the record most needs and cannot otherwise see.
    """
    direct = {name: fork_triggers(content) for name, content in contents.items()}
    events = {name: set(found) for name, found in direct.items() if found}
    changed = True
    while changed:
        changed = False
        for edge in edges:
            if edge['guarded'] or edge['event_pinned']:
                continue
            inherited = events.get(edge['workflow'])
            if not inherited or edge['callee'] not in jobs:
                continue
            target = events.setdefault(edge['callee'], set())
            if not inherited <= target:
                target |= inherited
                changed = True

    via = {}
    for edge in edges:
        if edge['workflow'] in events and edge['callee'] in jobs:
            via.setdefault(edge['callee'], []).append(
                {key: edge[key] for key in ('workflow', 'job', 'guarded', 'if', 'event_pinned')})

    return {name: sorted(found) for name, found in events.items()}, via, direct


def survey_repository(repo, ref, sha):
    """Every job record for one checkout, at the ref it was read at."""
    jobs, contents, records = read_workflows(repo, ref, sha)
    edges = call_edges(jobs)
    events, via, direct = reachable_workflows(jobs, contents, edges)

    for name in sorted(jobs):
        dispatch = has_workflow_dispatch(contents[name])
        for job, body in jobs[name]:
            condition = job_level_keys(body).get('if') or ''
            guarded = bool(GUARD_RE.search(condition))
            pinned, pinned_if = event_pin(body)
            value, labels, self_hosted, form = runner(body)
            checkout, checkout_ref, checkout_if = job_checkout(body)
            fork_events = events.get(name, [])
            records.append(record(
                repository=repo.name, ref=ref, sha=sha, workflow=name, job=job,
                runs_on=value, labels=labels, self_hosted=self_hosted, runner_form=form,
                fork_events=fork_events,
                reached_by=('direct' if direct.get(name) else
                            'workflow_call' if fork_events else 'none'),
                reached_via=via.get(name, []),
                uses=job_uses(body), calls=local_callee(body),
                guarded=guarded,
                guard_if=condition if guarded else '',
                event_pinned=pinned,
                pinned_if=pinned_if,
                workflow_dispatch=dispatch,
                checkout=checkout, checkout_ref=checkout_ref, checkout_if=checkout_if,
                fork_reachable=bool(fork_events) and not guarded and not pinned,
            ))
    return records


def checkouts_from_arguments(args, scope):
    """The (repository, path) pairs to survey, or SurveyError.

    `--clones` is the whole audit matrix at once and so insists on every
    repository in scope: a missing clone there is a silently short
    survey, and this tool's output is counted against the verdict file.
    `--repo-path` is one checkout, named by its directory, for working
    on a single repository.
    """
    pairs = []
    if args.clones:
        for name in scope:
            path = os.path.join(args.clones, name)
            if not os.path.isdir(path):
                raise SurveyError(
                    f'{name}: no checkout at {path}, so a survey of {args.clones} would '
                    f'cover {len(scope) - 1} of the {len(scope)} repositories in scope')
            pairs.append((name, path))
    for path in args.repo_path:
        name = os.path.basename(os.path.abspath(path))
        if name not in scope:
            raise SurveyError(
                f'{path} is named for "{name}", which the audit does not measure in full; '
                f'the survey covers {", ".join(scope)}')
        if not os.path.isdir(path):
            raise SurveyError(f'{name}: no checkout at {path}')
        pairs.append((name, path))
    if not pairs:
        raise SurveyError('nothing to survey: give --clones or at least one --repo-path')
    return pairs


def survey(pairs, scope):
    """The whole survey, as the object a run writes out."""
    records = []
    surveyed = []
    for name, path in pairs:
        repo = Repo(path, name)
        ref, sha = resolve_checkout(repo)
        surveyed.append({'repository': name, 'ref': ref, 'sha': sha, 'path': path})
        records.extend(survey_repository(repo, ref, sha))
    return {
        'matrix_source': {
            'workflow': MATRIX_WORKFLOW,
            'read_by': 'audit.scope.matrix_repos',
            'scoped_out': 'audit.repo.REPO_OVERRIDES entries carrying only_checks',
            'repositories': scope,
        },
        'surveyed': surveyed,
        'records': records,
    }


def summarise(output):
    """One line per count a reader checks a run against."""
    records = output['records']
    reachable = [r for r in records if r['fork_reachable']]
    unresolved = [r for r in reachable if r['runner_form'] in ('expression', 'empty')]
    return [
        f'{len(output["surveyed"])} checkouts, {len(records)} job records',
        f'{len(reachable)} fork-reachable, of which '
        f'{len([r for r in reachable if r["self_hosted"]])} self-hosted, '
        f'{len([r for r in reachable if r["self_hosted"] is False])} GitHub-hosted, '
        f'{len([r for r in reachable if r["runner_form"] == "no-runner"])} calling another '
        f'workflow and {len(unresolved)} with a runs-on this cannot resolve',
        f'{len([r for r in records if r["event_pinned"]])} pinned to another event, '
        f'{len([r for r in records if r["guarded"]])} fork-guarded, '
        f'{len([r for r in records if r["error"]])} workflows with no readable jobs',
    ]


def tally_verdicts(verdict_file):
    """One line per count the plan's table states, read from the verdict file.

    A count worth stating in prose is worth printing from the data it
    describes.
    """
    verdicts = verdict_file.get('verdicts') or []

    def by(key):
        counts = {}
        for entry in verdicts:
            counts[entry.get(key)] = counts.get(entry.get(key), 0) + 1
        return ', '.join(f'{name} {count}' for name, count in sorted(counts.items()))
    in_place = [e for e in verdicts if e.get('remedy_in_place')]
    allowed = [e for e in verdicts if e.get('remedy') == 'allowlist']
    allowed_in_place = [e for e in allowed if e.get('remedy_in_place')]
    return [
        f'{len(verdicts)} verdicts over {len(verdict_file.get("classified") or [])} repositories',
        f'exposure: {by("exposure")}',
        f'remedy: {by("remedy")}',
        f'{len(in_place)} carry the remedy already; {len(verdicts) - len(in_place)} are owed '
        f'something, of which {len(allowed) - len(allowed_in_place)} owe only the written record',
    ]


def in_scope_jobs(records):
    """The jobs a verdict is owed for, as sorted (repository, workflow, job).

    Fork-reachable and on a runner of ours *or* on one this cannot
    resolve. An unresolved `runs-on` stays in: the survey records it as
    unresolved because it may well be self-hosted, and dropping it
    would exempt a lane for being harder to read. `self_hosted` is
    `None` for both the unresolved forms and for a job whose whole body
    calls another workflow, and both are classified.
    """
    return sorted(
        (r['repository'], r['workflow'], r['job'])
        for r in records if r['fork_reachable'] and r['self_hosted'] is not False)


def snapshot(output):
    """The committed job set `--check-snapshot` reads in place of the clones.

    The survey itself is far too large and too volatile to commit: it
    carries every job in the fleet and moves whenever any of them does.
    What the reconciliation compares is the in-scope job set, so that is
    what is frozen, with the ref and commit each repository was read at
    so a stale snapshot can be dated. The checkout path is left out:
    it is where one machine happened to put a throwaway checkout, and
    committing it would date the file to a directory rather than to a
    commit.
    """
    return {
        'surveyed': [{key: entry[key] for key in ('repository', 'ref', 'sha')}
                     for entry in output['surveyed']],
        'in_scope': [list(key) for key in in_scope_jobs(output['records'])],
        'errors': sorted(f'{r["repository"]}:{r["workflow"]}: {r["error"]}'
                         for r in output['records'] if r['error']),
    }


VERDICT_KEYS = ('repository', 'workflow', 'job', 'runs_on', 'exposure', 'fails', 'remedy',
                'remedy_in_place', 'reason')


def verdict_shape_problems(verdict):
    """What is wrong with one verdict's keys and value types, as messages."""
    where = ':'.join(shown(str(verdict.get(key, '?'))) for key in ('repository', 'workflow', 'job')) \
        if isinstance(verdict, dict) else '?'
    if not isinstance(verdict, dict):
        return [f'{where}: a verdict is {type(verdict).__name__}, not an object']
    problems = []
    missing = [key for key in VERDICT_KEYS if key not in verdict]
    extra = sorted(set(verdict) - set(VERDICT_KEYS))
    if missing:
        problems.append(f'{where}: missing key(s) {", ".join(missing)}')
    if extra:
        problems.append(f'{where}: unexpected key(s) {", ".join(extra)}')
    for key in ('repository', 'workflow', 'job', 'exposure', 'remedy', 'reason'):
        if key in verdict and not isinstance(verdict[key], str):
            problems.append(f'{where}: {key} is not a string')
    if verdict.get('runs_on') is not None and not isinstance(verdict['runs_on'], str):
        problems.append(f'{where}: runs_on is neither a string nor null')
    if 'fails' in verdict and not (isinstance(verdict['fails'], list)
                                   and all(isinstance(part, str) for part in verdict['fails'])):
        problems.append(f'{where}: fails is not a list of parts')
    if 'remedy_in_place' in verdict and not isinstance(verdict['remedy_in_place'], bool):
        problems.append(f'{where}: remedy_in_place is not a boolean')
    return problems


def verdict_problems(verdicts):
    """Every verdict value the later phases could not act on.

    The level and the remedy must name one of the classes the rubric
    defines, the reason must say what the job does with its checkout,
    and a lane recorded as executing branch content must name a part of
    the four-part test that it fails -- a `RUNS_PR_CODE` entry failing
    none of the four is a contradiction rather than a finding.
    """
    problems = []
    for verdict in verdicts:
        shape = verdict_shape_problems(verdict)
        if shape:
            problems.extend(shape)
            continue
        where = ':'.join(shown(verdict[key]) for key in KEY_FIELDS)
        if verdict['exposure'] not in EXPOSURES:
            problems.append(f'{where}: exposure "{verdict["exposure"]}" is not one of '
                            f'{", ".join(EXPOSURES)}')
        if verdict['remedy'] not in REMEDIES:
            problems.append(f'{where}: remedy "{verdict["remedy"]}" is not one of '
                            f'{", ".join(REMEDIES)}')
        if not str(verdict['reason']).strip():
            problems.append(f'{where}: the reason is empty, and a lane with no reason cannot be '
                            'guarded or allowlisted from this file')
        for part in verdict['fails']:
            if part not in PARTS:
                problems.append(f'{where}: "{part}" is not one of the four parts')
        if verdict['exposure'] == 'RUNS_PR_CODE' and not verdict['fails']:
            problems.append(f'{where}: RUNS_PR_CODE with an empty fails -- a lane cannot execute '
                            'branch content and fail none of the four parts')
    return problems


KEY_FIELDS = ('repository', 'workflow', 'job')


def shown(text):
    """Text safe to print: as it is if printable, else escaped with ascii().

    Workflow and job names come from other repositories' checkouts. A
    control character or a leading `::` (a workflow command in a CI log)
    is shown as a quoted escape, as tools/source-size-ratchet.py does.
    """
    if text.isprintable() and not text.lstrip().startswith('::'):
        return text
    return ascii(text)


def shown_key(key):
    return ':'.join(shown(str(part)) for part in key)


def reconcile(job_keys, verdicts):
    """Every disagreement between an in-scope job set and the verdicts."""
    problems = []
    recorded = [(v['repository'], v['workflow'], v['job']) for v in verdicts
                if isinstance(v, dict) and all(isinstance(v.get(k), str) for k in KEY_FIELDS)]
    for key in sorted(set(job_keys) - set(recorded)):
        problems.append(f'{shown_key(key)}: fork-reachable on a runner this survey counts, and no '
                        'verdict names it')
    for key in sorted(set(recorded) - set(job_keys)):
        problems.append(f'{shown_key(key)}: a verdict names it and the survey finds no such '
                        'in-scope job')
    for key in sorted({key for key in recorded if recorded.count(key) > 1}):
        problems.append(f'{shown_key(key)}: {recorded.count(key)} verdicts for one job')
    return problems


def read_json(path, what):
    """One JSON file, or SurveyError naming what was wanted from it."""
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except OSError as e:
        raise SurveyError(f'{what} cannot be read at {path}: {e}') from e
    except ValueError as e:
        raise SurveyError(f'{what} at {path} is not JSON: {e}') from e


def json_member(document, key, what, kind):
    """One top-level member of a JSON document, or SurveyError naming what is wrong."""
    if not isinstance(document, dict) or not isinstance(document.get(key), kind):
        raise SurveyError(f'{what} has no {key} {kind.__name__}')
    return document[key]


def provenance_notes(snapshot_file, verdict_file):
    """Repositories whose snapshot was surveyed at a different commit than their verdicts were read at.

    Informational, not a failure: the job sets still reconcile, but the
    verdicts were written against a different tree than the one the
    snapshot froze.
    """
    sources = verdict_file.get('sources') if isinstance(verdict_file, dict) else None
    if not isinstance(sources, dict):
        return []
    notes = []
    for entry in snapshot_file.get('surveyed', []):
        read = (sources.get(entry.get('repository')) or {}).get('sha')
        surveyed = str(entry.get('sha') or '')
        if not read or not surveyed:
            continue
        # The two are abbreviated to different lengths, so compare the
        # prefix they share. startswith() one way round answers a
        # question about length as well as about the commit.
        shared = min(len(read), len(surveyed))
        if read[:shared] != surveyed[:shared]:
            notes.append(f'{shown(str(entry["repository"]))}: the snapshot was surveyed at {surveyed[:10]} '
                         f'but its verdicts were read at {read}')
    return notes


def check(args, scope):
    """The job set and the verdicts, held against each other.

    Two sources for the job set, and the difference is the point.
    `--check` re-runs the survey against the clones, so it also fails
    when one of them is missing or is not on its default branch: a gate
    that passes because there was nothing to read has measured nothing.
    `--check-snapshot` reads the committed snapshot instead, which is
    the only form the pre-commit hook may run, because `ci.yml` runs
    `pre-commit run --all-files` with this repository alone checked out
    and a hook that failed on a missing clone would leave a required
    check permanently red.
    """
    verdict_file = read_json(VERDICTS_FILE, 'the verdict file')
    verdicts = json_member(verdict_file, 'verdicts', 'the verdict file', list)
    if args.check_snapshot:
        source = f'the snapshot at {SNAPSHOT_FILE}'
        snapshot_file = read_json(SNAPSHOT_FILE, 'the snapshot')
        job_keys = [tuple(entry) for entry in json_member(snapshot_file, 'in_scope', 'the snapshot', list)]
        surveyed = {entry.get('repository') for entry in snapshot_file.get('surveyed', [])
                    if isinstance(entry, dict)}
        missing, extra = sorted(set(scope) - surveyed), sorted(surveyed - set(scope))
        snapshot_problems = []
        if missing:
            snapshot_problems.append('the snapshot does not survey ' + ', '.join(shown(r) for r in missing)
                                     + ', which the audit matrix puts in scope')
        if extra:
            snapshot_problems.append('the snapshot surveys ' + ', '.join(shown(str(r)) for r in extra)
                                     + ', which the audit matrix no longer puts in scope')
        if not job_keys:
            snapshot_problems.append('the snapshot has no in-scope jobs')
        for note in provenance_notes(snapshot_file, verdict_file):
            print(f'fork-lane-survey: note: {note}', file=sys.stderr)
    else:
        output = survey(checkouts_from_arguments(args, scope), scope)
        job_keys = in_scope_jobs(output['records'])
        # Only what was surveyed can be reconciled: held against the
        # whole verdict file, a one-repository run reports every other
        # repository's verdicts as stale.
        checked = {entry['repository'] for entry in output['surveyed']}
        verdicts = [v for v in verdicts if not isinstance(v, dict) or v.get('repository') in checked]
        source = f'a survey of {", ".join(sorted(checked))}'

    problems = reconcile(job_keys, verdicts) + verdict_problems(verdicts)
    if args.check_snapshot:
        problems += snapshot_problems
    if not args.check_snapshot:
        problems += [f'{shown(r["repository"])}:{shown(r["workflow"])}: {r["error"]}, so its jobs are not '
                     'in the job set' for r in output['records'] if r['error']]
    elif snapshot_file.get('errors'):
        problems += [f'{shown(str(e))}: unreadable when the snapshot was written'
                     for e in snapshot_file['errors']]
    for problem in problems:
        print(f'fork-lane-survey: {problem}', file=sys.stderr)
    print(f'fork-lane-survey: {len(job_keys)} in-scope jobs from {source}, {len(verdicts)} '
          f'verdicts, {len(problems)} problems', file=sys.stderr)
    return 1 if problems else 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Survey the jobs a fork pull request reaches on a self-hosted runner.')
    parser.add_argument(
        '--clones', metavar='DIRECTORY',
        help='a directory holding one checkout per repository, each named for its repository')
    parser.add_argument(
        '--repo-path', metavar='PATH', action='append', default=[],
        help='one checkout, named by its directory; repeatable')
    parser.add_argument(
        '--output', metavar='FILE',
        help='write the survey here rather than to standard output')
    parser.add_argument(
        '--check', action='store_true',
        help='re-survey the clones and exit non-zero on any disagreement with the verdict file, '
             'or on a clone that is not there')
    parser.add_argument(
        '--check-snapshot', action='store_true',
        help='hold the verdict file against tools/fork-lane-snapshot.json instead, which needs no '
             'clones; the only form the pre-commit hook runs')
    parser.add_argument(
        '--write-snapshot', action='store_true',
        help='write tools/fork-lane-snapshot.json from a survey of the clones')
    parser.add_argument(
        '--tally', action='store_true',
        help='print the verdict counts the plan states, and read no clones')
    args = parser.parse_args(argv)

    try:
        scope = full_scope_repositories(REPOSITORY_ROOT)
        if args.tally:
            for line in tally_verdicts(read_json(VERDICTS_FILE, 'the verdict file')):
                print(line)
            return 0
        if args.check or args.check_snapshot:
            if args.check and args.check_snapshot:
                raise SurveyError('--check reads the clones and --check-snapshot reads the '
                                  'snapshot; ask for one of them')
            if args.write_snapshot:
                raise SurveyError('--write-snapshot replaces the file --check reads, so asking for '
                                  'both in one run is ambiguous; run them separately')
            return check(args, scope)
        if args.write_snapshot and not args.clones:
            raise SurveyError('--write-snapshot replaces the whole committed snapshot, so it needs '
                              '--clones DIRECTORY covering every repository in scope')
        output = survey(checkouts_from_arguments(args, scope), scope)
        if args.write_snapshot:
            with open(SNAPSHOT_FILE, 'w', encoding='utf-8') as f:
                f.write(json.dumps(snapshot(output), indent=1, sort_keys=True) + '\n')
    except (SurveyError, ScopeParseError) as e:
        print(f'fork-lane-survey: {e}', file=sys.stderr)
        return 1

    text = json.dumps(output, indent=1, sort_keys=True)
    if args.output:
        with open(args.output, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
    elif not args.write_snapshot:
        print(text)
    for line in summarise(output):
        print(line, file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
