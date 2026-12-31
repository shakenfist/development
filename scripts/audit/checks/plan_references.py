"""The criteria about references to plans.

Documentation outside docs/plans/ and source of any kind describe the
software, not the history of how it was built: no phase, step or
decision numbers, and no pointer to a plan that is not there.
"""

import os
import re

from audit.check import Check
from audit.files import iter_doc_content_files, require_tracked_paths
from audit.text.markdown import blank_generated_blocks, iter_lines_outside_fences
from audit.text.plan_index import PLAN_SOURCE_TEMPLATE_NAME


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
# A step is written either way round, `step 5f` or `step-3d`. The two
# spellings are separate alternatives rather than one `[\s-]` class
# because PUSH-AUDIT.md carries this pattern rewritten for grep -E,
# where `\s` inside a bracket expression is a literal backslash and
# 's', and the two must keep matching the same shapes
# (PushAuditPlanReferenceGrepTest). The runbook's bare-label grep
# (`D13`) is deliberately absent here: a weekly criterion cannot judge its false hits, and a test asserts
# the gap (docs/audits/plan-history-in-source.md).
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
