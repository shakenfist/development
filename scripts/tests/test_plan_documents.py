#!/usr/bin/env python3

"""Tests for the documents this repository's plan tooling is written against.

Not tests of a check. Each class here reads a *document* -- `PUSH-AUDIT.md`,
a canonical file under `templates/shared-blocks/`, or the plan files that
copy one -- and asserts that a claim some other code or convention rests on
is still in it. A test of a runbook's wording is not a test of a
criterion, and a document tripwire added to a check's suite grows a file
that a whole-file review has to re-read.

What belongs here: a test whose *subject* is prose, and whose failure means
a document was reworded or retracted. What does not: a test whose subject is
a check -- one asserting what `run()` reports for a repository in some
shape, which is what a `CheckTestCase` or a `Repo` is almost always for.
The instrument does not decide it: `PushAuditPlanReferenceGrepTest` builds
a throwaway git repository to run a command the runbook spells, and the
fixture is how the document's claim is tested rather than the thing being
tested. docs/consistency-audits.md states the rule this way round, because
stating it as "no fixture tree" would evict that class from the suite it
was written for.

Run with: python3 scripts/tests/test_plan_documents.py
"""

# audit-ok: plan-reference-file
#
# The PLAN- paths below are fixtures and citations, not pointers: these
# tests name plans as the shapes their fixtures copy, and quote the
# canonical blocks that mention plan files.
#
# audit-ok: phase-reference-file
#
# Likewise the phase, decision and step numbers.

import glob
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit import plan_files  # noqa: E402
from audit.checks import contribution, plan_references, required_blocks  # noqa: E402
from audit.repo import Repo  # noqa: E402
from audit.text import plan_index, shared_blocks  # noqa: E402
from tests.base import REPO_ROOT, FixtureRepo, repo_text  # noqa: E402


MERGE_PROCESS_BLOCKS = contribution.MERGE_PROCESS_BLOCKS
PLAN_STATUSES = plan_index.PLAN_STATUSES
PLAN_TEMPLATE_BLOCKS = required_blocks.PLAN_TEMPLATE_BLOCKS
PUSH_AUDIT_BLOCKS = required_blocks.PUSH_AUDIT_BLOCKS
SHARED_BLOCKS_DIR = shared_blocks.SHARED_BLOCKS_DIR
# A digit is required so that words spelt from a-f ('defaced') do not match.
COMMIT_SHA_RE = re.compile(r'\b(?=[0-9a-f]{7,}\b)[0-9a-f]*[0-9][0-9a-f]*\b')
load_canonical_block = shared_blocks.load_canonical_block


def push_audit_skeletons(case):
    """Every runbook skeleton, failing the case if the glob found none."""
    pattern = os.path.join('templates', 'push-audit', '*', 'PUSH-AUDIT.md')
    skeletons = sorted(glob.glob(pattern, root_dir=REPO_ROOT))
    case.assertTrue(skeletons, f'{pattern} matched no file')
    return skeletons


def push_audit_runbooks(case):
    """This repository's own runbook, then every skeleton."""
    return ['PUSH-AUDIT.md'] + push_audit_skeletons(case)


def push_audit_documents(case):
    """Every document holding commands: the runbooks and the appendices."""
    pattern = os.path.join('templates', 'push-audit', 'mechanical', '*.md')
    appendices = sorted(glob.glob(pattern, root_dir=REPO_ROOT))
    case.assertTrue(appendices, f'{pattern} matched no file')
    return push_audit_runbooks(case) + appendices


class PushAuditRunbookRangeTest(unittest.TestCase):
    """The runbooks and appendices state a range that is safe to run.

    Against a stale local branch a range silently widens; against work
    that has already landed it is empty, and an empty diff reads as a
    clean audit rather than as no audit. An unset `$AUDIT_RANGE` is
    empty in the same way. Three plans recorded the defect in this
    repository's runbook and none fixed it, because only a person
    noticing stood in its way, and a skeleton hands it to every
    repository that copies one.
    """

    # The right-hand side is limited to what a command would name, so
    # that prose may discuss `A..B` and end a sentence in dots.
    RANGE_RE = re.compile(
        r'(?P<left>[^\s`():=,|*.-][^\s`():=,|*]*?)\.{2,3}[\'"]?(?:HEAD\b|\$|<\w|[0-9a-f]{7})')
    # A remote-tracking branch, or the parent of a landed commit.
    SAFE_LEFT_RE = re.compile(r'origin/.+|(?:<[\w-]+>|[0-9a-f]{7,40})\^1?')
    # A range variable with no default, or with one that is not safe.
    BARE_VARIABLE_RE = re.compile(
        r'\$(?:\w*RANGE\b|\{\w*RANGE\b(?!:-origin/[^\s}]+\.\.\.HEAD\}))')

    UNSAFE = (
        'main...HEAD', 'develop...HEAD', 'master...HEAD', 'feature/x...HEAD', 'refs/heads/develop...HEAD',
        'fork-origin/develop...HEAD', '<base>...HEAD', '<default-branch>...HEAD', '[[FILL IN: branch]]...HEAD',
        '$BASE...HEAD', '${BASE}...HEAD', '"$BASE"...HEAD', '$BASE..."$TIP"', '<first>...<last>',
        '1a2b3c4...5d6e7f8', '${AUDIT_RANGE:-develop...HEAD}', '${AUDIT_RANGE:-<default-branch>...HEAD}',
    )
    UNSAFE_VARIABLES = (
        '$AUDIT_RANGE', '"$AUDIT_RANGE"', '${AUDIT_RANGE}', '${AUDIT_RANGE:-}', '$RANGE',
        '${AUDIT_RANGE-origin/develop...HEAD}', '${AUDIT_RANGE:-origin/develop..HEAD}',
    )
    SAFE = (
        'git diff "${AUDIT_RANGE:-origin/develop...HEAD}" -- \'*.py\'',
        'Read `git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}"`.',
        'git diff origin/develop...HEAD', 'git log origin/master..HEAD',
        "export AUDIT_RANGE='<sha>^1..<sha>'", 'git diff <first>^..<last>', 'git diff <sha>^1...<sha>',
        'git diff 1a2b3c4^1..1a2b3c4', 'git diff 1a2b3c4^..5d6e7f8',
    )
    PROSE = (
        'Wait... then read HEAD.', 'Read on ...', 'Read on ...<br>',
        'Recorded as `first..last`, but `A..B` excludes `A`.',
        'See ../docs/ci.md and ../../HEAD.', 'Pages 1..3, e.g. a, b, ... and z.', '[[FILL IN: ...]]',
        'Set AUDIT_RANGE first.', 'The `AUDIT_RANGE` variable holds the range.',
    )

    def _hits(self, text):
        """The (line number, line) pairs holding an unsafe range."""
        # Blocks are skipped: the range block has to name the bare form
        # it forbids, and EmbeddedSharedBlocksTest pins every word.
        for _, _, block in shared_blocks.extract_shared_blocks(text):
            if block is not None:
                text = text.replace(block, '\n' * block.count('\n'))
        return [
            (n, line) for n, line in enumerate(text.splitlines(), 1)
            if self.BARE_VARIABLE_RE.search(line) or any(
                not self.SAFE_LEFT_RE.fullmatch(match['left'].strip('\'"'))
                for match in self.RANGE_RE.finditer(line))
        ]

    def test_no_runbook_holds_an_unsafe_range(self):
        for runbook in push_audit_documents(self):
            with self.subTest(runbook=runbook):
                self.assertEqual(
                    [], self._hits(repo_text(runbook)),
                    f'{runbook} has an unsafe range; use '
                    '"${AUDIT_RANGE:-origin/<default-branch>...HEAD}" instead')

    def test_each_unsafe_form_is_found(self):
        two_dots = tuple(form.replace('...', '..') for form in self.UNSAFE)
        for form in self.UNSAFE + two_dots + self.UNSAFE_VARIABLES:
            for line in (f'git diff {form} -- \'*.py\'', f'Read `git diff {form}`.', f'Read {form}, then'):
                with self.subTest(line=line):
                    self.assertEqual([(1, line)], self._hits(line))

    def test_safe_ranges_and_prose_are_not_found(self):
        for line in self.SAFE + self.PROSE:
            with self.subTest(line=line):
                self.assertEqual([], self._hits(line))

    def test_an_unsafe_range_beside_a_shared_block_is_found(self):
        unsafe = 'git diff $AUDIT_RANGE'
        for runbook in push_audit_runbooks(self):
            lines, expected = [], []
            for line in repo_text(runbook).splitlines():
                if shared_blocks.SHARED_BLOCK_BEGIN_RE.search(line):
                    lines.append(unsafe)
                    expected.append((len(lines), unsafe))
                lines.append(line)
                if shared_blocks.SHARED_BLOCK_END in line:
                    lines.append(unsafe)
                    expected.append((len(lines), unsafe))
            with self.subTest(runbook=runbook):
                self.assertEqual(2 * len(PUSH_AUDIT_BLOCKS), len(expected))
                self.assertEqual(expected, self._hits('\n'.join(lines)))


class PushAuditRunbookPathspecTest(unittest.TestCase):
    """No option in a runbook sits after `--`, where git reads paths.

    `git diff ... -- 'templates/shared-blocks/*.md' --name-only`
    printed 278 lines of patch for a one-commit range where the intent
    was a list of file names, because everything after `--` is a
    pathspec and `--name-only` became a path that matched nothing
    (#309). A wave 1 check whose output is the wrong shape is a check
    the auditor reads past: there is no error, just more than was
    asked for.

    Any command could regain the mistake, so this is a property of
    each file rather than of the one line that had it.
    """

    # Exact, because a command the parser stops seeing is a command
    # nothing below checks. Count again when adding or removing one.
    COMMAND_COUNTS = {
        'PUSH-AUDIT.md': 16,
        'templates/push-audit/docs/PUSH-AUDIT.md': 6,
        'templates/push-audit/flat/PUSH-AUDIT.md': 4,
        'templates/push-audit/wave/PUSH-AUDIT.md': 4,
        'templates/push-audit/mechanical/docs.md': 4,
        'templates/push-audit/mechanical/patches.md': 14,
        'templates/push-audit/mechanical/python.md': 7,
        'templates/push-audit/mechanical/rust.md': 8,
    }

    def _commands(self, runbook):
        """Every git command in one runbook, continuations joined.

        Returns (line number, tokens) with the pipeline cut at the
        first *bare* `|` token: what follows is grep or awk, whose
        options are its own business.

        Tokenised with shlex rather than cut at the first `|`
        character and split on whitespace. A literal pipe inside a
        quoted argument -- `git log --grep='a|b' -- path` -- truncates
        a character-level cut, which drops the command's `--` and
        makes the pathspec test skip it with nothing to say. No
        command in a runbook has that shape today, which is the
        reason to tokenise properly rather than to wait for one: a
        test that stops looking is indistinguishable from a test that
        looked and found nothing.
        """
        lines = repo_text(runbook).splitlines()
        commands = []
        current = None
        for lineno, line in enumerate(lines, 1):
            if current is None:
                if not line.startswith('git '):
                    continue
                current = (lineno, '')
            start, so_far = current
            stripped = line.rstrip()
            if stripped.endswith('\\'):
                current = (start, so_far + stripped[:-1])
                continue
            commands.append((start, so_far + stripped))
            current = None
        if current is not None:
            commands.append((current[0], current[1]))

        tokenised = []
        for lineno, command in commands:
            # shlex keeps a quoted pipe inside its token, so a bare
            # '|' token is the pipeline separator and nothing else.
            try:
                tokens = shlex.split(command)
            except ValueError as error:
                self.fail(
                    f'{runbook} line {lineno} does not tokenise '
                    f'({error}): {command}')
            if '|' in tokens:
                tokens = tokens[:tokens.index('|')]
            tokenised.append((lineno, tokens))
        self.assertTrue(tokenised, f'no git commands found in {runbook}')
        return tokenised

    def test_every_git_command_is_found(self):
        # Without this the tests below pass on an empty list, which
        # is what a change to how a runbook formats its commands
        # would produce.
        self.assertEqual(
            self.COMMAND_COUNTS,
            {runbook: len(self._commands(runbook)) for runbook in push_audit_documents(self)})

    def test_every_command_tokenises_to_a_git_invocation(self):
        """Nothing was truncated into something that is not a command.

        The count above catches the parse breaking wholesale. This
        catches one command being cut short: a truncated command still
        counts, and still begins `git`, but loses the tail where the
        pathspec separator lives. Asserting the subcommand survives
        and that nothing ends on `--` is the cheapest statement that
        each command reached its end.

        Not that no token holds a bare quote, which this asserted
        first: `shlex.split` consumes the quote characters and raises
        on an unbalanced one, which `_commands` already turns into a
        failure, so no token it returns can carry one. A trailing `--`
        is something the tokeniser really can produce, and it is
        exactly what a line continuation lost mid-command leaves
        behind -- which is the defect this class was written for.
        """
        for runbook in push_audit_documents(self):
            for lineno, tokens in self._commands(runbook):
                with self.subTest(runbook=runbook, line=lineno):
                    self.assertEqual('git', tokens[0], tokens)
                    self.assertGreater(len(tokens), 1, tokens)
                    self.assertNotEqual(
                        '--', tokens[-1],
                        f'ends on the pathspec separator, so the command lost its tail: {tokens}')

    def test_no_option_follows_the_pathspec_separator(self):
        for runbook in push_audit_documents(self):
            offenders = []
            for lineno, tokens in self._commands(runbook):
                if '--' not in tokens:
                    continue
                after = tokens[tokens.index('--') + 1:]
                offenders.extend(
                    f'line {lineno}: {token}' for token in after
                    if token.startswith('-')
                )
            with self.subTest(runbook=runbook):
                self.assertEqual(
                    [], offenders,
                    f'{runbook} puts an option after `--`, where git reads it '
                    'as a pathspec; move it before the separator')


class PushAuditPlanReferenceGrepTest(unittest.TestCase):
    """The runbook's plan-reference grep skips plans, and only plans.

    The command is run as the runbook spells it, against a fixture
    repository, because its exclusions are pathspecs and a pathspec
    reads as plausible whether or not it matches. `docs/**/plans/**`
    without `glob` magic matched nothing under docs/plans/, and the
    markdown exclusion hid that for every plan in this repository; a
    non-markdown file in a plans directory is the shape that shows it.
    """

    # The grep half of the command is the line that searches for plan
    # file names; the git diff half is the line before it. The bare
    # label grep names no plan file, so it is found by its own shape.
    GREP_MARKER = 'PLAN-[A-Za-z0-9._-]+'
    LABEL_MARKER = r'\bD[0-9]{1,2}\b'

    def _grep_command(self, marker, what):
        with open(os.path.join(REPO_ROOT, 'PUSH-AUDIT.md')) as f:
            lines = f.read().splitlines()
        found = [n for n, line in enumerate(lines)
                 if marker in line and 'grep' in line]
        self.assertEqual(
            1, len(found), f'expected exactly one {what} grep in PUSH-AUDIT.md')
        diff_line = lines[found[0] - 1]
        self.assertTrue(diff_line.startswith('git diff '), diff_line)
        self.assertTrue(diff_line.endswith('\\'), diff_line)
        return diff_line[:-1] + lines[found[0]]

    def _command(self):
        return self._grep_command(self.GREP_MARKER, 'plan-reference')

    def test_plans_directories_are_excluded_and_nothing_else(self):
        # Each command has its own fixture line, because the label
        # grep would not match a phase reference and the plan grep
        # would not match a label.
        commands = [
            ('plan-reference', self._command(), '# phase 5 {path}'),
            ('bare-label', self._grep_command(self.LABEL_MARKER, 'bare-label'), '# D13 {path}'),
        ]
        for what, command, template in commands:
            with self.subTest(command=what):
                self._assert_plans_excluded(command, template)

    def _assert_plans_excluded(self, command, template):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fixture = FixtureRepo(tmp.name)
        fixture.init_git()
        fixture.write('README.md', 'Fixture.\n')
        fixture.commit('base')
        # Each added line names its file, so a hit says where it came
        # from without the diff headers. True means it must be a hit.
        paths = {
            'scripts/tool.py': True,
            'docs/plansfoo/notes.txt': True,
            'docs/plans/diagram.yaml': False,
            'docs/sub/plans/notes.txt': False,
            'docs/guide.md': False,
        }
        fixture.write_all({path: template.format(path=path) + '\n' for path in paths})
        fixture.commit('add references')

        result = subprocess.run(
            ['bash', '-c', command], cwd=tmp.name,
            env=dict(os.environ, AUDIT_RANGE='HEAD^..HEAD'),
            capture_output=True, text=True)
        self.assertEqual('', result.stderr)
        hits = sorted(
            path for path in paths
            if re.search(re.escape(template.format(path=path)) + '$', result.stdout,
                         re.MULTILINE))
        self.assertEqual(
            sorted(path for path, expected in paths.items() if expected),
            hits, result.stdout)

    def test_every_copy_of_the_label_pattern_is_the_same(self):
        # The pattern is pasted into five commands in four files, and
        # nothing else ties them together: a copy narrowed or widened
        # alone changes what one lane reports and no test notices.
        pattern = self.LABEL_MARKER
        expected = {
            'PUSH-AUDIT.md': 1,
            'templates/push-audit/mechanical/python.md': 1,
            'templates/push-audit/mechanical/rust.md': 1,
            'templates/push-audit/mechanical/patches.md': 2,
        }
        for document, count in expected.items():
            with open(os.path.join(REPO_ROOT, document)) as f:
                commands = [line for line in f.read().splitlines()
                            if line.lstrip().startswith('grep') and 'D[0-9]' in line]
            with self.subTest(document=document):
                self.assertEqual(count, len(commands), commands)
                for command in commands:
                    self.assertTrue(command.rstrip().endswith(pattern + "'"), command)

    def test_the_grep_matches_the_shapes_the_audit_matches(self):
        # The runbook grep is the audit's pattern rewritten for grep -E,
        # so each shape is put to both, and a gap closed in one but not
        # the other shows here.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fixture = FixtureRepo(tmp.name)
        fixture.init_git()
        fixture.write('README.md', 'Fixture.\n')
        fixture.commit('base')
        shapes = ['phase 3', 'phase 3a', 'phase 12ab', 'step 5f',
                  'step 12ab', 'step 3', 'two-phase commit',
                  'step-5f', 'steps-2a', 'step-3', 'phase1']
        # With and without a comment marker, because a pattern that needs
        # a character first misses a reference which starts its line.
        fixture.write('scripts/tool.py', ''.join(f'# {shape} here\n{shape} here\n' for shape in shapes))
        fixture.commit('add references')

        result = subprocess.run(
            ['bash', '-c', self._command()], cwd=tmp.name,
            env=dict(os.environ, AUDIT_RANGE='HEAD^..HEAD'),
            capture_output=True, text=True)
        self.assertEqual('', result.stderr)
        for shape in shapes:
            expected = bool(plan_references.PLAN_HISTORY_RE.search(shape))
            for line in (f'# {shape} here', f'{shape} here'):
                self.assertEqual(expected, f'+{line}\n' in result.stdout, line)
        self.assertNotIn('# step 3 here', result.stdout)
        self.assertIn('# phase 12ab here', result.stdout)

    def test_a_bare_label_is_a_candidate_for_a_reviewer_not_a_weekly_finding(self):
        """The label grep matches what the audit pattern leaves alone.

        A hit here is a candidate judged by the person about to push,
        in a tree they are already reading, where a capitalised hex
        byte or a disk cluster name costs them a glance and a marker
        comment. The audit pattern is read by a run that files and
        closes issues in other people's repositories, and a shape
        nobody can judge without reading what the line is about does
        not belong in one. So the two part company here, and both
        halves are asserted: narrowing either closes the gap silently.

        What the grep reads is a line. Case and word boundaries are on
        it, so `d8`, `0xD8` and a label soldered into an identifier
        miss; the subject of the line is not, so a hex marker written
        in capitals is a hit, and the file header naming the fixture
        is not.
        """
        lines = ['# D13 of the plan', 'D13 = retry_budget',
                 '# the JPEG SOI marker is FF D8',
                 '# not d8, not 0xD8, not PHASE_D13_RETRY, not D2026']
        for line in lines:
            self.assertIsNone(plan_references.PLAN_HISTORY_RE.search(line), line)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fixture = FixtureRepo(tmp.name)
        fixture.init_git()
        fixture.write('README.md', 'Fixture.\n')
        fixture.commit('base')
        fixture.write('scripts/D7.py', ''.join(f'{line}\n' for line in lines))
        fixture.commit('add labels')
        result = subprocess.run(
            ['bash', '-c', self._grep_command(self.LABEL_MARKER, 'bare-label')], cwd=tmp.name,
            env=dict(os.environ, AUDIT_RANGE='HEAD^..HEAD'),
            capture_output=True, text=True)
        self.assertEqual('', result.stderr)
        self.assertEqual(
            [f'+{line}' for line in lines[:3]],
            [line.split(':', 1)[1] for line in result.stdout.splitlines()])


class EmbeddedSharedBlocksTest(unittest.TestCase):
    """The copies of the blocks held here match the canonical ones.

    The `push-audit` and `plan-template` criteria compare this
    repository's own two documents, but CI's audit smoke run does not
    assert verdicts, so without this a block bumped and not re-embedded
    passes its pull request (#518). No criterion reads the skeletons, so
    nothing else notices one handing a stale block to an adopter.
    """

    def _assert_current(self, document, required):
        problems = shared_blocks.validate_shared_blocks(
            repo_text(document), required=required)
        self.assertEqual([], problems, f'{document}: ' + '; '.join(problems))

    def test_push_audit_blocks_are_current(self):
        self._assert_current('PUSH-AUDIT.md', PUSH_AUDIT_BLOCKS)

    def test_push_audit_skeleton_blocks_are_current(self):
        for skeleton in push_audit_skeletons(self):
            with self.subTest(skeleton=skeleton):
                self._assert_current(skeleton, PUSH_AUDIT_BLOCKS)

    def test_plan_template_blocks_are_current(self):
        self._assert_current('PLAN-TEMPLATE.md', PLAN_TEMPLATE_BLOCKS)


class CanonicalSharedBlocksTest(unittest.TestCase):
    def test_real_canonical_blocks_parse(self):
        # Every canonical file in templates/shared-blocks/ must
        # contain a block whose name matches the filename.
        blocks_dir = SHARED_BLOCKS_DIR
        names = [
            f[:-3] for f in os.listdir(blocks_dir)
            if f.endswith('.md') and f != 'README.md'
        ]
        self.assertIn('readme-discipline', names)
        self.assertIn('comment-proportion', names)
        for name in names:
            canonical = load_canonical_block(name)
            self.assertIsNotNone(
                canonical,
                f'templates/shared-blocks/{name}.md has no '
                f'shared-block marker matching its filename',
            )

    def test_canonical_blocks_wrap_at_seventy_columns(self):
        # Prose in a block wraps at 70, because the block is pasted
        # into documents this repository does not control and a long
        # line is a diff nobody can read. Nothing else enforces it:
        # fork-safe-check reached 99 columns in a review round and no
        # check noticed. A table row is exempt -- GFM gives it no
        # continuation, so it is as wide as its cells.
        names = sorted(n for n in os.listdir(SHARED_BLOCKS_DIR)
                       if n.endswith('.md') and n != 'README.md')
        self.assertTrue(names)
        for name in names:
            path = os.path.join(SHARED_BLOCKS_DIR, name)
            with open(path, encoding='utf-8') as f:
                lines = f.read().splitlines()
            for number, line in enumerate(lines, start=1):
                if line.lstrip().startswith('|'):
                    continue
                with self.subTest(block=name, line=number):
                    self.assertLessEqual(
                        len(line), 70,
                        f'templates/shared-blocks/{name}:{number} is '
                        f'{len(line)} columns; rewrap it at 70')

    def test_canonical_blocks_use_no_em_dash(self):
        # The README's normalisation rule: blocks use ' -- '.
        names = sorted(n for n in os.listdir(SHARED_BLOCKS_DIR)
                       if n.endswith('.md') and n != 'README.md')
        self.assertTrue(names)
        for name in names:
            with self.subTest(block=name):
                with open(os.path.join(SHARED_BLOCKS_DIR, name),
                          encoding='utf-8') as f:
                    self.assertNotIn(
                        '\u2014', f.read(),
                        f'{name} has an em dash; use " -- "')

    def test_merge_process_template_is_documented(self):
        self.assertIn('templates/merge-process/', repo_text('README.md'))
        self.assertIn('## How drift is caught',
                      repo_text('templates', 'merge-process', 'README.md'))

    def _merge_process_names(self):
        names = sorted(n[:-3] for n in os.listdir(SHARED_BLOCKS_DIR)
                       if n.startswith('merge-process-') and n.endswith('.md'))
        self.assertTrue(names)
        return names

    #: The canonical version of each merge-process block that is past
    #: v1, so that a bump is a deliberate edit here rather than a
    #: silent one. `merge-process-injection-brief` reached v2 when
    #: `audit-range-rule` made the literal range it carried wrong for
    #: every adopter rather than only for the ones whose default
    #: branch is not `develop`.
    MERGE_PROCESS_VERSIONS = {'merge-process-injection-brief': 2}

    def test_merge_process_blocks_are_structurally_sound(self):
        # Exactly one block at its canonical version, named for its
        # file, headed by the do-not-edit notice naming its own path,
        # and free of commit SHAs: these files are pasted into
        # repositories this one does not control.
        self.assertLessEqual(
            set(self.MERGE_PROCESS_VERSIONS),
            set(self._merge_process_names()),
            'MERGE_PROCESS_VERSIONS names a block that does not exist')
        for name in self._merge_process_names():
            with self.subTest(block=name):
                blocks = shared_blocks.extract_shared_blocks(
                    repo_text('templates', 'shared-blocks', f'{name}.md'))
                self.assertEqual(1, len(blocks))
                expected = self.MERGE_PROCESS_VERSIONS.get(name, 1)
                self.assertEqual((name, expected), blocks[0][:2])
                body = blocks[0][2]
                self.assertIsNotNone(body)
                flat = ' '.join(body.split())
                self.assertIn('(shared block; do not edit', flat)
                self.assertIn(f'`templates/shared-blocks/{name}.md`):', flat)
                self.assertIsNone(COMMIT_SHA_RE.search(body))
                lines = body.splitlines()
                self.assertTrue(lines[0].startswith('Why ')
                                or '(shared block; do not edit' in
                                ' '.join(lines[:3]))
                notice_end = next(i for i, line in enumerate(lines)
                                  if line.endswith('):'))
                self.assertEqual(
                    '', lines[notice_end + 1],
                    f'{name}: blank line must follow the notice')

    def test_base_branch_wording_decisions_are_pinned(self):
        # No merge-process block names a branch: Wave 0 says 'the base
        # branch' whatever the repository calls it, and the injection
        # brief takes the range from the operator rather than spelling
        # one, because a range a sub-agent works out from a local
        # branch can be stale. The word is matched whole so that
        # 'shakenfist/development' does not count.
        wave0 = repo_text('templates', 'shared-blocks',
                          'merge-process-wave0-tooling.md')
        self.assertIn('the base branch', wave0)
        self.assertIsNone(re.search(r'\bdevelop\b', wave0))
        found = {}
        for name in self._merge_process_names():
            text = repo_text('templates', 'shared-blocks', f'{name}.md')
            hits = re.findall(r'.*\bdevelop\b.*', text)
            if hits:
                found[name] = hits
        self.assertEqual({}, found)
        brief = repo_text('templates', 'shared-blocks',
                          'merge-process-injection-brief.md')
        self.assertIn('the range the operator gives you', brief)
        self.assertIsNone(re.search(r'git diff', brief))

    #: Where the shared-blocks README's requirement list says which
    #: document must embed these blocks. The clause is sliced out
    #: between the end of the PLAN-TEMPLATE.md clause and its own, so
    #: a name that lands in the wrong clause fails here.
    CLAUSE_START = '`PLAN-TEMPLATE.md`;'
    CLAUSE_END = '`MERGE-TEMPLATE.md`;'

    def _merge_template_clause(self):
        flat = ' '.join(repo_text('templates', 'shared-blocks',
                                  'README.md').split())
        where = 'templates/shared-blocks/README.md'
        start = anchored(self, flat, self.CLAUSE_START, where)
        end = anchored(self, flat, self.CLAUSE_END, where, start)
        return flat[start + len(self.CLAUSE_START):end]

    def test_merge_process_blocks_are_required_in_merge_template_only(self):
        # Required in MERGE-TEMPLATE.md, and in neither plan document:
        # these blocks presuppose that runbook's step numbering, so a
        # PUSH-AUDIT.md or a plan told to embed one would be handed
        # prose citing Step 0. Asserting only the two plan lists, as
        # this did while nothing required the blocks, passes whatever
        # the merge-process list says, so the list the check reads and
        # the clause an adopter reads are both named.
        clause = self._merge_template_clause()
        for name in self._merge_process_names():
            with self.subTest(block=name):
                self.assertIn(name, MERGE_PROCESS_BLOCKS)
                self.assertIn(f'`{name}`', clause)
                self.assertNotIn(name, PUSH_AUDIT_BLOCKS)
                self.assertNotIn(name, PLAN_TEMPLATE_BLOCKS)

    def test_merge_process_blocks_are_listed_and_counted_in_both_readmes(self):
        names = self._merge_process_names()
        words = {12: 'twelve'}
        for readme in (('templates', 'merge-process', 'README.md'),
                       ('templates', 'shared-blocks', 'README.md')):
            text = repo_text(*readme)
            with self.subTest(readme='/'.join(readme)):
                for name in names:
                    self.assertIn(f'`{name}`', text)
                word = words.get(len(names))
                if word is None:
                    self.fail(f'{len(names)} blocks: add the spelled-out '
                              f'count to words and to both READMEs')
                self.assertIn(
                    word, text.lower(),
                    f'{"/".join(readme)} does not say "{word}" blocks')
                self.assertNotIn(
                    f'All {word} are `v1`', text,
                    f'{"/".join(readme)} claims a blanket version')
        shared = repo_text('templates', 'shared-blocks', 'README.md')
        for name, version in self.MERGE_PROCESS_VERSIONS.items():
            self.assertIn(f'`{name}` v{version}', shared)


class ForkSafeCheckBlockTest(unittest.TestCase):
    """The block's four conditions, and that the first two name the base branch.

    The block is a rubric a reader applies, so what a test can pin is
    that each condition is present and that conditions 1 and 2 do not
    say `develop`: a repository's default branch is not always that.
    The block is also required in `MERGE-TEMPLATE.md` now, and the
    README section carrying its provenance has to name the document
    requiring it: the last case below holds those two together, in
    both directions.
    """

    CONDITIONS = (
        'the tool and its entry point come from the base branch',
        'its configuration comes from the base branch',
        'reads the branch as *data*',
        'installs no dependency',
    )

    def setUp(self):
        content = repo_text('templates', 'shared-blocks',
                            'fork-safe-check.md')
        # The lower-level API, because load_canonical_block cannot say
        # the file holds exactly one block.
        self.blocks = shared_blocks.extract_shared_blocks(content)

    def block_text(self):
        self.assertEqual(1, len(self.blocks))
        text = self.blocks[0][2]
        self.assertIsNotNone(text)
        return text

    def test_parses_as_one_block_at_version_one(self):
        self.assertEqual(1, len(self.blocks))
        self.assertEqual('fork-safe-check', self.blocks[0][0])
        self.assertEqual(1, self.blocks[0][1])

    def test_markers_carry_no_commit_hash(self):
        # The text is copied verbatim into every adopting repository.
        # A SHA tripwire only: prose provenance (a pull request number,
        # a file citation) is left to review.
        self.assertIsNone(
            COMMIT_SHA_RE.search(self.block_text()),
            'provenance (commits, pins) belongs in the README entry, '
            'not between the block markers')

    def test_worked_pair_is_pinned(self):
        flat = ' '.join(self.block_text().split())
        for phrase in ('never import the module under test',
                       'chooses both the dependency set and the command'):
            self.assertIn(phrase, flat)

    def test_the_flake8_configuration_caveat_is_pinned(self):
        flat = ' '.join(self.block_text().split())
        self.assertIn('`--isolated`', flat)
        self.assertIn('`--config`', flat)

    def test_no_backticked_branch_name_in_the_body(self):
        self.assertNotIn('`develop`', self.block_text())

    def test_opens_with_the_do_not_edit_header(self):
        lines = self.block_text().splitlines()[1:]
        self.assertTrue(
            lines[0].startswith('Fork-safe check (shared block; '
                                'do not edit'), lines[0])
        self.assertIn('', lines, 'header must end with a blank line')
        blank = lines.index('')
        header = ' '.join(' '.join(lines[:blank]).split())
        self.assertTrue(
            header.endswith('`templates/shared-blocks/'
                            'fork-safe-check.md`):'), header)

    def test_names_all_four_conditions(self):
        flat = ' '.join(self.block_text().split())
        for phrase in self.CONDITIONS:
            self.assertIn(phrase, flat)

    def test_first_two_conditions_say_base_branch_not_develop(self):
        numbered = re.findall(r'^(\d+)\. (.*)$', self.block_text(),
                              re.MULTILINE)
        self.assertEqual(['1', '2', '3', '4'], [n for n, _ in numbered])
        for number, condition in numbered[:2]:
            self.assertIn('base branch', condition, f'condition {number}')
            self.assertNotIn('develop', condition, f'condition {number}')

    #: Every list a block can be required by, named by the document
    #: it is the list for. A fourth list is a fourth entry here: the
    #: README section is pinned against all of them, not against the
    #: two that existed when the block was written.
    REQUIREMENT_LISTS = (
        ('PUSH-AUDIT.md', PUSH_AUDIT_BLOCKS),
        ('PLAN-TEMPLATE.md', PLAN_TEMPLATE_BLOCKS),
        ('MERGE-TEMPLATE.md', MERGE_PROCESS_BLOCKS),
    )

    def test_not_yet_required_section_tracks_the_requirement_lists(self):
        """The README section says which document requires the block, or that none does.

        Bidirectional on purpose. While `fork-safe-check` is in no
        requirement list the README carries its *Blocks not yet
        required* section; once a list requires it that heading is a
        false statement about the fleet, and the section it headed --
        two hundred lines of provenance -- must be renamed rather than
        dropped, under a heading naming the document that requires it.
        """
        requiring = [document for document, names in self.REQUIREMENT_LISTS
                     if 'fork-safe-check' in names]
        readme = repo_text('templates', 'shared-blocks', 'README.md')
        where = 'templates/shared-blocks/README.md'
        not_yet = 'Blocks not yet required'
        self.assertEqual(
            bool(requiring), not_yet not in readme,
            f'fork-safe-check is required in '
            f'{", ".join(requiring) or "no document"}, so the README must '
            f'{"not " if requiring else ""}carry its "{not_yet}" section')
        start = anchored(self, readme,
                         not_yet if not requiring else 'Blocks required in',
                         where)
        end = readme.find('\n## ', start)
        section = readme[start:] if end == -1 else readme[start:end]
        self.assertIn('`fork-safe-check`', section)
        self.assertIn('merge-process', section)
        for document in requiring:
            self.assertIn(
                document, section,
                f'the section carrying the provenance does not say the '
                f'block is required in {document}')


class PlanStatusVocabularyBlockTest(unittest.TestCase):
    def test_canonical_block_lists_exactly_the_enforced_statuses(self):
        # The block is the wording repositories are handed and
        # PLAN_STATUSES is what the audit enforces. If they drift,
        # projects get told one thing and measured against another.
        canonical = load_canonical_block(
            'plan-status-vocabulary'
        )
        self.assertIsNotNone(canonical)
        _, text = canonical
        documented = re.findall(r'^- `([^`]+)`', text, re.MULTILINE)
        self.assertEqual(
            sorted(documented), sorted(PLAN_STATUSES)
        )

    def test_plan_templates_must_carry_the_block(self):
        self.assertIn(
            'plan-status-vocabulary', PLAN_TEMPLATE_BLOCKS
        )


class MergeProcessRequiredBlocksTest(unittest.TestCase):
    """The blocks the criterion requires, against the page adopters read.

    `templates/merge-process/README.md`'s table is what a repository is
    told to embed; `MERGE_PROCESS_BLOCKS` is what it is measured
    against. The table describes the twelve merge-process blocks and
    not `fork-safe-check`, which is the fork-safety rubric and is
    described in the shared-blocks README instead, so the criterion's
    list is that table plus it. Drift either way tells adopters one
    thing and measures them against another.
    """

    #: A row of the block table, which writes each name as a code span
    #: in its first cell.
    ROW_RE = re.compile(r'^\| `([a-z0-9-]+)` \|', re.MULTILINE)

    def table_names(self):
        names = self.ROW_RE.findall(
            repo_text('templates', 'merge-process', 'README.md'))
        self.assertTrue(names)
        return names

    def test_the_required_blocks_are_the_table_plus_fork_safe_check(self):
        # Compared as a list, so the order the constant claims to be in
        # is pinned too, and so a name added to either side alone fails.
        self.assertEqual(['fork-safe-check'] + self.table_names(),
                         list(MERGE_PROCESS_BLOCKS))

    def test_the_table_leaves_fork_safe_check_to_the_shared_blocks_readme(self):
        self.assertNotIn('fork-safe-check', self.table_names())


# The rules of plan-push-audit-phase that this repository reads by
# phrase, per the "a named constant and an assertion" rule in
# AGENTS.md. Each is the shortest fragment that cannot survive the
# rule being dropped: a reword should keep them, a retraction should
# not. Grep for this list before rewording the canonical block.
PUSH_AUDIT_BLOCK_RULES = {
    'where a table records it': '`Merged` column',
    'where prose records it': '`Merged:` line',
    'not in the status cell': '`Status` column keeps',
    'one commit is not a range': 'only ever enough when it is a merge commit',
    'complete plans are not reopened': 'not reopened to acquire',
    'the phases are audited together': 'taken together, not the last phase alone',
    'landings may be read one at a time': 'one pass per landing with the findings pooled',
    'landings may be read as a union': "the union of the landings' diffs",
    'landings are never read as one span': 'Never read it as one span',
    'no runbook still has a floor': 'at least the checklist below',
    'every landing has a recorded form': 'takes one of the forms above',
    'a bare range drops its first commit': '`A..B` excludes `A`',
    'the caret is explained where the forms are': 'Drop the caret and the first commit',
    'the floor reads a direct landing with a caret': 'range read as `<first>^..<last>`',
    'secrets enter no repository': 'No secret or token entered any repository',
    'private names stay private': 'more public than the one it came from',
    'unattended work reports failure': 'reports its own failure',
    'removals are checked by grep': 'with the greps stated',
    'publishing fails closed': 'fails closed',
}


# The rules of audit-range-rule, frozen by phrase for the reason
# PUSH_AUDIT_BLOCK_RULES is, per the "a named constant and an
# assertion" rule in AGENTS.md. Nothing mechanical reads a range: a
# reword that dropped the defaulted expansion, or the sentence saying
# why a bare variable reads nothing, would leave the block looking
# intact and every audit in fourteen repositories passing over an
# empty diff. Grep for this list before rewording the canonical block.
AUDIT_RANGE_RULE_RULES = {
    'fetch before the range is read': 'Fetch first',
    'the default range is three dots to HEAD':
        'default branch to `HEAD`, with three dots',
    'never a local branch': 'Never diff against a local branch',
    'the default lives inside the expansion':
        '`"${AUDIT_RANGE:-origin/<default-branch>...HEAD}"`',
    'a bare variable diffs the working tree':
        'comparing the working tree with the index',
    'and so reads nothing': 'every check passes over nothing',
    'landed work is outside the default range':
        'already landed is outside the default range',
    'a merge is read against its first parent':
        '`<sha>^1..<sha>` for a merge',
    'a direct landing keeps the caret':
        '`<first>^..<last>` for commits that landed directly',
    'several landings are pooled or unioned':
        'pool the findings, or read the union',
    'landings are never read as one span': 'Never use one span',
    'a sub-agent inherits no range':
        "A sub-agent's shell inherits nothing",
    'a reviewer is handed the range or a patch':
        'the resolved range, or a patch file made from it',
    'including a brief another document names':
        'another document sends a reviewer to a brief',
    'every review reports its totals':
        'reports the insertions and deletions it read',
    'an empty diff is not a pass':
        'was not audited, not that it passed',
}


# The wording v6 of plan-push-audit-phase retired. The block used to
# send a plan's last phase at the accumulated diff of the whole plan
# against the default branch; once the phases have merged that diff is
# empty, so v6 reads the recorded landings instead. The phrase outlives
# the block in the prose beside it, which no criterion compares with
# anything: two live plans still carried it a version later, and a
# third described a plan with no phases as having no accumulated diff
# to audit. A plan that needs to say what the block used to ask for
# names the version rather than reusing the phrase.
RETIRED_RANGE_WORDING = re.compile(r'accumulated(?:\s+\S+)?\s+diff')


# The rules of plan-file-conventions, frozen by phrase for the same
# reason PUSH_AUDIT_BLOCK_RULES is: nothing mechanical reads a plan's
# Execution table, so a revision that shortens one of these away
# would first be noticed by a planner who could not tell which form
# of plan was allowed. Grep for this list before rewording the block.
PLAN_FILE_CONVENTION_RULES = {
    'plans live in docs/plans': 'All planning documents live in `docs/plans/`',
    'a phase may be a file or a section':
        'either in a file of its own or as a prose section',
    'both forms are allowed': 'Both are allowed',
    'phase files are named for the plan': '-phase-NN-descriptive',
    'every phase is in one table': 'tracks every phase, in order, in one',
    'merged is last and the audit is last': 'the push audit is the last row',
    'the plan column goes with the files': 'absent with sections',
    'prose records a merged line': "`Merged:` line in that phase's own",
    'one commit per logical change': 'One commit per logical change',
}


class PlanFileConventionsBlockTest(unittest.TestCase):
    """The canonical block is the only statement of what shape a plan takes.

    v2 described one plan file per phase and an Execution table with a
    `Plan` column, while `plan-push-audit-phase` assumed phases could
    also be prose sections with a `Merged:` line and
    `plan-phase-landing` spoke only of a `Merged` cell. A planner
    could not tell from the blocks whether the prose form was allowed
    -- and it is the form this repository uses, in every one of its
    plans (#310). v3 says so. These phrases are what a retraction
    cannot survive.
    """

    def test_canonical_block_still_states_each_rule(self):
        canonical = load_canonical_block('plan-file-conventions')
        self.assertIsNotNone(canonical)
        _, text = canonical
        # Collapsed first, for the reason PushAuditPhaseBlockTest
        # gives: a reflow that changes no meaning must not fail.
        flat = ' '.join(text.split())
        for rule, phrase in PLAN_FILE_CONVENTION_RULES.items():
            with self.subTest(rule=rule):
                self.assertIn(phrase, flat)

    def test_both_table_shapes_are_shown(self):
        # Saying the column is optional and showing one table leaves
        # the reader to imagine the other, which is what v2 did with
        # the prose form. Both headers appear as examples.
        canonical = load_canonical_block('plan-file-conventions')
        self.assertIsNotNone(canonical)
        _, text = canonical
        self.assertIn('| Phase | Plan | Status | Merged |', text)
        self.assertIn('| Phase | Status | Merged |', text)

    def test_the_second_table_is_introduced_as_an_alternative(self):
        """Two tables and no sentence between them read as two tables.

        The block says the `Plan` column is "present with phase files
        and absent with sections" and then printed both shapes back to
        back, which a planner reading it cold can take as two tables a
        plan carries rather than two it chooses between -- the
        ambiguity v3 exists to remove, one paragraph along. Asserted
        on the text *between* the two headers, because a lead-in
        anywhere else does not do the job, and the wording is embedded
        verbatim in thirteen plans: clarifying it after the fact costs
        a v4 and another sweep.
        """
        canonical = load_canonical_block('plan-file-conventions')
        self.assertIsNotNone(canonical)
        _, text = canonical
        first = text.index('| Phase | Plan | Status | Merged |')
        second = text.index('| Phase | Status | Merged |', first)
        between = ' '.join(text[first:second].split())
        self.assertIn('Or, where the phases are sections', between)

    def test_plan_templates_must_carry_the_block(self):
        self.assertIn('plan-file-conventions', PLAN_TEMPLATE_BLOCKS)


# The rules of plan-phase-landing, frozen by phrase like its two
# siblings. The carrier rule is the one a plan is most tempted to
# reason around in prose, which is what #163 was: a plan argued the
# carve-out outside the conditions the block stated, and nothing
# mechanical could tell that case from the sanctioned one.
PLAN_PHASE_LANDING_RULES = {
    'a phase closes out in the next phase':
        'closed out in the first commit of the next phase',
    'the last phase closes itself out': 'The last phase closes itself out',
    'the carrier is whatever lands after':
        "lands *after* the audit phase's own",
    'a clean audit leaves no carrier':
        'the audit finds nothing, nothing follows the audit phase',
    'findings landing first leaves no carrier':
        'still in review, nothing follows it either',
    'the inverted ordering is the common one':
        'the common ordering rather than the exception',
    'findings pull requests are named instead':
        'names their pull requests in the row',
    'only the audit row may omit the cell':
        'only row permitted to omit the cell',
    'reviews are not pruned on a code branch':
        'is not pruned or regenerated in a pull request',
    'a review session is the exception': 'A review session is the exception',
}


def anchored(case, text, anchor, where, start=0):
    """The offset of anchor in text, asserted rather than assumed.

    AGENTS.md asks that any parse of a document by phrase gets "a
    named constant and a guard, not a bare `split()`". A bare
    `str.index` is the same hazard one layer down: a reworded heading
    or bullet raises ValueError out of the middle of a test body,
    where what a reader needs is the sentence that moved.
    """
    found = text.find(anchor, start)
    case.assertNotEqual(
        -1, found,
        f'{where} no longer carries {anchor!r}; this test slices on that '
        f'phrase, so reword the test with the document')
    return found


class PlanPhaseLandingBlockTest(unittest.TestCase):
    """The block decides when the push-audit row may omit its Merged cell.

    v1 granted that only where the audit found nothing, and assumed
    the findings pull request lands after the audit phase merges so it
    can carry the cell. One plan's push audit inverted the
    ordering -- both findings pull requests landed while the audit
    phase was still in review -- which left the last row Complete with
    an empty cell and no carrier, and the carve-out had to be argued
    in prose outside the conditions the block stated. Nothing
    mechanical separates the two cases: plan-audit-phase and
    plan-index pass either way (#163). v2 states the rule as a test
    instead, and these phrases are what a retraction cannot survive.
    """

    #: The sentences the carve-out passage is cut at. Named so a
    #: reword of the block fails saying which one moved.
    CARVE_OUT_START = 'The last phase closes itself out'
    CARVE_OUT_END = '`REVIEWS.md` is not pruned'

    def test_canonical_block_still_states_each_rule(self):
        canonical = load_canonical_block('plan-phase-landing')
        self.assertIsNotNone(canonical)
        _, text = canonical
        # Collapsed first, for the reason PushAuditPhaseBlockTest
        # gives: a reflow that changes no meaning must not fail.
        flat = ' '.join(text.split())
        for rule, phrase in PLAN_PHASE_LANDING_RULES.items():
            with self.subTest(rule=rule):
                self.assertIn(phrase, flat)

    def test_the_carve_out_is_not_stated_as_a_clean_audit_alone(self):
        # The specific regression: a later edit that tidies the two
        # orderings back into one sentence about finding nothing
        # restores the gap, and would keep every phrase above that
        # concerns the clean case. The block has to name both.
        canonical = load_canonical_block('plan-phase-landing')
        self.assertIsNotNone(canonical)
        _, text = canonical
        flat = ' '.join(text.split())
        start = anchored(self, flat, self.CARVE_OUT_START, 'the block')
        end = anchored(self, flat, self.CARVE_OUT_END, 'the block', start)
        passage = flat[start:end]
        self.assertIn('Two orderings leave no carrier', passage)

    def test_plan_templates_must_carry_the_block(self):
        self.assertIn('plan-phase-landing', PLAN_TEMPLATE_BLOCKS)


# Phrases chosen to be the rule itself rather than its example: the
# brief that produced v2 named a file the run stamps, so what must
# survive a reflow is the file-it-tests, quiet-when-idle and
# whole-file-masking rules, not the timestamp illustration.
SUBAGENT_STEP_GUIDANCE_RULES = {
    'a verification step names the files it tests':
        'name each file it tests',
    'each file must be quiet when the work did nothing':
        'why that file is quiet when the work did nothing',
    'a file the run rewrites cannot signal no change':
        'can never report "nothing moved" as a whole file',
    'excluding the volatile part keeps the file in the test':
        'only if the brief says which part of it is excluded',
}


class SubagentStepGuidanceBlockTest(unittest.TestCase):
    """v2 of the block stops a verification step testing a file the run rewrites.

    A brief's did-anything-change check read a file the run itself
    stamps, so it passed whether or not the work happened. The block
    holds the rule; docs/audits/plan-template.md restates it, and
    both are pinned so neither can revert to v1 with the suite green.
    """

    SPEC_ANCHOR = '**`subagent-step-guidance`**'
    SPEC_NEXT_BULLET = '**`subagent-model-roster`**'

    def test_canonical_block_still_states_each_rule(self):
        canonical = load_canonical_block('subagent-step-guidance')
        self.assertIsNotNone(canonical)
        _, text = canonical
        flat = ' '.join(text.split())
        for rule, phrase in SUBAGENT_STEP_GUIDANCE_RULES.items():
            with self.subTest(rule=rule):
                self.assertIn(phrase, flat)

    def test_audit_spec_restates_the_rule(self):
        spec = ' '.join(repo_text('docs', 'audits',
                                  'plan-template.md').split())
        start = anchored(self, spec, self.SPEC_ANCHOR,
                         'docs/audits/plan-template.md')
        end = anchored(self, spec, self.SPEC_NEXT_BULLET,
                       'docs/audits/plan-template.md', start + 1)
        passage = spec[start:end]
        for phrase in ('names the files it tests',
                       'quiet when the work did nothing',
                       'did-anything-change test',
                       'which part of it is excluded'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, passage)


class SharedBlocksReadmeExceptionTest(unittest.TestCase):
    """The blocks README summarises two exceptions, so each must carry its condition.

    templates/shared-blocks/README.md tells a reader to read
    `plan-phase-landing` with `plan-push-audit-phase` and says the
    first lets the push-audit phase record no `Merged` cell. The README
    stated the exception without any condition, which is the shape of
    error a summary makes (#310), and it is not a block, so nothing
    compared it with anything.

    The condition asserted here is the rule and not one of its cases.
    The first fix for #310 named the audit-found-nothing ordering,
    which `plan-phase-landing` v2 then made the narrower half: two
    orderings leave no carrier, and the one v2 calls common is the
    other one. A test pinned to a case freezes the summary at whatever
    the block said when it was written, so this asserts the carrier
    test the block states -- a pull request landing after the audit
    phase's own -- and that both orderings are named.

    The README's other exception, that a plan may sweep the fleet
    rather than wait, is guarded separately by
    `test_the_sweep_exception_is_stated_once_with_its_conditions`.
    """

    #: Where the README's summary of the exception begins, and how
    #: much of it the condition has to sit inside.
    SUMMARY_ANCHOR = 'Read `plan-phase-landing` together with'
    SUMMARY_CHARS = 800

    #: The README's second exception (a plan that sweeps the fleet
    #: rather than waiting for the scheduled run): the paragraph runs
    #: from the anchor to the next heading, and the conditions must
    #: sit inside it.
    SWEEP_ANCHOR = 'Nothing sweeps the fleet afterwards'
    SWEEP_END = '## Blocks required in MERGE-TEMPLATE.md'
    SWEEP_CLAUSE = 'A plan may sweep rather than wait'

    def test_the_merged_cell_exception_states_its_condition(self):
        readme = repo_text('templates', 'shared-blocks', 'README.md')
        flat = ' '.join(readme.split())
        start = anchored(self, flat, self.SUMMARY_ANCHOR,
                         'templates/shared-blocks/README.md')
        passage = flat[start:start + self.SUMMARY_CHARS]
        self.assertIn('lands *after* the audit phase', passage)
        self.assertIn('audit found nothing', passage)
        self.assertIn('while the audit phase was still in review', passage)

    def test_the_sweep_exception_is_stated_once_with_its_conditions(self):
        readme = repo_text('templates', 'shared-blocks', 'README.md')
        flat = ' '.join(readme.split())
        self.assertEqual(
            1, flat.count(self.SWEEP_ANCHOR),
            f'templates/shared-blocks/README.md must state {self.SWEEP_ANCHOR!r} exactly once')
        self.assertEqual(
            1, flat.count(self.SWEEP_CLAUSE),
            f'templates/shared-blocks/README.md must state {self.SWEEP_CLAUSE!r} exactly once')
        start = anchored(self, flat, self.SWEEP_ANCHOR,
                         'templates/shared-blocks/README.md')
        end = anchored(self, flat, self.SWEEP_END,
                       'templates/shared-blocks/README.md', start + 1)
        passage = flat[start:end]
        self.assertIn(self.SWEEP_CLAUSE, passage)
        self.assertIn("receiving repository's own `PUSH-AUDIT.md`", passage)
        self.assertIn('checklist in `plan-push-audit-phase` is not', passage)
        self.assertIn('already non-compliant on the next run', passage)
        self.assertIn('before it merges', passage)

    def test_the_condition_is_the_one_the_block_states(self):
        """The summary's carrier test is the block's, not a paraphrase.

        The README is a summary of `plan-phase-landing`, so the thing
        that makes it wrong is the block moving underneath it. Pinning
        both to the same phrase means a v3 that rewords the carrier
        test fails here rather than leaving the summary quietly
        describing v2.
        """
        canonical = load_canonical_block('plan-phase-landing')
        self.assertIsNotNone(canonical)
        _, block = canonical
        block_flat = ' '.join(block.split())
        self.assertIn('lands *after* the audit phase', block_flat)
        self.assertIn('Two orderings leave no carrier', block_flat)


class PushAuditPhaseBlockTest(unittest.TestCase):
    """The canonical block is the only statement of where a phase's
    landing commit is recorded, and of what counts as a range.

    Nothing mechanical reads a plan's Execution table, so if a later
    revision renames the column or shortens away one of these rules,
    the first thing to notice would be a sweep already halfway
    through thirty-six plans. That the block is required of every
    PLAN-TEMPLATE.md is asserted by PlanTemplateTest, which owns that
    invariant.
    """

    #: The clause the carve-out is cut to, named for the same reason.
    CARVE_OUT_START = 'a plan that is already'
    CARVE_OUT_END = 'is not reopened to acquire'

    def test_canonical_block_still_states_each_rule(self):
        canonical = load_canonical_block(
            'plan-push-audit-phase'
        )
        self.assertIsNotNone(canonical)
        _, text = canonical
        # Collapse whitespace first. These are prose wrapped at
        # seventy columns, so matching raw text would fail on a
        # reflow that changed no meaning -- and a test that fails on
        # cosmetic reflow teaches people to edit the test, which is
        # the reflex this tripwire exists to prevent.
        flat = ' '.join(text.split())
        for rule, phrase in PUSH_AUDIT_BLOCK_RULES.items():
            with self.subTest(rule=rule):
                self.assertIn(phrase, flat)

    def test_carve_out_names_every_terminal_status(self):
        # PUSH_AUDIT_BLOCK_RULES freezes the carve-out by the phrase
        # 'not reopened to acquire', which survives an edit that drops
        # Abandoned and Superseded back out of the sentence -- the
        # exact drift v3 was cut to close, when the check carved out
        # all three while the block said Complete alone. Held the way
        # plan-status-vocabulary is held to PLAN_STATUSES: the block
        # is the wording repositories are handed,
        # PLAN_TERMINAL_STATUSES is what the audit exempts, and if
        # they drift a project is told one thing and measured against
        # another.
        canonical = load_canonical_block(
            'plan-push-audit-phase'
        )
        self.assertIsNotNone(canonical)
        _, text = canonical
        flat = ' '.join(text.split())
        # Only the carve-out clause, not the block at large. The first
        # bullet says Complete twice and the trailing clause is about
        # a plan finishing before its own audit runs, so matching the
        # whole block would pass on that second mention alone.
        start = anchored(self, flat, self.CARVE_OUT_START, 'the block')
        end = anchored(self, flat, self.CARVE_OUT_END, 'the block', start)
        carve_out = flat[start:end]
        for status in plan_index.PLAN_TERMINAL_STATUSES:
            with self.subTest(status=status):
                self.assertIn(f'`{status}`', carve_out)


class AuditRangeRuleBlockTest(unittest.TestCase):
    """The canonical block is the only statement of what range an audit reads.

    Both mistakes it names look like a clean result rather than a
    failure -- a stale local branch quietly widens the diff, and a
    range over work that has already merged is empty -- so a retraction
    here is not noticed by the audit it breaks. That the block is
    required of every `PUSH-AUDIT.md` is asserted by PushAuditTest,
    which owns that invariant; this owns the wording.
    """

    def test_canonical_block_still_states_each_rule(self):
        canonical = load_canonical_block('audit-range-rule')
        self.assertIsNotNone(canonical)
        _, text = canonical
        # Collapsed first, for the reason PushAuditPhaseBlockTest
        # gives: a tripwire that fails on a cosmetic reflow teaches
        # people to edit the tripwire.
        flat = ' '.join(text.split())
        for rule, phrase in AUDIT_RANGE_RULE_RULES.items():
            with self.subTest(rule=rule):
                self.assertIn(phrase, flat)

    def test_the_block_names_no_default_branch(self):
        # The fleet runs both main and develop, so the block carries a
        # placeholder and the branch is spelled out in the commands
        # around it. A block that named one would be wrong for half the
        # repositories and byte-identical in all of them.
        canonical = load_canonical_block('audit-range-rule')
        self.assertIsNotNone(canonical)
        _, text = canonical
        flat = ' '.join(text.split())
        self.assertIn('origin/<default-branch>...HEAD', flat)
        self.assertNotIn('origin/main', flat)
        self.assertNotIn('origin/develop', flat)


class PlanRunbookParagraphTest(unittest.TestCase):
    """The per-repository paragraph beside the block, kept in step.

    `plan-shared-blocks` closes the blind spot where a live plan
    carries a stale copy of a *block*. The paragraph immediately after
    the `plan-push-audit-phase` block is not a block -- it is each
    repository's own account of its runbook -- so no criterion can
    compare it with anything, and thirteen plans here went on saying
    `PUSH-AUDIT.md`'s diff commands were written against a bare
    `main...HEAD` for as long as it took somebody to read one. That is
    the same failure one layer out, and the thing a planner is misled
    by is the same: a range that silently audits nothing.

    So the claim is checked against the runbook rather than against a
    fixed wording. Where `PUSH-AUDIT.md` takes its range from
    `AUDIT_RANGE`, a plan that describes the range at all has to say
    so; how it says it is its own business, which is why this asserts
    the variable's name and not a sentence.

    Every plan in `docs/plans/`, not the live ones. The criterion
    carves terminal plans out because a *version bump* would otherwise
    sweep every plan every repository has ever closed, every time, and
    that sweep is prose. This is not a version: it is one false
    sentence about this repository's own runbook, wrong in a finished
    plan exactly as it is in a live one, and fixed once. Binding only
    the live plans left six terminal files saying it -- with their
    block bumped to v5 beside the paragraph that contradicted v5 --
    and nothing to notice.

    The presence assertion carves the other way, live plans only: a
    closed plan that never carried the paragraph is not reopened to
    acquire one, the carve-out `plan-push-audit-phase` itself states.
    """

    #: The paragraph's opening, which is template text and so is the
    #: one part every copy shares.
    OPENING = '**In this repository.** `PUSH-AUDIT.md`'

    def _plans(self):
        """Every master plan file in docs/plans/, by name.

        The directory rather than the index, because a plan the index
        does not link still carries the paragraph and still misleads
        whoever opens it; an unindexed plan is `plan-index`'s finding
        under its own title, not a reason to stop reading the file.
        """
        plans_dir = os.path.join(REPO_ROOT, 'docs', 'plans')
        found = []
        for name in sorted(os.listdir(plans_dir)):
            if not name.startswith('PLAN-') or not name.endswith('.md'):
                continue
            found.append((name, os.path.join(plans_dir, name)))
        self.assertTrue(found, 'no plan files found in docs/plans/')
        return found

    def _live_plans(self):
        """Every live plan the index links, by name, with its content.

        The index rather than the directory, because liveness is the
        index's `Status` column and nothing in a plan file states it.
        A plan the index does not link is `plan-index`'s finding under
        its own title, which is why a target that does not resolve is
        skipped here rather than failed.
        """
        repo = Repo(REPO_ROOT, 'development')
        plans_dir = repo.join(os.path.dirname(plan_index.PLAN_INDEX_PATH))
        paths = plan_files.plan_file_paths(plans_dir)
        index = repo_text(plan_index.PLAN_INDEX_PATH)
        found = []
        for name, target, status in plan_index.plan_index_entries(index):
            # No status is not a live status: counting it would let an
            # index whose Status column stopped parsing pass.
            if status is None or plan_index.plan_status_is_terminal(status):
                continue
            path = plan_files.plan_index_target_path(
                repo, plans_dir, target, name, paths)
            if path is None:
                continue
            found.append((name, repo_text(repo.relative(path))))
        self.assertTrue(
            found,
            'no live plan was found through '
            f'{plan_index.PLAN_INDEX_PATH}; do its statuses still parse?')
        return found

    def test_the_runbook_takes_its_range_from_the_variable(self):
        # The premise the assertion below rests on. Were the runbook
        # to go back to a literal range, that test would be demanding
        # the wrong thing of every plan rather than failing here.
        runbook = repo_text('PUSH-AUDIT.md')
        self.assertIn('AUDIT_RANGE', runbook)

    def test_every_plan_describes_the_runbook_s_range_correctly(self):
        stale = []
        for name, path in self._plans():
            with open(path) as f:
                content = f.read()
            if self.OPENING not in content:
                continue
            start = content.index(self.OPENING)
            end = content.find('\n\n', start)
            paragraph = content[start:end if end != -1 else len(content)]
            if 'AUDIT_RANGE' not in paragraph:
                stale.append(f'{name}: {" ".join(paragraph.split())[:120]}')
        self.assertEqual(
            [], stale,
            'a plan describes PUSH-AUDIT.md\'s diff range without naming '
            'AUDIT_RANGE, so a planner reading it would not learn to set '
            'the variable for an already-landed phase: '
            + '; '.join(stale))

    def test_every_live_plan_with_the_block_carries_the_paragraph(self):
        # Keyed on the block: a plan with no phases carries neither.
        # Live plans only, because a closed plan is not reopened to
        # acquire the paragraph (see the class docstring).
        examined = []
        missing = []
        unclosed = []
        for name, content in self._live_plans():
            offset = 0
            for block, _version, text in shared_blocks.extract_shared_blocks(
                    content):
                if block != 'plan-push-audit-phase':
                    continue
                examined.append(name)
                # extract_shared_blocks pairs a begin marker with its
                # own end marker and returns None where the block never
                # closes, rather than borrowing the next block's.
                # Scanning for the marker by hand finds that next one
                # instead and reports a missing paragraph, which sends
                # the reader after prose that is already there.
                if text is None:
                    unclosed.append(name)
                    continue
                offset = content.find(text, offset) + len(text)
                after = content[offset:].lstrip('\n')
                if not after.startswith(self.OPENING):
                    missing.append(name)
        self.assertTrue(
            examined,
            'no live plan with a plan-push-audit-phase block was found '
            f'through {plan_index.PLAN_INDEX_PATH}; do its statuses still parse?')
        self.assertEqual(
            [], unclosed,
            'live plans whose plan-push-audit-phase block never closes, '
            f'so where its paragraph should start cannot be read; each '
            f'wants a {shared_blocks.SHARED_BLOCK_END} of its own before '
            'the next block begins: ' + ', '.join(unclosed))
        self.assertEqual(
            [], missing,
            f'live plans without the "{self.OPENING}" paragraph directly '
            'after their plan-push-audit-phase block: ' + ', '.join(missing))

    def test_no_live_plan_calls_the_range_an_accumulated_diff(self):
        # The item above keeps the paragraph in step with the runbook;
        # this keeps the rest of a live plan's prose in step with the
        # block. Flattened first: plans wrap at seventy columns, so the
        # phrase straddles a line break as often as not.
        stale = []
        for name, content in self._live_plans():
            flat = ' '.join(content.split())
            for match in RETIRED_RANGE_WORDING.finditer(flat):
                start = max(0, match.start() - 60)
                stale.append(f'{name}: ...{flat[start:match.end() + 20]}...')
        self.assertEqual(
            [], stale,
            "a live plan describes the push-audit phase's range in the "
            'wording plan-push-audit-phase v6 retired; that phase reads '
            'the recorded landings, pooled or unioned: ' + '; '.join(stale))


if __name__ == '__main__':
    unittest.main()
