"""The criteria about what a CI lane skips.

Whether a lane that costs a VM is filtered by path, and whether a change
to the review scope still reaches the lanes it has to.
"""

import os
import re

from audit.check import Check
from audit.files import (
    CI_REVIEW_DEVELOPER_WORKFLOWS, SECRET_SCANNERS, automated_reviewer_workflows, file_mentions,
)
from audit.text.workflows import (
    RUNS_ON_RE, indented_block, is_bound_runner_value, job_level_keys, parse_runner_labels,
    strip_yaml_comments, workflow_header, workflow_job_blocks,
)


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
    is of the credential scanner. CONTENT_SCANNERS is defined
    further down this file, and is read at call time rather than at
    import.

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


# Tools whose job is reading the repository's own human-written
# content for something dangerous, used by the path-filter exemption
# in ExpensiveLanePathFilter. A superset of SECRET_SCANNERS, because
# the exemption's argument is not specific to credentials: skillsaw
# lints the agent context for instructions smuggled into text an agent
# will load, and a prompt aimed at an agent lands in a document at
# least as readily as a key does.
#
# Kept separate from SECRET_SCANNERS so the two questions stay
# separate. SecretScanningCi, in audit/checks/ci_workflows.py, asks
# whether this repository scans for credentials at all, and skillsaw is
# not an answer to that.
CONTENT_SCANNERS = SECRET_SCANNERS + ['skillsaw']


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
