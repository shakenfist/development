"""Reading what a fork's pull request does to a workflow job.

Which events a fork can raise, whether a job's `if:` or its runner keeps
it out, and whether the job puts the fork's commit in its working tree.
Exercised through test_fork_guards.py and test_fork_inventory.py.
"""

import re

from audit.text.workflows import (
    EVENT_NAME_EQUALITY_RE, GITHUB_HOSTED_LABEL_RE, flow_trigger_re, indented_block,
    is_bound_runner_value, job_is_push_guarded, job_is_tag_guarded, job_level_keys, job_with_inputs,
    mapping_entries, parse_runner_labels, scalar_trigger_re, step_action, step_with_inputs,
    strip_yaml_comments, trigger_re, workflow_header, workflow_step_blocks,
)


#: The two events a fork's pull request arrives on. `pull_request`
#: runs the fork's own workflow file without secrets;
#: `pull_request_target` runs the base branch's with them, against a
#: head the fork chose, so both put a fork in front of a runner. Each
#: is read with all three spellings of a trigger, and separately:
#: `pull_request_target` is a different key rather than a longer
#: spelling of `pull_request`, which is why PR_TRIGGER_RE in
#: audit/checks/ci_lane_filters.py -- which excludes it deliberately --
#: cannot stand in here.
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
