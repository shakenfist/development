#!/usr/bin/env python3

"""Tests for the PlanIndex check in audit/checks/plans.py, and for the
subject column readers in audit/text/plan_index.py.

The other plan criteria, now modules of their own, have suites named for
the check; the plan-index suite kept the family name.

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
# Likewise the phase numbers: they are in the status text of a
# fixture index, which PlanIndex has to reject. Only the weekly
# audit reads this marker, so removing it fails nothing here.

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plans  # noqa: E402
from audit.text import plan_index  # noqa: E402
from tests.base import CheckTestCase, FixtureRepo  # noqa: E402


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
            plan_index.plan_index_entries(index))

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


class PlanSubjectColumnTest(unittest.TestCase):
    """Which column of an index table names the document.

    Keying on the heading text alone skipped a table whose subject
    column is called anything else, and skipped it in silence: 33fl's
    two point-in-time investigations were both terminal and 117 days
    past the clock, and nothing would ever have named them (#430).
    """

    def column(self, *headings):
        return plan_index.plan_subject_column(list(headings))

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


class PlanSubjectIsContainedTest(unittest.TestCase):
    """What a positionally-found subject cell has to link.

    plan_subject_column answers which column to read and cannot tell a
    `Document` column from a `Release` one, so containment is what
    tells them apart: docs/plan-retirement.md's first claim about a
    document that retires is that it is in `docs/plans/`. Enumerated
    here as shapes rather than exercised only through the check,
    because the shapes an index can write are the input space and most
    of them are absent from any tree.

    Textual containment, not existence. Nothing here reads a file,
    because plan_retirement_index reads revisions of the index out of
    git history and has no tree to resolve against.
    """

    def contained(self, target):
        return plan_index.plan_subject_is_contained(target)

    def test_a_sibling_of_the_index_is_contained(self):
        self.assertTrue(self.contained('PLAN-a.md'))

    def test_a_subdirectory_of_the_index_is_contained(self):
        self.assertTrue(self.contained('completed/PLAN-a.md'))

    def test_a_path_from_the_repository_root_is_contained(self):
        # How an index whose links are not written from beside itself
        # spells the same file; plan_index_target_path takes both, so
        # the textual reading has to as well.
        self.assertTrue(self.contained('docs/plans/PLAN-a.md'))

    def test_a_sibling_directory_is_not_contained(self):
        # The case that was being dated and named for deletion.
        self.assertFalse(self.contained('../releases/2026.1.md'))

    def test_a_sibling_whose_name_shares_the_prefix_is_not_contained(self):
        # docs/plans-archive/ is not docs/plans/, which is what the
        # separator in the comparison is for.
        self.assertFalse(self.contained('../plans-archive/PLAN-a.md'))

    def test_a_document_elsewhere_in_docs_is_not_contained(self):
        # The spelling the first bound let through: written from the
        # repository root this is a release note, while read beside
        # the index it would be `docs/plans/docs/releases/2026.1.md`
        # -- textually inside the plans root, and a wrong finding.
        self.assertFalse(self.contained('docs/releases/2026.1.md'))

    def test_the_prefix_sibling_from_the_root_is_not_contained(self):
        # The same shape as the `..` spelling above, reached by the
        # root-relative reading instead.
        self.assertFalse(self.contained('docs/plans-archive/PLAN-a.md'))

    def test_climbing_out_of_the_repository_is_not_contained(self):
        self.assertFalse(self.contained('../../../etc/passwd'))

    def test_an_absolute_path_is_not_contained(self):
        self.assertFalse(self.contained('/docs/plans/PLAN-a.md'))

    def test_an_empty_target_is_not_contained(self):
        self.assertFalse(self.contained(''))


if __name__ == '__main__':
    unittest.main()
