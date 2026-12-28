"""Reading a plan index: its links, its cells and its statuses.

Shared by every criterion that reads docs/plans/index.md, whichever
module it lives in, so that a link or a status means the same thing to
all of them.
"""

import os
import posixpath
import re

from audit.text.markdown import iter_markdown_table_rows


# PLAN-TEMPLATE.md is not a plan. It is the template plans are written
# from, it sits at the repository root rather than in docs/plans/, and
# the plan-template audit is what holds it there. Naming it in a script
# or a config is therefore not a pointer into docs/plans/ that can rot
# out from under a reader, so it is not this audit's business.
PLAN_SOURCE_TEMPLATE_NAME = 'PLAN-TEMPLATE.md'


def plan_quote(text, limit=60):
    """Bound a string read from a repository before it is quoted.

    Every detail string a plan criterion builds is published twice: into
    the generated compliance page, and into the body of an issue
    filed on the audited repository. The text quoted is a heading, a
    date or a table cell read from that repository's markdown, so its
    length is that repository's to choose, and PLAN_INDEX_MAX_SHOWN
    bounds how many items are named rather than how long each one is.

    The limit is an argument because two of those criteria disagreed
    about it -- 60 for a phase summary, 40 for a status cell -- and
    the disagreement is worth keeping while the second implementation
    of the truncation is not. audit_common.defuse() takes the
    structure out of these strings and this takes the volume out; the
    two are not substitutes.
    """
    if len(text) > limit:
        return text[:limit - 3] + '...'
    return text


# The controlled vocabulary a plan status cell may use, canonically
# documented in templates/shared-blocks/plan-status-vocabulary.md. A
# test asserts the two agree, so the wording repositories are handed
# and the wording we enforce cannot drift apart.
PLAN_STATUSES = (
    'Proposed',
    'Not started',
    'In progress',
    'Blocked',
    'Complete',
    'Abandoned',
    'Superseded',
)


# The statuses that carve a plan out of plan-audit-phase. A plan
# deliberately dropped or replaced is no more going to write the diff
# an audit would read than a finished one is, so all three terminal
# terms of the status vocabulary carve out and the four live ones
# bind. The plan-push-audit-phase block names all three terminal
# statuses from v3 onwards.
PLAN_TERMINAL_STATUSES = ('Complete', 'Abandoned', 'Superseded')


#: Where a repository's plan index lives. Named once because three
#: criteria read it and the retirement clock reads the file and then
#: its history, and those spellings cannot be allowed to drift apart.
PLAN_INDEX_PATH = 'docs/plans/index.md'


# A phase plan is named after its master plan, so it is not itself an
# entry the index has to carry.
PLAN_PHASE_FILE_RE = re.compile(r'-phase-\d')


# Markdown decoration ignored when reading a table cell.
PLAN_CELL_DECORATION_RE = re.compile(r'[`*_~]')


# Both halves are bounded, and the bound is the point rather than
# the length. Unbounded, `\[([^\]]*)\]\(([^)]+)\)` backtracks
# quadratically over a run of `[` with no closing paren: every `[` is
# a fresh start position, each one scans to the `]` and then unwinds
# the `+`. Measured on this pattern at 4x per doubling of the input,
# so a 2 MB index.md costs hours -- per check, and two checks read it
# -- against a job with no timeout whose failure skips issue filing
# and the compliance page for every repository in the matrix. Bounding
# only the target does not fix it and bounding neither with `[^)\n]`
# makes it slower; bounding both caps the work at each start position
# and the curve goes linear. No real link comes close to the bound:
# the longest in this repository's own plans is under 80 characters.
PLAN_LINK_MAX_CHARS = 512


PLAN_LINK_RE = re.compile(
    r'\[([^\]\n]{0,%d})\]\(([^)\n]{1,%d})\)'
    % (PLAN_LINK_MAX_CHARS, PLAN_LINK_MAX_CHARS))


# A link target that leaves this repository: an absolute URL, or
# anything else carrying a scheme. An index may point at a plan in
# another repository -- a superseded-by, or a mirror -- and such a
# target says nothing about the local tree. Resolved against
# docs/plans/ it is either judged as a same-named local plan, or
# reported as a plan whose file is missing, which reads as a broken
# link when the link is fine. Matching a scheme rather than "://"
# catches mailto: and friends, and cannot misread a relative link: a
# relative reference may not carry a colon in its first path segment
# (RFC 3986 section 4.2), for exactly this reason.
PLAN_LINK_SCHEME_RE = re.compile(r'^(?:[a-z][a-z0-9+.-]*:|//)', re.IGNORECASE)


# The optional title after a link's destination: `[a](a.md "t")`.
# Anchored to the end of the target, which PLAN_LINK_RE has already cut
# at the first closing paren.
PLAN_LINK_TITLE_RE = re.compile(r"""\s+(?:"[^"]*"|'[^']*')$""")


# How many offending items to name before summarising.
PLAN_INDEX_MAX_SHOWN = 5


def plan_link_target(target):
    """A link's destination, with the markdown around it removed.

    What PLAN_LINK_RE captured is the whole of the parenthesised part,
    which markdown lets carry more than the destination: it may be
    wrapped in angle brackets, a quoted title may follow it, and a
    `#fragment` may trail it.

    Split out of plan_link_path() for the one reader that wants the
    destinations that function answers None for. An absolute link in a
    plan index is either a retired plan's permalink or a plan in
    another repository, and telling those two apart means reading the
    URL; a second copy of this cleanup would be free to disagree with
    this one about where a link points.
    """
    path = target.strip()
    if path.startswith('<'):
        path = path[1:].split('>')[0]
    else:
        path = PLAN_LINK_TITLE_RE.sub('', path)
    return path.split('#')[0].strip()


def plan_link_path(target):
    """The path a link target names, or None if it leaves this repository.

    Every reader of an index's links comes through here, so that two of
    them cannot disagree about which file a link names.

    None for a target carrying a URL scheme, which names a file in
    another repository (see PLAN_LINK_SCHEME_RE). The directory part of
    a relative path is kept: callers that match by filename take the
    basename themselves.
    """
    path = plan_link_target(target)
    if PLAN_LINK_SCHEME_RE.match(path):
        return None
    return path


def plan_cell_text(cell):
    """A cell's text, with any markdown link collapsed to its label."""
    return PLAN_CELL_DECORATION_RE.sub(
        '', PLAN_LINK_RE.sub(r'\1', cell)
    ).strip()


def plan_table_columns(cells):
    """A table header row's cells, folded to comparable column names.

    Handed to iter_markdown_table_rows so that every table a plan
    criterion reads names its columns the same way: a header written `**Plan**`
    or `` `Status` `` is the column the check is looking for, and the
    decoration is presentation.
    """
    return [plan_cell_text(cell).lower() for cell in cells]


def plan_subject_column(header):
    """Which column of a plan index table names the document, or None.

    `Plan` where the header says so. Otherwise the column beside
    `Date`, which is where PLAN_INDEX_LEAD_COLUMNS requires the
    subject in the plans table and where a second table of
    point-in-time investigations puts its `Document` column too.

    Reading the heading text alone skipped such a table entirely, and
    silently: its rows could be terminal and years past the clock and
    nothing would ever name them (#430). What a column is called is a
    statement about what a reader should expect of the document, not
    about whether its reasoning is maintained, so it does not decide
    eligibility. docs/plan-retirement.md is the convention.

    None where the header names neither, which is a table whose
    subject nothing can identify rather than a deliberate choice.

    The fallback is positional and so cannot tell a `Document` column
    from a `Decision` one. Callers therefore have to ask whether the
    heading said `Plan` before they report anything about a cell --
    both when they could not read it and when they could: a
    positionally-found cell that links `../releases/2026.1.md` is a
    release, not a plan. plan_retirement_index (in
    audit/checks/plan_retirement.py) asks both questions, with
    plan_subject_is_contained for the second. This answers
    which column to read, never whether reading it was a good idea.
    """
    if not header:
        return None
    if 'plan' in header:
        return header.index('plan')
    if 'date' in header:
        column = header.index('date') + 1
        if column < len(header):
            return column
    return None


# The one directory a document retirement names has to be in, as
# docs/plan-retirement.md states it and as
# PLAN_RETIREMENT_PERMALINK_RE (audit/checks/plan_retirement.py)
# requires of a permalink, and the
# prefix that tells a target written from the repository root from
# one written beside the index: no index links into a `docs/`
# directory below `docs/plans/`, so only the root-relative spelling
# begins with it. Both in forward slashes because what is compared is
# a link target out of a markdown file, not a path from this
# filesystem, and the second derived rather than spelt again.
PLAN_SUBJECT_ROOT = 'docs/plans'


PLAN_SUBJECT_ROOT_PREFIX = PLAN_SUBJECT_ROOT.split('/')[0] + '/'


def plan_subject_is_contained(target):
    """Does a link target name a document inside `docs/plans/`?

    Written for the positional half of plan_subject_column: a column
    found beside `Date` carries no statement that its cells hold
    documents, so the cell proves it itself. The proof
    docs/plan-retirement.md gives is containment -- "it is in
    `docs/plans/`" is the first thing it says about a document that
    retires -- and PLAN_RETIREMENT_PERMALINK_RE, in
    audit/checks/plan_retirement.py, asks the same of an
    already-retired row's permalink, so the rule is one, not two.
    Textual, because plan_retirement_index there reads revisions of
    the index out of git history as well as the one in the checkout
    and has no tree to resolve against, so nothing here reads a file.

    Each of the two spellings an index uses is read the one way it
    can mean anything: a target under PLAN_SUBJECT_ROOT_PREFIX from
    the repository root, anything else from beside the index, where
    a markdown link resolves from. Reading every target the second
    way admits a root-relative `docs/releases/`, inside
    `docs/plans/` only as `docs/plans/docs/releases/`, a path nothing
    is at -- the wrong finding this bound exists to stop.

    A predicate and not the resolved path, because the caller takes
    the name from the target it was handed; resolving is for the
    comparison alone. No guards in front of it, because each one
    tried was dead: an absolute target, an empty one and a `..`
    climbing out all fail it on their own. The case that made this
    necessary is named in the caller, and PlanSubjectIsContainedTest
    enumerates the shapes, in both spellings.

    `posixpath` and not `os.path`, so that the code does what the
    paragraph above says. A markdown link's separator is `/` wherever
    the audit runs; `os.path.normpath` on a platform whose `os.sep` is
    `\\` would rewrite the separators and make the prefix test below
    false for every target, dropping every positionally-found subject
    with no finding -- the silent skip plan-retirement is written
    to avoid. The audit runs on Linux today, where the two modules are
    the same object, so this is what the comparison means rather than
    a bug fixed.
    """
    candidate = posixpath.normpath(target)
    if not candidate.startswith(PLAN_SUBJECT_ROOT_PREFIX):
        candidate = posixpath.normpath(
            posixpath.join(PLAN_SUBJECT_ROOT, target))
    return candidate.startswith(PLAN_SUBJECT_ROOT + '/')


def plan_index_summarise(label, items):
    """One problem string naming at most PLAN_INDEX_MAX_SHOWN items."""
    shown = ', '.join(items[:PLAN_INDEX_MAX_SHOWN])
    more = (
        '' if len(items) <= PLAN_INDEX_MAX_SHOWN
        else f' (+{len(items) - PLAN_INDEX_MAX_SHOWN} more)'
    )
    return f'{label}: {shown}{more}'


def plan_index_entries(content):
    """Every master plan the index links, with the status beside it.

    The index formats differ across the fleet by design -- one
    repository carries a phase count column, another an inline list of
    phase names, this one no phase column at all -- so nothing here
    reads a phase from the index. What is read is the pair the index
    does agree on: which plan files it links, and what each one's
    status cell says.

    A link in the Plan column takes that row's status. A link anywhere
    else -- prose above the table, a bullet list in a repository whose
    index is not a table yet, another column of the row -- is recorded
    with no status, and a later row that names the same plan properly
    fills it in. Statuses are never read from another plan's row,
    because a Description cell that mentions a second plan would
    otherwise hand it the first plan's status.

    The link target is carried alongside the filename rather than
    flattened to it. Archived plans are linked from a subdirectory --
    `completed/PLAN-<name>.md` -- and a caller handed the basename
    alone would look for a file that is not there and silently drop
    the plan.

    A target carrying a URL scheme is not recorded at all: it names a
    plan in another repository, and nothing under this repository's
    docs/plans/ can answer for it either way.

    A link inside a fenced code block is not recorded either. An index
    that shows what a row looks like -- which is how a repository
    documents its own conventions -- is showing sample text, not
    registering the plan it names, and reading it as a registration
    would hand a criterion a plan file that need not exist.

    Returns a list of (filename, link target, status or None) in the
    order the index introduces them.
    """
    lines = content.splitlines()

    found = {}

    def record(target, status):
        cleaned = plan_link_path(target)
        if cleaned is None:
            return
        name = os.path.basename(cleaned)
        if not name.startswith('PLAN-') or not name.endswith('.md'):
            return
        if PLAN_PHASE_FILE_RE.search(name):
            return
        if name == PLAN_SOURCE_TEMPLATE_NAME:
            return
        if name not in found or (found[name][1] is None and status):
            found[name] = (cleaned, status)

    for _offset, line, is_header, header, cells in iter_markdown_table_rows(
            lines, columns=plan_table_columns):
        if cells is None:
            # Prose between tables ends the run of rows, so a row is
            # never read against the header of an earlier table. The
            # iterator has already blanked fenced code, so an example
            # index shown in a runbook snippet registers nothing.
            for _, target in PLAN_LINK_RE.findall(line):
                record(target, None)
            continue
        if is_header:
            continue

        status = None
        plan_column = None
        if header:
            if 'status' in header:
                column = header.index('status')
                if column < len(cells):
                    status = plan_cell_text(cells[column]) or None
            # The Plan column, which plan-index requires to be the
            # second one. Found by name where the header names it, so
            # that a repository carrying an extra leading column is
            # read correctly rather than silently losing its statuses.
            plan_column = (
                header.index('plan') if 'plan' in header
                else (1 if len(header) > 1 else None)
            )

        for index, cell in enumerate(cells):
            for _, target in PLAN_LINK_RE.findall(cell):
                record(
                    target,
                    status if index == plan_column else None,
                )

    return [
        (name, target, status) for name, (target, status) in found.items()
    ]


def plan_status_is_terminal(status):
    """Whether a status cell means the work is not going to happen."""
    return (status or '').lower() in {
        term.lower() for term in PLAN_TERMINAL_STATUSES
    }
