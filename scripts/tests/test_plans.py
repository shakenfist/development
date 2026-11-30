#!/usr/bin/env python3

"""Tests for audit/checks/plans.py.

Run with: python3 scripts/tests/test_plans.py
"""

# audit-ok: plan-reference-file
#
# The PLAN- paths below are fixtures, not pointers. These
# criteria are tested by naming plans that do not resolve,
# so the marker belongs to the file rather than to any one
# line of it.
#
# audit-ok: phase-reference-file
#
# Likewise the phase, decision and step numbers: these suites
# are made of plan-shaped fixtures, and their docstrings cite
# real plans as the shapes those fixtures copy.

import locale
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plans  # noqa: E402
from audit.text import shared_blocks  # noqa: E402
from audit.repo import READ_MAX_BYTES, Repo  # noqa: E402
from tests.base import (  # noqa: E402
    REPO_ROOT, CheckTestCase, FixtureRepo, repo_text,
)


PLAN_STATUSES = plans.PLAN_STATUSES
PLAN_TEMPLATE_BLOCKS = plans.PLAN_TEMPLATE_BLOCKS
PUSH_AUDIT_BLOCKS = plans.PUSH_AUDIT_BLOCKS
SHARED_BLOCKS_DIR = shared_blocks.SHARED_BLOCKS_DIR
load_canonical_block = shared_blocks.load_canonical_block


class PlanPhaseReferencesTest(CheckTestCase):
    check_class = plans.PlanPhaseReferences

    def _check(self, files, props=None):
        """files maps repo-relative paths to content.

        A fresh fixture per call, via CheckTestCase.fresh_fixture,
        because the excludes case runs the check twice in one method and
        the marker-prose case runs it once per spelling, and files
        written by an earlier call would otherwise still be on disk.
        """
        self.fresh_fixture()
        self.fixture.write_all(files)
        return self.check(**(props or {}))

    def test_not_applicable_without_readme_or_docs(self):
        self.assert_skip(self._check({}))

    def test_clean_docs_pass(self):
        result = self._check({
            'README.md': '# Project\n\nA pitch.\n',
            'docs/usage.md': 'The frobnicator frobs on demand.\n',
        })
        self.assert_pass(result)

    def test_phase_reference_in_docs_fails_with_location(self):
        result = self._check({
            'docs/usage.md': (
                'Frobbing.\n\n'
                'Frobnication was implemented in phase 5.\n'
            ),
        })
        self.assert_fail(result, containing='docs/usage.md:3')

    def test_phase_reference_in_readme_fails(self):
        result = self._check({
            'README.md': 'Since Phase 3, frobbing is default.\n',
        })
        self.assert_fail(result, containing='README.md:1')

    def test_a_lettered_sub_phase_fails(self):
        # The letter after the digits defeated the word boundary the
        # pattern ends in, so `phase 3d` and `phase 6a` went unseen.
        result = self._check({
            'docs/usage.md': (
                'Since phase 3d the headroom is exact.\n'
                'Before phase 6a it deferred.\n'
                'Phase 12ab rewrote it.\n'
            ),
        })
        self.assert_fail(result, containing='3 plan phase reference(s)')
        for line in (1, 2, 3):
            self.assertIn(f'docs/usage.md:{line}', result['details'])

    def test_a_phase_number_run_into_a_word_passes(self):
        # The word boundary still ends the shape, so an identifier
        # that merely starts like a sub-phase is not one.
        result = self._check({
            'docs/usage.md': 'The phase 3d_old value is kept.\n',
        })
        self.assert_pass(result)

    def test_generated_compliance_block_is_not_scanned(self):
        """A harvested detail must not fail this repository's own audit.

        The compliance tables on docs/audits/compliance.md are written
        by audit-update-docs.py from detail strings collected in other
        repositories, and rendered as bare prose. The plan-index check
        quotes an offending status cell verbatim, and the canonical
        example of one is 'Complete (phases 1-5 and 2b, 2026-08-15)'.
        Once the audits tree moved under docs/ those files entered this
        check's scope, so without the exclusion the bot writes that
        phrase into docs/audits/plan-index.md on one run and this
        repository fails its own audit the next, having committed
        nothing.
        """
        result = self._check({
            'docs/audits/plan-index.md': (
                '# Audit: plan index\n'
                '\n'
                '<!-- consistency-audit:begin -->\n'
                '| Project | Status |\n'
                '|---------|--------|\n'
                '| ryll | FAIL |\n'
                '\n'
                'Details for non-compliant projects:\n'
                '\n'
                '- ryll: 1 plan has a freeform status cell '
                '(PLAN-x.md ("Complete (phases 1-5 and 2b, '
                '2026-08-15): shipped"))\n'
                '<!-- consistency-audit:end -->\n'
            ),
        })
        self.assert_pass(result)

    def test_prose_naming_the_markers_exempts_nothing(self):
        """Naming a marker in prose must not exempt anything.

        The first version of this exclusion matched
        'consistency-audit:begin' as a bare substring, so a sentence
        describing the markers triggered it. Documents that write the
        pair as one token -- '<!-- consistency-audit:begin/end -->' --
        matched the begin and never the end, blanking the rest of the
        file: 148 of 309 lines of one plan and 96 of 159 of another
        silently left docs-external-links. Both spellings below are
        taken from the real files that did it.
        """
        for prose in (
            'The `<!-- consistency-audit:begin/end -->` marker block so',
            'empty `<!-- consistency-audit:begin/end -->` block. Pairs with',
            'rewrites the table between the `<!-- consistency-audit:begin',
        ):
            result = self._check({
                'docs/notes.md': (
                    '# Notes\n'
                    '\n'
                    + prose + '\n'
                    '\n'
                    'This was wired up in phase 6.\n'
                ),
            })
            self.assertEqual(
                result['status'], 'fail',
                f'prose naming the markers exempted the rest of the '
                f'file: {prose!r}',
            )
            self.assertIn('docs/notes.md:5', result['details'])

    def test_prose_naming_both_markers_exempts_nothing_between_them(self):
        """Exact whole-line matching, pinned by the case that needs it.

        This is the one the substring test really got wrong and that
        the unterminated case cannot prove: docs/consistency-audits.md
        names the begin marker on one line and the end marker two
        lines later while explaining them, so a substring test found a
        matched pair and blanked the prose between. Only a whole-line
        match in the exact spelling audit-update-docs.py emits
        distinguishes that from a real block.
        """
        result = self._check({
            'docs/notes.md': (
                '# Notes\n'
                '\n'
                'audit-update-docs.py rewrites the table between the\n'
                '`<!-- consistency-audit:begin -->` and\n'
                'This part was wired up in phase 6.\n'
                '`<!-- consistency-audit:end -->` markers.\n'
            ),
        })
        self.assertEqual(
            result['status'], 'fail',
            'prose naming both markers exempted the lines between them',
        )
        self.assertIn('docs/notes.md:5', result['details'])

    def test_prose_naming_a_marker_does_not_open_a_real_block(self):
        """Prose and a real table in one file is the shape that bites.

        The earlier tests here put prose naming the markers in a file
        with no real block, so nothing could ever close what the prose
        loosely opened and the exemption stayed empty. A spec page that
        both explains the markers and carries a table has a real end
        marker further down, which closes the block the prose opened --
        blanking every line between the sentence and the table. That is
        a larger and more plausible exemption than the one measured in
        the plan files, and it is invisible in exactly the same way.
        """
        result = self._check({
            'docs/audits/plan-index.md': (
                '# Audit: plan index\n'
                '\n'
                'The `<!-- consistency-audit:begin -->` marker opens '
                'the table.\n'
                '\n'
                'This was wired up in phase 6.\n'
                '\n'
                '<!-- consistency-audit:begin -->\n'
                '| ryll | PASS |\n'
                '<!-- consistency-audit:end -->\n'
            ),
        })
        self.assertEqual(
            result['status'], 'fail',
            'prose naming the begin marker was closed by the real end '
            'marker further down, exempting everything between',
        )
        self.assertIn('docs/audits/plan-index.md:5', result['details'])

    def test_an_unterminated_block_exempts_nothing(self):
        # Failing towards more scanning: a hidden exemption is
        # invisible, a false positive is not.
        result = self._check({
            'docs/notes.md': (
                '<!-- consistency-audit:begin -->\n'
                'Wired up in phase 6.\n'
            ),
        })
        self.assert_fail(result, containing='docs/notes.md:2')

    def test_a_phase_reference_after_a_generated_block_still_fails(self):
        # The exclusion must end at the end marker, and must not shift
        # the reported line numbers: blanked lines are kept, not
        # dropped. Without both, this is a hole rather than a filter.
        result = self._check({
            'docs/audits/plan-index.md': (
                '# Audit: plan index\n'
                '\n'
                '<!-- consistency-audit:begin -->\n'
                '- ryll: shipped in phase 4\n'
                '<!-- consistency-audit:end -->\n'
                '\n'
                'This was wired up in phase 6.\n'
            ),
        })
        self.assert_fail(result, containing='docs/audits/plan-index.md:7')

    def test_markers_shown_inside_a_fence_do_not_open_a_block(self):
        # The same hazard as the docs-external-links case, and worth
        # pinning per caller: each one runs its own fence pass, and
        # both ran it after blanking. A closing fence blanked from
        # between a marker pair leaves the fence open for the rest of
        # the file, so the phase reference below escapes.
        result = self._check({
            'docs/audits/README.md': (
                '# Audit index\n'
                '\n'
                '```markdown\n'
                '<!-- consistency-audit:begin -->\n'
                '```\n'
                '<!-- consistency-audit:end -->\n'
                '\n'
                'This was wired up in phase 6.\n'
            ),
        })
        self.assertEqual(
            result['status'], 'fail',
            'a fence delimiter blanked from inside a marker pair left '
            'the rest of the file unscanned',
        )
        self.assertIn('docs/audits/README.md:8', result['details'])

    def test_plural_phases_fails(self):
        result = self._check({
            'docs/usage.md': 'Delivered across phases 2 and 3.\n',
        })
        self.assert_fail(result)

    def test_plans_directory_is_ignored(self):
        result = self._check({
            'docs/plans/PLAN-frob.md': '## Phase 1: frob\n',
            'docs/usage.md': 'Frobbing.\n',
        })
        self.assert_pass(result)

    def test_nested_plans_directory_is_ignored(self):
        result = self._check({
            'docs/parts/plans/PLAN-frob.md': '## Phase 2: frob\n',
            'docs/usage.md': 'Frobbing.\n',
        })
        self.assert_pass(result)

    def test_doc_content_excludes_are_skipped(self):
        # shakenfist's docs/components/ is an automated import of
        # other repositories' documentation; findings there must be
        # fixed at the source, not double-reported.
        files = {
            'docs/components/ryll/notes.md': 'As of phase 2.\n',
            'docs/usage.md': 'Frobbing.\n',
        }
        result = self._check(
            files,
            props={'doc_content_excludes': ['docs/components/']},
        )
        self.assert_pass(result)
        # Without the override the same tree fails, so the exclude
        # is doing the work.
        self.assert_fail(self._check(files))

    def test_code_blocks_do_not_count(self):
        result = self._check({
            'docs/usage.md': (
                'Frobbing.\n\n'
                '```\nlog line: entering phase 3\n```\n\n'
                'A `phase 3` inline span does not count either.\n'
            ),
        })
        self.assert_pass(result)

    def test_a_fence_is_closed_only_by_its_own_marker(self):
        # Read through iter_lines_outside_fences, as every other
        # structure reader is: a ``` shown inside a ~~~ block leaves it
        # open, and the line numbers reported after it still count the
        # fenced lines.
        result = self._check({
            'docs/usage.md': (
                '~~~\n'
                '```\n'
                'entering phase 3\n'
                '~~~\n'
                'This shipped in phase 4.\n'
            ),
        })
        self.assert_fail(result, containing='docs/usage.md:5')
        self.assertIn('1 plan phase reference(s)', result['details'])

    def test_audit_ok_marker_suppresses_the_line(self):
        result = self._check({
            'docs/electrics.md': (
                'A phase 3 supply feeds the rack. '
                '<!-- audit-ok: phase-reference -->\n'
            ),
        })
        self.assert_pass(result)

    def test_phase_without_a_number_passes(self):
        result = self._check({
            'docs/usage.md': (
                'Two-phase commit is used for the frob step.\n'
            ),
        })
        self.assert_pass(result)

    def test_non_markdown_files_are_ignored(self):
        result = self._check({
            'docs/notes.txt': 'Implemented in phase 4.\n',
            'docs/usage.md': 'Frobbing.\n',
        })
        self.assert_pass(result)


def assert_found(case, result, location):
    """Assert result fails with location among its findings.

    The plan-reference checks put each location in findings, where an
    issue body renders it as a code span, rather than in details.
    """
    case.assert_fail(result)
    case.assertTrue(any(location in finding for finding in result['findings']), result['findings'])


def link_outside(case, rel, content):
    """Commit-ready symlink at rel to a file outside case's checkout.

    git tracks symlinks, so this is how a repository points the walk
    at a file on the runner it does not contain. The target is in a
    tempdir() rather than written through FixtureRepo, which joins
    every path under the checkout.
    """
    target = os.path.join(case.tempdir(), 'outside.py')
    with open(target, 'w') as f:
        f.write(content)
    link = os.path.join(case.fixture.path, rel)
    os.makedirs(os.path.dirname(link), exist_ok=True)
    os.symlink(target, link)


def oversize(content):
    """content padded past READ_MAX_BYTES, the cap on every read."""
    return content + 'x' * (READ_MAX_BYTES + 1 - len(content))


# Long single-line bodies that a pattern opening with an unanchored
# greedy run scans quadratically: each of their characters is a start
# position that rescans the rest of the run. 100,000 characters took
# the unanchored patterns about thirty seconds each, against
# milliseconds once anchored, so the bound below is generous either
# way round. One body per shape the plan-reference patterns have to
# survive: a run with no `://` or `PLAN-`, the same run broken by a
# digit after every letter (a scheme must start with a letter), and
# many `PLAN-` with no `.md` after any of them.
LONG_LINE_BODIES = {
    'one run': 'a' * 100_000,
    'letters and digits': 'a1' * 50_000,
    'repeated plan prefix': 'PLAN-' * 20_000,
}
LONG_LINE_SECONDS = 5


def assert_long_lines_are_linear(case, prefix, assert_verdict):
    """Run case's check over each long body after prefix, timing it."""
    for name, body in LONG_LINE_BODIES.items():
        with case.subTest(body=name):
            case.fresh_fixture()
            start = time.monotonic()
            result = case._check({'src/frob.py': prefix + body + '\n'})
            elapsed = time.monotonic() - start
            assert_verdict(result)
            case.assertLess(elapsed, LONG_LINE_SECONDS)


class PlanSourceReferenceTest(CheckTestCase):
    """Plan pointers written into source and configuration."""

    check_class = plans.PlanSourceReferences

    def _check(self, files):
        """The check over a checkout holding these files, staged.

        The class's repository shape: this check reads the files git
        knows about rather than walking the tree, so every fixture is
        a real checkout with everything added.
        """
        self.fixture.write_all(files)
        self.fixture.init_git()
        self.fixture.git('add', '-A')
        return self.check()

    def test_a_resolving_reference_passes(self):
        result = self._check({
            'docs/plans/PLAN-frob.md': '# Frob\n',
            'src/frob.py': '# See docs/plans/PLAN-frob.md.\n',
        })
        self.assert_pass(result)

    def test_a_rotted_reference_fails(self):
        result = self._check({
            'docs/plans/PLAN-frob.md': '# Frob\n',
            'src/frob.py': '# See docs/plans/PLAN-gone.md.\n',
        })
        assert_found(self, result, 'src/frob.py:1 -> docs/plans/PLAN-gone.md')

    def test_a_non_ascii_path_is_read(self):
        """git C-quotes it unless -z is used (development#168)."""
        result = self._check({
            'src/\u00fcber/note.py': '# See PLAN-nonexistent.md.\n',
        })
        assert_found(self, result, 'src/\u00fcber/note.py:1 -> PLAN-nonexistent.md')

    def test_a_non_ascii_markdown_path_is_still_out_of_scope(self):
        result = self._check({
            'docs/\u00fcber.md': 'See PLAN-nonexistent.md.\n',
        })
        self.assert_skip(result)

    def test_a_directory_that_is_not_a_checkout_is_a_tool_failure(self):
        """A failed listing is not a repository with nothing in it."""
        self.fixture.write('src/frob.py', '# See PLAN-gone.md.\n')
        self.assert_tool_failure(self.check, containing='not the root of a checkout')

    def test_a_rotted_reference_in_a_test_still_fails(self):
        # Test files carry prose pointers like any other source, and
        # they rot the same way -- instar's tests/test_adversarial.py
        # cites a plan that no longer exists in its module docstring.
        # Skipping a file because its name looks like a test would
        # hide exactly that.
        result = self._check({
            'tests/test_frob.py': '"""See PLAN-gone.md."""\n',
        })
        assert_found(self, result, 'tests/test_frob.py:1 -> PLAN-gone.md')

    def test_the_file_marker_exempts_a_whole_file(self):
        result = self._check({
            'tests/test_frob.py': (
                '# audit-ok: plan-reference-file\n'
                '"""See PLAN-gone.md and PLAN-also-gone.md."""\n'
            ),
        })
        self.assert_skip(result)

    def test_the_line_marker_exempts_one_line(self):
        result = self._check({
            'docs/plans/PLAN-frob.md': '# Frob\n',
            'src/frob.py': (
                "PATTERN = 'PLAN-*.md'  # audit-ok: plan-reference\n"
                '# See docs/plans/PLAN-gone.md.\n'
            ),
        })
        self.assert_fail(result)
        self.assertEqual(['src/frob.py:2 -> docs/plans/PLAN-gone.md'], result['findings'])

    def test_plan_template_is_not_a_plan_reference(self):
        # PLAN-TEMPLATE.md lives at the repository root, not in
        # docs/plans/, and the plan-template audit is what holds it
        # there. Naming it is not a pointer that can rot.
        result = self._check({
            'tools/check.sh': 'grep x PLAN-TEMPLATE.md\n',
        })
        self.assert_skip(result)

    def test_a_captured_diff_in_a_plans_directory_is_history(self):
        # A push-audit phase can keep the diffs it reviewed beside its
        # findings. Those quote every plan path the diff touched,
        # including plans renamed since and plans in other
        # repositories, and rewriting them would falsify the record.
        result = self._check({
            'docs/plans/PLAN-frob.md': '# Frob\n',
            'docs/plans/audit/diffs/abc123.diff': '+# See PLAN-gone.md.\n',
        })
        self.assert_skip(result)

    def test_a_plans_directory_outside_docs_is_still_source(self):
        # Only docs/ holds the plan record. A plans/ package in the
        # code is code, and its pointers rot like any other.
        result = self._check({
            'docs/plans/PLAN-frob.md': '# Frob\n',
            'src/plans/billing.py': '# See PLAN-gone.md.\n',
        })
        assert_found(self, result, 'src/plans/billing.py:1 -> PLAN-gone.md')

    def test_a_file_named_plans_in_docs_is_still_source(self):
        # The exemption is for a plans directory, not for a file that
        # happens to carry the name.
        result = self._check({
            'docs/tools/plans': '# See PLAN-gone.md.\n',
        })
        assert_found(self, result, 'docs/tools/plans:1 -> PLAN-gone.md')

    def test_a_nested_plans_directory_in_docs_is_history(self):
        # The same depth plan-phase-references exempts, so the two
        # agree on what a plans directory is.
        result = self._check({
            'docs/plans/PLAN-frob.md': '# Frob\n',
            'docs/archive/plans/abc123.diff': '+# See PLAN-gone.md.\n',
        })
        self.assert_skip(result)

    def test_an_absolute_url_is_not_flagged(self):
        result = self._check({
            'src/frob.py': (
                '# See https://github.com/shakenfist/ryll/blob/'
                'develop/docs/plans/PLAN-gone.md.\n'
            ),
        })
        self.assert_skip(result)

    def test_locations_are_findings_rather_than_details(self):
        """A path is the repository's to choose, and details is not code-spanned.

        An `@org/team` in a path renders as a live mention in an issue
        body, under the bot's identity. Each finding is rendered inside
        a code span by audit-manage-issues.py, so the locations travel
        there and details carries only the counts.
        """
        result = self._check({
            'src/@org/team/x.py': '# See PLAN-gone.md.\n',
        })
        self.assert_fail(result, containing='1 of 1 plan reference(s)')
        self.assertIn('in 1 file(s)', result['details'])
        self.assertNotIn('@', result['details'])
        self.assertEqual(['src/@org/team/x.py:1 -> PLAN-gone.md'], result['findings'])

    def test_a_symlink_out_of_the_checkout_is_not_read(self):
        link_outside(self, 'src/leak.py', '# See PLAN-missing.md.\n')
        self.assert_skip(self._check({'src/frob.py': 'x = 1\n'}))

    def test_an_oversize_file_is_not_read(self):
        result = self._check({'src/huge.py': oversize('# See PLAN-missing.md.\n')})
        self.assert_skip(result)

    def test_a_long_line_is_scanned_in_linear_time(self):
        assert_long_lines_are_linear(self, '# See PLAN-gone.md. ', self.assert_fail)


class PlanHistoryInSourceTest(CheckTestCase):
    """Plan phase, decision and step numbers cited in source."""

    check_class = plans.PlanHistoryInSource

    def _check(self, files):
        """The check over a checkout holding these files, staged.

        The same repository shape as PlanSourceReferenceTest: both
        checks read the files git knows about, through the same walk.
        """
        self.fixture.write_all(files)
        self.fixture.init_git()
        self.fixture.git('add', '-A')
        return self.check()

    def test_clean_source_passes(self):
        result = self._check({
            'src/frob.py': '# Frob twice: the first pass warms the cache.\n',
        })
        self.assert_pass(result)
        self.assertEqual(result['details'], 'No plan history references in source')

    def test_not_applicable_without_source(self):
        result = self._check({
            'README.md': '# Frob\n\nAdded in phase 3.\n',
        })
        self.assert_skip(result, containing='No source or configuration files')

    def test_a_directory_that_is_not_a_checkout_is_a_tool_failure(self):
        """A failed listing is not a repository with nothing in it."""
        self.fixture.write('src/frob.py', '# Added in phase 3.\n')
        self.assert_tool_failure(self.check, containing='not the root of a checkout')

    def test_each_shape_fails(self):
        shapes = {
            'phase': '# Added in phase 3.\n',
            'plural phase': '# Phases 2 and 3 built this.\n',
            'hyphenated phase': '# Found by the phase-4 leaks pass.\n',
            'decision': '# Per decision 3, frob twice.\n',
            'decision with a sub-number': '# See decision 6.4.\n',
            'lettered step': '# Pending step 5f.\n',
            'hyphenated lettered step': '# Pending step-5f.\n',
        }
        for name, line in shapes.items():
            with self.subTest(shape=name):
                self.fresh_fixture()
                result = self._check({'src/frob.py': 'x = 1\n' + line})
                assert_found(self, result, 'src/frob.py:2')

    def test_the_message_says_what_to_do_and_where(self):
        result = self._check({
            'src/a.py': '# Added in phase 3.\n',
            'src/b.rs': '// Per decision 2.\n',
        })
        self.assert_fail(result, containing='write the reason the code is this way')
        self.assertIn('2 plan history reference(s) in source, in 2 file(s)', result['details'])
        self.assertEqual(['src/a.py:1', 'src/b.rs:1'], result['findings'])

    def test_every_hit_is_a_finding(self):
        # Findings are not capped the way a details string listing
        # them was, since the fix is per line.
        result = self._check({
            'src/frob.py': ''.join(f'# Added in phase {n}.\n' for n in range(12)),
        })
        self.assert_fail(result, containing='12 plan history reference(s) in source, in 1 file(s)')
        self.assertEqual([f'src/frob.py:{n}' for n in range(1, 13)], result['findings'])

    def test_string_literals_are_read(self):
        # A log line announcing a plan phase is as much history as a
        # comment saying it.
        result = self._check({
            'src/frob.py': "LOG.info('entering phase 3')\n",
        })
        assert_found(self, result, 'src/frob.py:1')

    def test_two_phase_commit_passes(self):
        result = self._check({
            'src/frob.py': '# Two-phase commit, so a crash leaves nothing half done.\n',
        })
        self.assert_pass(result)

    def test_a_bare_numbered_step_passes(self):
        # Procedural comments say "step 1: open the file" in the
        # ordinary sense; only the lettered form is a plan's.
        result = self._check({
            'src/frob.py': '# Step 3: close the file.\n# Steps 4 and 5 retry.\n',
        })
        self.assert_pass(result)

    def test_a_hyphenated_lettered_step_is_matched(self):
        # The leak this closed: the audit reported a repository clean
        # while twelve step-4c and step-3d citations sat in its source,
        # seven of them in test module docstrings. The review found
        # them; the check could not, because the step shape required
        # whitespace before the number where the phase shape already
        # took a hyphen.
        result = self._check({
            'src/a.py': '# The step-4a bar.\n',
            'src/b.rs': '//! Step-3d simulation harness.\n',
        })
        assert_found(self, result, 'src/a.py:1')
        assert_found(self, result, 'src/b.rs:1')
        self.assertIn('2 plan history reference(s)', result['details'])

    def test_a_bare_hyphenated_step_and_a_joined_phase_pass(self):
        # Where the hyphen stops, measured over the fleet's clones
        # rather than argued: step-429 is an HTTP status code in
        # private-ci, and phase1/phase2 are git branch names in a
        # kerbside test fixture, ten of them. Widening to either shape
        # would have filed those as plan history. Pinned so that
        # widening is a decision rather than an accident.
        result = self._check({
            'src/frob.py': (
                '# The after window\'s step-429 false positives.\n'
                '# Branch phase1 lands before phase2.\n'
                '# Checked out as phase_1.\n'
            ),
        })
        self.assert_pass(result)

    def test_a_backticked_match_is_ignored(self):
        result = self._check({
            'src/frob.py': '# The pattern matches `phase 3` and `step 5f`.\n',
        })
        self.assert_pass(result)

    def test_a_backtick_string_literal_is_ignored_too(self):
        # Code span removal cannot tell a template literal from a
        # quoted shape in a comment, so this under-reports. Pinned so
        # that changing it is a decision rather than an accident.
        result = self._check({
            'src/frob.js': 'log(`entering phase 3`);\nlog("entering phase 4");\n',
        })
        assert_found(self, result, 'src/frob.js:2')
        self.assertIn('1 plan history reference(s)', result['details'])

    def test_a_lettered_sub_phase_is_matched(self):
        # Letters after the number once defeated the word boundary the
        # phase and step shapes end in.
        result = self._check({
            'src/a.py': '# Added in phase 3a.\n',
            'src/b.py': '# Revised in step 12ab.\n',
        })
        assert_found(self, result, 'src/a.py:1')
        assert_found(self, result, 'src/b.py:1')
        self.assertIn('2 plan history reference(s)', result['details'])

    def test_the_line_marker_exempts_one_line(self):
        result = self._check({
            'src/power.py': (
                'SUPPLY = 3  # phase 3 supply  # audit-ok: phase-reference\n'
                '// audit-ok: phase-reference -- phase 2 in C syntax\n'
                '# Added in phase 4.\n'
            ),
        })
        assert_found(self, result, 'src/power.py:3')
        self.assertIn('1 plan history reference(s)', result['details'])

    def test_the_documentation_marker_form_exempts_a_line_too(self):
        # The bare token is what is matched, so the HTML comment form
        # plan-phase-references accepts works in source as well.
        result = self._check({
            'src/frob.html': 'Phase 3 wiring <!-- audit-ok: phase-reference -->\n',
        })
        self.assert_pass(result)

    def test_the_file_marker_exempts_a_whole_file(self):
        result = self._check({
            'tests/test_frob.py': (
                '# audit-ok: phase-reference-file\n'
                '#\n'
                '# Fixtures for the phase pattern.\n'
                "FIXTURES = ['phase 3', 'decision 4', 'step 5f']\n"
            ),
        })
        self.assert_pass(result)

    def test_the_line_marker_alone_does_not_exempt_the_file(self):
        # The line token is a prefix of the file token, so a file that
        # carries only the line marker must not read as file-exempt.
        result = self._check({
            'src/frob.py': (
                '# phase 3 wiring  # audit-ok: phase-reference\n'
                '# Added in phase 4.\n'
            ),
        })
        assert_found(self, result, 'src/frob.py:2')

    def test_a_file_marker_elsewhere_does_not_exempt_this_file(self):
        result = self._check({
            'tests/test_frob.py': '# audit-ok: phase-reference-file\n',
            'src/frob.py': '# Added in phase 4.\n',
        })
        self.assert_fail(result)
        self.assertEqual(['src/frob.py:1'], result['findings'])

    def test_mkdocs_configuration_is_skipped(self):
        # mkdocs nav entries title plan pages by phase. That is
        # documentation structure, not a claim about code.
        nav = (
            'nav:\n'
            '  - "Phase 5: Direct-qemu CI": plans/PLAN-harness-phase-05.md\n'
        )
        for path in ('mkdocs.yml', 'docs/components/kerbside/mkdocs.yml', 'mkdocs.yaml'):
            with self.subTest(path=path):
                self.fresh_fixture()
                result = self._check({path: nav, 'src/frob.py': 'x = 1\n'})
                self.assert_pass(result)

    def test_only_mkdocs_configuration_is_not_applicable(self):
        result = self._check({
            'mkdocs.yml': 'nav:\n  - "Phase 5": plans/PLAN-x.md\n',
        })
        self.assert_skip(result)

    def test_a_plans_directory_is_skipped(self):
        result = self._check({
            'docs/plans/audit/diffs/abc123.diff': '+# Added in phase 3.\n',
            'src/frob.py': 'x = 1\n',
        })
        self.assert_pass(result)

    def test_a_plans_directory_outside_docs_is_still_source(self):
        result = self._check({
            'src/plans/billing.py': '# Added in phase 3.\n',
        })
        assert_found(self, result, 'src/plans/billing.py:1')

    def test_markdown_is_skipped(self):
        # Markdown is documentation, plan-phase-references' scope.
        result = self._check({
            'notes.md': 'Added in phase 3.\n',
            'src/frob.py': 'x = 1\n',
        })
        self.assert_pass(result)

    def test_a_plan_filename_with_a_phase_in_it_is_not_history(self):
        # A plan with a file per phase names the phase in the file.
        # The pointer is plan-source-references' business, not prose.
        result = self._check({
            'src/frob.py': (
                '# Deferred; see docs/plans/PLAN-harness-phase-05-qemu.md.\n'
                '# Deferred; see PLAN-x-phase-05-y.md.\n'
            ),
        })
        self.assert_pass(result)

    def test_a_url_is_not_history(self):
        result = self._check({
            'src/frob.py': '# See https://example.com/rollout/phase-3/notes for the schedule.\n',
        })
        self.assert_pass(result)

    def test_prose_beside_a_plan_filename_is_still_read(self):
        result = self._check({
            'src/frob.py': '# Added in phase 3 of PLAN-x.md.\n',
        })
        assert_found(self, result, 'src/frob.py:1')

    def test_locations_are_findings_rather_than_details(self):
        """The same reason as PlanSourceReferenceTest's case of this name."""
        result = self._check({
            'src/@org/team/x.py': '# Added in phase 3.\n',
        })
        self.assert_fail(result, containing='1 plan history reference(s) in source, in 1 file(s)')
        self.assertNotIn('@', result['details'])
        self.assertEqual(['src/@org/team/x.py:1'], result['findings'])

    def test_a_symlink_out_of_the_checkout_is_not_read(self):
        link_outside(self, 'src/leak.py', '# Added in phase 3.\n')
        self.assert_pass(self._check({'src/frob.py': 'x = 1\n'}))

    def test_an_oversize_file_is_not_read(self):
        result = self._check({
            'src/huge.py': oversize('# Added in phase 3.\n'),
            'src/frob.py': 'x = 1\n',
        })
        self.assert_pass(result)

    def test_a_long_line_is_scanned_in_linear_time(self):
        assert_long_lines_are_linear(self, '# Added in phase 1. ', self.assert_fail)


class PlanIndexTest(CheckTestCase):
    """docs/plans/index.md layout, ordering, statuses and coverage."""

    check_class = plans.PlanIndex

    HEADER = (
        '| Date | Plan | Intent | Status |\n'
        '|------|------|--------|--------|\n'
    )

    def _check(self, plans=None, index=None):
        """Run the check over a docs/plans/ built from the arguments.

        plans is a list of file names to create; index is the content
        of index.md, or None to leave it out entirely.

        A fresh fixture per call, via CheckTestCase.fresh_fixture,
        because the blank-versus-omitted status pair runs the check
        twice in one method, and "leave index.md out entirely" cannot
        mean that if a previous call already wrote one.
        """
        self.fresh_fixture()
        os.makedirs(os.path.join(self.fixture.path, 'docs', 'plans'))
        for name in plans or []:
            self.fixture.write(os.path.join('docs', 'plans', name),
                               '# A plan\n')
        if index is not None:
            self.fixture.write(os.path.join('docs', 'plans', 'index.md'),
                               index)
        return self.check()

    def test_not_applicable_without_plans_directory(self):
        # A repository with no docs/plans/ at all, rather than the
        # empty one the helper builds.
        self.fixture = FixtureRepo('/nonexistent')
        result = self.check()
        self.assert_skip(result, containing='No docs/plans/ directory')

    def test_not_applicable_with_no_plans_and_no_index(self):
        self.assert_skip(self._check(), containing='No plans in docs/plans/')

    def test_missing_index_with_plans_fails(self):
        result = self._check(plans=['PLAN-thing.md'], index=None)
        self.assert_fail(result, containing='index.md is missing')

    def test_well_formed_index_passes(self):
        result = self._check(
            plans=['PLAN-one.md', 'PLAN-two.md'],
            index=(
                '# Plans index\n\n' + self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | Complete |\n'
                '| 2026-02-01 | [Two](PLAN-two.md) | Do two | In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_phase_plans_need_no_index_row(self):
        # Phase files are named after their master plan and tracked in
        # it, so the index carries the master plan alone.
        result = self._check(
            plans=['PLAN-one.md', 'PLAN-one-phase-01-start.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | Complete |\n'
            ),
        )
        self.assert_pass(result)

    def test_plan_first_columns_fail(self):
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                '| Plan | Phase | Status |\n'
                '|------|-------|--------|\n'
                '| [One](PLAN-one.md) | 1. Start | Complete |\n'
            ),
        )
        self.assert_fail(result, containing='not led by Date then Plan')

    def test_wrong_columns_suppress_date_and_status_findings(self):
        # Reading a date out of a column that holds something else
        # would bury the finding that actually needs fixing.
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                '| Plan | Phase | Status |\n'
                '|------|-------|--------|\n'
                '| [One](PLAN-one.md) | 1. Start | Whenever |\n'
            ),
        )
        self.assertNotIn('date', result['details'])
        self.assertNotIn('vocabulary', result['details'])

    def test_rows_out_of_date_order_fail(self):
        result = self._check(
            plans=['PLAN-one.md', 'PLAN-two.md'],
            index=(
                self.HEADER +
                '| 2026-02-01 | [Two](PLAN-two.md) | Do two | Complete |\n'
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | Complete |\n'
            ),
        )
        self.assert_fail(result, containing='out of date order')
        self.assertIn('One', result['details'])

    def test_dates_are_not_compared_across_tables(self):
        # Each table is its own chronological run, so a second table
        # starting earlier than the first ended is not a finding.
        result = self._check(
            plans=['PLAN-one.md', 'PLAN-two.md'],
            index=(
                '## Master plans\n\n' + self.HEADER +
                '| 2026-02-01 | [Two](PLAN-two.md) | Do two | Complete |\n'
                '\n## Standalone plans\n\n' + self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | Complete |\n'
            ),
        )
        self.assert_pass(result)

    def test_malformed_date_fails(self):
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                self.HEADER +
                '| April 2026 | [One](PLAN-one.md) | Do one | Complete |\n'
            ),
        )
        self.assert_fail(result, containing='YYYY-MM-DD')

    def test_status_outside_the_vocabulary_fails(self):
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | '
                'Code landed; awaiting verification |\n'
            ),
        )
        self.assert_fail(result, containing='vocabulary')

    def test_qualified_status_fails(self):
        # The whole point of the vocabulary: "Complete (phases 1-5,
        # 2026-08-15): every merge to develop..." is how a status
        # column turns into prose.
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | '
                'Complete (phases 1-5) |\n'
            ),
        )
        self.assert_fail(result, containing='vocabulary')

    def test_status_matching_is_case_insensitive(self):
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | '
                'In Progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_decorated_status_passes(self):
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | '
                '**Complete** |\n'
            ),
        )
        self.assert_pass(result)

    def test_table_without_a_status_column_is_fine(self):
        # Standalone plan listings carry no status, and that is not a
        # defect: they are registered, just not tracked.
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                '| Date | Plan | Intent |\n'
                '|------|------|--------|\n'
                '| 2026-01-01 | [One](PLAN-one.md) | Do one |\n'
            ),
        )
        self.assert_pass(result)

    def test_blank_status_cell_fails_but_an_omitted_one_does_not(self):
        # The pair that decides how wide plan-audit-phase's statusless
        # opt-out really is, asserted here because this criterion is
        # the half that detects anything. Both rows are unjudgeable
        # there; only the blank one is caught, because reading the
        # cell requires the row to reach it. If a later change makes
        # these two behave alike, the "opt-out that nothing detects"
        # paragraph in docs/audits/plan-audit-phase.md is wrong, in
        # one direction or the other.
        blank = self._check(
            plans=['PLAN-one.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | |\n'
            ),
        )
        self.assert_fail(blank, containing='vocabulary')

        omitted = self._check(
            plans=['PLAN-one.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one |\n'
            ),
        )
        self.assert_pass(omitted)

    def test_unregistered_master_plan_fails(self):
        result = self._check(
            plans=['PLAN-one.md', 'PLAN-orphan.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | Complete |\n'
            ),
        )
        self.assert_fail(result, containing='PLAN-orphan.md')

    def test_bullet_list_index_fails(self):
        result = self._check(
            plans=['PLAN-one.md'],
            index='# Plans\n\n* [One](PLAN-one.md).\n',
        )
        self.assert_fail(result, containing='no plan table')
        # Linked plans still count as registered, so the only finding
        # is the missing table.
        self.assertNotIn('not listed in the index', result['details'])

    def test_table_without_plan_rows_is_ignored(self):
        # An index may explain itself with a table that lists no
        # plans. Judging its columns would be a finding nobody could
        # act on.
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                '| Term | Meaning |\n'
                '|------|---------|\n'
                '| Blocked | Waiting on something else |\n'
                '\n' + self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | Complete |\n'
            ),
        )
        self.assert_pass(result)

    def test_link_free_row_is_not_read_as_a_header(self):
        # A header is the row the separator underlines. A data row
        # with no link must not reset the column mapping, or the rows
        # after it go unchecked.
        result = self._check(
            plans=['PLAN-one.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | Not yet written up | Do it | Complete |\n'
                '| 2026-02-01 | [One](PLAN-one.md) | Do one | Whenever |\n'
            ),
        )
        self.assert_fail(result, containing='vocabulary')
        self.assertNotIn('not led by Date then Plan', result['details'])

    def test_a_fenced_example_table_is_not_read_as_an_index_table(self):
        # An index that shows what a row looks like is documenting
        # itself, not registering a plan. Reading the example as a
        # table gave a second set of columns to judge, and its link
        # registered a plan the index never lists.
        result = self._check(
            plans=['PLAN-one.md', 'PLAN-two.md'],
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | Complete |\n'
                '\n'
                'Add a row like this one:\n'
                '\n'
                '```markdown\n'
                '| Plan | Date |\n'
                '|------|------|\n'
                '| [Two](PLAN-two.md) | whenever |\n'
                '```\n'
            ),
        )
        self.assert_fail(result)
        # The example's columns are sample text, not a table this
        # criterion judges.
        self.assertNotIn('not led by Date then Plan', result['details'])
        self.assertNotIn('without a YYYY-MM-DD date', result['details'])
        # And its link is not a registration.
        self.assertIn('PLAN-two.md', result['details'])
        self.assertIn('not listed in the index', result['details'])

    def _plan_rows(self, *targets):
        """An index with one row per link target, in date order."""
        return self.HEADER + ''.join(
            f'| 2026-01-{day:02d} | [Plan]({target}) | Do it | Complete |\n'
            for day, target in enumerate(targets, start=1)
        )

    def test_a_link_to_another_repository_does_not_register_a_local_plan(self):
        # The URL names a plan in another repository that happens to
        # share the filename. Reading it as the local plan would hide
        # a plan the index never lists.
        result = self._check(
            plans=['PLAN-a.md'],
            index=self._plan_rows(
                'https://github.com/other/repo/blob/main/docs/plans/'
                'PLAN-a.md'),
        )
        self.assert_fail(result, containing='not listed in the index')
        self.assertIn('PLAN-a.md', result['details'])

    def test_a_retired_row_is_legal(self):
        # A retired plan's file is gone but its row stays: the row is
        # the index's record that the plan existed, now linking a
        # permalink. A check demanding that every linked plan exist
        # locally would break every retired row.
        result = self._check(
            plans=['PLAN-live.md'],
            index=(
                self.HEADER
                + '| 2026-01-01 | [Gone](https://github.com/shakenfist/'
                'development/blob/0123456789abcdef0123456789abcdef01234567/'
                'docs/plans/PLAN-gone.md) | Do it | Complete |\n'
                + '| 2026-01-02 | [Live](PLAN-live.md) | Do it '
                '| In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_a_scheme_relative_link_does_not_register_a_local_plan(self):
        result = self._check(
            plans=['PLAN-a.md'],
            index=self._plan_rows('//example.com/docs/plans/PLAN-a.md'),
        )
        self.assert_fail(result, containing='not listed in the index')

    def test_a_titled_link_registers_the_plan(self):
        for target in ('PLAN-a.md "The title"', "PLAN-a.md 'The title'"):
            with self.subTest(target=target):
                self.assert_pass(self._check(
                    plans=['PLAN-a.md'], index=self._plan_rows(target)))

    def test_an_angle_bracketed_link_registers_the_plan(self):
        for target in ('<PLAN-a.md>', '<PLAN-a.md> "The title"',
                       '<PLAN-a.md#section>'):
            with self.subTest(target=target):
                self.assert_pass(self._check(
                    plans=['PLAN-a.md'], index=self._plan_rows(target)))

    def test_a_link_with_a_fragment_registers_the_plan(self):
        self.assert_pass(self._check(
            plans=['PLAN-a.md'],
            index=self._plan_rows('PLAN-a.md#section')))

    def test_a_link_into_a_subdirectory_registers_the_plan_by_name(self):
        # Finished plans are filed under docs/plans/completed/, and
        # the plan sitting beside the index is the one the row names.
        result = self._check(
            plans=['PLAN-a.md'],
            index=self._plan_rows('completed/PLAN-a.md'),
        )
        self.assert_pass(result)

    def test_link_targets_are_read_the_same_by_both_index_readers(self):
        # plan_index_entries and this criterion read the same index,
        # and a link one of them sees and the other does not is how
        # they come to disagree about which plans it lists.
        index = self._plan_rows(
            'PLAN-plain.md', 'PLAN-titled.md "t"', '<PLAN-angle.md>',
            '<PLAN-both.md> \'t\'', 'completed/PLAN-sub.md',
            'https://example.com/docs/plans/PLAN-remote.md')
        self.assertEqual(
            [('PLAN-plain.md', 'PLAN-plain.md', 'Complete'),
             ('PLAN-titled.md', 'PLAN-titled.md', 'Complete'),
             ('PLAN-angle.md', 'PLAN-angle.md', 'Complete'),
             ('PLAN-both.md', 'PLAN-both.md', 'Complete'),
             ('PLAN-sub.md', 'completed/PLAN-sub.md', 'Complete')],
            plans.plan_index_entries(index))

    def test_more_than_the_shown_limit_is_summarised(self):
        names = [f'PLAN-{letter}.md' for letter in 'abcdefg']
        result = self._check(
            plans=['PLAN-one.md'] + names,
            index=self._plan_rows('PLAN-one.md'),
        )
        self.assert_fail(result, containing='7 master plan(s) not listed')
        for name in names[:5]:
            self.assertIn(name, result['details'])
        for name in names[5:]:
            self.assertNotIn(name, result['details'])
        self.assertIn('(+2 more)', result['details'])

    def test_exactly_the_shown_limit_is_not_summarised(self):
        names = [f'PLAN-{letter}.md' for letter in 'abcde']
        result = self._check(
            plans=['PLAN-one.md'] + names,
            index=self._plan_rows('PLAN-one.md'),
        )
        self.assert_fail(result, containing='5 master plan(s) not listed')
        self.assertIn('PLAN-e.md', result['details'])
        self.assertNotIn('more)', result['details'])

    def test_a_master_plan_linked_out_of_the_clone_is_not_one(self):
        # The names listed are quoted into the finding, so a
        # docs/plans/PLAN-x.md that is a link to a file elsewhere on
        # the runner is not a master plan to list.
        self.fresh_fixture()
        self.fixture.write('docs/plans/PLAN-one.md', '# A plan\n')
        self.fixture.write('docs/plans/index.md',
                           self._plan_rows('PLAN-one.md'))
        outside = os.path.join(self.tempdir(), 'PLAN-x.md')
        with open(outside, 'w') as f:
            f.write('# Not ours\n')
        os.symlink(outside,
                   os.path.join(self.fixture.path, 'docs', 'plans',
                                'PLAN-x.md'))
        self.assert_pass(self.check())


class PlanAuditPhaseTest(CheckTestCase):
    """Master plans ending with a phase that runs PUSH-AUDIT.md."""

    check_class = plans.PlanAuditPhase

    HEADER = (
        '| Date | Plan | Intent | Status |\n'
        '|------|------|--------|--------|\n'
    )

    # An index that tracks no status at all. plan-index allows this:
    # a Status column is optional, so a table of this shape is
    # registered but not tracked, and every plan in it is unjudgeable.
    NO_STATUS_HEADER = (
        '| Date | Plan | Intent |\n'
        '|------|------|--------|\n'
    )

    def _plan(self, phases):
        """A plan whose Execution table holds the given phases.

        Each phase is a title, or a (title, status) pair where the
        phase's own status matters -- an audit phase that has already
        run wants a different fix from one that has not.
        """
        rows = ''
        for n, phase in enumerate(phases, 1):
            title, status = (
                phase if isinstance(phase, tuple) else (phase, 'Not started')
            )
            rows += f'| {n}. {title} | {status} |\n'
        return (
            '# A plan\n'
            '\n'
            '## Execution\n'
            '\n'
            '| Phase | Status |\n'
            '|-------|--------|\n'
            f'{rows}'
        )

    def _audit_plan(self, phases):
        """The same, ending with a push audit phase that names it."""
        return (
            self._plan(list(phases) + ['Push audit'])
            + '\n'
            'The last phase runs `PUSH-AUDIT.md` over the accumulated\n'
            'diff of every phase in this plan.\n'
        )

    def _check(self, files, index=None, links=None, outside=None):
        """Run the check over a docs/plans/ built from the arguments.

        files maps plan file names to content; index is the content of
        index.md, or None to leave it out entirely.

        The directory is created before anything is written to it,
        because an index linking no plans is one of the cases and a
        check that walks docs/plans/ distinguishes an empty directory
        from an absent one. No method here runs the check twice, so
        the fixture setUp made is enough; makedirs without exist_ok is
        what would say so if one ever did.

        outside maps names to content written in a directory the
        checkout does not contain, and links maps a name inside
        docs/plans/ to one of them -- which is how a repository points
        the audit at a file it does not contain, since git tracks
        symlinks.

        That pair is built here rather than through FixtureRepo, which
        joins every path under the checkout and so can express neither
        half. The rule this migration followed is that a helper earns
        its place in base.py at its second caller, and this is the only
        migrated class that needs a symlink; SfuiVendorTest keeps its
        own two-repository arrangement for the same reason. The
        directory half needs nothing new: tempdir() already is that
        helper, and it is what the escape wants -- a throwaway
        directory that is deliberately not the repository under test,
        cleaned up with the fixture, rather than a fixed name beside
        it that two suites running at once would race over.
        """
        os.makedirs(os.path.join(self.fixture.path, 'docs', 'plans'))
        if outside or links:
            elsewhere = self.tempdir()
            for name, content in (outside or {}).items():
                with open(os.path.join(elsewhere, name), 'w') as f:
                    f.write(content)
            for name, target in (links or {}).items():
                os.symlink(
                    os.path.join(elsewhere, target),
                    os.path.join(self.fixture.path, 'docs', 'plans', name))
        self.fixture.write_all({
            os.path.join('docs', 'plans', name): content
            for name, content in files.items()
        })
        if index is not None:
            self.fixture.write(os.path.join('docs', 'plans', 'index.md'),
                               index)
        return self.check()

    def test_not_applicable_without_an_index(self):
        result = self._check({'PLAN-one.md': self._plan(['Build'])})
        self.assert_skip(result, containing='docs/plans/index.md')

    def test_not_applicable_without_a_plans_directory(self):
        # A repository with no docs/plans/ at all, rather than the
        # empty one the helper builds.
        self.fixture = FixtureRepo('/nonexistent')
        result = self.check()
        self.assert_skip(result)

    def test_an_unreadable_index_is_a_finding_not_not_applicable(self):
        # The same conflation the retirement criterion had, in the
        # criterion beside it: read() answers None for a directory the
        # same way it does for an absent file, and a not_applicable
        # closes this criterion's open issue as though the repository
        # had stopped planning this way.
        plans_dir = self._plans_dir_with_one_plan()
        os.makedirs(os.path.join(plans_dir, 'index.md'))
        self.assert_fail(self.check(), 'could not be read')

    def test_a_dangling_index_link_is_a_finding(self):
        plans_dir = self._plans_dir_with_one_plan()
        os.symlink('gone.md', os.path.join(plans_dir, 'index.md'))
        self.assert_fail(self.check(), 'could not be read')

    def _plans_dir_with_one_plan(self):
        """docs/plans/ holding one master plan and no index yet.

        _check() runs the check as it builds the tree, and these cases
        put something at the index path that it cannot write through.
        """
        plans_dir = os.path.join(self.fixture.path, 'docs', 'plans')
        os.makedirs(plans_dir)
        with open(os.path.join(plans_dir, 'PLAN-one.md'), 'w') as handle:
            handle.write(self._plan(['Build']))
        return plans_dir

    def test_a_plans_directory_linked_out_of_the_clone_is_still_skipped(self):
        # The one unreadable shape that stays not_applicable, because
        # plan-index already decides that a docs/plans which is itself
        # a link out of the clone is not a directory this audit has.
        # An index inside one is absent rather than unreadable, and the
        # criteria reading it agree about that.
        elsewhere = self.tempdir()
        with open(os.path.join(elsewhere, 'index.md'), 'w') as f:
            f.write(self.HEADER)
        os.makedirs(os.path.join(self.fixture.path, 'docs'))
        os.symlink(elsewhere,
                   os.path.join(self.fixture.path, 'docs', 'plans'))
        self.assert_skip(self.check(), containing='No docs/plans/index.md')

    def test_index_linking_no_plans_is_not_applicable(self):
        result = self._check({}, index='# Plans\n\nNothing yet.\n')
        self.assert_skip(result)

    def test_compliant_repository_passes(self):
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build', 'Ship']),
                'PLAN-two.md': self._audit_plan(['Measure']),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
                '| 2026-02-01 | [Two](PLAN-two.md) | Do two | Not started |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('2 incomplete master plan(s)', result['details'])

    def test_incomplete_plan_without_the_phase_fails_and_is_named(self):
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build']),
                'PLAN-two.md': self._plan(['Measure', 'Report']),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
                '| 2026-02-01 | [Two](PLAN-two.md) | Do two | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='PLAN-two.md')
        self.assertIn('no push audit phase', result['details'])
        # The compliant plan is not named as an offender.
        self.assertNotIn('PLAN-one.md', result['details'])

    def test_complete_plan_without_the_phase_passes(self):
        """The carve-out: a Complete plan is not reopened.

        This is the single behaviour whose failure mode is not a red
        test but an issue filed against every plan the fleet has ever
        finished. The shared block says a plan that is already
        Complete and does not carry the phase is not reopened to
        acquire one, because the diff it would audit is not going to
        be written. Nothing here may make that conditional on the
        plan's shape, its age, or how many phases it had.
        """
        result = self._check(
            {'PLAN-old.md': self._plan(['Build', 'Ship'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [Old](PLAN-old.md) | Done | Complete |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('1 terminal-status', result['details'])
        self.assertNotIn('PLAN-old.md', result['details'])

    def test_complete_plan_with_the_phase_not_last_passes(self):
        # Whether a Complete plan's audit actually ran is a judgement
        # about its own record. A grep cannot decide it, so it is not
        # this check's business either way.
        result = self._check(
            {
                'PLAN-old.md': self._plan(
                    ['Build', 'Push audit', 'One more thing']),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [Old](PLAN-old.md) | Done | Complete |\n'
            ),
        )
        self.assert_pass(result)

    def test_abandoned_plan_without_the_phase_passes(self):
        """The carve-out covers every terminal status, not Complete.

        A plan deliberately dropped is not going to write the diff an
        audit would read, so it is not reopened to acquire a phase
        either.

        The fixture carries a phase structure, and the check never
        reads it: the terminal-status branch is taken before the plan
        file is opened, which is the whole point of the carve-out.
        This docstring used to claim the opposite -- that the check
        "genuinely reads it and passes on the status rather than
        passing because there was nothing to judge" -- and the push
        audit of this plan disproved it by making
        plan_audit_phase_state() raise unconditionally and watching
        all three terminal-status tests still pass. What this test
        pins is the short-circuit, not the reading, and anyone
        chasing a phase-ordering regression should look elsewhere.
        """
        result = self._check(
            {'PLAN-dropped.md': self._plan(['Build', 'Ship'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [Dropped](PLAN-dropped.md) | Nope '
                '| Abandoned |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('1 terminal-status', result['details'])
        self.assertNotIn('PLAN-dropped.md', result['details'])

    def test_the_link_pattern_is_bounded_on_both_halves(self):
        """The bound is the point, not the length.

        Unbounded, this pattern backtracks quadratically over a run of
        `[` with no closing paren -- every `[` is a fresh start
        position that scans to the `]` and then unwinds the `+`. The
        push audit measured it at 4x per doubling, against two checks
        that both read index.md and a workflow job that had no
        timeout. Bounding only the target does not fix it and
        excluding newlines makes it slower; bounding both caps the
        work at each start position.
        """
        from audit.checks.plans import PLAN_LINK_MAX_CHARS, PLAN_LINK_RE
        over = 'x' * (PLAN_LINK_MAX_CHARS + 1)
        self.assertEqual([], PLAN_LINK_RE.findall(f'[a]({over})'))
        self.assertEqual([], PLAN_LINK_RE.findall(f'[{over}](a.md)'))
        # Real links are nowhere near it, and still match.
        self.assertEqual(
            [('Push audit phase', 'PLAN-push-audit-phase.md')],
            PLAN_LINK_RE.findall(
                '[Push audit phase](PLAN-push-audit-phase.md)'))
        # A link may not span a line break, which every call site
        # already guarantees by passing a single line or a cell.
        self.assertEqual([], PLAN_LINK_RE.findall('[a](b\nc.md)'))

    def test_a_symlinked_plan_out_of_the_tree_is_not_read(self):
        """Containment is proved with realpath, not with normpath.

        normpath is textual: it stops a `../../` link target and it
        does not stop a symlink committed inside docs/plans/, because
        os.path.isfile() follows one. The escape works end to end --
        the file is read and its content quoted into the details
        string, which audit-manage-issues.py posts to GitHub.
        """
        result = self._check(
            {},
            outside={'SECRET.md': self._plan(['Build'])},
            links={'PLAN-leak.md': 'SECRET.md'},
            index=(
                self.HEADER +
                '| 2026-01-01 | [Leak](PLAN-leak.md) | Nope | In progress |\n'
            ),
        )
        # Unresolved rather than judged: the criterion declines a plan
        # it cannot reach without leaving the checkout.
        self.assertIn('PLAN-leak.md', result['details'])
        self.assertIn('link', result['details'].lower())

    def test_a_plans_directory_linked_out_of_the_clone_is_not_read(self):
        """Holding a plan to docs/plans/ does not hold it to the clone.

        When docs/plans is itself a symlink out of the checkout, every
        candidate resolves inside the directory it points at, so a
        comparison against docs/plans alone passes a file the audit was
        never pointed at.
        """
        elsewhere = self.tempdir()
        with open(os.path.join(elsewhere, 'PLAN-leak.md'), 'w') as f:
            f.write(self._plan(['Build']))
        with open(os.path.join(elsewhere, 'index.md'), 'w') as f:
            f.write(self.HEADER + '| 2026-01-01 | [Leak](PLAN-leak.md) | '
                    'Nope | In progress |\n')
        os.makedirs(os.path.join(self.fixture.path, 'docs'))
        plans_dir = os.path.join(self.fixture.path, 'docs', 'plans')
        os.symlink(elsewhere, plans_dir)
        repo = self.repo()
        self.assertIsNone(plans.plan_index_target_path(
            repo, plans_dir, 'PLAN-leak.md', 'PLAN-leak.md',
            plans.plan_file_paths(plans_dir)))
        self.assert_skip(self.check(), containing='No docs/plans/index.md')

    def test_an_oversize_plan_is_declined_rather_than_truncated(self):
        """A truncated plan is a wrong verdict, not a declined one.

        Reading a prefix and reporting "no push audit phase" would
        file an issue on another repository about a phase that may sit
        just past the cut, so an oversize plan joins the unresolved
        bucket instead.
        """
        huge = self._audit_plan(['Build']) + ('\n<!-- %s -->' % ('x' * 128))
        huge += 'y' * (READ_MAX_BYTES + 1 - len(huge))
        result = self._check(
            {'PLAN-huge.md': huge},
            index=(
                self.HEADER +
                '| 2026-01-01 | [Huge](PLAN-huge.md) | Big | In progress |\n'
            ),
        )
        self.assertIn('PLAN-huge.md', result['details'])
        self.assertNotIn('no push audit phase', result['details'])

    def test_a_long_near_miss_heading_is_bounded_when_quoted(self):
        """The quoted heading is another repository's text, published.

        It reached the details string uncapped, so a 180-character
        "heading" rendered in full in an issue body.
        """
        heading = 'Push audit ' + 'z' * 180
        plan = self._plan(['Build']) + f'\n## {heading}\n'
        result = self._check(
            {'PLAN-near.md': plan},
            index=(
                self.HEADER +
                '| 2026-01-01 | [Near](PLAN-near.md) | X | In progress |\n'
            ),
        )
        self.assertIn('...', result['details'])
        self.assertNotIn('z' * 180, result['details'])

    def test_superseded_plan_without_the_phase_passes(self):
        # The same, for a plan replaced by another one. Matching is
        # case-insensitive, per the status vocabulary block.
        result = self._check(
            {'PLAN-old.md': self._plan(['Build', 'Ship'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [Old](PLAN-old.md) | Replaced '
                '| superseded |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('1 terminal-status', result['details'])
        self.assertNotIn('PLAN-old.md', result['details'])

    def test_terminal_statuses_come_from_the_shared_vocabulary(self):
        # The carve-out is stated in terms of the vocabulary, so a
        # term renamed there must not leave a dangling carve-out.
        self.assertTrue(
            set(plans.PLAN_TERMINAL_STATUSES) <= set(PLAN_STATUSES))

    def test_unrun_audit_phase_that_is_not_last_asks_to_move_it(self):
        # An audit that has not run yet is simply in the wrong place,
        # and the fix is to put it after the phases it must audit.
        result = self._check(
            {
                'PLAN-one.md': self._plan(
                    ['Build', 'Push audit', 'Follow-up defects'])
                + '\nPhase 2 runs `PUSH-AUDIT.md`.\n',
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='not last')
        self.assertIn('move the audit phase after it', result['details'])
        self.assertIn('Follow-up defects', result['details'])

    def test_reopened_plan_asks_for_a_new_audit_phase(self):
        """A completed audit followed by later phases wants a second one.

        This is shakenfist's PLAN-queue-performance.md: phase 8 ran the
        audit and is Complete, then the plan was reopened with phases
        9 to 11, which nothing has audited. Moving the finished phase
        to the end would claim it audited work that landed after it,
        so the remedy is a new phase and the message has to say so.
        """
        result = self._check(
            {
                'PLAN-one.md': self._plan([
                    ('Build', 'Complete'),
                    ('Push audit', 'Complete'),
                    ('Reopened work', 'In progress'),
                ]) + '\nPhase 2 ran `PUSH-AUDIT.md`.\n',
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(
            result,
            containing='phase 2 is the push audit phase and is Complete')
        self.assertIn('append a new push audit phase', result['details'])
        self.assertIn('Reopened work', result['details'])
        # The remedy for the other shape must not be offered here.
        self.assertNotIn('move the audit phase', result['details'])
        # The check sees phases after a finished audit phase. Whether
        # they were appended after it ran is not something it can see,
        # so the sentence must not assert that they were.
        self.assertNotIn('was reopened', result['details'])
        self.assertIn('if that work landed after the audit ran',
                      result['details'])

    def test_audit_phase_that_never_names_the_runbook_fails(self):
        # A phase called "push audit" that points at nothing is the
        # shape the sweep produced where a repository had no runbook.
        # The block asks such a phase to say so; it still names the
        # file it cannot run.
        result = self._check(
            {'PLAN-one.md': self._plan(['Build', 'Push audit'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='never names PUSH-AUDIT.md')

    def test_plan_without_phases_is_not_judged(self):
        # ryll's standalone plans track follow-ups without phased
        # execution. There is no last phase for the rule to bind, and
        # inventing one files issues against work nobody phased.
        result = self._check(
            {
                'PLAN-followups.md': (
                    '# Follow-ups\n'
                    '\n'
                    '## 1. A thing to fix\n'
                    '\n'
                    'Some prose.\n'
                    '\n'
                    '## 2. Another thing\n'
                    '\n'
                    'More prose.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [Follow-ups](PLAN-followups.md) | Bits '
                '| In progress |\n'
            ),
        )
        self.assert_pass(result)
        # Named, not merely counted: a plan the check declined to
        # judge is not the same as a plan it found nothing wrong
        # with, and only the name lets a person tell them apart.
        self.assertIn('no phases this check can read', result['details'])
        self.assertIn('PLAN-followups.md', result['details'])

    def test_phases_written_as_sections_are_read(self):
        # A plan whose phases are numbered sections rather than table
        # rows, which is how this repository writes them.
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Implementation\n'
                    '\n'
                    '### 1. Foundations\n'
                    '\n'
                    'Groundwork.\n'
                    '\n'
                    '### 2. Push audit\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over the accumulated diff.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_trailing_audit_section_counts_as_the_last_phase(self):
        # The audit appended as its own section after the numbering
        # was settled is still last, and is still the audit.
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Implementation\n'
                    '\n'
                    '### 1. Foundations\n'
                    '\n'
                    'Groundwork.\n'
                    '\n'
                    '## Push audit\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over the accumulated diff.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_audit_section_after_a_phase_table_is_the_last_phase(self):
        # shakenfist's PLAN-qemu-futures.md: an Execution table whose
        # rows point at per-phase plan files, and the audit written as
        # a section under the same heading. Nothing describes a phase
        # below the audit, so the audit is still last.
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '| Phase | Plan | Status |\n'
                    '|-------|------|--------|\n'
                    '| 1. Foundations | TBD | Not started |\n'
                    '| 2. Deploy | TBD | Not started |\n'
                    '\n'
                    '### Push audit\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over the accumulated diff.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_audit_section_above_the_last_phase_is_not_last(self):
        """A table-driven plan whose audit section is outrun.

        The audit section sits after the Execution table but before
        the section describing the plan's final phase, so the phase
        the table numbers last is described below the audit and
        nothing audits it. Comparing the section against the table row
        rather than against the phase's own section passed this.

        A section carries no Status cell -- that is what makes it a
        section rather than a phase -- so the remedy is conditional
        here for the same reason it is for a phase whose status the
        plan does not record: asserting the reorder tells an author
        whose audit has already run to write a false record of what
        was audited.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '| Phase | Status |\n'
                    '|-------|--------|\n'
                    '| 1. Foundations | Complete |\n'
                    '| 2. Deploy | Not started |\n'
                    '\n'
                    '### 1. Foundations\n'
                    '\n'
                    'Groundwork.\n'
                    '\n'
                    '## Push audit\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over phase 1.\n'
                    '\n'
                    '### 2. Deploy\n'
                    '\n'
                    'Work the audit above cannot have covered.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        # The section is seen, and the phase that outran it is named.
        # Both matter: if the section stopped being read as outrun the
        # plan would pass, and if it stopped being read at all the
        # finding would be "no push audit phase" rather than this.
        self.assert_fail(result, containing='push audit section')
        self.assertIn('come after it', result['details'])
        self.assertIn('2. Deploy', result['details'])
        # Neither remedy is asserted on its own.
        self.assertIn('if it has not run', result['details'])
        self.assertIn('append a new push audit phase if it has',
                      result['details'])

    def test_dash_separated_headings_are_read_as_phases(self):
        """"### Phase 1 -- Foundations" is a phase, not prose.

        The separator between a phase's number and its name is
        presentation. Accepting only "." ":" and ")" meant a plan
        written entirely with dashes had no phases this check could
        read, so it was reported as unjudged -- the silent skip this
        criterion exists to remove -- rather than passed or failed on
        what it actually says.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Phases\n'
                    '\n'
                    '### Phase 1 -- Foundations\n'
                    '\n'
                    'Groundwork.\n'
                    '\n'
                    '### Phase 2 -- Push audit\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over the accumulated diff.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)
        # Passing is not enough on its own: a plan with no phases at
        # all also avoids failing. The plan must have been judged.
        self.assertNotIn('PLAN-one.md', result['details'])

    def test_dash_separated_heading_does_not_hide_an_outrun_audit(self):
        """test_audit_section_above_the_last_phase_is_not_last, dashed.

        The same fixture with "### 2. Deploy" written "### 2 -- Deploy".
        The dash form matching nothing did not merely lose a phase: it
        dropped the audit section's comparison back to the table row,
        which every heading in the document sits below, so an outrun
        audit was reported as compliant. One character turned a
        correct finding into a false pass.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '| Phase | Status |\n'
                    '|-------|--------|\n'
                    '| 1. Foundations | Complete |\n'
                    '| 2. Deploy | Not started |\n'
                    '\n'
                    '### 1. Foundations\n'
                    '\n'
                    'Groundwork.\n'
                    '\n'
                    '## Push audit\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over phase 1.\n'
                    '\n'
                    '### 2 -- Deploy\n'
                    '\n'
                    'Work the audit above cannot have covered.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='push audit section')
        self.assertIn('come after it', result['details'])
        # Quoted from the table row rather than from the heading: the
        # heading supplies the anchor that makes the audit outrun, and
        # the row supplies the name the author will search for.
        self.assertIn('2. Deploy', result['details'])

    def test_closing_hash_audit_heading_is_read(self):
        """"## Push audit ##" is a heading named "Push audit".

        Closing hashes are ATX syntax, never part of a heading's name.
        Leaving them on failed a compliant plan with a message quoting
        a heading back with stray hashes on it -- and that message is
        filed verbatim as an issue on another repository, which is the
        expensive direction to be wrong in.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Phases\n'
                    '\n'
                    '### Phase 1: Foundations\n'
                    '\n'
                    'Groundwork.\n'
                    '\n'
                    '## Push audit ##\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over the accumulated diff.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_runbook_named_only_inside_a_fence_does_not_count(self):
        """A fenced example is not the phase running the runbook.

        Every other read here blanks fenced code first, so that sample
        text is not mistaken for structure. This clause read the raw
        file, which meant a plan *about* the push audit convention --
        one that shows the runbook in an example block and never runs
        it -- satisfied the requirement by quoting it.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Phases\n'
                    '\n'
                    '### Phase 1: Foundations\n'
                    '\n'
                    'Groundwork.\n'
                    '\n'
                    '### Phase 2: Push audit\n'
                    '\n'
                    'The convention asks a plan to end by running the\n'
                    'runbook, like so:\n'
                    '\n'
                    '```\n'
                    'cat PUSH-AUDIT.md\n'
                    '```\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='never names PUSH-AUDIT.md')

    def test_bare_phase_cells_named_by_their_sections_pass(self):
        """A Phase column of "Phase 1", "Phase 2" and named sections.

        The whole row is read where the Phase cell is a bare number,
        on the reasoning that such a plan describes its phases in a
        later column. A plan that describes them in section headings
        instead was reported as having no audit phase at all -- a
        false failure whose message denied the phase existed, filed
        as an issue against a plan that had done everything asked of
        it.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '| Phase | Status |\n'
                    '|-------|--------|\n'
                    '| Phase 1 | Complete |\n'
                    '| Phase 2 | Not started |\n'
                    '\n'
                    '### Phase 1: Foundations\n'
                    '\n'
                    'Groundwork.\n'
                    '\n'
                    '### Phase 2: Push audit\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over the accumulated diff.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_numbered_findings_below_the_audit_section_pass(self):
        """A plan that ran its audit and wrote the findings up.

        The findings are numbered from one, exactly as the phases
        are. Anchoring every numbered heading dragged each phase's
        anchor below the audit section and reported the plan for
        putting its audit in the wrong place -- telling an author who
        had run the audit this criterion asks for to move it below
        its own findings list.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '| Phase | Status |\n'
                    '|-------|--------|\n'
                    '| 1. Build | Complete |\n'
                    '| 2. Ship | Complete |\n'
                    '\n'
                    '## Push audit\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over the accumulated diff.\n'
                    '\n'
                    '## Findings\n'
                    '\n'
                    '### 1. A defect we noticed\n'
                    '\n'
                    'Fixed in review.\n'
                    '\n'
                    '### 2. Another defect\n'
                    '\n'
                    'Filed as an issue.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_a_plan_linked_by_absolute_url_is_not_judged(self):
        """An index row pointing at another repository's plan.

        A superseded-by or mirrored plan is linked by URL, and nothing
        under this repository's docs/plans/ can answer for it. Reading
        the basename off the URL judged a same-named local file as
        though the index had linked it -- PLAN-two.md here is not
        indexed at all and does not carry the phase -- and where no
        local file matched, named the plan in the verdict as one whose
        file is missing, which reads as a broken link when the link is
        fine.
        """
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build']),
                'PLAN-two.md': self._plan(['Build', 'Ship']),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
                '| 2026-01-02 | [Two](https://github.com/shakenfist/ryll/'
                'blob/main/docs/plans/PLAN-two.md) | Elsewhere '
                '| In progress |\n'
            ),
        )
        self.assert_pass(result)
        self.assertNotIn('PLAN-two.md', result['details'])
        self.assertNotIn('no file under docs/plans/', result['details'])

    def test_a_near_miss_audit_heading_is_named(self):
        # "Push audit phase" is not read as a phase, deliberately, so
        # that "Push audit findings" is not either. Saying the plan
        # has no push audit phase denied a heading its author can see
        # on the page; the heading is named and the shapes that are
        # read are spelled out instead.
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '| Phase | Status |\n'
                    '|-------|--------|\n'
                    '| 1. Foundations | Complete |\n'
                    '\n'
                    '## Push audit phase\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over the accumulated diff.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='"Push audit phase" heading')
        self.assertIn('headed exactly "Push audit"', result['details'])

    def test_a_bare_number_phase_is_quoted_by_its_row(self):
        # `phase 8 is "8"` tells a reader who has only the issue body
        # what the phase number already told them. The row names
        # something.
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '| Phase | Work | Status |\n'
                    '|-------|------|--------|\n'
                    '| 1 | Foundations | Complete |\n'
                    '| 8 | Ship the thing | Not started |\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='phase 8')
        self.assertIn('Ship the thing', result['details'])
        self.assertNotIn('phase 8 is "8"', result['details'])

    def test_a_later_column_mentioning_an_audit_is_not_a_phase(self):
        # The whole row is read only where the Phase cell is a bare
        # number. A named phase answers for itself, so a Notes column
        # that happens to say "push audit" does not pass the plan.
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '| Phase | Status | Notes |\n'
                    '|-------|--------|-------|\n'
                    '| 1. Foundations | Complete | groundwork |\n'
                    '| 2. Deploy | Not started | replaces the push '
                    'audit approach, see PUSH-AUDIT.md |\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='no push audit phase')
        self.assertIn('2. Deploy', result['details'])

    def test_numbered_prose_sections_are_not_read_as_phases(self):
        # A findings list numbered like phases, outside any execution
        # section, must not be judged as one -- that reading fails
        # every follow-up plan in the fleet for not ending its list of
        # bugs with an audit.
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Findings\n'
                    '\n'
                    '### 1. A bug\n'
                    '\n'
                    'Prose.\n'
                    '\n'
                    '### 2. Another bug\n'
                    '\n'
                    'Prose.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('PLAN-one.md', result['details'])

    def test_phases_under_a_workstreams_heading_are_read(self):
        """divergulent's PLAN-release-1.0.md, which escaped the check.

        Eight numbered sections under "Must-do workstreams", tracked
        as phases in that repository's index. They are phases in
        substance, and the only reason the check missed them was the
        word in the enclosing heading.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Must-do workstreams\n'
                    '\n'
                    '### 1. Finish the cache\n'
                    '\n'
                    'Work.\n'
                    '\n'
                    '### 2. Trust hardening\n'
                    '\n'
                    'More work.\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='no push audit phase')
        self.assertIn('Trust hardening', result['details'])

    def test_unjudged_plans_are_named_alongside_failures(self):
        # The fail path names them too. A repository reading its
        # issue must be able to see the plans the check did not judge
        # as well as the ones it did.
        result = self._check(
            {
                'PLAN-one.md': self._plan(['Build']),
                'PLAN-loose.md': '# Loose ends\n\n## Steps\n\nProse.\n',
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
                '| 2026-02-01 | [Loose](PLAN-loose.md) | Bits | Blocked |\n'
            ),
        )
        self.assert_fail(result, containing='PLAN-one.md')
        self.assertIn('no phases this check can read', result['details'])
        self.assertIn('PLAN-loose.md', result['details'])

    def test_phase_described_in_a_later_column_is_read(self):
        # A Phase column holding a bare number describes the phase in
        # a later column, so the whole row is what names the audit.
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Phases\n'
                    '\n'
                    '| Phase | Status | Content |\n'
                    '|-------|--------|---------|\n'
                    '| 1 | Complete | Groundwork |\n'
                    '| 2 | Not started | Push audit: runs '
                    '`PUSH-AUDIT.md` over the whole plan |\n'
                ),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_phase_count_column_index_shape(self):
        # shakenfist's index carries a phase count column. The count
        # says nothing about which phases exist, so the check reads
        # the plan file and the count is ignored.
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build']),
                'PLAN-two.md': self._plan(['Measure']),
            },
            index=(
                '| Date | Plan | Intent | Status | Phases |\n'
                '|------|------|--------|--------|--------|\n'
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress '
                '| 1 of 2 |\n'
                '| 2026-02-01 | [Two](PLAN-two.md) | Do two | Complete '
                '| 1 of 1 |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('1 terminal-status', result['details'])

    def test_index_without_a_phase_column_shape(self):
        # This repository's index deliberately carries a status and no
        # phase column at all.
        result = self._check(
            {'PLAN-one.md': self._audit_plan(['Build'])},
            index=(
                '# Plans index\n'
                '\n'
                'Where a plan is phased its phases are sections inside\n'
                'it; this page carries only the one-line status.\n'
                '\n' + self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_pass(result)

    def test_inline_phases_list_index_shape(self):
        # divergulent's Phases cell is an inline list of phase names
        # with tick marks, and it links the phase plans. Those links
        # are phase files rather than master plans, and reading them
        # as master plans would judge each phase of a plan as a plan.
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build']),
                'PLAN-one-phase-01-build.md': self._plan(['Build']),
            },
            index=(
                '| Date | Plan | Phases | Status |\n'
                '|------|------|--------|--------|\n'
                '| 2026-01-01 | [PLAN-one.md](PLAN-one.md) | 1. Build '
                '[plan](PLAN-one-phase-01-build.md) ✓ · 2. Push '
                'audit ◐ | In progress |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('1 incomplete master plan(s)', result['details'])

    def test_status_is_not_taken_from_another_plans_row(self):
        # A description cell that mentions a second plan must not hand
        # it the first plan's status, or a Complete row silently
        # exempts a plan that is still running. The plan linked from
        # the Intent column records no status of its own, so it is
        # named as statusless rather than judged -- but it must not be
        # counted among the terminal-status plans, which is the thing
        # inheriting a status would do and the thing this test is for.
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build']),
                'PLAN-two.md': self._plan(['Measure']),
            },
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Follows on from '
                '[Two](PLAN-two.md) | Complete |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('1 terminal-status plan(s)', result['details'])
        self.assertIn(
            '1 plan(s) the index links without recording a status, not '
            'judged: PLAN-two.md', result['details'])

    def test_bullet_list_index_records_no_status_and_is_not_judged(self):
        # occystrap's index names its plans in a bullet list and
        # records no status anywhere. plan_index_entries returns None
        # for a prose or bullet link exactly as it does for an empty
        # cell in a table, so the verdict is worded about the index
        # rather than about a row -- and this is the shape it is
        # actually worded for.
        result = self._check(
            {'PLAN-one.md': self._plan(['Build'])},
            index='# Plans\n\n* [One](PLAN-one.md) -- does one thing.\n',
        )
        self.assert_pass(result)
        self.assertIn('without recording a status', result['details'])
        self.assertIn('PLAN-one.md', result['details'])
        self.assertNotIn('no push audit phase', result['details'])

    def test_table_without_a_status_column_is_not_judged_but_is_named(self):
        """A plan nobody has said is open is not told to acquire a phase.

        The carve-out turns on the status, so a plan the index never
        placed on either side of it cannot be judged: demanding a push
        audit phase would demand the one thing the shared block's
        carve-out may forbid, and the check cannot tell which. Named
        rather than dropped, because a plan walked past silently is
        indistinguishable from one that passed.

        This is the first of the three ways a table reaches the
        bucket: no Status column, so plan_index_entries never enters
        the 'status' in header branch at all. The other two are the
        two tests below, which use a header that does carry the
        column.
        """
        result = self._check(
            {'PLAN-one.md': self._plan(['Build'])},
            index=(
                self.NO_STATUS_HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn(
            '1 plan(s) the index links without recording a status, not '
            'judged: PLAN-one.md', result['details'])
        self.assertNotIn('no push audit phase', result['details'])

    def test_row_stopping_before_the_status_column_is_not_judged(self):
        # A separate branch from the test above: the header names the
        # column, but this row has only three cells, so the column
        # index is past the end of the row and no status is read
        # (column < len(cells) is false). This is the shape the
        # criterion's specification calls an opt-out nothing detects,
        # and it is undetected precisely because plan-index reads no
        # cell here either -- see the blank-cell test below, which is
        # the case that *is* caught.
        result = self._check(
            {'PLAN-one.md': self._plan(['Build'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn(
            '1 plan(s) the index links without recording a status, not '
            'judged: PLAN-one.md', result['details'])
        self.assertNotIn('no push audit phase', result['details'])

    def test_blank_status_cell_is_not_judged_here(self):
        # The third way in: the row reaches the column and the cell is
        # empty. Two independent normalisations carry it to the same
        # bucket -- the "or None" on plan_cell_text, and the "if not
        # status" the run loop tests with -- so this asserts the
        # property rather than either line, and breaking one alone
        # leaves it green. That was measured, not assumed.
        #
        # Unlike the two shapes above, this one does not escape the
        # fleet: plan-index fails an empty cell as a status outside
        # the shared vocabulary. The pair is asserted in PlanIndexTest
        # so that a change to that half cannot quietly widen the
        # opt-out the specification describes.
        result = self._check(
            {'PLAN-one.md': self._plan(['Build'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn(
            '1 plan(s) the index links without recording a status, not '
            'judged: PLAN-one.md', result['details'])
        self.assertNotIn('no push audit phase', result['details'])

    def test_the_same_row_with_a_status_is_failed_as_before(self):
        # The pair to the test above: the same plan, the same index,
        # one status cell added. Without this, a defect that stopped
        # judging every plan in the fleet leaves that test green.
        result = self._check(
            {'PLAN-one.md': self._plan(['Build'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
            ),
        )
        self.assert_fail(result, containing='PLAN-one.md')
        self.assertIn('no push audit phase', result['details'])

    def test_an_index_of_only_statusless_plans_is_not_n_a(self):
        # occystrap's shape once this lands: every plan the index
        # links is statusless and nothing else is. The early return
        # that reports "links no master plans" has to account for the
        # new bucket, or a repository linking two plans is reported as
        # linking none -- an N/A claiming there is nothing here, when
        # what there is is a silence somebody has to look at.
        result = self._check(
            {
                'PLAN-one.md': self._plan(['Build']),
                'PLAN-two.md': self._audit_plan(['Measure']),
            },
            index=(
                self.NO_STATUS_HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one |\n'
                '| 2026-02-01 | [Two](PLAN-two.md) | Do two |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn(
            '2 plan(s) the index links without recording a status, not '
            'judged: PLAN-one.md, PLAN-two.md', result['details'])

    def test_a_statusless_link_to_no_file_is_named_as_unresolved(self):
        # The file is looked for before the status is read, and the
        # order is easy to invert. A link naming nothing is a broken
        # link whatever the index says about its status, and calling
        # it statusless would send a repository looking for a status
        # cell to fill in rather than for a file that moved.
        result = self._check(
            {'PLAN-one.md': self._audit_plan(['Build'])},
            index=(
                self.NO_STATUS_HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one |\n'
                '| 2026-01-02 | [Gone](PLAN-gone.md) | Do two |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn(
            '1 plan(s) the index links without recording a status, not '
            'judged: PLAN-one.md', result['details'])
        self.assertIn(
            '1 plan(s) the index links but no file under docs/plans/ '
            'matches, not judged: PLAN-gone.md', result['details'])

    def test_a_statusless_unphased_plan_is_named_as_statusless(self):
        # Both reasons to decline apply here, and which one is
        # reported is a decision rather than an accident of where the
        # bucket happens to sit in the loop. Not knowing whether a
        # plan is open is the stronger reason: an unphased plan is one
        # the check could not read, a statusless one is a plan it was
        # never told it may judge.
        result = self._check(
            {'PLAN-loose.md': '# Loose ends\n\n## Steps\n\nProse.\n'},
            index=(
                self.NO_STATUS_HEADER +
                '| 2026-01-01 | [Loose](PLAN-loose.md) | Bits |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn(
            '1 plan(s) the index links without recording a status, not '
            'judged: PLAN-loose.md', result['details'])
        self.assertNotIn('no phases this check can read', result['details'])

    def test_two_table_index_judges_only_the_table_with_statuses(self):
        # ryll's actual shape: `## Master plans` carries
        # Date | Plan | Intent | Status | Phases, and
        # `## Standalone plans` below it carries Date | Plan | Intent.
        # The standalone entries stop being judged; the master plans
        # above them are judged exactly as before, in the same index.
        result = self._check(
            {
                'PLAN-one.md': self._plan(['Build']),
                'PLAN-notes.md': self._plan(['Tidy']),
            },
            index=(
                '## Master plans\n'
                '\n'
                '| Date | Plan | Intent | Status | Phases |\n'
                '|------|------|--------|--------|--------|\n'
                '| 2026-01-01 | [One](PLAN-one.md) | Do one '
                '| In progress | 1 |\n'
                '\n'
                '## Standalone plans\n'
                '\n'
                '| Date | Plan | Intent |\n'
                '|------|------|--------|\n'
                '| 2026-02-01 | [Notes](PLAN-notes.md) | Bits |\n'
            ),
        )
        self.assert_fail(result, containing='PLAN-one.md (')
        self.assertIn(
            '1 plan(s) the index links without recording a status, not '
            'judged: PLAN-notes.md', result['details'])

    def test_unresolvable_link_is_left_to_the_link_checks(self):
        # The broken link itself is docs-external-links' finding, so
        # this check does not fail for it -- but it names the plan it
        # could not read rather than dropping it silently.
        result = self._check(
            {},
            index=(
                self.HEADER +
                '| 2026-01-01 | [Gone](PLAN-gone.md) | Do one | In progress '
                '|\n'
            ),
        )
        self.assert_skip(result, containing='PLAN-gone.md')

    def test_unresolvable_link_is_named_alongside_judged_plans(self):
        result = self._check(
            {'PLAN-one.md': self._audit_plan(['Build'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
                '| 2026-01-02 | [Gone](PLAN-gone.md) | Do two | In progress '
                '|\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('PLAN-gone.md', result['details'])
        self.assertIn('not judged', result['details'])

    def test_plan_linked_from_a_subdirectory_is_judged(self):
        # Archived plans live in docs/plans/completed/, and an index
        # links them by that path. Flattening the link to its basename
        # left a path that does not exist, so the plan was skipped:
        # not judged, not carved out, not named.
        result = self._check(
            {'completed/PLAN-one.md': self._plan(['Build'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](completed/PLAN-one.md) | Do one | '
                'In progress |\n'
            ),
        )
        self.assert_fail(result, containing='PLAN-one.md')
        self.assertIn('no push audit phase', result['details'])

    def test_plan_linked_by_a_path_that_moved_is_found_by_name(self):
        # A link written from the repository root, or one left behind
        # by a plan that has since been archived, still names a file
        # the repository has. Finding it by name is what the rest of
        # this module does with a bare plan reference.
        result = self._check(
            {'completed/PLAN-one.md': self._audit_plan(['Build'])},
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](docs/plans/PLAN-one.md) | Do one | '
                'In progress |\n'
            ),
        )
        self.assert_pass(result)
        self.assertIn('1 incomplete master plan(s)', result['details'])

    def test_unphased_only_repository_does_not_lead_with_a_zero(self):
        # Nothing was measured here, and a verdict opening "0 ... end
        # with a PUSH-AUDIT.md phase" reads as a claim that it was.
        unphased = '# A plan\n\nJust prose, no phases.\n'
        result = self._check(
            {'PLAN-one.md': unphased, 'PLAN-two.md': unphased},
            index=(
                self.HEADER +
                '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
                '| 2026-01-02 | [Two](PLAN-two.md) | Do two | In progress |\n'
            ),
        )
        self.assert_pass(result)
        self.assertFalse(
            result['details'].startswith('0 '), result['details'])
        self.assertIn('no phases this check can read', result['details'])
        self.assertIn('PLAN-one.md', result['details'])

    ONE_ROW = (
        '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'
    )

    def test_a_shell_comment_in_a_fence_does_not_end_a_phase_section(self):
        """A `#` comment in a snippet is not a heading.

        The bare phase table below is only read as a phase table
        because it sits under a heading naming execution. Popping the
        heading stack on a shell comment took the table out of that
        section, and the plan came back with no phases the check could
        read -- passing in silence, which is the worst of the three.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    'Regenerate the tables first:\n'
                    '\n'
                    '```bash\n'
                    '# refresh the compliance page\n'
                    'tools/audit.sh\n'
                    '```\n'
                    '\n'
                    '| Phase | Status |\n'
                    '|-------|--------|\n'
                    '| 1. Build | Complete |\n'
                    '| 2. Push audit | Not started |\n'
                    '\n'
                    'Phase 2 runs `PUSH-AUDIT.md`.\n'
                ),
            },
            index=self.HEADER + self.ONE_ROW,
        )
        self.assert_pass(result)
        self.assertNotIn('no phases this check can read', result['details'])
        self.assertIn('1 incomplete master plan(s)', result['details'])

    def test_an_example_phase_heading_in_a_fence_is_not_a_phase(self):
        # A plan showing what a phase section looks like invented a
        # phase 9, and the plan failed for an audit that is not last.
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build']) + (
                    '\n'
                    'Write a phase section like this:\n'
                    '\n'
                    '```markdown\n'
                    '### 9. Cleanup\n'
                    '\n'
                    'Tidy up.\n'
                    '```\n'
                ),
            },
            index=self.HEADER + self.ONE_ROW,
        )
        self.assert_pass(result)
        self.assertNotIn('not last', result['details'])

    def test_an_example_phase_table_in_a_fence_adds_no_phase(self):
        # The same for a fenced example of the Execution table itself,
        # which is what a plan about plans shows its readers.
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build']) + (
                    '\n'
                    'Write the Execution table like this:\n'
                    '\n'
                    '```markdown\n'
                    '| Phase | Status |\n'
                    '|-------|--------|\n'
                    '| 3. Example | Not started |\n'
                    '```\n'
                ),
            },
            index=self.HEADER + self.ONE_ROW,
        )
        self.assert_pass(result)
        self.assertNotIn('not last', result['details'])

    def test_a_plan_linked_only_from_a_fenced_index_row_is_not_judged(self):
        # An index showing an example row is sample text. Reading its
        # link as a registration judges a plan the index never lists,
        # and a repository documenting its own index conventions would
        # be judged on the file its example happens to name.
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build']),
                'PLAN-two.md': self._plan(['Build', 'Ship']),
            },
            index=(
                self.HEADER + self.ONE_ROW +
                '\n'
                'Add a row like this one:\n'
                '\n'
                '```markdown\n'
                '| 2026-02-02 | [Two](PLAN-two.md) | Do two | Proposed |\n'
                '```\n'
            ),
        )
        self.assert_pass(result)
        self.assertNotIn('PLAN-two.md', result['details'])

    def test_a_section_audit_with_no_status_leaves_the_remedy_open(self):
        """A heading-based plan's audit phase carries no status cell.

        Both remedies are still possible, and the wrong one is the
        expensive one: moving a finished audit phase to the end is the
        false record of what was audited that this criterion exists to
        prevent. So the message states what is seen and lets the
        author pick, the way the terminal-status message does.
        """
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '### 1. Build\n'
                    '\n'
                    'Groundwork.\n'
                    '\n'
                    '### 2. Push audit\n'
                    '\n'
                    'Ran `PUSH-AUDIT.md` over phases 1 and 2.\n'
                    '\n'
                    '### 3. Reopened work\n'
                    '\n'
                    'More work arrived after the audit ran.\n'
                ),
            },
            index=self.HEADER + self.ONE_ROW,
        )
        self.assert_fail(result, containing='phase 2 is the push audit phase')
        self.assertIn('records no status', result['details'])
        self.assertIn('Reopened work', result['details'])
        # Neither remedy is asserted on its own.
        self.assertIn('if it has not run', result['details'])
        self.assertIn('append a new one if it has', result['details'])

    def test_bare_phase_headings_are_read(self):
        # "### Phase 1", "### Phase 2" with no title. The number is
        # explicit enough to read, and the section's own prose says
        # what the phase is, so the plan is judged rather than named
        # as one the check could not read.
        result = self._check(
            {
                'PLAN-one.md': (
                    '# A plan\n'
                    '\n'
                    '## Execution\n'
                    '\n'
                    '### Phase 1\n'
                    '\n'
                    'Build the thing.\n'
                    '\n'
                    '### Phase 2\n'
                    '\n'
                    'Run `PUSH-AUDIT.md` over the accumulated diff.\n'
                ),
            },
            index=self.HEADER + self.ONE_ROW,
        )
        self.assert_pass(result)
        self.assertNotIn('no phases this check can read', result['details'])

    def test_a_bare_numbered_heading_is_still_not_a_phase(self):
        # Only the explicit "Phase N" form may omit its title. A bare
        # "### 3" is the numbered subsection that plans write for
        # findings lists, and reading it as a phase would report a
        # plan for not ending its findings with an audit.
        result = self._check(
            {
                'PLAN-one.md': self._audit_plan(['Build']) + (
                    '\n'
                    '## Push audit findings\n'
                    '\n'
                    '### 3\n'
                    '\n'
                    'Something the audit turned up.\n'
                ),
            },
            index=self.HEADER + self.ONE_ROW,
        )
        self.assert_pass(result)
        self.assertNotIn('not last', result['details'])

    def test_two_audit_phases_pass(self):
        # The shape the specification's fix instructions ask an author
        # to produce: a finished audit, later work, and a second audit
        # covering it. The last phase is still the audit phase.
        result = self._check(
            {
                'PLAN-one.md': self._plan([
                    ('Build', 'Complete'),
                    ('Push audit', 'Complete'),
                    ('Reopened work', 'Complete'),
                    ('Push audit', 'Not started'),
                ]) + '\nEach audit phase runs `PUSH-AUDIT.md`.\n',
            },
            index=self.HEADER + self.ONE_ROW,
        )
        self.assert_pass(result)


class PushAuditRunbookRangeTest(unittest.TestCase):
    """This repository's own PUSH-AUDIT.md states an explicit range.

    Three plans recorded the `main...HEAD` defect and none fixed it,
    because the only thing standing between the runbook and its
    return was a person noticing. Against a stale local `main` the
    range silently widens; against work that has already landed it is
    empty, and an empty diff reads as a clean audit rather than as no
    audit. This test is that noticing, done on every run.

    `origin/main...HEAD` is the documented default and contains the
    forbidden string as a substring, so the pattern requires the
    match to be unqualified.
    """

    BARE_RANGE_RE = re.compile(r'(^|[^/])main\.\.\.HEAD')

    def test_no_diff_command_uses_a_bare_main_head_range(self):
        path = os.path.join(REPO_ROOT, 'PUSH-AUDIT.md')
        with open(path) as f:
            hits = [
                (n, line.rstrip()) for n, line in enumerate(f, 1)
                if self.BARE_RANGE_RE.search(line)
            ]
        self.assertEqual(
            [], hits,
            'PUSH-AUDIT.md has regained a bare main...HEAD range; use '
            '"${AUDIT_RANGE:-origin/main...HEAD}" instead')


class PushAuditRunbookPathspecTest(unittest.TestCase):
    """No option in the runbook sits after `--`, where git reads paths.

    `git diff ... -- 'templates/shared-blocks/*.md' --name-only`
    printed 278 lines of patch for a one-commit range where the intent
    was a list of file names, because everything after `--` is a
    pathspec and `--name-only` became a path that matched nothing
    (#309). A wave 1 check whose output is the wrong shape is a check
    the auditor reads past: there is no error, just more than was
    asked for.

    The two surviving copies of the mistake would be a flag on any of
    fourteen commands, so this is a property of the file rather than
    of the one line that had it.
    """

    def _commands(self):
        """Every git command in the runbook, continuations joined.

        Returns (line number, tokens) with the pipeline cut at the
        first *bare* `|` token: what follows is grep or awk, whose
        options are its own business.

        Tokenised with shlex rather than cut at the first `|`
        character and split on whitespace. A literal pipe inside a
        quoted argument -- `git log --grep='a|b' -- path` -- truncates
        a character-level cut, which drops the command's `--` and
        makes the pathspec test skip it with nothing to say. No
        command in the runbook has that shape today, which is the
        reason to tokenise properly rather than to wait for one: a
        test that stops looking is indistinguishable from a test that
        looked and found nothing.
        """
        with open(os.path.join(REPO_ROOT, 'PUSH-AUDIT.md')) as f:
            lines = f.read().splitlines()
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
                    f'PUSH-AUDIT.md line {lineno} does not tokenise '
                    f'({error}): {command}')
            if '|' in tokens:
                tokens = tokens[:tokens.index('|')]
            tokenised.append((lineno, tokens))
        self.assertTrue(tokenised, 'no git commands found in PUSH-AUDIT.md')
        return tokenised

    def test_every_git_command_is_found(self):
        # Without this the test below passes on an empty list, which
        # is what a change to how the runbook formats its commands
        # would produce.
        self.assertEqual(15, len(self._commands()))

    def test_every_command_tokenises_to_a_git_invocation(self):
        """Nothing was truncated into something that is not a command.

        The count above catches the parse breaking wholesale. This
        catches one command being cut short: a truncated command still
        counts, and still begins `git`, but loses the tail where the
        pathspec separator lives. Asserting the subcommand survives
        and that nothing is left holding a bare quote is the cheapest
        statement that each command reached its end.
        """
        for lineno, tokens in self._commands():
            self.assertEqual('git', tokens[0], f'line {lineno}: {tokens}')
            self.assertGreater(len(tokens), 1, f'line {lineno}: {tokens}')
            for token in tokens:
                self.assertNotIn(
                    "'", token,
                    f'line {lineno} kept a quote in a token, so the '
                    f'command was split rather than tokenised: {tokens}')

    def test_no_option_follows_the_pathspec_separator(self):
        offenders = []
        for lineno, tokens in self._commands():
            if '--' not in tokens:
                continue
            after = tokens[tokens.index('--') + 1:]
            offenders.extend(
                f'line {lineno}: {token}' for token in after
                if token.startswith('-')
            )
        self.assertEqual(
            [], offenders,
            'PUSH-AUDIT.md puts an option after `--`, where git reads it '
            'as a pathspec; move it before the separator: '
            + '; '.join(offenders))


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
    # file names; the git diff half is the line before it.
    GREP_MARKER = 'PLAN-[A-Za-z0-9._-]+'

    def _command(self):
        with open(os.path.join(REPO_ROOT, 'PUSH-AUDIT.md')) as f:
            lines = f.read().splitlines()
        found = [n for n, line in enumerate(lines)
                 if self.GREP_MARKER in line and 'grep' in line]
        self.assertEqual(
            1, len(found),
            'expected exactly one plan-reference grep in PUSH-AUDIT.md')
        diff_line = lines[found[0] - 1]
        self.assertTrue(diff_line.startswith('git diff '), diff_line)
        self.assertTrue(diff_line.endswith('\\'), diff_line)
        return diff_line[:-1] + lines[found[0]]

    def test_plans_directories_are_excluded_and_nothing_else(self):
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
        fixture.write_all({path: f'# phase 5 {path}\n' for path in paths})
        fixture.commit('add references')

        result = subprocess.run(
            ['bash', '-c', self._command()], cwd=tmp.name,
            env=dict(os.environ, AUDIT_RANGE='HEAD^..HEAD'),
            capture_output=True, text=True)
        self.assertEqual('', result.stderr)
        hits = sorted(
            path for path in paths
            if re.search(rf'phase 5 {re.escape(path)}$', result.stdout,
                         re.MULTILINE))
        self.assertEqual(
            sorted(path for path, expected in paths.items() if expected),
            hits, result.stdout)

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
        fixture.write('scripts/tool.py', ''.join(f'# {shape} here\n' for shape in shapes))
        fixture.commit('add references')

        result = subprocess.run(
            ['bash', '-c', self._command()], cwd=tmp.name,
            env=dict(os.environ, AUDIT_RANGE='HEAD^..HEAD'),
            capture_output=True, text=True)
        self.assertEqual('', result.stderr)
        for shape in shapes:
            expected = bool(plans.PLAN_HISTORY_RE.search(shape))
            found = f'# {shape} here' in result.stdout
            self.assertEqual(expected, found, shape)
        self.assertNotIn('# step 3 here', result.stdout)
        self.assertIn('# phase 12ab here', result.stdout)


class PushAuditTest(CheckTestCase):
    check_class = plans.PushAudit

    def setUp(self):
        super().setUp()
        # A private canonical blocks directory so the tests do not
        # depend on the real templates/shared-blocks/ content.
        self.blocks_dir = self.tempdir()
        self.readme_block = (
            '<!-- shared-block: readme-discipline v2 -->\n'
            'Canonical wording.\n'
            '<!-- shared-block-end -->\n'
        )
        # A different version number, so the tests prove versions are
        # tracked per block rather than globally.
        self.comment_block = (
            '<!-- shared-block: comment-proportion v3 -->\n'
            'Comment wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.phase_block = (
            '<!-- shared-block: plan-phase-references v1 -->\n'
            'Phase wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.llm_doc_block = (
            '<!-- shared-block: llm-doc-discipline v1 -->\n'
            'Agent doc wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.path_block = (
            '<!-- shared-block: path-traversal-review v1 -->\n'
            'Path wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.python_block = (
            '<!-- shared-block: python-version-discipline v1 -->\n'
            'Python wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.tests_block = (
            '<!-- shared-block: functional-test-coverage v1 -->\n'
            'Testing wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.diagram_block = (
            '<!-- shared-block: diagram-discipline v1 -->\n'
            'Diagram wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.size_block = (
            '<!-- shared-block: source-file-size v1 -->\n'
            'File size wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.code_refs_block = (
            '<!-- shared-block: plan-references-in-code v1 -->\n'
            'Code plan reference wording.\n'
            '<!-- shared-block-end -->\n'
        )
        for name, block in (
            ('readme-discipline', self.readme_block),
            ('llm-doc-discipline', self.llm_doc_block),
            ('diagram-discipline', self.diagram_block),
            ('comment-proportion', self.comment_block),
            ('source-file-size', self.size_block),
            ('plan-references-in-code', self.code_refs_block),
            ('plan-phase-references', self.phase_block),
            ('path-traversal-review', self.path_block),
            ('python-version-discipline', self.python_block),
            ('functional-test-coverage', self.tests_block),
        ):
            with open(
                os.path.join(self.blocks_dir, f'{name}.md'), 'w'
            ) as f:
                f.write(block)
        self.canonical = (
            f'{self.readme_block}\n{self.llm_doc_block}\n'
            f'{self.diagram_block}\n{self.comment_block}\n'
            f'{self.size_block}\n{self.code_refs_block}\n'
            f'{self.phase_block}\n'
            f'{self.path_block}\n{self.python_block}\n'
            f'{self.tests_block}'
        )

    def _check(self, files):
        # A referencing AGENTS.md is supplied unless the case brings
        # its own, so the block-validation cases below keep testing
        # block validation instead of all failing on the reference
        # check. The reference check has its own cases.
        files = dict(files)
        named = None
        for candidate in ('PUSH-AUDIT.md', 'PUSH-TEMPLATE.md'):
            # `is not None` rather than `in`, so a case using the
            # absent-file sentinel selects the same filename the
            # check will.
            if files.get(candidate) is not None:
                named = candidate
                break
        if named and 'AGENTS.md' not in files:
            files['AGENTS.md'] = f'# Agents\n\nSee {named}.\n'
        # None means "this file is absent", which is how a case opts
        # out of the default AGENTS.md above, and is what write_all
        # means by it too -- so the mapping goes over as it stands.
        self.fixture.write_all(files)
        return self.check(check_args={'blocks_dir': self.blocks_dir})

    def test_not_applicable_without_file(self):
        self.assert_skip(self._check({}), containing='No pre-push audit file')

    def test_an_oversize_runbook_fails_rather_than_being_absent(self):
        for name in ('PUSH-AUDIT.md', 'PUSH-TEMPLATE.md'):
            with self.subTest(name=name):
                self.fresh_fixture()
                result = self._check({name: oversize(self.canonical)})
                self.assert_fail(result, containing=f'{name} could not be read')
                self.assertIn('2 MB read limit', result['details'])

    def test_a_runbook_linked_out_of_the_clone_fails_rather_than_being_absent(self):
        for name in ('PUSH-AUDIT.md', 'PUSH-TEMPLATE.md'):
            with self.subTest(name=name):
                self.fresh_fixture()
                link_outside(self, name, self.canonical)
                result = self._check({})
                self.assert_fail(result, containing=f'{name} could not be read')
                self.assertIn('link out of the repository', result['details'])

    def test_an_unreadable_legacy_file_does_not_stop_a_readable_runbook(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'PUSH-TEMPLATE.md': oversize(self.canonical),
        })
        self.assert_fail(result, containing='legacy filename PUSH-TEMPLATE.md')
        self.assertNotIn('could not be read', result['details'])
        self.assertNotIn('missing shared block', result['details'])

    def test_current_block_passes(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
        })
        self.assert_pass(result)

    def test_legacy_filename_fails(self):
        result = self._check({
            'PUSH-TEMPLATE.md': f'# Audit\n\n{self.canonical}\n',
        })
        self.assert_fail(result, containing='legacy filename')

    def test_missing_block_fails(self):
        result = self._check({'PUSH-AUDIT.md': '# Audit\n'})
        self.assert_fail(result,
                         containing='missing shared block readme-discipline')
        self.assertIn(
            'missing shared block comment-proportion',
            result['details'],
        )

    def test_missing_comment_proportion_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.readme_block}\n',
        })
        self.assert_fail(result,
                         containing='missing shared block comment-proportion')

    def test_missing_llm_doc_discipline_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': (
                f'# Audit\n\n{self.readme_block}\n'
                f'{self.comment_block}\n{self.phase_block}\n'
            ),
        })
        self.assert_fail(result,
                         containing='missing shared block llm-doc-discipline')

    def test_missing_plan_phase_references_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': (
                f'# Audit\n\n{self.readme_block}\n'
                f'{self.comment_block}\n'
            ),
        })
        self.assert_fail(
            result,
            containing='missing shared block plan-phase-references')

    def test_stale_version_fails(self):
        stale = self.canonical.replace('v2', 'v1')
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{stale}\n',
        })
        self.assert_fail(
            result, containing='stale (v1 embedded, v2 current; copy it verbatim')
        self.assertIn(
            'copy it verbatim from templates/shared-blocks/'
            'readme-discipline.md in the development repository',
            result['details'])

    def test_drifted_content_fails(self):
        drifted = self.canonical.replace(
            'Canonical wording.', 'Mutated wording.'
        )
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{drifted}\n',
        })
        self.assert_fail(result, containing='drifted')

    def test_trailing_whitespace_is_ignored(self):
        padded = self.canonical.replace(
            'Canonical wording.', 'Canonical wording.   '
        )
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{padded}\n',
        })
        self.assert_pass(result)

    def test_unknown_block_fails(self):
        content = (
            f'# Audit\n\n{self.canonical}\n'
            '<!-- shared-block: no-such-block v1 -->\n'
            'Words.\n'
            '<!-- shared-block-end -->\n'
        )
        result = self._check({'PUSH-AUDIT.md': content})
        self.assert_fail(result,
                         containing='unknown shared block no-such-block')

    def test_missing_end_marker_fails(self):
        content = (
            '# Audit\n\n'
            '<!-- shared-block: readme-discipline v2 -->\n'
            'Canonical wording.\n'
        )
        result = self._check({'PUSH-AUDIT.md': content})
        self.assert_fail(result, containing='no <!-- shared-block-end -->')
        # The last block in a file has no next block, so the hint must
        # not depend on one.
        self.assertIn('add one after the block', result['details'])

    def test_both_files_fails_even_with_current_block(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'PUSH-TEMPLATE.md': '# Old\n',
        })
        self.assert_fail(result, containing='legacy filename')

    def test_unreferenced_audit_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'AGENTS.md': '# Agents\n\nNothing about the audit here.\n',
        })
        self.assert_fail(
            result,
            containing='AGENTS.md does not reference PUSH-AUDIT.md')

    def test_missing_agents_file_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'AGENTS.md': None,
        })
        self.assert_fail(result, containing='no AGENTS.md to reference')

    def test_legacy_name_reference_names_the_legacy_file(self):
        # A repository still on the old name gets told to rename it,
        # not told twice about a file it does not have.
        result = self._check({
            'PUSH-TEMPLATE.md': f'# Audit\n\n{self.canonical}\n',
            'AGENTS.md': '# Agents\n\nSee PUSH-TEMPLATE.md.\n',
        })
        self.assert_fail(result, containing='legacy filename')
        self.assertNotIn('does not reference', result['details'])

    def test_reference_is_reported_alongside_block_problems(self):
        # Both failures at once, so a repository fixing one is not
        # surprised by the other on the next scheduled run.
        result = self._check({
            'PUSH-AUDIT.md': '# Audit\n',
            'AGENTS.md': '# Agents\n\nNothing here.\n',
        })
        self.assert_fail(result, containing='missing shared block')
        self.assertIn('does not reference', result['details'])

    def test_both_files_with_only_the_legacy_name_referenced(self):
        # The code resolves filename to the new name when both are
        # present, so an AGENTS.md naming only the legacy file gets
        # both a rename message and a reference message. Pinning the
        # behaviour rather than asserting it is desirable.
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'PUSH-TEMPLATE.md': '# Old\n',
            'AGENTS.md': '# Agents\n\nSee PUSH-TEMPLATE.md.\n',
        })
        self.assert_fail(result, containing='legacy filename')
        self.assertIn(
            'AGENTS.md does not reference PUSH-AUDIT.md',
            result['details'],
        )

    def test_shallowness_is_deliberate(self):
        # The spec says the check looks for the filename and not for
        # particular wording, so a mention inside a fenced code block
        # counts. That is a known false positive, kept on purpose:
        # this test exists so a later tightening is a deliberate
        # decision rather than a quiet one.
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'AGENTS.md': (
                '# Agents\n\n```\ncat PUSH-AUDIT.md\n```\n'
            ),
        })
        self.assert_pass(result)

    def test_pass_details_mention_the_reference(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
        })
        self.assert_pass(result)
        self.assertIn('referenced from AGENTS.md', result['details'])

    def test_source_file_size_is_required(self):
        # The line of this change with the widest fleet consequence:
        # naming the block here is what marks seven currently
        # compliant repositories non-compliant.
        self.assertIn('source-file-size', PUSH_AUDIT_BLOCKS)

    def test_plan_references_in_code_is_required(self):
        # Like source-file-size, naming the block here marks every
        # repository carrying a PUSH-AUDIT.md without it non-compliant.
        self.assertIn('plan-references-in-code', PUSH_AUDIT_BLOCKS)

    def test_every_required_block_has_a_canonical_copy(self):
        # A name in the list with no file under
        # templates/shared-blocks would report every repository as
        # carrying an unknown block.
        for name in PUSH_AUDIT_BLOCKS:
            with self.subTest(block=name):
                self.assertTrue(os.path.exists(os.path.join(
                    REPO_ROOT, 'templates', 'shared-blocks',
                    f'{name}.md')))

    def test_every_required_block_is_named_in_the_spec(self):
        # A criterion spans four files that must stay in sync. A
        # block required here but absent from the spec page files a
        # fleet issue naming something that page never mentions,
        # which is exactly the cross-file drift this suite exists to
        # catch.
        with open(os.path.join(
                REPO_ROOT, 'docs', 'audits', 'push-audit.md')) as f:
            spec = f.read()
        for name in PUSH_AUDIT_BLOCKS:
            with self.subTest(block=name):
                self.assertIn(name, spec)

    def test_every_required_block_is_named_in_the_blocks_readme(self):
        # templates/shared-blocks/README.md is the page a repository
        # fixing one of these issues is pointed at to learn what it
        # must embed. It named five of the nine required here until a
        # review round counted them, which is the same cross-file
        # drift the spec-page guard above exists to catch -- one file
        # further out.
        readme = repo_text('templates', 'shared-blocks', 'README.md')
        for name in PUSH_AUDIT_BLOCKS:
            with self.subTest(block=name):
                self.assertIn(name, readme)

    def test_the_fixture_covers_every_required_block(self):
        # Otherwise a block added to the list is never exercised
        # here: self.canonical would simply be missing it and every
        # case in this class would fail for the same reason.
        self.assertEqual(
            sorted(PUSH_AUDIT_BLOCKS),
            sorted(os.path.splitext(name)[0]
                   for name in os.listdir(self.blocks_dir)),
        )


class PlanTemplateTest(CheckTestCase):
    """Tests for PlanTemplate.

    The check had no direct coverage at all, which matters once
    PLAN_TEMPLATE_BLOCKS gains an entry: adding a name to that list
    marks every repository carrying the previous set non-compliant
    on the next scheduled run, and nothing asserted either the list's
    contents or that the check reads it.
    """

    check_class = plans.PlanTemplate

    def setUp(self):
        super().setUp()
        # A private canonical blocks directory, for the same reason
        # PushAuditTest keeps one: these fixtures are deliberately
        # independent of templates/shared-blocks/.
        self.blocks_dir = self.tempdir()
        self.blocks = {}
        for name in PLAN_TEMPLATE_BLOCKS:
            block = (
                f'<!-- shared-block: {name} v1 -->\n'
                f'Canonical {name} wording.\n'
                '<!-- shared-block-end -->\n'
            )
            self.blocks[name] = block
            with open(
                os.path.join(self.blocks_dir, f'{name}.md'), 'w'
            ) as f:
                f.write(block)

    def _check(self, files):
        self.fixture.write_all(files)
        return self.check(check_args={'blocks_dir': self.blocks_dir})

    def _template(self, omit=None):
        return '# Plan template\n\n' + '\n'.join(
            block for name, block in self.blocks.items()
            if name != omit
        )

    def _assert_names_only(self, result, name):
        # Every problem string names the block it is about, so a
        # fault in one block that is reported against its neighbours
        # shows up as another name in the details.
        for other in PLAN_TEMPLATE_BLOCKS:
            if other != name:
                with self.subTest(other=other):
                    self.assertNotIn(other, result['details'])

    def _stale(self, name):
        # Take the marker from the fixture setUp built rather than
        # naming a version. These fixtures are deliberately
        # independent of templates/shared-blocks/, so a literal here
        # would be a version this test does not otherwise track.
        marker = self.blocks[name].splitlines()[0]
        return self._template().replace(
            marker, f'<!-- shared-block: {name} v0 -->')

    def test_not_applicable_without_template(self):
        self.assert_skip(self._check({}), containing='No PLAN-TEMPLATE.md')

    def test_an_oversize_template_fails_rather_than_being_absent(self):
        # Standing down on a file nobody could read would close an
        # open issue about it.
        result = self._check({'PLAN-TEMPLATE.md': oversize(self._template())})
        self.assert_fail(result, containing='PLAN-TEMPLATE.md could not be read')
        self.assertIn('2 MB read limit', result['details'])

    def test_a_template_linked_out_of_the_clone_fails_rather_than_being_absent(self):
        link_outside(self, 'PLAN-TEMPLATE.md', self._template())
        result = self._check({})
        self.assert_fail(result, containing='PLAN-TEMPLATE.md could not be read')
        self.assertIn('link out of the repository', result['details'])

    def test_a_dangling_or_directory_template_fails_rather_than_being_absent(self):
        for kind in ('dangling', 'directory'):
            with self.subTest(kind=kind):
                self.fresh_fixture()
                path = os.path.join(self.fixture.path, 'PLAN-TEMPLATE.md')
                if kind == 'dangling':
                    os.symlink(os.path.join(self.tempdir(), 'gone.md'), path)
                else:
                    os.makedirs(path)
                result = self._check({})
                self.assert_fail(result, containing='PLAN-TEMPLATE.md could not be read')
                self.assertIn('not a regular file', result['details'])

    def test_all_blocks_passes(self):
        result = self._check({'PLAN-TEMPLATE.md': self._template()})
        self.assert_pass(result)

    def test_missing_push_audit_phase_block_fails(self):
        result = self._check({
            'PLAN-TEMPLATE.md': self._template(
                omit='plan-push-audit-phase'),
        })
        self.assert_fail(
            result,
            containing='missing shared block plan-push-audit-phase')

    def test_stale_push_audit_phase_block_fails(self):
        result = self._check({
            'PLAN-TEMPLATE.md': self._stale('plan-push-audit-phase'),
        })
        self.assert_fail(
            result,
            containing='shared block plan-push-audit-phase is stale')
        self.assertIn(
            'copy it verbatim from templates/shared-blocks/'
            'plan-push-audit-phase.md in the development repository',
            result['details'])
        self._assert_names_only(result, 'plan-push-audit-phase')

    def test_stale_model_roster_block_is_the_only_block_named(self):
        # The roster is versioned apart from the blocks around it, so
        # that a change to the models moves one block across the
        # fleet and not the whole template. A validator that reported
        # every block once one was stale would undo that.
        result = self._check({
            'PLAN-TEMPLATE.md': self._stale('subagent-model-roster'),
        })
        self.assert_fail(
            result,
            containing='shared block subagent-model-roster is stale')
        self._assert_names_only(result, 'subagent-model-roster')

    def test_drifted_block_fails(self):
        drifted = self._template().replace(
            'Canonical plan-review-checklist wording.',
            'Mutated plan-review-checklist wording.')
        result = self._check({'PLAN-TEMPLATE.md': drifted})
        self.assert_fail(
            result,
            containing='shared block plan-review-checklist has drifted')
        self.assertIn(
            'copy it verbatim from templates/shared-blocks/'
            'plan-review-checklist.md in the development repository',
            result['details'])
        self._assert_names_only(result, 'plan-review-checklist')

    def test_missing_end_marker_on_an_inner_block_fails(self):
        # Not the last block: a block missing its end marker once
        # borrowed the next block's, and was reported as drifted.
        first = self.blocks['plan-file-conventions']
        unclosed = self._template().replace(
            first, first.replace('<!-- shared-block-end -->\n', ''))
        result = self._check({'PLAN-TEMPLATE.md': unclosed})
        self.assert_fail(
            result,
            containing='shared block plan-file-conventions has no '
                       '<!-- shared-block-end --> marker')
        self.assertNotIn('drifted', result['details'])
        self._assert_names_only(result, 'plan-file-conventions')

    def test_nested_block_fails(self):
        # The inner block is whole and current, so only the outer
        # block, which has lost its end marker to it, is reported.
        outer = self.blocks['plan-file-conventions']
        inner = self.blocks['plan-status-vocabulary']
        nested = outer.replace(
            '<!-- shared-block-end -->\n',
            f'{inner}<!-- shared-block-end -->\n')
        template = self._template(omit='plan-status-vocabulary').replace(
            outer, nested)
        result = self._check({'PLAN-TEMPLATE.md': template})
        self.assert_fail(
            result,
            containing='shared block plan-file-conventions has no '
                       '<!-- shared-block-end --> marker')
        self.assertNotIn('drifted', result['details'])
        self._assert_names_only(result, 'plan-file-conventions')

    def test_duplicated_block_fails(self):
        template = (
            self._template() + '\n'
            + self.blocks['plan-closeout-sections'])
        result = self._check({'PLAN-TEMPLATE.md': template})
        self.assert_fail(
            result,
            containing='shared block plan-closeout-sections is embedded '
                       '2 times')
        self._assert_names_only(result, 'plan-closeout-sections')

    def test_unknown_block_fails(self):
        template = (
            self._template()
            + '<!-- shared-block: no-such-block v1 -->\n'
            'Words.\n'
            '<!-- shared-block-end -->\n')
        result = self._check({'PLAN-TEMPLATE.md': template})
        self.assert_fail(
            result, containing='unknown shared block no-such-block')
        self._assert_names_only(result, 'no-such-block')

    def test_huge_version_is_a_problem_not_an_error(self):
        # int() refuses more than 4,300 digits by default, and an
        # exception here would turn the check into an error, which
        # skips the fleet's compliance update. A marker that long is
        # not a marker, so the block it was meant to open is missing.
        marker = self.blocks['plan-planning-effort'].splitlines()[0]
        template = self._template().replace(
            marker,
            '<!-- shared-block: plan-planning-effort v'
            + '9' * 5000 + ' -->')
        result = self._check({'PLAN-TEMPLATE.md': template})
        self.assert_fail(
            result,
            containing='missing shared block plan-planning-effort')
        self._assert_names_only(result, 'plan-planning-effort')

    def test_many_unclosed_markers_stay_small(self):
        # About 200 KB of begin markers and a single end marker. Each
        # marker once sliced its own copy of everything up to that
        # end marker, which is about 400 MB at this size and grows
        # with the square of the input; the read cap allows ten
        # times this much. Measured at about 2 MB since, so 50 MB is
        # headroom rather than a target.
        marker = '<!-- shared-block: plan-file-conventions v1 -->\n'
        template = (
            marker * (200_000 // len(marker))
            + '<!-- shared-block-end -->\n')
        self.fixture.write_all({'PLAN-TEMPLATE.md': template})
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        result = self.check(check_args={'blocks_dir': self.blocks_dir})
        _, peak = tracemalloc.get_traced_memory()
        self.assert_fail(
            result,
            containing='shared block plan-file-conventions has no '
                       '<!-- shared-block-end --> marker')
        # Said once, not once per marker: the details become an
        # issue body.
        self.assertEqual(1, result['details'].count('has no'))
        self.assertLess(peak, 50 * 1024 * 1024)

    def test_required_blocks_are_pinned(self):
        # Spelled out rather than read from the list, because the
        # fixtures above are built from the list: a name dropped from
        # it would be dropped from them too, and every case here
        # would still pass. Changing this list re-marks the fleet,
        # which is what this class exists to make deliberate.
        self.assertEqual(
            [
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
            ],
            PLAN_TEMPLATE_BLOCKS)

    def test_push_audit_phase_is_required(self):
        # The line of this change with the widest fleet consequence:
        # naming the block here is what marks four currently
        # compliant repositories non-compliant.
        self.assertIn(
            'plan-push-audit-phase', PLAN_TEMPLATE_BLOCKS
        )

    def test_phase_landing_is_required(self):
        # The widest fleet consequence of enforcing this block:
        # naming it here marks eight of the ten repositories
        # carrying a PLAN-TEMPLATE.md non-compliant, leaving this
        # one compliant.
        self.assertIn(
            'plan-phase-landing', PLAN_TEMPLATE_BLOCKS
        )

    def test_every_required_block_is_named_in_the_spec(self):
        # A criterion spans several files that must stay in step. A
        # block required here but absent from the spec page files a
        # fleet issue naming something that page never mentions.
        # PushAuditTest has had this guard and this one did not, so
        # docs/audits/plan-template.md could describe eight of the
        # nine required blocks with the suite still green -- which is
        # how it stood until plan-phase-landing was enforced.
        with open(os.path.join(
                REPO_ROOT, 'docs', 'audits', 'plan-template.md')) as f:
            spec = f.read()
        for name in PLAN_TEMPLATE_BLOCKS:
            with self.subTest(block=name):
                self.assertIn(name, spec)

    def test_every_required_block_is_named_in_the_blocks_readme(self):
        # The same guard one file further out: the shared-blocks
        # README is what a repository fixing this issue reads to
        # learn what it must embed.
        readme = repo_text('templates', 'shared-blocks', 'README.md')
        for name in PLAN_TEMPLATE_BLOCKS:
            with self.subTest(block=name):
                self.assertIn(name, readme)

    def test_every_required_block_has_a_canonical_copy(self):
        # A name in the list with no file under
        # templates/shared-blocks would report every repository as
        # carrying an unknown block.
        for name in PLAN_TEMPLATE_BLOCKS:
            with self.subTest(block=name):
                self.assertTrue(os.path.exists(os.path.join(
                    REPO_ROOT, 'templates', 'shared-blocks',
                    f'{name}.md')))


class PlanRetirementTest(CheckTestCase):
    """The retirement clock, over synthetic histories of a real index.

    Every case here builds a git history and lets the check read it,
    rather than mocking what git says. The criterion's whole subject is
    what the index said on an earlier day, so a fixture with no history
    would be testing the row reader and calling it the clock.
    """

    check_class = plans.PlanRetirement

    HEADER = ('| Date | Plan | Intent | Status |\n'
              '|------|------|--------|--------|\n')

    def index(self, *rows):
        """An index holding one Date | Plan | Intent | Status table."""
        return (
            '# Plans index\n\nEvery plan, oldest first.\n\n'
            + self.HEADER + ''.join(rows)
        )

    def row(self, link, status, name='A plan', date='2026-01-01'):
        return f'| {date} | [{name}]({link}) | Intent | {status} |\n'

    def days_ago(self, days):
        """A commit date `days` days back, in git's raw date format.

        Raw seconds rather than a formatted date because the check
        reads the commit date as an integer and compares it with
        `time.time()`: handing git the same clock the check reads is
        what keeps a case built around the 90-day boundary from turning
        on the runner's timezone.
        """
        return f'{int(time.time()) - days * 86400} +0000'

    def history(self, revisions, files=None):
        """Commit each (days ago, index content) revision, oldest first.

        A README is committed first, older than every revision, so that
        the index's own first revision is not the repository's: a
        history whose oldest commit creates the index is the shape that
        cannot be dated, and only the cases about that shape should
        have it.
        """
        fixture = self.fresh_fixture()
        fixture.init_git()
        oldest = max(days for days, _ in revisions) + 10
        fixture.commit_files(
            {'README.md': 'Fixture.\n'}, 'base', when=self.days_ago(oldest))
        for days, content in revisions:
            fixture.commit_files(
                {'docs/plans/index.md': content},
                f'index as it stood {days} days ago',
                when=self.days_ago(days))
        if files:
            fixture.commit_files(files, 'touch the plans', when=self.days_ago(1))
        return fixture

    def unreadable_revision(self, ref='HEAD'):
        """Delete the blob holding the index at `ref`, keeping its tree.

        What a checkout filtered of blobs looks like when the promisor
        remote will not hand a blob over: the commit and its trees are
        there and say the index is in the revision, and the content is
        not. Written by deleting the loose object rather than by
        filtering a clone, because a filtered clone fetches on demand
        from a remote this suite would then have to break, and the two
        are the same thing to everything that reads the object store.
        """
        blob = self.fixture.git(
            'rev-parse', f'{ref}:docs/plans/index.md').stdout.strip()
        os.remove(os.path.join(self.fixture.path, '.git', 'objects',
                               blob[:2], blob[2:]))

    def test_a_repository_with_no_plan_index_is_not_applicable(self):
        # Nothing at the path at all, which is the one shape that
        # justifies closing the backlog issue: this repository keeps
        # no plan index, so it never had a backlog to count.
        self.fixture.write('README.md', 'Fixture.\n')
        self.assert_skip(self.check(), 'No docs/plans/index.md')

    def test_a_plans_directory_linked_out_of_the_clone_is_not_applicable(self):
        # The guard both index-reading criteria share: a docs/plans
        # that is itself a link out of the clone is not a directory
        # this audit has, so the index inside it is absent rather than
        # unreadable and the backlog issue is rightly closed.
        self.fixture.write('README.md', 'Fixture.\n')
        elsewhere = self.tempdir()
        with open(os.path.join(elsewhere, 'index.md'), 'w') as f:
            f.write(self.index(self.row('PLAN-a.md', 'Complete')))
        os.makedirs(os.path.join(self.fixture.path, 'docs'))
        os.symlink(elsewhere,
                   os.path.join(self.fixture.path, 'docs', 'plans'))
        self.assert_skip(self.check(), 'No docs/plans/index.md')

    def test_a_directory_where_the_index_belongs_is_a_finding(self):
        # read() answers None for a directory the same way it does
        # for an absent file, and reading that as "not applicable"
        # closed the backlog issue of a repository that has one.
        # Reported as this criterion's own finding instead: the
        # repository put a directory there, so it is the repository's
        # to fix, and an error would be a check an audited repository
        # can break (tests/test_containment.py).
        self.fixture.write('README.md', 'Fixture.\n')
        os.makedirs(os.path.join(self.fixture.path, 'docs', 'plans',
                                 'index.md'))
        self.assert_fail(self.check(), 'could not be read')

    def test_an_index_linked_out_of_the_checkout_is_a_finding(self):
        # The shape read() refuses on purpose, so that an audited
        # repository cannot choose what the audit reads and quotes
        # into an issue. Refusing to read it is right; reading the
        # refusal as an absent index is not.
        self.fixture.write('README.md', 'Fixture.\n')
        link_outside(self, 'docs/plans/index.md',
                     self.index(self.row('PLAN-a.md', 'Complete')))
        self.assert_fail(self.check(), 'could not be read')

    def test_a_dangling_index_link_is_a_finding(self):
        # A link to nothing is still something the repository put at
        # the path, and os.path.exists() answers no for it, which is
        # why the question asked is lexists().
        self.fixture.write('README.md', 'Fixture.\n')
        os.makedirs(os.path.join(self.fixture.path, 'docs', 'plans'))
        os.symlink('gone.md', os.path.join(self.fixture.path, 'docs',
                                           'plans', 'index.md'))
        self.assert_fail(self.check(), 'could not be read')

    def test_an_index_over_the_read_cap_is_a_finding(self):
        # The cap applied to the index as it stands, rather than to a
        # revision of it. Unreachable in the fleet today -- the
        # largest index is 62 KB against a 2 MB cap -- and reported
        # rather than retired for the same reason as the shapes above.
        self.fixture.write('README.md', 'Fixture.\n')
        self.fixture.write(
            'docs/plans/index.md',
            oversize(self.index(self.row('PLAN-a.md', 'Complete'))))
        self.assert_fail(self.check(), 'could not be read')

    def test_a_plan_terminal_inside_the_window_is_not_eligible(self):
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))),
            (10, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        result = self.assert_pass(self.check())
        self.assertIn('No plan has been terminal for more than 90 days',
                      result['details'])
        self.assertIn('1 terminal plan(s) not yet eligible',
                      result['details'])

    def test_a_plan_terminal_for_longer_than_the_threshold_is_eligible(self):
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        result = self.assert_fail(
            self.check(), '1 plan(s) terminal for more than 90 days')
        self.assertIn('PLAN-a.md (Complete, at least 120 days)',
                      result['details'])
        self.assertEqual(
            ['docs/plans/index.md:7: PLAN-a.md is Complete and has been '
             'terminal for at least 120 days'],
            result['findings'])

    def test_an_investigations_table_retires_on_the_same_clock(self):
        """A second table whose subject column is not called Plan.

        The shape 33fl keeps: documents named without the `PLAN-`
        prefix, so that the prefix keeps meaning "intended work",
        listed in `docs/plans/` because several plans rest on them.
        They are finished, they record a status, and what they hold is
        a measurement -- which is what retirement exists to preserve.
        docs/plan-retirement.md says they retire; before #430 the
        reader skipped the whole table and said nothing.
        """
        investigations = (
            '\n## Point-in-time investigations\n\n'
            '| Date | Document | Intent | Status |\n'
            '|------|----------|--------|--------|\n'
            '| 2026-07-27 | [Loki rates](loki-rates.md) | Volume | %s |\n'
        )
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))
             + investigations % 'In progress'),
            (120, self.index(self.row('PLAN-a.md', 'In progress'))
             + investigations % 'Complete'),
        ])
        result = self.assert_fail(
            self.check(), '1 plan(s) terminal for more than 90 days')
        self.assertIn('loki-rates.md (Complete, at least 120 days)',
                      result['details'])

    def test_the_plan_prefix_is_not_what_makes_a_document_retire(self):
        # The same row inside the plans table, to show the prefix is
        # not the thing being tested above.
        self.history([
            (200, self.index(self.row('notes.md', 'In progress'))),
            (120, self.index(self.row('notes.md', 'Complete'))),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('notes.md (Complete, at least 120 days)',
                      result['details'])

    # The shape item 3 of development#488's review asked about: a
    # table with neither a Date nor a Plan column. Retirement skips
    # it, and these three cases are why that is not a silent drop.
    SUBJECTLESS_TABLE = (
        '\n## Something else\n\n'
        '| Document | Intent | Status |\n'
        '|----------|--------|--------|\n'
        '| [Notes](notes.md) | Intent | Complete |\n'
    )

    def test_a_table_naming_no_subject_is_skipped_here(self):
        """Neither a Date nor a Plan column, so no subject to read.

        Skipped rather than reported. Where such a table carries a
        link, plan-index already fails the repository for it -- it
        holds every linked table in the index to the Date then Plan
        lead -- and one cause failing two criteria is what the rest of
        this module avoids. The test that it is not silently lost is
        the next one, which asserts plan-index does report it.
        """
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))
                + self.SUBJECTLESS_TABLE),
        ])
        result = self.check()
        details = result.get('details', '')
        # Not eligible, and not named as unreadable or unstatused
        # either: nothing about this table reaches this criterion.
        self.assertNotIn('notes.md', details)
        self.assertNotIn('Notes', details)

    def test_plan_index_is_the_criterion_that_reports_it(self):
        """The other half of the claim docs/plan-retirement.md makes.

        Retirement skipping the table is only defensible because
        something else fails for it. Asserting the skip alone would
        pass just as well if plan-index stopped reporting it, which is
        the state the prose says cannot happen -- so the fixture is
        run through plan-index here rather than described.
        """
        index = (self.index(self.row('PLAN-a.md', 'In progress'))
                 + self.SUBJECTLESS_TABLE)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fixture = FixtureRepo(tmp.name)
        fixture.write('docs/plans/index.md', index)
        fixture.write('docs/plans/PLAN-a.md', '# A\n')
        result = plans.PlanIndex().run(
            Repo(fixture.path, 'testrepo', 'shakenfist'))
        self.assertEqual('fail', result['status'], result.get('details'))
        self.assertIn('not led by Date then Plan', result['details'])

    def test_a_dated_table_of_something_else_reports_no_rows(self):
        """A `| Date | Decision |` table is not an index of documents.

        The subject column is found positionally where the heading is
        not `Plan`, which cannot tell a `Document` column from a
        `Decision` one. Unbounded, every row of a decision log or a
        release table becomes one 'its decision cell links nothing'
        finding -- and plan-index cannot report alongside it, because
        a table carrying no link is not one it holds to the lead
        columns. So nothing reports it, which makes the noise this
        criterion's own.
        """
        decisions = (
            '\n## Decisions\n\n'
            '| Date | Decision | Status |\n'
            '|------|----------|--------|\n'
            '| 2026-01-01 | Use sqlite | Complete |\n'
            '| 2026-02-01 | Drop eventlet | Complete |\n'
        )
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))
                + decisions),
        ])
        result = self.check()
        details = result.get('details', '')
        self.assertNotIn('links nothing', details)
        self.assertNotIn('Decision', details)

    def test_a_plan_column_cell_that_links_nothing_is_still_reported(self):
        """The bound above must not take the finding it was added for.

        Where the heading says `Plan`, an empty cell is a plans table
        with a row somebody got wrong, which is exactly the row this
        report exists to name. Only the positional reading is
        untrusted.
        """
        self.history([
            (200, self.index(
                self.row('PLAN-a.md', 'In progress')
                + '| 2026-03-01 | Nothing linked | Intent | Complete |\n')),
        ])
        result = self.check()
        self.assertIn('links nothing', result.get('details', ''))

    def test_a_live_plan_is_never_eligible_however_old_its_row(self):
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))),
        ])
        result = self.assert_pass(self.check())
        self.assertNotIn('PLAN-a.md', result['details'])

    def test_a_retirement_permalink_row_is_already_retired(self):
        # The row of a plan that has been retired: its files are gone
        # and its link pins the commit holding their final text. It
        # keeps its terminal status, because retired is not a status,
        # so nothing but the link tells the difference.
        permalink = (
            'https://github.com/shakenfist/testrepo/blob/'
            + '0' * 40 + '/docs/plans/PLAN-old.md')
        self.history([
            (200, self.index(self.row(permalink, 'Complete'))),
        ])
        result = self.assert_pass(self.check())
        self.assertIn('1 row(s) already retired: PLAN-old.md',
                      result['details'])
        self.assertIn('docs/plans/index.md: PLAN-old.md: its link is a '
                      'permalink into this repository', result['findings'])

    def test_a_permalink_into_another_repository_is_cross_repository(self):
        # Same shape, pinned in somebody else's repository, which is
        # not this repository's plan however it is spelt.
        permalink = (
            'https://github.com/shakenfist/elsewhere/blob/'
            + '0' * 40 + '/docs/plans/PLAN-old.md')
        self.history([
            (200, self.index(self.row(permalink, 'Complete'))),
        ])
        result = self.assert_pass(self.check())
        self.assertIn('1 row(s) naming a plan in another repository: line 7',
                      result['details'])

    def test_a_cross_repository_row_is_reported_and_not_counted(self):
        link = 'https://github.com/shakenfist/elsewhere/blob/main/docs/plans/PLAN-b.md'
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'),
                             self.row(link, 'Complete'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'),
                             self.row(link, 'Complete'))),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('1 row(s) naming a plan in another repository: line 8',
                      result['details'])
        self.assertNotIn('PLAN-b.md', result['details'])

    def test_a_table_with_no_status_column_is_reported_and_never_failed(self):
        index = (
            '# Plans index\n\n'
            'These plans record no status, because a status here would\n'
            'be inferred rather than recorded.\n\n'
            '| Date | Plan | Intent |\n'
            '|------|------|--------|\n'
            '| 2026-01-01 | [A plan](PLAN-a.md) | Intent |\n'
            '| 2026-01-02 | [Another](PLAN-b.md) | Intent |\n'
        )
        self.history([(200, index)])
        result = self.assert_pass(self.check())
        self.assertIn(
            '2 plan(s) in 1 table(s) with no Status column, which can '
            'never become eligible: PLAN-a.md, PLAN-b.md',
            result['details'])
        self.assertIn('docs/plans/index.md: PLAN-a.md: its table records '
                      'no status', result['findings'])

    def test_a_status_outside_the_vocabulary_is_reported_not_read(self):
        self.history([(200, self.index(self.row('PLAN-a.md', 'all done')))])
        result = self.assert_pass(self.check())
        self.assertIn(
            '1 row(s) not read: line 7 (its status "all done" is not in '
            'the shared vocabulary)', result['details'])
        # The item carries the reason the index reader gave, so the
        # finding says the file, the row and that reason, and no
        # generic second reason after it.
        self.assertEqual(
            ['docs/plans/index.md: line 7 (its status "all done" is not '
             'in the shared vocabulary)'],
            result['findings'])

    def test_a_plan_whose_files_moved_recently_is_still_eligible(self):
        # The case the clock exists for: the row went terminal long
        # ago, and both the plan's files and the index have been
        # touched since by changes that are not about it.
        self.history(
            [
                (200, self.index(self.row('PLAN-a.md', 'In progress'))),
                (95, self.index(self.row('PLAN-a.md', 'Complete'))),
                (2, self.index(self.row('PLAN-a.md', 'Complete'),
                               self.row('PLAN-b.md', 'In progress',
                                        name='Another'))),
            ],
            files={'docs/plans/PLAN-a.md': '# A plan\n\nRewritten links.\n'},
        )
        result = self.assert_fail(self.check())
        self.assertIn('PLAN-a.md (Complete, at least 95 days)',
                      result['details'])

    def test_a_plan_reopened_and_finished_again_restarts_the_clock(self):
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (200, self.index(self.row('PLAN-a.md', 'Complete'))),
            (100, self.index(self.row('PLAN-a.md', 'In progress'))),
            (10, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        result = self.assert_pass(self.check())
        self.assertIn('1 terminal plan(s) not yet eligible',
                      result['details'])

    def test_a_change_between_terminal_statuses_does_not_restart_the_clock(self):
        # Complete to Superseded is not a plan finishing. A clock that
        # restarted on it would hand every finished plan an extension
        # for a word change.
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
            (5, self.index(self.row('PLAN-a.md', 'Superseded'))),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('PLAN-a.md (Superseded, at least 120 days)',
                      result['details'])

    def test_a_row_rewritten_without_its_status_does_not_restart_the_clock(self):
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
            (5, self.index(self.row('completed/PLAN-a.md', 'Complete',
                                    name='A finished plan'))),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('PLAN-a.md (Complete, at least 120 days)',
                      result['details'])

    def test_a_row_terminal_at_the_oldest_revision_read_gets_a_lower_bound(self):
        # The walk stops at the first revision older than the
        # threshold. This row is terminal there, so how long it has
        # been terminal is a lower bound and is reported as one -- the
        # earlier revision that would pin the date exactly is never
        # read, which is what makes the walk cost what the index
        # churned inside the window.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (91, self.index(self.row('PLAN-a.md', 'Complete'))),
            (89, self.index(self.row('PLAN-a.md', 'Complete',
                                     name='A plan, relabelled'))),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('at least 91 days', result['details'])

    def test_the_walk_stops_at_the_first_revision_past_the_threshold(self):
        # Two revisions older than the threshold, terminal in both.
        # The walk stops at the newer of them, so the lower bound is
        # 120 days and not 150: reading further back would only
        # establish by how much, which no decision here turns on, and
        # a walk that went one revision further would cost a promisor
        # fetch for a number nothing reads.
        #
        # The case above cannot see this. Its two older revisions sit
        # either side of the boundary, so a walk that ran to the end
        # of the history would land on the same figure and pass.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (150, self.index(self.row('PLAN-a.md', 'Complete'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete',
                                      name='A plan, relabelled'))),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('at least 120 days', result['details'])
        self.assertNotIn('at least 150 days', result['details'])

    def test_a_row_that_went_terminal_inside_the_window_is_dated_exactly(self):
        # The mirror of the case above, one revision the other side of
        # the threshold: the walk reads the revision that pins the
        # change, and 89 days is not more than 90.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (89, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        self.assert_pass(self.check())

    def test_an_index_renamed_into_place_inside_the_window_is_not_dated(self):
        # Without --follow the history of docs/plans/index.md starts at
        # the commit that moved the file there, where the row was
        # already terminal. Dating the plan by that commit would retire
        # it on the strength of a rename, so it is reported undated.
        fixture = self.fresh_fixture()
        fixture.init_git()
        fixture.commit_files(
            {'docs/plans/PLANS.md': self.index(
                self.row('PLAN-a.md', 'Complete'))},
            'the index under its old name', when=self.days_ago(200))
        fixture.git('mv', 'docs/plans/PLANS.md', 'docs/plans/index.md')
        fixture.commit('rename the index', when=self.days_ago(10))
        result = self.assert_pass(self.check())
        self.assertIn(
            '1 terminal row(s) the history does not date: PLAN-a.md',
            result['details'])
        self.assertIn(
            'docs/plans/index.md: PLAN-a.md: no revision of it inside the '
            'window shows its status changing', result['findings'])

    def test_a_row_terminal_only_in_an_uncommitted_edit_is_not_dated(self):
        # The status is read from the working tree, because that is
        # what the repository says today, and the clock is read from
        # the history, because that is the only thing that can date
        # it. An edit nobody has committed is terminal in the first
        # and absent from the second, so there is no revision in which
        # the row changed and nothing to date it by. Dating it by the
        # newest commit would start the clock at a commit that does
        # not say the row is terminal -- and for a row edited and left
        # alone for a year, would declare it eligible on the strength
        # of an uncommitted file.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
        ])
        self.fixture.write('docs/plans/index.md',
                           self.index(self.row('PLAN-a.md', 'Complete')))
        result = self.assert_pass(self.check())
        self.assertIn(
            '1 terminal row(s) the history does not date: PLAN-a.md',
            result['details'])

    def test_a_commit_that_deleted_the_index_dates_nothing(self):
        # A deleted index says nothing about any row's status, so the
        # commit that brings it back is not where a clock lands.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        self.fixture.git('rm', '-q', 'docs/plans/index.md')
        self.fixture.commit('drop the index', when=self.days_ago(20))
        self.fixture.commit_files(
            {'docs/plans/index.md': self.index(
                self.row('PLAN-a.md', 'Complete'))},
            'restore the index', when=self.days_ago(10))
        result = self.assert_fail(self.check())
        self.assertIn('PLAN-a.md (Complete, at least 120 days)',
                      result['details'])

    def test_git_failing_to_answer_is_a_tool_failure(self):
        # No history at all: the directory is not a checkout, so git
        # cannot say what the index used to hold, and a verdict built
        # on that is worse than none.
        self.fixture.write('docs/plans/index.md',
                           self.index(self.row('PLAN-a.md', 'Complete')))
        self.assert_tool_failure(self.check, 'Could not read the history')

    def test_a_shallow_checkout_is_a_tool_failure(self):
        # The audit's own clone flags are what make the history
        # readable, and a truncated history reports every repository in
        # the fleet as having nothing to retire.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        shallow = FixtureRepo(self.tempdir())
        shallow.git('clone', '--quiet', '--depth', '1',
                    'file://' + self.fixture.path, shallow.path)
        self.fixture = shallow
        self.assert_tool_failure(self.check, 'The checkout is shallow')

    def test_a_revision_the_history_has_but_git_cannot_read_raises(self):
        # The distinction the two-step read exists for. This row was
        # reopened ten days ago and finished again, and the revision
        # that reopened it is the one whose content cannot be read.
        # Read as "the commit deleted the index" it is skipped, the
        # walk goes on to the revision where the row had been Complete
        # for two hundred days, and a plan finished last week is named
        # as overdue for retirement.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (200, self.index(self.row('PLAN-a.md', 'Complete'))),
            (10, self.index(self.row('PLAN-a.md', 'In progress'))),
            (1, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        self.unreadable_revision('HEAD~1')
        failure = self.assert_tool_failure(
            self.check, 'Could not read docs/plans/index.md at ')
        self.assertIn('which that revision carries', str(failure))

    def test_a_commit_that_never_had_the_index_is_still_skipped(self):
        # The other half of the same distinction, which the two-step
        # read must not turn into a failure: a commit the index is
        # absent from says nothing about any row and is passed over.
        # The history of the path holds such a commit because the
        # deletion itself touched it.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        self.fixture.git('rm', '-q', 'docs/plans/index.md')
        self.fixture.commit('drop the index', when=self.days_ago(20))
        self.fixture.commit_files(
            {'docs/plans/index.md': self.index(
                self.row('PLAN-a.md', 'Complete'))},
            'restore the index', when=self.days_ago(10))
        result = self.assert_fail(self.check())
        self.assertIn('PLAN-a.md (Complete, at least 120 days)',
                      result['details'])

    def test_a_non_ascii_revision_is_read_under_an_ascii_locale(self):
        # git's output is decoded as UTF-8 whatever the runner's
        # locale is. The fleet's indexes carry check marks and em
        # dashes, and a runner on the C locale would otherwise raise
        # while decoding a historical revision. The locale is set to
        # C around the check so that the case fails without the
        # decoding rather than passing because this machine happens to
        # run in UTF-8; the content is written as UTF-8 bytes, not
        # through the fixture's locale-encoded writer.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        non_ascii = self.index(self.row(
            'PLAN-a.md', 'Complete', name='A plan \u2014 \u2713'))
        with open(os.path.join(self.fixture.path, 'docs/plans/index.md'),
                  'wb') as f:
            f.write(non_ascii.encode('utf-8'))
        self.fixture.commit('reword the row', when=self.days_ago(60))

        previous = locale.setlocale(locale.LC_CTYPE)
        self.addCleanup(locale.setlocale, locale.LC_CTYPE, previous)
        locale.setlocale(locale.LC_CTYPE, 'C')

        result = self.assert_fail(self.check())
        self.assertIn('PLAN-a.md (Complete, at least 120 days)',
                      result['details'])

    def test_an_oversize_revision_is_refused_rather_than_parsed(self):
        # The size bound repo.read() puts on the index as it stands,
        # applied to a revision of it -- after the read, because the
        # size of a blob that may still have to be fetched cannot be
        # learned without fetching it. Refused rather than skipped:
        # skipping it is the mistake the read failure above makes.
        padding = 'A paragraph nobody wrote.\n' * 90000
        self.assertGreater(len(padding), READ_MAX_BYTES)
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (10, self.index(self.row('PLAN-a.md', 'Complete')) + padding),
            (1, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        failure = self.assert_tool_failure(
            self.check, 'byte cap a file is read under')
        # Not marked transient: the revision is this repository's own
        # content, so excusing it would let a repository that once
        # committed a 3 MB index keep its cell in a permanently
        # excused error state.
        self.assertFalse(failure.transient)

    def test_a_walk_that_spends_its_budget_is_a_tool_failure(self):
        # A remote answering every read slowly rather than not at all
        # sits inside the per-revision timeout however long the walk
        # takes, and the audit's own leg is what runs out: one error
        # row here beats losing every other criterion's verdict for
        # the repository. The budget is set to nothing so that the
        # case does not have to wait for one.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        original = plans.PLAN_RETIREMENT_WALK_BUDGET
        plans.PLAN_RETIREMENT_WALK_BUDGET = 0
        self.addCleanup(
            setattr, plans, 'PLAN_RETIREMENT_WALK_BUDGET', original)
        failure = self.assert_tool_failure(
            self.check, 'did not finish within 0 seconds')
        self.assertIn('after 0 revision(s)', str(failure))
        # Marked transient: what runs long here is one read waiting on
        # the promisor remote, so the leg warns rather than failing.
        self.assertTrue(failure.transient)

    def test_only_a_remote_read_is_marked_transient(self):
        # audit-raised.py excuses a tool failure the raise site marked
        # transient, so which failures carry the mark decides which
        # ones fail the repository's leg. Only the blob read and the
        # spent walk budget can be a remote; everything else in the
        # walk is this runner's own git. Marking the criterion by id
        # instead excused all eight paths, so a clone step regressing
        # to --depth 1 would have warned and passed on every leg while
        # the criterion errored fleet-wide.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        self.unreadable_revision()
        failure = self.assert_tool_failure(self.check, 'Could not read')
        self.assertTrue(failure.transient)

    def test_a_timed_out_blob_read_is_marked_transient(self):
        # The other half of the read that reaches the promisor remote.
        # The exit-status case above covers a fetch the remote refused;
        # this one covers a fetch it never answered, which is the more
        # likely shape of an outage and arrives through run_tool()
        # rather than from a return code. Only the blob read's own
        # timeout is shortened, so the shallow query and the log that
        # run before it on the longer one still answer.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (120, self.index(self.row('PLAN-a.md', 'Complete'))),
        ])
        original = plans.PLAN_RETIREMENT_SHOW_TIMEOUT
        plans.PLAN_RETIREMENT_SHOW_TIMEOUT = 0
        self.addCleanup(
            setattr, plans, 'PLAN_RETIREMENT_SHOW_TIMEOUT', original)
        failure = self.assert_tool_failure(self.check, 'git show timed out')
        self.assertTrue(failure.transient)

    def test_a_shallow_checkout_is_not_marked_transient(self):
        # The case the mark exists to exclude: a shallow checkout is
        # this runner's clone step, not a remote, and the leg has to
        # fail for it. ARCHITECTURE.md's "a broken audit looks like a
        # healthy one" is what excusing it would produce, fleet-wide
        # and on every run.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
        ])
        shallow = FixtureRepo(self.tempdir())
        shallow.git('clone', '--quiet', '--depth', '1',
                    'file://' + self.fixture.path, shallow.path)
        self.fixture = shallow
        failure = self.assert_tool_failure(self.check, 'checkout is shallow')
        self.assertFalse(failure.transient)

    def test_a_shallow_checkout_is_refused_with_nothing_to_date(self):
        # The refusal is about the history the criterion reads, not
        # about what the index happens to hold today: a shallow
        # checkout of a repository with no terminal row would
        # otherwise pass without ever establishing that the history it
        # would have measured could be read at all.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
        ])
        shallow = FixtureRepo(self.tempdir())
        shallow.git('clone', '--quiet', '--depth', '1',
                    'file://' + self.fixture.path, shallow.path)
        self.fixture = shallow
        self.assert_tool_failure(self.check, 'The checkout is shallow')

    def test_the_clock_reads_the_committer_date_not_the_author_date(self):
        # A row made terminal by a commit applied from elsewhere: the
        # author date is ten months back, the day the work was
        # written, and the committer date is ten days back, the day it
        # landed here. What is measured is how long the row has said
        # terminal in this repository, so this plan is not eligible.
        fixture = self.fresh_fixture()
        fixture.init_git()
        fixture.commit_files({'README.md': 'Fixture.\n'}, 'base',
                             when=self.days_ago(400))
        fixture.commit_files(
            {'docs/plans/index.md': self.index(
                self.row('PLAN-a.md', 'In progress'))},
            'the plan is open', when=self.days_ago(310))
        fixture.commit_files(
            {'docs/plans/index.md': self.index(
                self.row('PLAN-a.md', 'Complete'))},
            'the plan is finished, applied from a branch written then',
            when=self.days_ago(10), author_when=self.days_ago(300))
        result = self.assert_pass(self.check())
        self.assertIn('1 terminal plan(s) not yet eligible',
                      result['details'])
        self.assertNotIn('PLAN-a.md (Complete', result['details'])

    def test_a_renamed_plan_file_starts_a_new_clock(self):
        # Rows are keyed by the plan file's name, so renaming the file
        # and the index link together is a row the earlier revisions
        # do not have, and its clock starts at the rename. That errs
        # towards not retiring, which is the safe direction, and
        # docs/audits/plan-retirement.md says so.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (200, self.index(self.row('PLAN-a.md', 'Complete'))),
            (10, self.index(self.row('PLAN-renamed.md', 'Complete'))),
        ])
        result = self.assert_pass(self.check())
        self.assertIn('1 terminal plan(s) not yet eligible',
                      result['details'])

    def test_a_rename_older_than_the_threshold_is_eligible_again(self):
        # The other end of the same behaviour: the new clock runs out
        # like any other, so a rename delays a retirement rather than
        # preventing one.
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))),
            (200, self.index(self.row('PLAN-a.md', 'Complete'))),
            (100, self.index(self.row('PLAN-renamed.md', 'Complete'))),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('PLAN-renamed.md (Complete, at least 100 days)',
                      result['details'])

    def test_the_walk_budget_is_the_five_minutes_the_page_states(self):
        # The budget case sets this constant to zero so that it does
        # not have to wait for one, which leaves nothing asserting the
        # value it actually ships with. Both halves matter: five
        # minutes is a judgement about how long a leg may spend
        # waiting on a promisor remote before one error row beats
        # losing every other criterion's verdict, and the page a
        # reader checks a finding against has to carry the same
        # number the code applies.
        self.assertEqual(plans.PLAN_RETIREMENT_WALK_BUDGET, 300)
        self.assertIn(
            'five-minute',
            repo_text('docs', 'audits', 'plan-retirement.md'))

    def test_the_specification_states_the_threshold(self):
        # The page people read to decide whether a finding is right has
        # to carry the number the code applies.
        spec = repo_text('docs', 'audits', 'plan-retirement.md')
        self.assertIn(f'{plans.RETIREMENT_AGE_DAYS} days', spec)
        self.assertIn('retire-plans', spec)


class PlanSubjectColumnTest(unittest.TestCase):
    """Which column of an index table names the document.

    Keying on the heading text alone skipped a table whose subject
    column is called anything else, and skipped it in silence: 33fl's
    two point-in-time investigations were both terminal and 117 days
    past the clock, and nothing would ever have named them (#430).
    """

    def column(self, *headings):
        return plans.plan_subject_column(list(headings))

    def test_a_plan_column_is_the_subject(self):
        self.assertEqual(1, self.column('date', 'plan', 'intent', 'status'))

    def test_a_plan_column_wins_wherever_it_sits(self):
        # Not the column beside Date, where the two disagree: a table
        # naming a Plan column means it.
        self.assertEqual(2, self.column('date', 'intent', 'plan', 'status'))

    def test_without_one_the_subject_is_the_column_beside_date(self):
        self.assertEqual(
            1, self.column('date', 'document', 'intent', 'status'))

    def test_date_last_names_no_subject(self):
        # Nothing follows it, so there is no column to read.
        self.assertIsNone(self.column('document', 'status', 'date'))

    def test_neither_heading_names_no_subject(self):
        self.assertIsNone(self.column('document', 'intent', 'status'))

    def test_an_empty_header_names_no_subject(self):
        self.assertIsNone(self.column())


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


class PlanPhaseLandingBlockTest(unittest.TestCase):
    """The block decides when the push-audit row may omit its Merged cell.

    v1 granted that only where the audit found nothing, and assumed
    the findings pull request lands after the audit phase merges so it
    can carry the cell. PLAN-review-coverage's phase 6 inverted the
    ordering -- both findings pull requests landed while the audit
    phase was still in review -- which left the last row Complete with
    an empty cell and no carrier, and the carve-out had to be argued
    in prose outside the conditions the block stated. Nothing
    mechanical separates the two cases: plan-audit-phase and
    plan-index pass either way (#163). v2 states the rule as a test
    instead, and these phrases are what a retraction cannot survive.
    """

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
        start = flat.index('The last phase closes itself out')
        end = flat.index('`REVIEWS.md` is not pruned')
        passage = flat[start:end]
        self.assertIn('Two orderings leave no carrier', passage)

    def test_plan_templates_must_carry_the_block(self):
        self.assertIn('plan-phase-landing', PLAN_TEMPLATE_BLOCKS)


class SharedBlocksReadmeExceptionTest(unittest.TestCase):
    """The blocks README summarises an exception, so it must carry its condition.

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
    """

    def test_the_merged_cell_exception_states_its_condition(self):
        readme = repo_text('templates', 'shared-blocks', 'README.md')
        flat = ' '.join(readme.split())
        start = flat.index('Read `plan-phase-landing` together with')
        passage = flat[start:start + 800]
        self.assertIn('lands *after* the audit phase', passage)
        self.assertIn('audit found nothing', passage)
        self.assertIn('while the audit phase was still in review', passage)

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
        start = flat.index('a plan that is already')
        end = flat.index('is not reopened to acquire')
        carve_out = flat[start:end]
        for status in plans.PLAN_TERMINAL_STATUSES:
            with self.subTest(status=status):
                self.assertIn(f'`{status}`', carve_out)


if __name__ == '__main__':
    unittest.main()
