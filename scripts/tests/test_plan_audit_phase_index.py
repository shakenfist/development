#!/usr/bin/env python3

"""Tests for how PlanAuditPhase reads the plan index.

The check is in audit/checks/plan_audit_phase.py. Its verdicts are tested
in test_plan_audit_phase.py.

Run with: python3 scripts/tests/test_plan_audit_phase_index.py
"""

# audit-ok: plan-reference-file
#
# The PLAN- paths below are fixtures, not pointers. These
# criteria are tested by naming plans that do not resolve,
# so the marker belongs to the file rather than to any one
# line of it.

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plan_audit_phase  # noqa: E402
from tests.plan_audit_phase_fixtures import PlanAuditPhaseTestCase  # noqa: E402


class PlanAuditPhaseIndexTest(PlanAuditPhaseTestCase):
    """Which plans the index leads to.

    And what it says each one's status is.
    """

    check_class = plan_audit_phase.PlanAuditPhase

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


if __name__ == '__main__':
    unittest.main()
