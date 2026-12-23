"""The criteria about documentation content.

What README.md is for, where its links point, whether pages under
docs/ link outward absolutely, how diagrams are drawn, and whether
there is a guide to reading the code at all.

Five of the six judge prose a person wrote, so all five have to know
which parts of a page were generated and must not be judged at all.
The sixth, reading-guide, asks instead whether a document exists and
whether the README points at it, which is why it is the one here that
counts source files.
"""

import os
import re
import urllib.parse

from audit.check import Check
from audit.files import (
    WALK_SKIP, iter_doc_content_files, iter_docs_markdown_files,
    require_tracked_paths, template_python_blobs,
)
from audit.text.markdown import (
    MD_LINK_RE, MD_REFDEF_RE, blank_generated_blocks, iter_fenced_blocks,
    iter_lines_outside_fences, link_target, link_target_is_relative,
    strip_markdown_code,
)


# README structure limits: the top-level README is a pitch, not a
# reference manual. See docs/audits/readme-structure.md.
README_MAX_LINES = 150


README_MAX_WORDS = 1200


# Box-drawing characters, used to tell a drawn block from prose.
DIAGRAM_BOX_CHARS = set('─│┌└├┐┘┬┴┼╭╮╰╯━┃')

# The corner of a drawn box, in either character set. A file tree uses
# tees and elbows but never a top corner, which is most of why this is
# measured separately from DIAGRAM_BOX_CHARS.
DIAGRAM_CORNER_RE = re.compile(r'[┌┐╭╮]|\+-{2,}\+')

# An edge between two nodes: a solid triangular arrowhead anywhere, or
# an ASCII or box rule of at least two characters ending in an angle
# bracket. Thin single arrows (up, down, left, right) are deliberately
# absent. In this fleet they are overwhelmingly annotation pointers --
# "0x08: data_gpa (u64) <- guest phys addr" inside a register map, or
# the head and tail markers under a ring buffer -- and counting them
# turns two memory maps into diagrams.
DIAGRAM_ARROW_RE = re.compile(r'[▼▲▶◀►◄]|[-─━=]{2,}>|<[-─━=]{2,}')

# A flow connector: a line drawn from nothing but connector glyphs,
# carrying a downward arrowhead, optionally with a parenthetical label
# ("v  (L2 table offset)"). A file tree's "| # comment" is not one,
# because it has prose on it. Only the downward forms count: a caret
# is the callout character in a bit-field diagram, where a row of them
# points up at the fields above.
DIAGRAM_FLOW_RE = re.compile(
    r'^[\s|│+\-─━]*[v▼][\s|│+\-─━v▼]*(\s*\(.*\))?\s*$'
)


# A row of a memory map or address table: an offset in the first
# column. Three of them mean the block is a layout, where alignment
# carries the meaning and mermaid has nothing to offer.
DIAGRAM_HEX_ROW_RE = re.compile(r'^\s*(0x)?[0-9A-Fa-f]{4}[_ :]')


DIAGRAM_FORMAT_OK = 'audit-ok: diagram-format'


DIAGRAM_MAX_SHOWN = 10


# A source location cited by line: a path ending in a source or
# configuration extension, a colon and a line number, optionally a
# range or a comma list. A location carrying a column as well
# (app.rs:278:17) is quoted tool output -- a panic, a compiler or
# linter message -- rather than a pointer somebody will follow, so the
# lookahead leaves it alone.
LINE_REFERENCE_RE = re.compile(
    r'\b[\w./-]+\.(?:py|pyi|rs|go|sh|proto|js|ts|c|h|cc|cpp|toml|ya?ml|'
    r'j2|html):\d+(?:[-,]\d+)*(?![\d:])'
)

# A GitHub line anchor on a link that names a branch. A permalink
# pinned to a full commit sha addresses an immutable file and cannot
# drift, so it is allowed.
LINE_ANCHOR_RE = re.compile(r'/blob/(?![0-9a-f]{40}/)[^\s)#]+#L\d+')

DOCS_LINE_REFERENCES_OK = 'audit-ok: docs-line-references'


#: Where a reading guide lives. One name across the fleet, for the
#: same reason AGENTS.md has one name: the guide exists for somebody
#: who has never opened this repository, and a path they have to
#: search for is a path they will not find. See
#: docs/audits/reading-guide.md.
READING_GUIDE_PATH = 'docs/reading-guide.md'


#: The file types counted as code to read. Extensions rather than a
#: language detector, because the only question being asked is how
#: much of this repository somebody would have to read their way into,
#: and that is answered well enough by counting files.
#:
#: Shell is deliberately absent. A tree of helper scripts in tools/ is
#: not a codebase anybody reads in order, and counting it would put
#: repositories whose only "source" is CI glue over the threshold.
#:
#: The list is a snapshot, not a judgment: it is the languages the
#: in-scope repositories were measured in, and .tsx, .jsx, .hpp, .cxx
#: and the other spellings in source-size-ratchet's SOURCE_EXTENSIONS
#: are absent only because nothing measured uses them. A repository
#: written in one of them is undercounted and reports N/A, so extend
#: the list when one is adopted.
READING_GUIDE_SOURCE_GLOBS = (
    '*.c', '*.cc', '*.cpp', '*.go', '*.h', '*.js', '*.py', '*.rs', '*.ts',
)


#: Test code, which the count leaves out. A reading guide is a route
#: through the code under test; the tests themselves are read beside
#: whatever they test, and a repository whose test suite is larger
#: than its source -- which several here are -- should not cross the
#: threshold on the strength of it.
READING_GUIDE_TEST_PATH_RE = re.compile(
    r'(^|/)tests?/'
    r'|(^|/)test_[^/]+$'
    r'|(^|/)[^/]*_test\.[^/.]+$'
    r'|(^|/)[^/]*\.(?:test|spec)\.[^/.]+$'
)


#: How much code makes a reading guide worth the work. Below it the
#: criterion reports not applicable with the count as the reason: a
#: reader can get their bearings in a four-file project by opening the
#: four files, and asking for a document about it would be ceremony.
#: Measured across the fleet on 2026-12-23, this scopes the criterion
#: to ten repositories and leaves thirteen out.
READING_GUIDE_MIN_SOURCE_FILES = 25


#: The floor under a guide's length, which is all that is measured
#: about its content. Whether the guide is any good is a judgment call
#: the specification leaves with a reviewer; this only catches the
#: placeholder committed to close the issue, and is set well under the
#: shortest real guide in the fleet (instar's, at 486 lines).
READING_GUIDE_MIN_LINES = 40


def is_ascii_diagram(lang, lines):
    """Is this fenced block a diagram drawn in characters?

    Deliberately conservative. A false positive files an issue against
    a repository whose documentation is correct, and the only way to
    close it is to mark the block exempt; a false negative costs
    nothing, because the diagram-discipline shared block puts a human
    reviewer in front of every new one. So the rule asks for a drawn
    structure *and* an unambiguous edge, and lets the ambiguous cases
    through.
    """
    # The first word of the info string, so that an attribute after
    # the language ("```mermaid title=x") is still mermaid source
    # rather than something to run the ASCII heuristic over.
    if lang.lower().split()[:1] == ['mermaid']:
        return False
    if sum(1 for line in lines if DIAGRAM_HEX_ROW_RE.match(line)) >= 3:
        return False

    corners = sum(
        1 for line in lines if DIAGRAM_CORNER_RE.search(line)
    )
    box_lines = sum(
        1 for line in lines
        if any(c in DIAGRAM_BOX_CHARS for c in line)
    )
    arrows = sum(1 for line in lines if DIAGRAM_ARROW_RE.search(line))
    flows = sum(
        1 for line in lines
        if line.strip() and DIAGRAM_FLOW_RE.match(line)
    )

    # Boxes plus any edge at all. The corner is what separates a drawn
    # diagram from a file tree, which has neither corners nor edges.
    if corners >= 1 and (arrows >= 1 or flows >= 1):
        return True
    # Boxless flows: a sequence diagram drawn with bare verticals, or
    # a pipeline drawn with arrows and no boxes at all. Two edges
    # rather than one, because there is no corner here to corroborate
    # them.
    return box_lines >= 2 and (arrows >= 2 or flows >= 2)


def diagram_format_exempt(lines, fence_lineno):
    """Is this fence marked exempt from the diagram-format audit?

    The marker is accepted on the fence line itself or on the nearest
    non-blank line above it. Blank lines are skipped because putting
    one after an HTML comment is ordinary markdown style and what most
    markdown linters prefer, so a window of exactly one line means the
    natural way to write the exemption is the way that silently does
    not work -- and the failure presents as an issue filed against a
    repository that believes it has already answered.

    Only blank lines are skipped, so the marker cannot be inherited
    from a paragraph further up that was talking about something else.
    """
    index = fence_lineno - 1
    if index < len(lines) and DIAGRAM_FORMAT_OK in lines[index]:
        return True
    index -= 1
    while index >= 0 and not lines[index].strip():
        index -= 1
    return index >= 0 and DIAGRAM_FORMAT_OK in lines[index]


class ReadmeStructure(Check):
    id = 'readme-structure'
    spec = 'docs/audits/readme-structure.md'
    template = None
    issue_title = 'README structure'

    def run(self, repo):
        """Check that the top-level README.md reads as a pitch.

        "Is this a good pitch" is a judgment call enforced at push time by
        the readme-discipline shared block (see PushAudit); this
        check enforces the measurable proxies: a length cap, and a link
        into docs/ when a docs/ directory exists.
        """
        content = repo.read('README.md')
        if content is None:
            return self.skip('No top-level README.md')

        problems = []
        lines = len(content.splitlines())
        words = len(content.split())
        if lines > README_MAX_LINES or words > README_MAX_WORDS:
            problems.append(
                f'README.md is {lines} lines / {words} words (limits: '
                f'{README_MAX_LINES} lines, {README_MAX_WORDS} words); '
                f'move detail into docs/ and keep the README a pitch'
            )

        if os.path.isdir(os.path.join(repo.path, 'docs')):
            scannable = strip_markdown_code(content)
            targets = [
                m.group(1) for m in MD_LINK_RE.finditer(scannable)
            ] + [
                m.group(1) for m in MD_REFDEF_RE.finditer(scannable)
            ]
            if not any('docs/' in t for t in targets):
                problems.append(
                    'README.md has no link into docs/ despite a docs/ '
                    'directory existing; add curated links to the '
                    'detailed documentation'
                )

        if problems:
            return self.fail('; '.join(problems))
        return self.ok('README.md is pitch-sized and links into docs/')


class ReadmeAbsoluteLinks(Check):
    id = 'readme-absolute-links'
    spec = 'docs/audits/readme-absolute-links.md'
    template = None
    issue_title = 'README absolute links'

    def run(self, repo):
        """Check that every link in the top-level README.md is absolute.

        Only the top-level README.md is audited: it is the file rendered
        off the repository landing page (PyPI long description, crates.io,
        mirrors), where relative links -- resolved against the wrong base
        -- silently break. READMEs in subdirectories are only ever viewed
        on the GitHub tree, where relative links resolve correctly, so
        they are intentionally out of scope.
        """
        content = repo.read('README.md')
        if content is None:
            return self.skip('No top-level README.md')

        scannable = strip_markdown_code(content)
        relative = []
        for match in MD_LINK_RE.finditer(scannable):
            if link_target_is_relative(match.group(1)):
                relative.append(match.group(1).strip())
        for match in MD_REFDEF_RE.finditer(scannable):
            if link_target_is_relative(match.group(1)):
                relative.append(match.group(1).strip())

        if relative:
            uniq = sorted(set(relative))
            shown = ', '.join(uniq[:10])
            more = '' if len(uniq) <= 10 else f' (+{len(uniq) - 10} more)'
            return self.fail(
                f'{len(uniq)} relative link target(s) in README.md '
                f'(use absolute URLs so the README renders off the '
                f'repo landing page): {shown}{more}')
        return self.ok('All README.md links are absolute')


class DocsExternalLinks(Check):
    id = 'docs-external-links'
    spec = 'docs/audits/docs-external-links.md'
    template = None
    issue_title = 'Links out of docs/ are absolute'

    def run(self, repo):
        """Check docs/ links resolve inside docs/, or else are absolute.

        docs/ is not only rendered on the GitHub file tree. It is
        synchronised into shakenfist/shakenfist under docs/components/
        and published on shakenfist.com, where the tree above docs/ does
        not exist. A relative link out of docs/ -- ../tools/x.sh,
        ../README.md -- resolves against the wrong base there and 404s,
        while the same link looks fine on GitHub, so nothing catches it.

        Links whose target stays inside docs/ are fine and stay relative:
        they move with the tree and resolve in both renderings. Anything
        pointing outside docs/ must be an absolute
        https://github.com/<org>/<repo>/blob/<branch>/... URL.

        A relative target that resolves inside docs/ but names no file
        that exists is reported too. It is nearly always a link out of
        docs/ written against the repository root (ryll/src/app.rs rather
        than ../../ryll/src/app.rs), which is the same defect wearing a
        different spelling, and it is dead on GitHub as well.

        Site-root-absolute targets (/operator_guide/locks/) are left
        alone. They are the mkdocs convention for addressing another page
        of the same site and resolve on the published site, which is the
        rendering this audit exists to protect.

        Generated consistency-audit blocks are skipped: see
        blank_generated_blocks().
        """
        if not os.path.isdir(os.path.join(repo.path, 'docs')):
            return self.skip('No docs/ directory')

        offenders = []
        for rel_path in iter_docs_markdown_files(repo):
            scannable = strip_markdown_code(
                blank_generated_blocks(repo.read(rel_path))
            )

            rel_dir = os.path.dirname(rel_path)
            raw_targets = [m.group(1) for m in MD_LINK_RE.finditer(scannable)]
            raw_targets += [m.group(1) for m in MD_REFDEF_RE.finditer(scannable)]
            for raw in raw_targets:
                if not link_target_is_relative(raw):
                    continue
                target = link_target(raw)
                if target.startswith('/'):
                    continue
                # Drop the fragment: it addresses a heading in the target
                # document, not a path component.
                path = target.split('#', 1)[0]
                if not path:
                    continue
                resolved = os.path.normpath(
                    os.path.join(rel_dir, urllib.parse.unquote(path))
                )
                if resolved == 'docs' or resolved.startswith('docs/'):
                    if repo.exists(resolved):
                        continue
                offenders.append(f'{rel_path} -> {target}')

        if offenders:
            uniq = sorted(set(offenders))
            shown = ', '.join(uniq[:10])
            more = '' if len(uniq) <= 10 else f' (+{len(uniq) - 10} more)'
            return self.fail(
                f'{len(uniq)} relative link(s) in docs/ that do not '
                f'resolve to a file inside docs/ (use absolute '
                f'https://github.com/... URLs, which survive the docs '
                f'site import): {shown}{more}')
        return self.ok('All links out of docs/ are absolute')


class DiagramFormat(Check):
    id = 'diagram-format'
    spec = 'docs/audits/diagram-format.md'
    template = None
    issue_title = 'Diagram format'

    def run(self, repo):
        """Check documentation draws its diagrams in mermaid.

        A diagram of structure or flow -- boxes and the arrows between
        them, an ordered exchange, a state machine -- renders as a picture
        on GitHub and on the mkdocs sites when it is written as a mermaid
        fence, and as a wall of characters when it is drawn by hand. The
        fleet was split down the middle on this: three repositories used
        mermaid and the rest had not started.

        Scope is the documentation content files, so plans are out. A plan
        is a working document read by the people writing it, and sweeping
        a repository's plan history for diagrams is archaeology rather
        than maintenance.

        What is *not* a diagram is most of what this had to learn to
        ignore: file trees, memory maps, register and bit-field layouts
        with caret callouts, wire-format byte tables. See is_ascii_diagram
        for how they are told apart, and
        templates/shared-blocks/diagram-discipline.md for the policy a
        reviewer applies where a script cannot.

        A block that is genuinely better drawn by hand is exempted by an
        "audit-ok: diagram-format" comment on the fence line or the line
        above it.
        """
        files = list(iter_doc_content_files(repo))
        if not files:
            return self.skip('No documentation content to audit')

        hits = []
        for rel in files:
            content = blank_generated_blocks(repo.read(rel))
            lines = content.splitlines()
            for lang, start, body in iter_fenced_blocks(content):
                if not is_ascii_diagram(lang, body):
                    continue
                if diagram_format_exempt(lines, start):
                    continue
                hits.append(f'{rel}:{start}')

        if hits:
            shown = ', '.join(hits[:DIAGRAM_MAX_SHOWN])
            more = (
                '' if len(hits) <= DIAGRAM_MAX_SHOWN
                else f' (+{len(hits) - DIAGRAM_MAX_SHOWN} more)'
            )
            return self.fail(
                f'{len(hits)} diagram(s) drawn in ASCII rather than '
                f'mermaid (convert them, or mark a block that is '
                f'genuinely better drawn by hand with an '
                f'"audit-ok: diagram-format" comment above the '
                f'fence): {shown}{more}')
        return self.ok(
            'No ASCII diagrams in README.md, AGENTS.md, '
            'ARCHITECTURE.md or docs/')


class DocsLineReferences(Check):
    id = 'docs-line-references'
    spec = 'docs/audits/docs-line-references.md'
    template = None
    issue_title = 'Documentation names code by symbol, not line number'

    def applies(self, repo):
        if not any(iter_doc_content_files(repo)):
            return 'No documentation content to audit'
        return None

    def run(self, repo):
        """Check documentation does not cite code by line number.

        A file.py:123 reference goes stale on the next edit to that
        file, and the edit is nearly always in a pull request that never
        touches the document, so no review of a diff sees it happen and
        nothing renders the reference broken. The reader who follows it
        lands on unrelated code, which is worse than no pointer. When
        kerbside's use-case pages were cleaned up, several of their
        forty-odd references had already drifted. A function or class
        name survives nearly every edit and can be searched for.

        Scope is the documentation content files, so plans are out: a
        plan is a dated record of the code as it was when it was written,
        and a line number there is accurate for that date.

        Fenced blocks and generated consistency-audit blocks are
        blanked, because quoted tool output and generated reports carry
        locations nobody is asked to follow. Inline code is scanned:
        that is where nearly every reference is written. A line which
        genuinely needs a line number carries an
        "audit-ok: docs-line-references" comment.
        """
        hits = []
        for rel in iter_doc_content_files(repo):
            content = blank_generated_blocks(repo.read(rel))
            for offset, line in iter_lines_outside_fences(
                content.splitlines()
            ):
                if DOCS_LINE_REFERENCES_OK in line:
                    continue
                if (LINE_REFERENCE_RE.search(line)
                        or LINE_ANCHOR_RE.search(line)):
                    hits.append(f'{rel}:{offset + 1}')

        if hits:
            shown = ', '.join(hits[:DIAGRAM_MAX_SHOWN])
            more = (
                '' if len(hits) <= DIAGRAM_MAX_SHOWN
                else f' (+{len(hits) - DIAGRAM_MAX_SHOWN} more)'
            )
            return self.fail(
                f'{len(hits)} line(s) in the documentation cite code by '
                f'line number, which goes stale on the next edit to '
                f'that code (name the function or class instead, or '
                f'use a GitHub permalink pinned to a commit sha): '
                f'{shown}{more}')
        return self.ok('No line-number references to code in the '
                       'documentation')


class ReadingGuide(Check):
    id = 'reading-guide'
    spec = 'docs/audits/reading-guide.md'
    template = None
    issue_title = 'Reading guide'

    def run(self, repo):
        """Check for a reading guide, and a README link to it.

        A reading guide is an order to read the code in and what to
        look at in each file: the document that turns a repository
        from a pile of files into something a newcomer can work
        through. instar's Lions-style commentary was where the idea
        came from and andris has one of its own, and andris is also
        why the criterion has two halves rather than one: its guide is
        as good as any in the fleet and its README does not mention
        it, so nobody who was not told found it. The guide exists at a
        path that is the same everywhere, and the README says so.

        Both halves are reported together rather than as two criteria.
        They are one piece of work, and a repository that has neither
        should get one issue describing it rather than two that each
        describe half.

        Applicability is decided here rather than in `applies()`,
        because deciding it means counting the repository's source
        files, and that is a measurement rather than the cheap
        identity question `applies()` is for -- it can fail, and a
        `git ls-files` that could not answer has to report `error`
        rather than a verdict.

        A `docs/reading-guide.md` the audit cannot read -- a
        directory, a link out of the clone, a file over the cap -- is
        reported as the absence of a guide rather than through
        `unreadable()`, and the wording says "that the audit can
        read" so that it stays true either way. Nothing told this
        criterion the file was there: its absence is the finding it
        exists to make, so there is no gate for a read to disagree
        with.
        """
        if repo.props.get('is_docs_only'):
            return self.skip(
                'Docs-only repository: there is no codebase to read '
                'in order')

        tracked = require_tracked_paths(
            repo.path, *READING_GUIDE_SOURCE_GLOBS)
        templates = template_python_blobs()
        source = [
            path for path in tracked
            if not READING_GUIDE_TEST_PATH_RE.search(path)
            and not WALK_SKIP.intersection(path.split('/'))
            and repo.read_blob(path) not in templates
        ]
        if len(source) < READING_GUIDE_MIN_SOURCE_FILES:
            return self.skip(
                f'{len(source)} non-test source file(s), under the '
                f'{READING_GUIDE_MIN_SOURCE_FILES} at which a reading '
                f'guide earns its keep')

        problems = []
        guide = repo.read(READING_GUIDE_PATH)
        if guide is None:
            problems.append(
                f'there is no {READING_GUIDE_PATH} that the audit can '
                f'read, so a reader of {len(source)} source files has no '
                f'stated order to read them in')
        else:
            lines = len(guide.splitlines())
            if lines < READING_GUIDE_MIN_LINES:
                problems.append(
                    f'{READING_GUIDE_PATH} is {lines} lines, under the '
                    f'{READING_GUIDE_MIN_LINES} a guide to {len(source)} '
                    f'source files takes; a placeholder closes the issue '
                    f'without helping the reader it is for')

        readme = repo.read('README.md')
        if readme is None:
            problems.append(
                'there is no README.md the audit can read, so nothing '
                'tells a reader arriving at the repository that the '
                'guide exists')
        elif not self._readme_links_guide(repo, readme):
            problems.append(
                f'README.md does not link {READING_GUIDE_PATH}; a guide '
                f'nobody is told about is a guide nobody reads')

        if problems:
            return self.fail('; '.join(problems))
        return self.ok(
            f'{READING_GUIDE_PATH} exists and README.md links it')

    @staticmethod
    def _readme_links_guide(repo, readme):
        """Does the README link this repository's own reading guide?

        A link rather than a mention, and the link may be relative or
        absolute: readme-absolute-links is the criterion that insists
        on absolute, and the audit has to accept both. The target must
        end at the guide's path (a #fragment is allowed), and an
        absolute one must name this repository, so another project's
        guide, which this README is likely to link as an example, does
        not satisfy it.

        Code blocks are stripped for the reason ReadmeStructure strips
        them: a path shown as an example of how to do something is not
        a link a reader can follow.
        """
        scannable = blank_generated_blocks(strip_markdown_code(readme))
        targets = [
            match.group(1) for match in MD_LINK_RE.finditer(scannable)
        ] + [
            match.group(1) for match in MD_REFDEF_RE.finditer(scannable)
        ]
        own = re.compile(
            r'^(?:(?:\./)?|https?://github\.com/[^/]+/'
            + re.escape(repo.name) + r'/blob/[^/]+/)'
            + re.escape(READING_GUIDE_PATH) + r'(?:#[^/]*)?$')
        return any(own.match(target.strip()) for target in targets)
