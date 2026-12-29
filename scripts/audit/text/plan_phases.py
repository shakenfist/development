"""Reading the phases of a plan, and which of them is its push audit.

A plan writes its phases as rows of a table, as headings, or as both.
plan_phases() reads all three, and plan_audit_phase_state() judges what
it found. plan-audit-phase, in audit/checks/plan_audit_phase.py, is the
criterion that asks.
"""

import re

from audit.text.markdown import (
    iter_lines_outside_fences, iter_markdown_table_rows, markdown_heading,
)
from audit.text.plan_index import (
    plan_cell_text, plan_quote, plan_status_is_terminal, plan_table_columns,
)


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
# a divergulent plan turned out to be carrying eight phases under
# one. A plan that files its phases under some other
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
