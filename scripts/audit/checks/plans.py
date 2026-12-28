"""The criteria about planning documents.

Where plans live, how they are indexed, what a plan template must
carry, and the rule that documentation outside docs/plans/ describes
the software rather than the history of how it was built.

push-audit is here too. It is about a runbook rather than a plan, but
what it checks is the same shared blocks the plan template is checked
against. The file is long because it holds several checks, not because
they share a validator (that lives in audit.text.shared_blocks). A
future split would use one seam: PushAudit, PlanTemplate,
unreadable_file_detail and their block lists form a group of
shared-block consumers, and could move together to their own module.
"""

import os
import posixpath
import re
import time

from audit.check import Check, ToolFailure, run_tool
from audit.repo import READ_MAX_BYTES, path_is_within
from audit.files import check_file_contains, iter_doc_content_files, require_tracked_paths
from audit.text.markdown import (
    blank_generated_blocks, iter_lines_outside_fences,
    iter_markdown_table_rows, markdown_heading,
)
from audit.text.shared_blocks import validate_shared_blocks


# Plan phase references: documentation outside plans directories
# describes current behaviour, not the phase of the plan that built
# it. See docs/audits/plan-phase-references.md. The number may carry
# letters, because a plan's sub-phases are written `phase 3d`, and
# without them the word boundary after the digits fails and the
# reference goes unseen.
PHASE_REFERENCE_RE = re.compile(r'\bphases?\s+\d+[a-z]*\b', re.IGNORECASE)


# An inline code span, removed from a line before it is matched so
# that a comment or a page can quote the shape it is talking about.
CODE_SPAN_RE = re.compile(r'`+[^`\n]*`+')


# The phase-reference marker, bare. Documentation carries it as an
# HTML comment so that it does not render (PHASE_REFERENCE_OK), and
# source carries it in whatever comment syntax the language has --
# `# ...` or `// ...` -- so plan-history-in-source matches the token
# rather than the comment around it.
PHASE_REFERENCE_TOKEN = 'audit-ok: phase-reference'


PHASE_REFERENCE_OK = f'<!-- {PHASE_REFERENCE_TOKEN} -->'


# Plan source references: a plan pointer written into source or
# configuration must resolve in this repository, or else be an
# absolute URL. See docs/audits/plan-source-references.md.
#
# Both patterns run on every line of another repository's files, so
# both must be linear in line length. Opening with an unanchored
# greedy run is not: each character of a long run lacking `PLAN-` (or
# `://`) is a fresh start that rescans the run, and one 60 KB line
# took twenty seconds. The lookbehind admits a start only where a run
# begins, which is where the leftmost match began anyway, so the
# matches are unchanged. The name is bounded as well, since each of
# many `PLAN-` in one run would otherwise rescan the rest for `.md`;
# 247 keeps the `PLAN-...md` component within the 255 bytes a
# filename can have, so nothing that could resolve is excluded.
PLAN_SOURCE_REF_RE = re.compile(r'(?<![\w./-])[\w./-]*PLAN-[\w.-]{0,247}\.md')


# A scheme starts with a letter, so the run in front of the letter is
# captured and put back: `1http://x` loses `http://x`, as it did
# before the lookbehind. Strip with plan_source_strip_urls().
PLAN_SOURCE_URL_RE = re.compile(r'(?<![a-z0-9+.-])([0-9+.-]*)[a-z][a-z0-9+.-]*://\S*', re.IGNORECASE)


def plan_source_strip_urls(text):
    """Remove each absolute URL from text, keeping what precedes it."""
    return PLAN_SOURCE_URL_RE.sub(r'\1', text)


PLAN_SOURCE_REF_OK = 'audit-ok: plan-reference'


# The file-scope form of the marker above, for a file that is made of
# plan paths rather than merely containing one -- a suite exercising
# this check has to build both references that resolve and references
# that deliberately do not, and neither kind is a pointer a reader
# follows. It exempts the whole file, so it is the blunter instrument
# of the two: a file carrying it stops being audited for plan
# references entirely, including for prose that really has rotted.
# Prefer the line marker, and say in the file why the exemption is
# right.
PLAN_SOURCE_FILE_OK = 'audit-ok: plan-reference-file'


# The file-scope form of PHASE_REFERENCE_TOKEN, for a file made of
# plan-shaped fixtures. Built from the token rather than written out,
# so that this module, which defines it, does not exempt itself. The
# token being a prefix of it is harmless: the file test asks for the
# whole string.
PHASE_REFERENCE_FILE_OK = f'{PHASE_REFERENCE_TOKEN}-file'


# Plan history in source: the numbered shapes a plan gives its parts.
# See docs/audits/plan-history-in-source.md. A bare `step 3` is not
# matched, because procedural comments number steps in the ordinary
# sense and only the lettered form is a plan's. String literals are
# not stripped: a log line announcing a phase is history too.
#
# A step is written either way round, `step 5f` or `step-3d`, for the
# same reason a phase is. The two spellings are separate alternatives
# rather than one `[\s-]` class because PUSH-AUDIT.md carries this
# pattern rewritten for grep -E, where `\s` inside a bracket
# expression is a literal backslash and 's', and the two must keep
# matching the same shapes (PushAuditPlanReferenceGrepTest).
PLAN_HISTORY_RE = re.compile(
    PHASE_REFERENCE_RE.pattern
    + r'|\bphase-\d+\b'
    + r'|\bdecisions?\s+\d+(?:\.\d+)?\b'
    + r'|\bsteps?\s+\d+[a-z]+\b'
    + r'|\bsteps?-\d+[a-z]+\b',
    re.IGNORECASE)


# mkdocs configuration names plan pages by their titles in its nav, so
# a plan with phase pages puts a nav entry per phase into it. That is
# documentation structure, not a claim about code, and the pages it
# names are audited as documentation where they live.
PLAN_HISTORY_MKDOCS_NAMES = ('mkdocs.yml', 'mkdocs.yaml')


def plan_source_is_plan_record(rel):
    """Is this tracked path part of a plans directory under docs/?

    A plans directory is the record of how the software was built,
    and citing plans is its job: a push-audit phase that keeps the
    diffs it reviewed beside its findings keeps every plan path those
    diffs touched, including plans since renamed and plans in other
    repositories. Rewriting a captured diff so its pointers resolve
    would falsify the record, so nothing there is a pointer this
    check can ask to be fixed. The scope matches the one
    iter_doc_content_files() gives plan-phase-references: a plans/
    directory under docs/ at any depth.
    """
    parts = rel.split('/')
    return parts[0] == 'docs' and 'plans' in parts[1:-1]


def iter_plan_source_files(repo, tracked):
    """Yield (rel, content) for each source or configuration file to audit.

    The files are the tracked paths from tracked_paths(), which the
    caller lists and passes in so that a failed git ls-files stays its
    verdict to report rather than an empty walk. Left out are:

    - markdown, which is documentation and audited as documentation:
      its links by docs-external-links, its phase talk by
      plan-phase-references.
    - anything under a plans directory in docs/, which is plan
      history rather than source; see plan_source_is_plan_record().
    - anything Repo.read() will not return: a file that is not a
      regular file once symlinks are followed, that resolves outside
      the repository, or that is over READ_MAX_BYTES. A file too large
      to judge is declined rather than read in part, because a
      truncated file is a wrong verdict rather than a declined one,
      and a wrong verdict here files an issue on somebody else's
      repository.

    Content is decoded with errors='replace', so a binary file that
    slips through is read as noise rather than raising.
    """
    for rel in tracked:
        if rel.endswith('.md'):
            continue
        if plan_source_is_plan_record(rel):
            continue
        # git tracks symlinks, so a repository can point one at
        # anything on the runner and have a check quote what it reads
        # into an issue body. Repo.read() is what refuses it.
        content = repo.read(rel)
        if content is None:
            continue
        yield rel, content


def plan_quote(text, limit=60):
    """Bound a string read from a repository before it is quoted.

    Every detail string this module builds is published twice: into
    the generated compliance page, and into the body of an issue
    filed on the audited repository. The text quoted is a heading, a
    date or a table cell read from that repository's markdown, so its
    length is that repository's to choose, and PLAN_INDEX_MAX_SHOWN
    bounds how many items are named rather than how long each one is.

    The limit is an argument because the two checks here disagreed
    about it -- 60 for a phase summary, 40 for a status cell -- and
    the disagreement is worth keeping while the second implementation
    of the truncation is not. audit_common.defuse() takes the
    structure out of these strings and this takes the volume out; the
    two are not substitutes.
    """
    if len(text) > limit:
        return text[:limit - 3] + '...'
    return text


def plan_path_is_contained(root, candidate):
    """True when candidate resolves inside root, symlinks included.

    os.path.normpath is textual, and does not stop a symlink committed
    inside docs/plans/: the linked file would be read and quoted into
    an issue. This is Repo.contains() with a narrower root -- a plan
    has to sit under docs/plans/, not merely in the repository -- so it
    shares that primitive rather than writing the comparison again.
    """
    return path_is_within(root, candidate)


# PLAN-TEMPLATE.md is not a plan. It is the template plans are written
# from, it sits at the repository root rather than in docs/plans/, and
# the plan-template audit is what holds it there. Naming it in a script
# or a config is therefore not a pointer into docs/plans/ that can rot
# out from under a reader, so it is not this audit's business.
PLAN_SOURCE_TEMPLATE_NAME = 'PLAN-TEMPLATE.md'


def plan_file_names(repo_path):
    """Basenames of every markdown file under docs/plans/, any depth.

    Archived plans live in docs/plans/completed/, so the index is
    built recursively: a bare `PLAN-<name>.md` in a comment names no
    directory and should resolve wherever the file actually sits.
    """
    names = set()
    for _dirpath, _dirnames, filenames in os.walk(
        os.path.join(repo_path, 'docs', 'plans')
    ):
        for filename in filenames:
            if filename.endswith('.md'):
                names.add(filename)
    return names


def plan_reference_resolves(repo, token, names):
    """Whether a plan reference names a file this repository has.

    A path-qualified reference (docs/plans/PLAN-<name>.md) is resolved
    as written, from the repository root and then from docs/ -- the
    latter because mkdocs navigation addresses pages relative to the
    documentation root. A bare filename is matched against every
    plan file in the repository.
    """
    if repo.exists(token):
        return True
    if repo.exists(os.path.join('docs', token)):
        return True
    return '/' not in token and token in names


# The blocks every PUSH-AUDIT.md must carry. Named here rather than
# inline so docs/audits/push-audit.md can be tested against the list:
# a block required by the check but absent from its spec page files a
# fleet issue naming something the page never mentions.
PUSH_AUDIT_BLOCKS = [
    'readme-discipline', 'llm-doc-discipline',
    'diagram-discipline', 'comment-proportion',
    'source-file-size', 'plan-references-in-code',
    'plan-phase-references', 'log-context',
    'path-traversal-review', 'python-version-discipline',
    'functional-test-coverage', 'reading-guide-discipline',
    'test-tooling-separation', 'evidence-controls',
    'embedded-languages',
]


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


#: Where a repository's plan index lives. Named once because three
#: criteria read it and the retirement clock reads the file and then
#: its history, and those spellings cannot be allowed to drift apart.
PLAN_INDEX_PATH = 'docs/plans/index.md'


# The leading columns every docs/plans/index.md table must carry, in
# this order. Chronological order is the reading order for a plan
# index, and a fixed column order is what lets tooling find the status
# without guessing.
PLAN_INDEX_LEAD_COLUMNS = ('date', 'plan')


PLAN_INDEX_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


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


# The optional title after a link's destination: `[a](PLAN-a.md "t")`.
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

    Handed to iter_markdown_table_rows so that every table this module
    reads names its columns the same way: a header written `**Plan**`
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
    release, not a plan. plan_retirement_index asks both questions,
    with plan_subject_is_contained for the second. This answers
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
# PLAN_RETIREMENT_PERMALINK_RE requires of a permalink, and the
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
    retires -- and PLAN_RETIREMENT_PERMALINK_RE asks the same of an
    already-retired row's permalink, so the rule is one, not two.
    Textual, because plan_retirement_index reads revisions of the
    index out of git history as well as the one in the checkout and
    has no tree to resolve against, so nothing here reads a file.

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
    with no finding -- the silent skip this module is written to
    avoid. The audit runs on Linux today, where the two modules are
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


# The statuses that carve a plan out of this criterion. A plan
# deliberately dropped or replaced is no more going to write the diff
# an audit would read than a finished one is, so all three terminal
# terms of the status vocabulary carve out and the four live ones
# bind. The plan-push-audit-phase block names all three terminal
# statuses from v3 onwards.
PLAN_TERMINAL_STATUSES = ('Complete', 'Abandoned', 'Superseded')


# The runbook a master plan's final phase runs. Named here rather
# than written into each message so the check and the sentence it
# files an issue with cannot disagree about the filename.
PLAN_AUDIT_RUNBOOK = 'PUSH-AUDIT.md'


# What a push audit phase calls itself. The rule is about a phase, and
# a phase names itself in its title -- `8. Push audit` in an Execution
# table, `### Phase 5: Push audit` as a section -- while the sentence
# that names PUSH-AUDIT.md sits in the prose under it. Requiring the
# literal filename inside the phase entry would therefore fail almost
# every compliant plan in the fleet, so the title is what is matched
# here and the plan is separately required to name the runbook file
# somewhere.
PLAN_AUDIT_PHASE_RE = re.compile(r'push[-\s]?audit', re.IGNORECASE)


# A push audit phase written as a trailing section of its own rather
# than as a numbered phase, which is how a plan whose phases are
# headings ends when the audit was appended after the numbering was
# settled. Anchored and terminated so that "Push audit findings",
# which is a record of a completed audit rather than a phase, does not
# count as one.
PLAN_AUDIT_SECTION_RE = re.compile(r'^push[-\s]audit\s*$', re.IGNORECASE)


# A heading that all but names the trailing audit section: "Push audit
# phase", "Push audit (final)", "Push audit findings". None of these is
# read as a phase, and deliberately so -- but a message saying the plan
# has no push audit phase denies a heading its author can see on the
# page. Collected so the message can name the heading it did not read
# rather than pretending it is not there.
PLAN_AUDIT_SECTION_NEAR_RE = re.compile(r'^push[-\s]audit\b', re.IGNORECASE)


# Where a plan's phases live: a heading naming execution, an
# implementation, phases, or workstreams. The numbered subsections
# under such a heading are the plan's phases. The list is empirical
# rather than principled -- it is the set of headings the fleet has
# actually been observed to write, and `workstreams` joined it when
# divergulent's PLAN-release-1.0.md turned out to be carrying eight
# phases under one. A plan that files its phases under some other
# heading is reported as unjudged rather than judged wrongly, which
# is what makes the next shape visible instead of silent.
PLAN_PHASE_SECTION_RE = re.compile(
    r'execution|implementation|phase|workstream', re.IGNORECASE)


# A heading that is a phase: `### Phase 5: Push audit`, or a bare
# `### 5. Push audit` inside one of the sections above. The bare form
# is only read inside a phase section because plans also number
# ordinary subsections -- ryll's follow-up plans are lists of numbered
# findings -- and reading those as phases would report a plan for not
# ending its findings list with an audit.
#
# The title is optional, because `### Phase 1`, `### Phase 2` is a
# shape the fleet writes and a plan using it had no phases this check
# could read at all. Only the explicit form is allowed to omit it --
# see where this is matched -- since a heading that is a bare number
# is exactly the numbered subsection the paragraph above excludes.
#
# The punctuation between the number and the title is the same set
# PLAN_PHASE_NUMBER_RE strips, dashes included. Accepting only "." ":"
# and ")" here meant "### 2 -- Deploy" matched nothing at all, so a
# plan writing its headings that way had no phase sections for a
# trailing audit to be judged against: the audit was compared against
# the table row instead, and an outrun audit passed. A separator that
# is only presentation must not decide whether the check can see the
# phase.
PLAN_PHASE_HEADING_RE = re.compile(
    r'^(?:phase\s*)?(\d+)\s*(?:[.:)\u2013\u2014-]+\s+(\S.*))?$',
    re.IGNORECASE)


PLAN_PHASE_EXPLICIT_HEADING_RE = re.compile(r'^phase\s*\d', re.IGNORECASE)


# A phase table's first cell. Looser than the heading form because the
# cell is a column rather than a sentence: it is written `8`, `8.`,
# `8. Push audit` and `Phase 8` across the fleet, and the row's other
# cells carry the description either way.
PLAN_PHASE_CELL_RE = re.compile(r'^(?:phase\s*)?(\d+)\b', re.IGNORECASE)


# The punctuation between a phase cell's number and its name, stripped
# so that "8." and "8) " are recognised as the bare-number shape while
# "8. Push audit" is recognised as a named one.
PLAN_PHASE_CELL_TAIL_RE = re.compile(r'^[\s.:)\u2013\u2014-]+')


# The heading a phase table's first column carries.
PLAN_PHASE_TABLE_COLUMN = 'phase'


# The number a phase entry opens with, in either shape: a table cell
# (`8`, `8.`, `8. Push audit`, `Phase 8`) or a section heading
# (`Phase 8: Push audit`). Stripped off so that what remains is the
# phase's name and nothing else.
PLAN_PHASE_NUMBER_RE = re.compile(
    r'^(?:phase\s*)?(\d+)\s*[.:)–—-]*\s*', re.IGNORECASE)


PLAN_PHASE_WORD_RE = re.compile(r'[^0-9a-z]+')


def plan_phase_name(text):
    """The words a phase entry carries after its number.

    Empty for a bare-number entry -- `8`, `8.`, `Phase 8` -- which
    names nothing, and a list of lower-case words otherwise. Reduced
    to words so that a table row and the section heading describing
    the same phase can be compared without the punctuation between
    them mattering: "1. Foundations" and "1. Foundations -- this
    repository" agree on the word that identifies the phase.
    """
    stripped = text.strip()
    match = PLAN_PHASE_NUMBER_RE.match(stripped)
    rest = stripped[match.end():] if match else stripped
    return [word for word in PLAN_PHASE_WORD_RE.split(rest.lower()) if word]


def plan_section_summary(lines, offset):
    """The first paragraph under a heading, joined into one line.

    What a phase written as a bare `### Phase 5` heading says it is.
    The heading names nothing, so its prose has to answer for it, and
    the prose is read the way a bare table cell's row is read: whole,
    because the plan put the phase's name wherever the document read
    best. Bounded to the first paragraph and stopped by the next
    heading, so a cross-reference three paragraphs down cannot name
    the phase. `lines` is expected to have had fenced code blanked
    already, so a runbook snippet under the heading contributes
    nothing.
    """
    body = []
    for line in lines[offset + 1:]:
        stripped = line.strip()
        if markdown_heading(stripped):
            break
        if not stripped:
            if body:
                break
            continue
        body.append(stripped)
    return ' '.join(body)


def plan_phase_heading_extends(title, label):
    """Whether a numbered heading is a table row's own section.

    A plan carrying both shapes writes one entry per phase in each,
    and the heading is where the phase's prose actually sits. But
    plans number things that are not phases too -- a findings list
    under a trailing audit section is numbered from one, exactly as
    the phases are -- and treating such a heading as a phase's section
    drags the phase's anchor below the audit, which reports a plan
    that recorded its audit's findings for putting the audit in the
    wrong place. So a heading is accepted only where its name begins
    with the row's: "2. Deploy" for the row "2. Deploy", and
    "1. Foundations -- this repository" for "1. Foundations", but not
    "1. A defect we noticed" for "1. Build". A row that names nothing
    has nothing to compare, and is decided by the caller.
    """
    name = plan_phase_name(label)
    return bool(name) and plan_phase_name(title)[:len(name)] == name


# A plan the check cannot judge because it has no phases at all: a
# standalone follow-up list, or a plan still in prose. There is no
# last phase to require anything of, and inventing one would file
# issues against work that was never phased.
PLAN_AUDIT_UNPHASED = 'unphased'


PLAN_AUDIT_OK = 'ok'


PLAN_AUDIT_PROBLEM = 'problem'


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
    would hand this criterion a plan file that need not exist.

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


def plan_file_paths(plans_dir):
    """Basename to path for every markdown file under plans_dir.

    Built once by the caller and handed to plan_index_target_path,
    the way plan_file_names() is handed to plan_reference_resolves():
    the by-name fallback fires for every link an index writes from the
    repository root rather than from beside itself, and walking the
    tree once per link is a walk per plan for no answer that changes.

    First one wins: a basename that appears twice resolves to whichever
    copy os.walk reaches first.
    """
    paths = {}
    for dirpath, _dirnames, filenames in os.walk(plans_dir):
        for filename in filenames:
            if filename.endswith('.md'):
                paths.setdefault(filename, os.path.join(dirpath, filename))
    return paths


def plan_index_target_path(repo, plans_dir, target, name, paths):
    """The plan file an index link names, or None if there is none.

    Resolved as the link is written first, so that a plan linked from
    docs/plans/completed/ is found where it actually sits. A target
    that does not resolve that way is looked up by basename in
    `paths`, the plan_file_paths() map of everything under
    docs/plans/, which is how plan references resolve elsewhere in
    this module and covers an index whose links are written from the
    repository root rather than from beside it.

    Held to two roots. docs/plans/ is the narrower rule: a plan sits
    there. The repository is the one that keeps the read inside the
    clone, and it is not implied by the first: when docs/plans is
    itself a symlink out of the clone, every candidate resolves
    inside the directory it points at, so the narrower comparison
    passes a path the audit was never pointed at.
    """
    def contained(path):
        return (plan_path_is_contained(plans_dir, path)
                and repo.contains(path))

    candidate = os.path.normpath(os.path.join(plans_dir, target))
    root = os.path.normpath(plans_dir)
    if (candidate == root or candidate.startswith(root + os.sep)) \
            and os.path.isfile(candidate) \
            and contained(candidate):
        return candidate
    # The by-name fallback needs the same proof. plan_file_paths()
    # walks docs/plans/, so every value in the map is textually
    # inside it, which says nothing about where a symlink there
    # points.
    fallback = paths.get(name)
    if fallback is not None and contained(fallback):
        return fallback
    return None


def plan_phases(content):
    """The plan's numbered phases, and where any audit section sits.

    Phases are read from whichever of the two shapes the plan uses,
    and from both where it uses both: the rows of a table whose first
    column is Phase, and headings that number themselves. They are
    keyed by phase number rather than by position, because a plan that
    carries both shapes also carries other tables -- the reconstructed
    landing commits of a backfilled plan are a Phase table sitting
    inside the audit phase's own section -- and the phase numbers
    agree where document order does not.

    Returns a dict of number to (line index, text, label, status).

    The line index is where the phase's own content sits: its section
    heading where the plan writes one for it, and otherwise the table
    row that introduces it. That distinction is what a trailing audit
    section is judged against, so it matters that a phase described
    below the table is anchored below the table.

    The text is what the phase is matched against. A named phase cell
    (`8. Push audit`) answers for itself, because the row's other
    columns -- a Notes cell mentioning an audit the phase is not --
    must not answer for it. A bare-number cell (`8`, `Phase 8`) names
    nothing, so there the whole row is read, which is where a plan
    with a numbers-only Phase column describes its phases. A heading
    that names nothing either -- `### Phase 8` -- is answered for by
    the first paragraph of its own section, for the same reason.

    The label is the short name a message quotes back, and the status
    is the phase's own Status cell where its table has one. The status
    is what separates a plan whose audit has not run yet from one
    carrying phases after a finished audit, which want opposite fixes.
    Returns, alongside the phases, the line indexes of any trailing
    push audit section headings, and the titles of any headings that
    all but name one -- "Push audit phase", "Push audit findings" --
    so that a message can name what it did not read rather than say
    the plan has no such heading at all. Last comes the document with
    its fenced lines blanked, so that a caller reading the plan's text
    for anything else reads the same document this did.
    """
    # Fenced code is blanked once, up front. This function reads both
    # the document's headings and its tables, and the two readings
    # have to agree about which lines are sample text: a `# comment` in
    # a shell snippet popped the heading stack and took the phase table
    # below it out of the plan's Execution section, which reported the
    # plan as having no phases at all. iter_markdown_table_rows blanks
    # again below, which is a no-op on an already-blanked list.
    lines = [
        line for _, line in iter_lines_outside_fences(content.splitlines())
    ]
    phases = {}
    sections = []
    near = []
    anchors = {}
    bare = set()
    stack = []
    in_phase_table = False
    status_column = None

    for offset, line, is_header, columns, cells in iter_markdown_table_rows(
            lines, columns=plan_table_columns):
        stripped = line.strip()

        heading = markdown_heading(stripped) if cells is None else None
        if heading:
            level, raw = heading
            title = plan_cell_text(raw)
            while stack and stack[-1][0] >= level:
                stack.pop()
            in_phase_table = False

            numbered = PLAN_PHASE_HEADING_RE.match(title)
            inside = any(
                PLAN_PHASE_SECTION_RE.search(text) for _, text in stack
            )
            explicit = PLAN_PHASE_EXPLICIT_HEADING_RE.match(title)
            if numbered and numbered.group(2) is None and not explicit:
                # A heading that is a number and nothing else -- `### 5`
                # -- is not read as a phase. Plans number ordinary
                # subsections too, and a findings list under a
                # completed audit is numbered from one exactly as the
                # phases are. Only the explicit `### Phase 5` form is
                # unambiguous enough to be read without a title.
                numbered = None
            if numbered:
                # Anchored on every numbered heading, not only the
                # ones read as phases here. The anchor answers "where
                # does phase N's own prose sit", and a plan that
                # carries both shapes writes its phase sections
                # wherever the document reads best -- under the
                # audit's own heading in the fixture that motivated
                # this -- so a rule that only anchored headings this
                # loop reads as phases would put the anchor back on
                # the table row and lose the comparison. Which of
                # these headings actually belongs to a phase is
                # decided below, once the table rows are known. First
                # occurrence wins, so a later numbered heading reusing
                # the number cannot drag a phase's anchor down the
                # document.
                anchors.setdefault(
                    int(numbered.group(1)),
                    (offset, title, bool(inside or explicit)))
            if numbered and (inside or explicit):
                # A phase written as a section carries no status
                # cell, so there is none to read.
                name = numbered.group(2)
                text = title
                if name is None:
                    # `### Phase 5` names nothing beyond its number,
                    # so the phase's own prose answers for it -- the
                    # same reading a bare `| 5 |` cell gets, where the
                    # rest of the row answers instead of the cell.
                    # Without it a plan whose headings are bare is
                    # judged on titles that say only what the phase
                    # number already said.
                    body = plan_section_summary(lines, offset)
                    if body:
                        text = f'{title} {body}'
                phases.setdefault(
                    int(numbered.group(1)),
                    (offset, text, name or title, None))
            elif PLAN_AUDIT_SECTION_RE.match(title):
                sections.append(offset)
            elif PLAN_AUDIT_SECTION_NEAR_RE.match(title):
                near.append(title)

            stack.append((level, title))
            continue

        if cells is None:
            in_phase_table = False
            continue

        if is_header:
            in_phase_table = bool(
                columns
                and columns[0] == PLAN_PHASE_TABLE_COLUMN
                and any(PLAN_PHASE_SECTION_RE.search(text)
                        for _, text in stack)
            )
            status_column = (
                columns.index('status') if 'status' in columns else None
            )
            continue

        if in_phase_table and cells:
            label = plan_cell_text(cells[0])
            numbered = PLAN_PHASE_CELL_RE.match(label)
            if numbered:
                status = None
                if status_column is not None and status_column < len(cells):
                    status = plan_cell_text(cells[status_column]) or None
                named = PLAN_PHASE_CELL_TAIL_RE.sub(
                    '', label[numbered.end():]).strip()
                number = int(numbered.group(1))
                if number not in phases:
                    phases[number] = (
                        offset,
                        label if named else plan_cell_text(stripped),
                        label,
                        status)
                    if not named:
                        bare.add(number)

    # A phase's section heading, where it has one, is later in the
    # document than the table row that lists it, and it is the section
    # that says what the phase does. Anchoring on it is what stops a
    # push audit section written above the last phase's own section
    # from counting as the plan's final phase.
    #
    # A heading counts as a phase's own only where this loop already
    # read it as a phase in its own right, or where its name begins
    # with the row's. Anchoring on every numbered heading instead
    # hands a plan that ran its audit and wrote the findings up as a
    # numbered list -- which is what a plan looks like once the phase
    # this criterion asks for has done its job -- an anchor below its
    # own audit section, and reports it for putting the audit in the
    # wrong place.
    for number, (offset, text, label, status) in list(phases.items()):
        anchor = anchors.get(number)
        if anchor is None:
            continue
        anchor_offset, title, heading_is_phase = anchor
        if not (heading_is_phase
                or plan_phase_heading_extends(title, label)):
            continue
        if number in bare:
            # The row named nothing, so this heading is where the
            # phase says what it is, and dropping the title would
            # leave the plan looking as though the phase were
            # nameless: a Phase column of `Phase 1`, `Phase 2` whose
            # names live in `### Phase 2: Push audit` sections was
            # reported as having no audit phase at all. The row is
            # kept alongside the title rather than replaced, because
            # a bare row is read whole precisely so that a later
            # column can answer for the phase too.
            text = f'{text} {title}'
            label = title
        phases[number] = (max(offset, anchor_offset), text, label, status)

    return phases, sections, near, lines


def plan_status_is_terminal(status):
    """Whether a status cell means the work is not going to happen."""
    return (status or '').lower() in {
        term.lower() for term in PLAN_TERMINAL_STATUSES
    }


def plan_audit_phase_state(content):
    """Whether a plan's last phase is the push audit phase.

    Returns (state, detail). The state is PLAN_AUDIT_UNPHASED for a
    plan with no phases to judge, PLAN_AUDIT_OK for a compliant one,
    and PLAN_AUDIT_PROBLEM otherwise, in which case the detail says
    what is wrong in the terms the plan's author would fix it in.

    An audit phase that is not last has two quite different causes,
    and naming the wrong one sends the author to the wrong edit. A
    plan whose audit has not run yet simply has its phases in the
    wrong order, and the fix is to move the audit after them. A plan
    carrying phases after an audit that has already run cannot be
    fixed that way at all: moving a finished phase to the end would
    claim it audited work that landed after it. That one wants a
    second audit phase covering the later work, so the phase's own
    status is what decides which sentence the author is handed.

    Where there is no status to read -- a phase written as a numbered
    section carries no Status cell, which is how this repository and
    several others write plans -- neither sentence can be asserted, so
    the message states what is seen and names both fixes. Guessing the
    reorder there is the guess that costs something: it is exactly the
    false record of what was audited the other branch exists to avoid.
    """
    phases, sections, near, blanked = plan_phases(content)
    if not phases:
        return PLAN_AUDIT_UNPHASED, None

    last = max(phases)
    line, text, label, _ = phases[last]

    # Read outside fences, like every other read here. Against the raw
    # file, a plan whose only mention of the runbook sat in a fenced
    # example -- which is exactly what a plan *about* the push audit
    # convention writes -- satisfied this clause without any phase
    # actually running the runbook.
    named = PLAN_AUDIT_RUNBOOK in '\n'.join(blanked)

    # The trailing-section shape: a push audit written as a section of
    # its own rather than as a numbered phase, which is how a plan
    # whose phases were numbered before the convention arrived ends.
    # It counts only when it sits after the last phase's own content
    # -- its section heading where the plan writes one, its table row
    # otherwise -- because comparing against the table row alone says
    # only that the audit heading is somewhere below the plan's index
    # of phases, which every heading in the document is. That reading
    # passed a plan whose final phase was described below the audit
    # section, which is exactly the outrun audit this criterion
    # exists to catch.
    if PLAN_AUDIT_PHASE_RE.search(text) or any(s > line for s in sections):
        if named:
            return PLAN_AUDIT_OK, None
        return PLAN_AUDIT_PROBLEM, (
            f'ends with a push audit phase that never names '
            f'{PLAN_AUDIT_RUNBOOK}'
        )

    summary = label
    if not plan_phase_name(label):
        # A bare-number label quotes nothing back: `phase 8 is "8"`
        # tells a reader who has only the issue body what the phase
        # number already told them. The row the phase was read from
        # names something.
        summary = text
    summary = plan_quote(summary)

    # An audit phase somewhere earlier, rather than the words
    # appearing anywhere in the plan: a Future work note mentioning a
    # push audit is not a phase, and telling an author their phase is
    # in the wrong place when they never wrote one sends them looking
    # for something that is not there.
    audits = [
        number for number, (_, other, _, _) in phases.items()
        if PLAN_AUDIT_PHASE_RE.search(other)
    ]
    if audits:
        audit = max(audits)
        status = phases[audit][3]
        if plan_status_is_terminal(status):
            # Stated as what the plan says, not as what happened to
            # it. The check sees a terminal audit phase with phases
            # after it; whether those phases were appended after the
            # audit ran, or were always there, or are simply stale is
            # not visible from here, and this sentence is filed
            # verbatim as a GitHub issue on another repository, where
            # a confident wrong diagnosis costs a round trip. So the
            # facts are asserted and the remedy is conditional on the
            # one the author can check.
            return PLAN_AUDIT_PROBLEM, (
                f'phase {audit} is the push audit phase and is '
                f'{status}, but phases up to {last} ("{summary}") come '
                f'after it; if that work landed after the audit ran, '
                f'append a new push audit phase rather than moving the '
                f'finished one'
            )
        if status is None:
            # No status to read at all, which is the ordinary case for
            # a plan whose phases are numbered sections: a heading
            # carries no Status cell. Asserting "move the audit phase
            # after it" here is a guess, and it is the guess that is
            # wrong precisely when the audit has already run --
            # moving a finished phase to the end is the false record
            # of what was audited that this criterion exists to
            # prevent. So the same shape as the terminal branch: the
            # facts, and a remedy the author picks between.
            return PLAN_AUDIT_PROBLEM, (
                f'phase {audit} is the push audit phase, but phases up '
                f'to {last} ("{summary}") come after it and the plan '
                f'records no status for the audit phase; move the audit '
                f'phase after them if it has not run, and append a new '
                f'one if it has'
            )
        # A status the plan states and that is not terminal: the audit
        # has not run, so the phases are simply in the wrong order and
        # the remedy can be asserted.
        return PLAN_AUDIT_PROBLEM, (
            f'push audit phase is not last, so phase {last} '
            f'("{summary}") is unaudited; move the audit phase after it'
        )
    if sections:
        # The trailing-section shape, outrun. A section carries no
        # Status cell at all -- that is what makes it a section rather
        # than a phase -- so this is the unknown-status case above
        # with no cell to have read, and it gets the same shape for
        # the same reason: telling an author to move a section whose
        # audit has already run asks for the false record of what was
        # audited that this criterion exists to prevent.
        return PLAN_AUDIT_PROBLEM, (
            f'the plan has a push audit section, but phases up to '
            f'{last} ("{summary}") come after it and the plan records '
            f'no status for it; move the audit section after them if it '
            f'has not run, and append a new push audit phase if it has'
        )
    if near:
        # A heading the author can see on the page, that this check
        # deliberately does not read as a phase. Saying the plan has
        # no push audit phase sends them looking for something they
        # believe they already wrote, so the heading is named and the
        # two shapes that are read are spelled out instead.
        return PLAN_AUDIT_PROBLEM, (
            f'no push audit phase; the plan has a '
            f'"{plan_quote(near[-1])}" heading, '
            f'but that is not read as one -- a push audit phase is a '
            f'numbered phase, or a section headed exactly "Push audit"'
        )
    return PLAN_AUDIT_PROBLEM, (
        f'no push audit phase; phase {last} is "{summary}"'
    )


# Shared blocks every PLAN-TEMPLATE.md must carry. The model roster
# is deliberately separate from the rest of the step guidance: it
# churns whenever a model ships or retires, and keeping it apart
# means the issue filed against a lagging repository names the
# roster rather than the surrounding prose.
#
# plan-phase-landing is enforced as of 2026-09-20, and follows
# plan-push-audit-phase because it amends it: it states the one
# exception to that block's account of the Merged column. It was
# required rather than offered because a rule aimed at a systemic
# problem -- merge conflicts and round-trip pull requests over
# prose -- is adopted only by the repositories that were already
# going to adopt it, which is not the ones causing the problem.
# The cost was eight of the ten applicable repositories marked
# non-compliant on the next scheduled run. See
# templates/shared-blocks/README.md.
PLAN_TEMPLATE_BLOCKS = [
    'plan-file-conventions',
    'plan-status-vocabulary',
    'subagent-execution-model',
    'plan-planning-effort',
    'subagent-step-guidance',
    'subagent-model-roster',
    'plan-review-checklist',
    'plan-closeout-sections',
    'plan-push-audit-phase',
    'plan-phase-landing',
]


class PlanPhaseReferences(Check):
    id = 'plan-phase-references'
    spec = 'docs/audits/plan-phase-references.md'
    template = None
    issue_title = 'Plan phase references'

    def run(self, repo):
        """Check documentation does not cite implementation plan phases.

        Docs describe the current state of the software, and
        `implemented in phase 5` describes the history of how it was
        built, usually without even naming the plan. The word "phase"
        is reserved for plan documents (procedural docs use "step" or
        "stage"), so any "phase <number>" outside a plans/ directory is
        flagged. Fenced code, inline code spans, generated
        consistency-audit blocks, and lines carrying the audit-ok:
        phase-reference marker are skipped.
        """
        files = list(iter_doc_content_files(repo))
        if not files:
            return self.skip('No documentation content to audit')

        hits = []
        for rel in files:
            content = blank_generated_blocks(repo.read(rel))

            for offset, line in iter_lines_outside_fences(content.splitlines()):
                if PHASE_REFERENCE_OK in line:
                    continue
                scannable = CODE_SPAN_RE.sub('', line)
                if PHASE_REFERENCE_RE.search(scannable):
                    hits.append(f'{rel}:{offset + 1}')

        if hits:
            shown = ', '.join(hits[:10])
            more = '' if len(hits) <= 10 else f' (+{len(hits) - 10} more)'
            return self.fail(
                f'{len(hits)} plan phase reference(s) in '
                f'documentation (describe the current behaviour, or '
                f'link the master plan in docs/plans/ instead of '
                f'citing a phase number): {shown}{more}')
        return self.ok('No plan phase references in README.md or docs/')


class PlanSourceReferences(Check):
    id = 'plan-source-references'
    spec = 'docs/audits/plan-source-references.md'
    template = None
    issue_title = 'Plan references in source'

    def run(self, repo):
        """Check plan references in source and configuration resolve.

        Comments and configuration point at docs/plans/PLAN-*.md to say
        where a decision is recorded. Nothing renders those pointers, so
        when a plan is renamed or archived into docs/plans/completed/
        they rot silently. Every reference must resolve in this
        repository or be an absolute URL. The files read are the ones
        iter_plan_source_files() yields, and it says what it leaves
        out and why.

        A test suite is deliberately not out of scope. Test files carry
        rotted pointers like anything else -- instar's
        tests/test_adversarial.py cites a plan that no longer exists in
        its module docstring -- so a suite that genuinely is all fixture
        paths marks itself with PLAN_SOURCE_FILE_OK rather than being
        skipped by its name.
        """
        tracked = require_tracked_paths(repo.path)

        names = plan_file_names(repo.path)
        hits = []
        files = set()
        total = 0
        for rel, content in iter_plan_source_files(repo, tracked):
            if 'PLAN-' not in content:
                continue
            if PLAN_SOURCE_FILE_OK in content:
                continue
            for lineno, line in enumerate(content.splitlines(), 1):
                if 'PLAN-' not in line or PLAN_SOURCE_REF_OK in line:
                    continue
                scannable = plan_source_strip_urls(line)
                for match in PLAN_SOURCE_REF_RE.finditer(scannable):
                    token = match.group(0)
                    if os.path.basename(token) == PLAN_SOURCE_TEMPLATE_NAME:
                        continue
                    total += 1
                    if not plan_reference_resolves(repo, token, names):
                        hits.append(f'{rel}:{lineno} -> {token}')
                        files.add(rel)

        if not total:
            return self.skip('No plan references outside markdown files')

        if hits:
            return self.fail(
                f'{len(hits)} of {total} plan reference(s) in source '
                f'or configuration do not resolve, in {len(files)} '
                f'file(s) (update the path, or use an absolute '
                f'https://github.com/... URL for a plan in another '
                f'repository)', findings=hits)
        return self.ok(f'All {total} plan reference(s) outside markdown resolve')


class PlanHistoryInSource(Check):
    id = 'plan-history-in-source'
    spec = 'docs/audits/plan-history-in-source.md'
    template = None
    issue_title = 'Plan history in source'

    def run(self, repo):
        """Check source and configuration do not cite plan phases, decisions or steps.

        docs/audits/plan-history-in-source.md says what is matched,
        what is stripped and what is exempt. The files are
        iter_plan_source_files()'s, less mkdocs configuration. A line
        loses its code spans, then its URLs, then its plan filenames,
        before it is matched; the order matters, and is explained where
        it happens. Generated files are deliberately not exempt: a stub
        repeating a citation copied it from its source, which is where
        the fix belongs.
        """
        tracked = require_tracked_paths(repo.path)

        hits = []
        files = set()
        walked = 0
        for rel, content in iter_plan_source_files(repo, tracked):
            if os.path.basename(rel) in PLAN_HISTORY_MKDOCS_NAMES:
                continue
            walked += 1
            if PHASE_REFERENCE_FILE_OK in content:
                continue
            if not PLAN_HISTORY_RE.search(content):
                continue
            for lineno, line in enumerate(content.splitlines(), 1):
                if not PLAN_HISTORY_RE.search(line) or PHASE_REFERENCE_TOKEN in line:
                    continue
                # Code spans before URLs: a URL match runs to the next
                # whitespace, so stripping it first could take a
                # closing backtick with it and unpair the spans after.
                scannable = CODE_SPAN_RE.sub('', line)
                scannable = plan_source_strip_urls(scannable)
                scannable = PLAN_SOURCE_REF_RE.sub('', scannable)
                if PLAN_HISTORY_RE.search(scannable):
                    hits.append(f'{rel}:{lineno}')
                    files.add(rel)

        if not walked:
            return self.skip('No source or configuration files outside markdown to audit')

        if hits:
            return self.fail(
                f'{len(hits)} plan history reference(s) in source, in '
                f'{len(files)} file(s) (write the reason the code is '
                f'this way instead of citing the plan step that '
                f'produced it)', findings=hits)
        return self.ok('No plan history references in source')


class PlanIndex(Check):
    id = 'plan-index'
    spec = 'docs/audits/plan-index.md'
    template = 'templates/shared-blocks/'
    issue_title = 'Plan index'

    def run(self, repo):
        """Check docs/plans/index.md layout, ordering and statuses.

        The index is the one place that answers "what has this repository
        planned, and what still wants attention". That only works if it is
        mechanically readable, so every table in it leads with a Date
        column and a Plan column, rows run in date order, every master
        plan is listed, and status cells are drawn from the shared
        vocabulary rather than written as prose.

        Repositories with no docs/plans/ directory are N/A. Whether every
        project should plan this way is a separate decision.
        """
        plans_dir = os.path.join(repo.path, 'docs', 'plans')
        # The names listed here are quoted into the finding, so a
        # docs/plans that is a link out of the clone is not one.
        if not (os.path.isdir(plans_dir) and repo.exists('docs/plans')):
            return self.skip('No docs/plans/ directory')

        masters = sorted(
            name for name in os.listdir(plans_dir)
            if name.endswith('.md')
            and name != 'index.md'
            and not PLAN_PHASE_FILE_RE.search(name)
            and repo.isfile(f'docs/plans/{name}')
        )
        content = repo.read(PLAN_INDEX_PATH)
        if content is None:
            if not masters:
                return self.skip('No plans in docs/plans/')
            # "or could not be read" because read() answers None for
            # both, and a repository told its index is missing when a
            # directory or a dangling link is sitting at the path
            # looks for the wrong problem.
            return self.fail(
                f'{PLAN_INDEX_PATH} is missing or could not be read, so '
                f'none of the {len(masters)} plan(s) in docs/plans/ are '
                f'registered')

        linked = set()
        statuses = {s.lower() for s in PLAN_STATUSES}

        # Findings are gathered per table and only reported for tables that
        # turn out to list plans. An index may hold a table that is not a
        # plan listing at all, and holding a legend to the plan layout
        # would be a finding nobody could act on.
        tables = []
        current = None
        # A header is the row the separator underlines. Recognising it by
        # its position rather than by "has no links" means a data row that
        # happens to carry no link cannot be mistaken for the start of a
        # new table. That reading, and the fence handling that keeps an
        # example index out of it, are iter_markdown_table_rows' job: this
        # criterion, plan_index_entries and plan_phases all read the same
        # markdown, and three copies of the idiom is how a fix reaches two
        # of them.
        for offset, line, is_header, columns, cells in \
                iter_markdown_table_rows(content.splitlines(),
                                         columns=plan_table_columns):
            lineno = offset + 1
            for _, target in PLAN_LINK_RE.findall(line):
                # By basename on purpose: finished plans are filed
                # under docs/plans/completed/, and a link written from
                # there or from the repository root names the same plan.
                path = plan_link_path(target)
                if path is not None and path.endswith('.md'):
                    linked.add(os.path.basename(path))

            if cells is None:
                # Prose between tables ends the run of rows, so two
                # adjacent tables never compare dates across the boundary.
                current = None
                continue

            stripped = line.strip()
            if is_header:
                current = {
                    'columns': columns,
                    'lead_ok': (tuple(columns[:len(PLAN_INDEX_LEAD_COLUMNS)])
                                == PLAN_INDEX_LEAD_COLUMNS),
                    'header': (
                        f'line {lineno} starts '
                        f'"{plan_quote(" | ".join(cells[:2]))}"'),
                    'has_plans': False,
                    'previous_date': None,
                    'bad_dates': [],
                    'unsorted': [],
                    'bad_statuses': [],
                }
                tables.append(current)
                continue

            if current is None or len(current['columns']) < 2 or len(cells) < 2:
                continue
            if PLAN_LINK_RE.search(stripped):
                current['has_plans'] = True
            if not current['lead_ok']:
                # The column order is already reported; reading dates and
                # statuses out of the wrong columns would only add noise.
                continue

            plan = plan_quote(plan_cell_text(cells[1])) or f'line {lineno}'

            date = plan_cell_text(cells[0])
            if not PLAN_INDEX_DATE_RE.match(date):
                current['bad_dates'].append(
                    f'{plan} ("{plan_quote(date)}")')
            else:
                previous = current['previous_date']
                if previous is not None and date < previous:
                    current['unsorted'].append(f'{plan} ({date} after {previous})')
                current['previous_date'] = date

            if 'status' in current['columns']:
                index = current['columns'].index('status')
                if index < len(cells):
                    status = plan_cell_text(cells[index])
                    if status.lower() not in statuses:
                        excerpt = plan_quote(status, limit=40)
                        current['bad_statuses'].append(f'{plan} ("{excerpt}")')

        plan_tables = [t for t in tables if t['has_plans']]

        problems = []
        if not plan_tables:
            problems.append(
                'index has no plan table (it must list plans in a table '
                'led by Date and Plan columns, not as prose or a bullet '
                'list)'
            )

        bad_columns = [t['header'] for t in plan_tables if not t['lead_ok']]
        if bad_columns:
            problems.append(plan_index_summarise(
                f'{len(bad_columns)} table(s) not led by Date then Plan '
                f'columns', bad_columns))

        bad_dates = [item for t in plan_tables for item in t['bad_dates']]
        if bad_dates:
            problems.append(plan_index_summarise(
                f'{len(bad_dates)} row(s) without a YYYY-MM-DD date',
                bad_dates))

        unsorted = [item for t in plan_tables for item in t['unsorted']]
        if unsorted:
            problems.append(plan_index_summarise(
                f'{len(unsorted)} row(s) out of date order', unsorted))

        bad_statuses = [item for t in plan_tables for item in t['bad_statuses']]
        if bad_statuses:
            problems.append(plan_index_summarise(
                f'{len(bad_statuses)} status cell(s) outside the shared '
                f'vocabulary ({", ".join(PLAN_STATUSES)})', bad_statuses))

        unregistered = [name for name in masters if name not in linked]
        if unregistered:
            problems.append(plan_index_summarise(
                f'{len(unregistered)} master plan(s) not listed in the '
                f'index', unregistered))

        if problems:
            return self.fail('; '.join(problems))
        return self.ok(
            f'{PLAN_INDEX_PATH} lists {len(masters)} plan(s) in date '
            f'order with statuses from the shared vocabulary')


class PlanAuditPhase(Check):
    id = 'plan-audit-phase'
    spec = 'docs/audits/plan-audit-phase.md'
    template = None
    issue_title = 'Push audit phase in master plans'

    def run(self, repo):
        """Check master plans end with a push audit phase.

        Every master plan's last phase runs the repository's
        PUSH-AUDIT.md over the accumulated diff of the whole plan.
        Last is the part of the rule that matters and the part that
        rots: an audit scheduled in the middle of a plan is outrun by
        the phases that follow it, and the plan reaches Complete with
        several phases nothing ever audited. The convention was swept
        into the fleet's plans by hand, and until this check existed
        nothing stopped the next plan from omitting it.

        A plan whose status is terminal -- Complete, Abandoned or
        Superseded -- and that does not carry the phase passes. That
        is the shared block's carve-out, not an oversight: a plan
        whose work has landed, or that was dropped or replaced, is not
        reopened to acquire a phase that would audit a diff nobody is
        going to write. It also decides the difference between a check
        that names the handful of plans still able to act on a finding
        and one that files an issue against every plan the fleet has
        ever closed. The converse is equally deliberate: such a plan
        that does carry the phase is not inspected either, because
        whether the audit was actually run is a judgement about a
        plan's own record, not something the presence of a heading can
        settle.

        A plan with no phases the check can read is not judged, but
        it is named. Follow-up plans, issue lists and single-commit
        plans are written without an Execution table, and there is no
        last phase for the rule to bind -- but a plan that keeps its
        phases under a heading this check does not recognise looks
        exactly the same from here, and passing it silently is how
        that stays undiscovered. Naming them in the result is what
        lets a person check the handful by hand.

        A plan whose index link names no file under docs/plans/ is
        named the same way, for the same reason. Whether the link is
        broken is docs-external-links' finding rather than this one's,
        but a plan this check walked past has to be visible as one.

        A plan the index links without recording a status is not
        judged either, and is named for the third time for the same
        reason. The carve-out above turns on the status, so a plan
        with none cannot be placed on either side of it: judging it
        would demand a push audit phase for a plan nobody has said is
        still open, which is the one thing the shared block's
        carve-out may forbid, and the check cannot tell which. That
        covers more than an empty cell in a status table -- a plan
        linked from prose, or from a bullet list in an index that is
        not a table yet, records no status either -- so the wording
        says the index records no status rather than naming a row.

        Repositories with no docs/plans/index.md are N/A -- whether
        every project should plan this way is a separate decision,
        made by plan-index rather than here. An index that is there
        and cannot be read is a finding, not an N/A: closing this
        criterion's issue as not applicable on the strength of a file
        the audit could not open is the same conflation the retirement
        criterion below had.
        """
        detail = plan_index_unreadable_detail(repo)
        if detail is not None:
            return self.fail(detail)

        index = repo.read(PLAN_INDEX_PATH)
        if index is None:
            return self.skip(f'No {PLAN_INDEX_PATH}')

        plans_dir = repo.join('docs', 'plans')
        # Built once rather than per link: the by-name fallback fires
        # for every index whose links are written from the repository
        # root, and that is a walk of docs/plans/ per plan.
        paths = plan_file_paths(plans_dir)
        judged = 0
        terminal = 0
        unphased = []
        unresolved = []
        statusless = []
        problems = []
        for name, target, status in plan_index_entries(index):
            path = plan_index_target_path(repo, plans_dir, target, name, paths)
            if path is None:
                # Whose fault a broken link is stays docs-external-
                # links' business, and this check does not fail for
                # one. But a plan it silently walked past is
                # indistinguishable from a plan it passed, so the name
                # is carried into the verdict rather than dropped.
                unresolved.append(name)
                continue
            if not status:
                # No status is not a terminal status, so this is not
                # the carve-out below; it is a refusal to judge. The
                # carve-out turns on what the status says, and a plan
                # the index never placed on either side of it would
                # otherwise be told to acquire a phase auditing a diff
                # that may never be written. Tested before the plan is
                # read so that a statusless plan with no phases lands
                # here rather than in unphased: not knowing whether a
                # plan is open is the stronger reason not to judge it.
                statusless.append(name)
                continue
            if plan_status_is_terminal(status):
                terminal += 1
                continue

            content = repo.read(repo.relative(path))
            if content is None:
                # An oversize plan, declined rather than judged on a
                # fragment. Reading the first 2 MB and reporting "no
                # push audit phase" would file an issue on another
                # repository about a phase that may sit just past the
                # cut.
                unresolved.append(name)
                continue
            state, detail = plan_audit_phase_state(content)
            if state == PLAN_AUDIT_UNPHASED:
                unphased.append(name)
                continue

            judged += 1
            if state == PLAN_AUDIT_PROBLEM:
                problems.append(f'{name} ({detail})')

        if not judged and not terminal and not unphased and not statusless:
            if unresolved:
                return self.skip(plan_index_summarise(
                    f'{PLAN_INDEX_PATH} links no master plan file that '
                    f'resolves', unresolved))
            return self.skip(f'{PLAN_INDEX_PATH} links no master plans')

        # The unjudged plans are named on both paths. A plan whose
        # phases this check cannot find is not the same thing as a
        # plan that is fine, and a verdict that only counts them
        # leaves nobody able to tell which was which.
        unjudged = []
        if unphased:
            unjudged.append(plan_index_summarise(
                f'{len(unphased)} plan(s) with no phases this check can '
                f'read, not judged', unphased))
        if statusless:
            unjudged.append(plan_index_summarise(
                f'{len(statusless)} plan(s) the index links without '
                f'recording a status, not judged', statusless))
        if unresolved:
            unjudged.append(plan_index_summarise(
                f'{len(unresolved)} plan(s) the index links but no file '
                f'under docs/plans/ matches, not judged', unresolved))

        if problems:
            # The remedy is per plan rather than in the preamble: an
            # audit that has not run yet is moved, one that ran and was
            # overtaken is joined by a second, and one sentence cannot
            # ask for both.
            found = plan_index_summarise(
                f'{len(problems)} of {judged} incomplete master plan(s) '
                f'do not end with a phase running {PLAN_AUDIT_RUNBOOK}, '
                f'which the plan-push-audit-phase shared block requires; '
                f'each is named with the fix it needs', problems)
            return self.fail('; '.join([found] + unjudged))

        # The count leads only when there is something behind it. A
        # repository where every linked plan was carved out or could
        # not be read has had nothing measured in it, and opening its
        # verdict with "0 ... end with a PUSH-AUDIT.md phase" reads as
        # a statement of compliance rather than of silence.
        parts = []
        if judged:
            parts.append(
                f'{judged} incomplete master plan(s) end with a '
                f'{PLAN_AUDIT_RUNBOOK} phase')
        if terminal:
            parts.append(f'{terminal} terminal-status plan(s) not judged')
        return self.ok('; '.join(parts + unjudged))


def unreadable_file_detail(repo, name):
    """Why a file that is there cannot be read, or None if it can or is absent.

    Repo.read() returns None for an absent file and for one it will
    not read -- over the read cap, a link out of the clone, not a
    regular file -- and a criterion that takes None to mean "absent"
    reports not_applicable, which closes the open issue about it. The
    file is there; an audit that cannot read it has found a problem
    to name, not a reason to stand down.
    """
    if repo.isfile(name) or not os.path.lexists(repo.join(name)):
        return None
    return (
        f'{name} could not be read (it may be over the '
        f'{READ_MAX_BYTES // (1024 * 1024)} MB read limit, a link out '
        f'of the repository, or not a regular file)'
    )


def plan_index_unreadable_detail(repo):
    """Why docs/plans/index.md is there and cannot be read, or None.

    unreadable_file_detail() for the plan index, with one thing added:
    the question is only asked when docs/plans is the repository's own
    directory. A docs/plans that is itself a link out of the clone is
    not a directory this audit has, which is what plan-index decides
    when it skips with "No docs/plans/ directory" -- so an index
    inside one is absent rather than unreadable, and the two criteria
    reading the same index say the same thing about it.
    """
    if not repo.exists('docs/plans'):
        return None
    return unreadable_file_detail(repo, PLAN_INDEX_PATH)


class PushAudit(Check):
    id = 'push-audit'
    spec = 'docs/audits/push-audit.md'
    template = 'templates/shared-blocks/'
    issue_title = 'Pre-push audit file'

    def __init__(self, blocks_dir=None):
        """The canonical blocks to compare against.

        A parameter rather than a constant so the tests can point the
        check at a fixture directory. Constructor state because a Check
        is instantiated once and asked to run many times.
        """
        self.blocks_dir = blocks_dir

    def run(self, repo):
        """Check the pre-push audit file name and its shared blocks.

        The pre-push audit runbook must be named PUSH-AUDIT.md (the
        historical PUSH-TEMPLATE.md name is flagged as legacy) and must
        embed the current PUSH_AUDIT_BLOCKS shared blocks -- the
        documentation and code-quality standards, plus the three criteria
        delegated to the reviewer because no grep can judge them.
        Repositories with no pre-push audit file at all are N/A --
        whether every project should have one is a separate decision.

        The runbook must also be reachable. Checking only its contents
        is how it went untriggered: across the fleet the file was
        current and correct in eight repositories while three AGENTS.md
        files mentioned it at all, and exactly one of those said when to
        run it. Mention is what this check measures. AGENTS.md is loaded
        into every session, which makes it the one place a reference is
        certain to be read.
        """
        # Only the file that would be audited can stop the audit: a
        # readable PUSH-AUDIT.md is audited whatever state a leftover
        # PUSH-TEMPLATE.md is in, and the legacy name is flagged below
        # either way.
        detail = unreadable_file_detail(repo, 'PUSH-AUDIT.md')
        has_new = repo.isfile('PUSH-AUDIT.md')
        if not detail and not has_new:
            detail = unreadable_file_detail(repo, 'PUSH-TEMPLATE.md')
        if detail:
            return self.fail(detail)

        has_legacy = os.path.lexists(repo.join('PUSH-TEMPLATE.md'))
        if not has_new and not has_legacy:
            return self.skip('No pre-push audit file')

        problems = []
        if has_legacy:
            problems.append(
                'legacy filename PUSH-TEMPLATE.md (rename to '
                'PUSH-AUDIT.md and update references)'
            )

        filename = 'PUSH-AUDIT.md' if has_new else 'PUSH-TEMPLATE.md'
        content = repo.read(filename)
        problems += validate_shared_blocks(
            content,
            required=PUSH_AUDIT_BLOCKS,
            blocks_dir=self.blocks_dir,
        )

        # The reference check. Match the filename the repository
        # actually uses, so a repository on the legacy name is told
        # about the rename once rather than being told twice that
        # nothing points at a file it does not have.
        if not repo.isfile('AGENTS.md'):
            problems.append(
                f'no AGENTS.md to reference {filename} from (see the '
                'llm-tooling audit)'
            )
        elif not check_file_contains(
            repo, 'AGENTS.md', re.escape(filename)
        ):
            problems.append(
                f'AGENTS.md does not reference {filename} (an audit '
                'nothing points at does not get run)'
            )

        if problems:
            return self.fail('; '.join(problems))
        return self.ok(
            'PUSH-AUDIT.md carries current shared blocks and is '
            'referenced from AGENTS.md')


class PlanTemplate(Check):
    id = 'plan-template'
    spec = 'docs/audits/plan-template.md'
    template = 'templates/shared-blocks/'
    issue_title = 'Plan template'

    def __init__(self, blocks_dir=None):
        """The canonical blocks to compare against.

        A parameter rather than a constant so the tests can point the
        check at a fixture directory. Constructor state because a Check
        is instantiated once and asked to run many times.
        """
        self.blocks_dir = blocks_dir

    def run(self, repo):
        """Check PLAN-TEMPLATE.md carries the current shared blocks.

        The generic half of a plan template -- phase file naming, the
        sub-agent execution model, the effort ladder, the model roster,
        the review checklist and the close-out sections -- is shared
        fleet-wide; only the project-specific half (what to read before
        planning, the success criteria) is written per repository.

        Repositories with no PLAN-TEMPLATE.md at all are N/A: whether
        every project should have one is a separate decision.
        """
        content = repo.read('PLAN-TEMPLATE.md')
        if content is None:
            detail = unreadable_file_detail(repo, 'PLAN-TEMPLATE.md')
            if detail:
                return self.fail(detail)
            return self.skip('No PLAN-TEMPLATE.md')
        problems = validate_shared_blocks(
            content,
            required=PLAN_TEMPLATE_BLOCKS,
            blocks_dir=self.blocks_dir,
        )

        if problems:
            return self.fail('; '.join(problems))
        return self.ok('PLAN-TEMPLATE.md carries current shared blocks')


# Plan retirement. The constants, the index reader and the history
# walk sit together here, below the rest of the module's helpers,
# because this is the one criterion in the file that measures a
# repository's past rather than its present: everything above reads
# the tree as it stands, and everything below reads what the index
# said on earlier days. The convention is docs/plan-retirement.md and
# the criterion is docs/audits/plan-retirement.md.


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
