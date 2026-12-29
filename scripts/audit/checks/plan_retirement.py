"""The criterion that finished plans are retired.

The one criterion about plans that measures a repository's past rather
than its present: the others read the tree as it stands, and this reads
what the index said on earlier days. The convention is
docs/plan-retirement.md and the criterion is
docs/audits/plan-retirement.md.
"""

import os
import re
import time

from audit.check import Check, ToolFailure, run_tool
from audit.plan_files import plan_index_unreadable_detail
from audit.repo import READ_MAX_BYTES
from audit.text.markdown import iter_markdown_table_rows
from audit.text.plan_index import (
    PLAN_INDEX_PATH, PLAN_LINK_RE, PLAN_STATUSES, plan_cell_text,
    plan_index_summarise, plan_link_path, plan_link_target, plan_quote,
    plan_status_is_terminal, plan_subject_column, plan_subject_is_contained,
    plan_table_columns,
)


#: How long a row must have carried a terminal status before its plan
#: is eligible for retirement. docs/plan-retirement.md sets ninety
#: days and the retire-plans skill's helper applies the same number;
#: changing it here changes which plans the audit names, not what the
#: convention says, so the two are changed together or not at all.
RETIREMENT_AGE_DAYS = 90


#: A day, in seconds. The clock is compared in seconds and reported in
#: whole days, as the helper does, so that the criterion naming a plan
#: and the skill retiring it agree about a row sitting within hours of
#: the threshold.
PLAN_RETIREMENT_DAY = 86400


#: How long git is given to answer. The log is one command for the
#: whole walk, and listing a revision's tree is one command each;
#: both are answered out of the object store, which a checkout
#: filtered of blobs holds in full for trees and commits, so they get
#: the local allowance. Reading a revision of the index is a command
#: each too, and each of those may fetch the blob it reads, so the
#: per-revision allowance is the one that has to cover a round trip to
#: the server.
PLAN_RETIREMENT_LOG_TIMEOUT = 120


PLAN_RETIREMENT_SHOW_TIMEOUT = 60


#: How long the whole walk is given, across every revision it reads.
#: The per-revision timeout bounds one read, and a remote answering
#: every read slowly rather than not at all stays inside it while the
#: walk as a whole runs for as long as the index churned. The audit's
#: matrix leg is given thirty minutes, so a walk that overran would
#: take down the other criteria's verdicts for that repository along
#: with its own; five minutes is far past any real walk -- the
#: repositories with the most churn inside the window read their
#: revisions in under a second from a checkout that has the blobs --
#: so what it catches is a remote that has stopped answering usefully,
#: and one error row is a better outcome than a dead leg.
PLAN_RETIREMENT_WALK_BUDGET = 300


#: How git's output is decoded. run_tool() would otherwise decode it
#: with the runner's locale under errors='strict', and this is the
#: first criterion to push whole markdown documents through it: the
#: fleet's plan indexes carry check marks and em dashes, so on a runner
#: whose locale is C or POSIX a historical revision would raise
#: UnicodeDecodeError instead of reaching a verdict. UTF-8 with
#: replacement is what Repo.read() does to the index as it stands, so a
#: revision of it is read the same way. Applied to the listing and the
#: log as well as the content, because a path or a ref can carry
#: non-ASCII too.
PLAN_RETIREMENT_GIT_TEXT = {'encoding': 'utf-8', 'errors': 'replace'}


#: A retired plan's row: the link in its Plan cell is a permalink into
#: this repository, pinning the commit that holds the plan's final
#: text (docs/plan-retirement.md, "The index row stays"). Owner and
#: name are matched without regard to case, as GitHub matches them.
#: Any other absolute link names a plan somewhere else, which this
#: repository's history cannot date and this repository's pull request
#: cannot retire.
PLAN_RETIREMENT_PERMALINK_RE = re.compile(
    r'^https://github\.com/([^/]+)/([^/]+)/blob/[0-9a-f]{40}'
    r'/docs/plans/\S+\.md$', re.IGNORECASE)


def plan_retirement_index(content, repository=None):
    """How each row of a plan index bears on retirement.

    Returns a dict:

    * `statuses`: {plan file name: (status, line number)} for every row
      whose Plan cell links a plan in this repository and whose table
      records a status. The first row naming a plan wins, so a plan
      named twice is dated once.
    * `retired`: the file name of each plan whose row is already
      retired -- its link is a permalink into `repository`, the
      (owner, name) pair of the repository under audit. Without a
      `repository` nothing is a permalink into it, which is the right
      answer for a revision of the index read out of history: the walk
      only wants the statuses.
    * `cross_repository`: one 'line N' per row whose Plan link leaves
      this repository by any other route.
    * `unreadable`: one 'line N (why)' per row with a subject cell
      this cannot read -- but only where the header says `Plan`, so
      that a dated table of something else does not report every row
      as a plan nothing links. `cross_repository` is bounded the same
      way, and for the same reason: a release table's rows all link
      elsewhere.
    * `unstatused`: {header line number: [plan file names]} for the
      tables that name a subject and have no Status column.

    One function reads the index as it stands and the index as it stood
    at every revision the clock examines, which is why the statuses
    come back beside the accounting rather than from a second reader. A
    second reader would be free to conclude that a row is terminal
    today and that the same row was not terminal in the revision
    before, out of nothing but a disagreement about how to read a cell,
    and that difference is a plan retired ninety days early.

    Rows are sorted into the same five buckets the retire-plans helper
    sorts them into, and in the same order, because the criterion that
    names a plan and the skill that retires it have to agree about
    which rows are in play.

    The subject column is found by plan_subject_column, which takes
    the column beside `Date` where the heading is not `Plan`, so a
    second table of point-in-time investigations headed `Document`
    retires on the same clock as the plans above it
    (docs/plan-retirement.md says why, and #430 is the case). Where
    the column was found that way, a row only counts as a subject if
    its cell links a document under `docs/plans/` -- locally, by
    plan_subject_is_contained, or as a permalink, which
    PLAN_RETIREMENT_PERMALINK_RE already requires it of. A heading
    that says `Plan` asserts its cells are plans; a column found by
    its position asserts nothing, so the cell has to, and without
    that a `| Date | Release |` row linking a local file was being
    dated off the index's history and named as eligible for deletion.

    Keying on the heading text skipped such a table in silence:
    nothing else read it either, because plan_index_entries only
    records a link whose basename starts with `PLAN-`, so an
    investigation named without the prefix was invisible to every
    criterion rather than being plan-index's finding as this once
    claimed.
    """
    found = {}
    retired = []
    cross_repository = []
    unreadable = []
    unstatused = {}
    known = {status.lower() for status in PLAN_STATUSES}
    header_lineno = 0

    for offset, _line, is_header, header, cells in iter_markdown_table_rows(
            content.splitlines(), columns=plan_table_columns):
        lineno = offset + 1
        if is_header:
            header_lineno = lineno
            continue
        column = plan_subject_column(header)
        if cells is None or column is None:
            continue

        # A column found because it sits beside `Date` carries no
        # statement that its cells hold documents at all, so every
        # outcome below asks whether the heading said `Plan` before it
        # reports anything. docs/plan-retirement.md is the convention.
        positional = 'plan' not in header

        targets = (PLAN_LINK_RE.findall(cells[column])
                   if column < len(cells) else [])
        if not targets:
            if positional:
                # The column was found positionally, so the heading
                # does not assert it holds documents at all. A table
                # headed `| Date | Decision | Status |` would otherwise
                # contribute one finding per row, naming rows that are
                # not plans as plans nothing links -- noise that
                # plan-index cannot even report alongside, because a
                # table carrying no link is not one it holds to the
                # lead-column rule. docs/plan-retirement.md is the
                # convention. A row of such a table that *does* link a
                # local plan file still retires: what is dropped here
                # is the complaint, not the reading.
                continue
            # A plan nothing links cannot be retired by a tool that
            # finds its files through the index, so the row is reported
            # rather than passed over in silence. The heading says
            # `Plan`, so an empty cell is a plans table with a row
            # somebody got wrong rather than a table of something else.
            unreadable.append(
                f'line {lineno} (its Plan cell links nothing)')
            continue

        local = [path for path in
                 (plan_link_path(target) for _, target in targets) if path]
        if not local:
            url = plan_link_target(targets[0][1])
            match = PLAN_RETIREMENT_PERMALINK_RE.match(url)
            if (match and repository
                    and match.group(1).lower() == repository[0].lower()
                    and match.group(2).lower() == repository[1].lower()):
                # A permalink is proof of its own: the pattern
                # requires /docs/plans/ in the path, which is the
                # containment plan_subject_is_contained asks of a
                # local link below. So an already-retired document is
                # still counted out of a positionally-read table.
                retired.append(os.path.basename(url))
            elif not positional:
                cross_repository.append(f'line {lineno}')
            # else: a link leaving this repository from a table whose
            # heading never claimed to hold documents. Reported, it
            # would put one accounting line per row of somebody's
            # release table under "naming a plan in another
            # repository", which is the same noise the no-link branch
            # above drops and for the same reason.
            continue

        if positional and not plan_subject_is_contained(local[0]):
            # The case that produces a wrong finding rather than
            # silence: `| Date | Release |` whose second cell links
            # `../releases/2026.1.md` would otherwise be dated off the
            # index's own history and named as a plan eligible for
            # deletion. A document that retires is in `docs/plans/`
            # -- docs/plan-retirement.md says so first of all -- and
            # a cell found positionally has to show it, where a
            # `Plan` heading asserts it.
            continue

        name = os.path.basename(local[0])
        if 'status' not in header:
            unstatused.setdefault(header_lineno, []).append(name)
            continue

        index = header.index('status')
        status = plan_cell_text(cells[index]) if index < len(cells) else ''
        if status.lower() not in known:
            # Not bounded by `positional`, unlike the three branches
            # above, and deliberately. Those drop a complaint about a
            # row that never showed it holds a document; this row has
            # shown it -- plan_subject_is_contained passed above, so
            # the cell links a file in `docs/plans/` -- and a document
            # that retires with a status nothing can read is this
            # criterion's business whatever its column is called. The
            # heading decides who may be complained about; containment
            # decides who is a subject, and a subject's status is
            # always read.
            unreadable.append(
                f'line {lineno} (its status "{plan_quote(status, limit=40)}" '
                f'is not in the shared vocabulary)')
            continue
        found.setdefault(name, (status, lineno))

    return {
        'statuses': found,
        'retired': retired,
        'cross_repository': cross_repository,
        'unreadable': unreadable,
        'unstatused': unstatused,
    }


def plan_retirement_clocks(repo_path, names, threshold):
    """When each named plan's row last changed into a terminal status.

    {plan file name: timestamp} for the commit where the row changed
    into a terminal status from one that was not -- or, for a row still
    terminal at the oldest revision examined, that revision's
    timestamp, which is a lower bound and is all eligibility needs: a
    row terminal at a revision older than `threshold` has been terminal
    for longer than the threshold, however much longer it really is.

    A name the walk cannot date at all is absent from the result rather
    than given a date. The index's own history does not reach back to
    that row's status change, which is what a repository whose index
    was created or renamed into place inside the window looks like, and
    dating such a row by the commit that moved the file would retire a
    plan on the strength of a rename. Absent therefore reads as "not
    eligible", which is the conservative half of the two mistakes
    available: a plan named late costs a reader nothing, and a plan
    named wrongly costs a repository a pull request deleting a document
    somebody is still using.

    The walk is newest-first and stops at the first revision older than
    `threshold`, so what it costs is how much the index churned inside
    the window rather than how old the repository is. The reading is:
    still terminal here, keep looking further back; not terminal here,
    so the row changed in the revision after this one. Because the walk
    stops where eligibility starts, an exact date is only ever found
    for a row that turns out to be too recent -- every eligible row's
    age is a lower bound, and is reported as one.

    The date read is the committer date (%ct), not the author date. A
    rebase, a cherry-pick or a patch applied from elsewhere keeps the
    author date of the original work, so an author date can be older
    than the repository it sits in; what is being measured is how long
    the row has said terminal here, which is when the commit landed.

    Only a change from a non-terminal status starts the clock, which is
    why each revision's status is tested for terminality rather than
    compared with the status the row carries now. A move from one
    terminal status to another -- Complete to Superseded -- and a row
    rewritten without its status being touched are not a plan
    finishing, and a clock that restarted on either would never run out
    for a row the fleet's maintenance sweeps keep editing
    (docs/plan-retirement.md, "Eligibility").

    Each revision is read in two steps, because in a checkout
    filtered of blobs one exit status would otherwise mean two things.
    `git show` fails both for a commit that does not carry the index
    and for a blob the promisor remote would not hand over, and
    reading the second as the first skips the revision -- which, since
    the walk stops at the first revision where a row is not terminal,
    is how a plan somebody is still working on gets declared eligible.
    So the revision's tree is listed first, out of the trees a
    filtered checkout holds in full: no output means the commit
    genuinely does not have the index, and output means the revision
    has it, so a read that then fails is a read failure and says so.

    A revision larger than READ_MAX_BYTES is refused rather than
    parsed, which is the bound repo.read() puts on the index as it
    stands. It cannot be applied before the read the way that one is:
    `git cat-file -s <sha>:<path>` wants the blob's object info, and
    for a blob filtered out of the checkout that is precisely what the
    fetch would bring, so a historical blob's size cannot be learned
    without fetching the blob. The refusal raises rather than skipping
    the revision, for the same reason a read failure does.

    Raises ToolFailure when git cannot answer, when the walk has spent
    its budget, and for a shallow checkout, whose history cannot reach
    back to the threshold. Only the blob read and the spent budget are
    marked transient, because only those two can be a remote rather
    than this runner; see audit_snapshot.transient_tool_failure(). The
    shallow refusal is the one that matters: a truncated history answers "nothing is
    eligible" for every repository on earth, and a verdict built on
    nothing is worse than none at all. The shallow question is asked
    before anything else, the shortcut for an index with no terminal
    rows included: a checkout whose history cannot be read has not
    established that it would have found a terminal row to measure
    either, and a pass on those grounds is the same unearned verdict
    wherever it is reached.
    """
    shallow = run_tool(
        ['git', '-C', repo_path, 'rev-parse', '--is-shallow-repository'],
        'git rev-parse', timeout=PLAN_RETIREMENT_LOG_TIMEOUT)
    if shallow.returncode != 0:
        raise ToolFailure(
            f'Could not read the history of {PLAN_INDEX_PATH}: '
            f'{shallow.stderr.strip()}')
    if shallow.stdout.strip() == 'true':
        raise ToolFailure(
            f'The checkout is shallow, so the history of '
            f'{PLAN_INDEX_PATH} does not reach {RETIREMENT_AGE_DAYS} '
            f'days back (fetch it with --filter=blob:none rather than '
            f'--depth 1)')

    if not names:
        return {}

    log = run_tool(
        ['git', '-C', repo_path, 'log', '--format=%H %ct', 'HEAD',
         '--', PLAN_INDEX_PATH],
        'git log', timeout=PLAN_RETIREMENT_LOG_TIMEOUT,
        **PLAN_RETIREMENT_GIT_TEXT)
    if log.returncode != 0:
        raise ToolFailure(
            f'Could not read the history of {PLAN_INDEX_PATH}: '
            f'{log.stderr.strip()}')

    # One revision per line, so that a change to the format fails here
    # on the unpacking rather than pairing shas with the wrong dates.
    revisions = []
    for line in log.stdout.splitlines():
        if not line.strip():
            continue
        sha, when = line.split()
        revisions.append((sha, int(when)))

    clocks = {}
    pending = set(names)
    # The revision the pending rows were last seen terminal in, which
    # is where the clock lands as soon as one of them is found not to
    # have been terminal in the revision before it. None until the
    # first revision has been read, so that a row terminal only in the
    # working tree -- an uncommitted edit -- is left undated rather
    # than dated by a commit that does not say it.
    previous = None
    # Measured rather than counted, because what runs long here is one
    # read waiting on a remote rather than a repository with many
    # revisions to read.
    started = time.monotonic()
    read = 0

    for sha, when in revisions:
        if not pending:
            break
        if time.monotonic() - started > PLAN_RETIREMENT_WALK_BUDGET:
            raise ToolFailure(
                f'Reading the history of {PLAN_INDEX_PATH} did not finish '
                f'within {PLAN_RETIREMENT_WALK_BUDGET} seconds, after '
                f'{read} revision(s)',
                transient=True)

        listed = run_tool(
            ['git', '-C', repo_path, 'ls-tree', '--name-only', sha,
             '--', PLAN_INDEX_PATH],
            'git ls-tree', timeout=PLAN_RETIREMENT_LOG_TIMEOUT,
            **PLAN_RETIREMENT_GIT_TEXT)
        if listed.returncode != 0:
            raise ToolFailure(
                f'Could not list {PLAN_INDEX_PATH} in {sha}: '
                f'{listed.stderr.strip()}')
        if not listed.stdout.strip():
            # The commit deleted the index, so it says nothing about
            # any row's status and is not where a clock can land: the
            # commit that brought the index back dates nothing either,
            # because the revision before the deletion is the one the
            # rows are compared with.
            continue

        # The only read in the audit package that a promisor remote
        # has to satisfy, so the only one whose failure is marked
        # transient: in the filtered clone the workflow makes, the
        # blob is not in the object store and this fetches it. Every
        # other failure in this function -- the shallow check, the
        # log, the ls-tree of a tree a filtered clone holds in full,
        # the read cap -- is local, and stays unmarked so that it
        # fails the repository's leg.
        shown = run_tool(
            ['git', '-C', repo_path, 'show', f'{sha}:{PLAN_INDEX_PATH}'],
            'git show', timeout=PLAN_RETIREMENT_SHOW_TIMEOUT,
            transient=True, **PLAN_RETIREMENT_GIT_TEXT)
        if shown.returncode != 0:
            raise ToolFailure(
                f'Could not read {PLAN_INDEX_PATH} at {sha}, which that '
                f'revision carries: {shown.stderr.strip()}',
                transient=True)
        size = len(shown.stdout.encode('utf-8'))
        if size > READ_MAX_BYTES:
            raise ToolFailure(
                f'{PLAN_INDEX_PATH} at {sha} is {size} bytes, over the '
                f'{READ_MAX_BYTES} byte cap a file is read under')
        read += 1

        statuses = plan_retirement_index(shown.stdout)['statuses']
        for name in sorted(pending):
            entry = statuses.get(name)
            if plan_status_is_terminal(entry[0] if entry else None):
                continue
            if previous is not None:
                clocks[name] = previous
            pending.discard(name)

        if when < threshold:
            # Older than the threshold and these rows are terminal in
            # it, so they have been terminal for longer than the
            # threshold. Reading further back would only establish by
            # how much, which no decision here turns on.
            for name in pending:
                clocks[name] = when
            pending.clear()
            break
        previous = when

    return clocks


class PlanRetirement(Check):
    id = 'plan-retirement'
    spec = 'docs/audits/plan-retirement.md'
    template = None
    issue_title = 'Completed plans awaiting retirement'

    def applies(self, repo):
        """Only a repository that has no index at all is skipped.

        A `not_applicable` verdict closes this criterion's backlog
        issue, with "not applicable to this project", so the question
        asked here has to be the one that justifies closing it: the
        repository keeps no plan index, and never had a backlog this
        could be counting. A repository that does keep one, but keeps
        something at the path that read() will not read, has not
        answered that question, and run() names it as a finding
        instead -- which is what unreadable_file_detail() is for, and
        what push-audit and plan-template already do with it.

        The walk below already draws that line for a historical
        revision: a commit that does not carry the index is skipped,
        and a revision that does carry it but cannot be read raises
        rather than being treated as a revision without it. HEAD is
        held to the same rule here.
        """
        if repo.isfile(PLAN_INDEX_PATH):
            return None
        if plan_index_unreadable_detail(repo) is not None:
            return None
        return f'No {PLAN_INDEX_PATH}'

    def run(self, repo):
        """Name the finished plans whose retirement is overdue.

        A plan nobody retires is not a tidiness problem. What a
        finished plan holds that the documentation does not -- why the
        code is the shape it is, which designs were tried and
        rejected, the work it deferred -- is never read again once the
        plan stops being current, so it is lost while still sitting in
        the tree, and every session that searches the repository reads
        it as a description of software that has since been rewritten.
        docs/plan-retirement.md is the convention; the retire-plans
        skill does the work, one reviewed pull request per repository.

        The clock is the index row's change into a terminal status,
        read from the history of docs/plans/index.md, and never the
        last commit to touch the plan's files. Finished plans are
        edited all the time by changes that are not about them -- a
        sweep making links absolute, a template fix, retirement itself
        rewriting pointers in other plans -- so a clock that restarted
        on every touch would never run out, and the plans most worth
        retiring are exactly the ones those sweeps keep touching.

        Four kinds of row are reported rather than counted, because
        each is a plan this criterion cannot speak for and silence
        about them reads as approval. A row already retired, whose
        link is a permalink into this repository. A row naming a plan
        in another repository, which neither this history can date nor
        this repository's pull request can retire. A row whose
        subject cell this cannot read. And the plans in a table with
        no Status column, which can never become eligible: that is
        reported on a
        passing result and never failed, because a repository may have
        decided deliberately not to record a status it would have to
        invent, and nothing here can tell that apart from an omission.
        A repository keeping such a table should say in the index why.

        The issue this files is a backlog rather than a deadline, and
        it stays open while any eligible plan remains: a repository
        that retires three of its eleven has made the page better and
        is not finished, and the issue saying so is the record of
        what is left.
        """
        # applies() let this through: there is something at the path
        # and it is not a file this will read. A finding rather than
        # an error, because the repository put it there -- it is that
        # repository's to fix, not a statement about the audit -- and
        # because a check that errors on a shape an audited repository
        # chose is what tests/test_containment.py forbids. Not a pass
        # or a not_applicable either: both close this criterion's
        # backlog issue, and telling a repository that keeps plans
        # that the criterion is "not applicable to this project" is
        # the defect this replaced.
        detail = plan_index_unreadable_detail(repo)
        if detail is not None:
            return self.fail(
                f'{detail}, so whether any plan here is overdue for '
                f'retirement cannot be established')

        index = plan_retirement_index(
            repo.read(PLAN_INDEX_PATH), repository=(repo.org, repo.name))
        terminal = {
            name: entry for name, entry in index['statuses'].items()
            if plan_status_is_terminal(entry[0])
        }

        now = time.time()
        threshold = now - RETIREMENT_AGE_DAYS * PLAN_RETIREMENT_DAY
        clocks = plan_retirement_clocks(repo.path, set(terminal), threshold)

        overdue = []
        findings = []
        undated = []
        waiting = 0
        for name in sorted(terminal):
            status, lineno = terminal[name]
            when = clocks.get(name)
            if when is None:
                undated.append(name)
                continue
            if when >= threshold:
                waiting += 1
                continue
            days = int((now - when) // PLAN_RETIREMENT_DAY)
            # A file name is the repository's to choose the length of,
            # like any other cell this quotes, so it is bounded where
            # it is published; the full name stays the key above.
            shown = plan_quote(name)
            overdue.append(f'{shown} ({status}, at least {days} days)')
            findings.append(
                f'{PLAN_INDEX_PATH}:{lineno}: {shown} is {status} and has '
                f'been terminal for at least {days} days')

        unstatused = sorted(
            plan_quote(name) for names in index['unstatused'].values()
            for name in names)
        reports = [
            (f'{len(index["retired"])} row(s) already retired',
             'its link is a permalink into this repository',
             sorted(plan_quote(name) for name in index['retired'])),
            (f'{len(index["cross_repository"])} row(s) naming a plan in '
             f'another repository',
             'its link leaves this repository',
             index['cross_repository']),
            # No reason of its own: every item in this bucket already
            # carries the one the index reader gave, in parentheses,
            # and a generic second reason suffixed onto it says less
            # than the first did.
            (f'{len(index["unreadable"])} row(s) not read',
             None,
             index['unreadable']),
            (f'{len(unstatused)} plan(s) in '
             f'{len(index["unstatused"])} table(s) with no Status column, '
             f'which can never become eligible',
             'its table records no status',
             unstatused),
            (f'{len(undated)} terminal row(s) the history does not date',
             'no revision of it inside the window shows its status '
             'changing',
             [plan_quote(name) for name in undated]),
        ]

        # Everything reported goes into details as well as into
        # findings, bounded and in a fixed order. findings is read only
        # when an issue is filed, so on a passing result details is the
        # only place a report is published at all -- and it is the
        # string the audit's own regression net compares byte for byte.
        parts = []
        if overdue:
            parts.append(plan_index_summarise(
                f'{len(overdue)} plan(s) terminal for more than '
                f'{RETIREMENT_AGE_DAYS} days', overdue))
        else:
            parts.append(
                f'No plan has been terminal for more than '
                f'{RETIREMENT_AGE_DAYS} days')
        if waiting:
            parts.append(f'{waiting} terminal plan(s) not yet eligible')
        # A finding is a line in an issue body, read next to the
        # overdue ones above, so each says which file it is about
        # before it says anything else. The item keeps the form it has
        # in details -- a plan's file name, or the line its row is on
        # -- because details is compared byte for byte between runs.
        for label, why, items in reports:
            if not items:
                continue
            parts.append(plan_index_summarise(label, items))
            findings.extend(
                f'{PLAN_INDEX_PATH}: {item}' + (f': {why}' if why else '')
                for item in items)

        details = '; '.join(parts)
        if overdue:
            return self.fail(details, findings=findings)
        if findings:
            return self.ok(details, findings=findings)
        return self.ok(details)
