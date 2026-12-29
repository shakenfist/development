"""The criterion that fuzzing runs nightly and says what it finds.

A fuzz target is worth having if a schedule runs it, nothing in the merge
queue waits for it, and a crash files an issue.
"""

import os
import re

from audit.check import Check
from audit.files import WALK_SKIP
from audit.text.workflows import (
    MERGE_GROUP_FLOW_RE, MERGE_GROUP_TRIGGER_RE, SCHEDULE_TRIGGER_RE, WORKFLOW_CALL_FLOW_RE,
    WORKFLOW_CALL_TRIGGER_RE, strip_yaml_comments, workflow_header,
)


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
