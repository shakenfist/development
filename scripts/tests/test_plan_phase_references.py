#!/usr/bin/env python3

"""Tests for the PlanPhaseReferences check in audit/checks/plan_references.py.

Run with: python3 scripts/tests/test_plan_phase_references.py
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

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plan_references  # noqa: E402
from tests.base import CheckTestCase  # noqa: E402


class PlanPhaseReferencesTest(CheckTestCase):
    check_class = plan_references.PlanPhaseReferences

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


if __name__ == '__main__':
    unittest.main()
