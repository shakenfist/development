#!/usr/bin/env python3

"""Tests for the rows the PlanRetirement check reads, in audit/checks/plans.py.

Its clock is tested in test_plan_retirement_clock.py.

Run with: python3 scripts/tests/test_plan_retirement.py
"""

# audit-ok: plan-reference-file
#
# The PLAN- paths below are fixtures, not pointers. These
# criteria are tested by naming plans that do not resolve,
# so the marker belongs to the file rather than to any one
# line of it.

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plans  # noqa: E402
from audit.repo import Repo  # noqa: E402
from tests.base import FixtureRepo  # noqa: E402
from tests.plan_fixtures import link_outside, oversize  # noqa: E402
from tests.plan_retirement_fixtures import PlanRetirementTestCase  # noqa: E402


class PlanRetirementTest(PlanRetirementTestCase):
    """Which rows of the index the criterion reads.

    And what it reports of the rest.
    """

    check_class = plans.PlanRetirement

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

    def test_a_dated_table_linking_a_document_elsewhere_reports_no_rows(self):
        """The positional case that produces a wrong finding, not silence.

        `test_a_dated_table_of_something_else_reports_no_rows` covers a
        table whose cells link nothing. A `| Date | Release |` table
        whose second cell *links* a local file was read as a document
        that retires -- dated off the index's own history and named as
        eligible after ninety days -- and the file did not have to be
        under `docs/plans/` at all. Rows here are three hundred days
        terminal, so a regression names them rather than merely
        counting them.
        """
        releases = (
            '\n## Releases\n\n'
            '| Date | Release | Status |\n'
            '|------|---------|--------|\n'
            '| 2026-01-01 | [2026.1](../releases/2026.1.md) | Complete |\n'
            '| 2026-02-01 | [2026.2](../releases/2026.2.md) | Complete |\n'
        )
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))
                + releases),
        ])
        result = self.check()
        details = result.get('details', '')
        self.assertNotIn('2026.1.md', details)
        self.assertNotIn('2026.2.md', details)
        # Nor counted out under any of the accounting buckets: the
        # heading never claimed the column held documents, so none of
        # its rows are this criterion's to mention.
        self.assertNotIn('links nothing', details)
        self.assertNotIn('another repository', details)

    def test_the_same_table_written_from_the_repository_root(self):
        """The spelling the first bound let through.

        `../releases/2026.1.md` climbs out of `docs/plans/` and fails
        containment on the index-relative reading alone. The same
        table written from the repository root does not climb
        anywhere: read beside the index it would be
        `docs/plans/docs/releases/2026.1.md`, inside the plans root
        and so a document eligible for deletion, which is the wrong
        finding one spelling along. Both spellings resolve the same
        table, so both have to reach the same verdict.
        """
        releases = (
            '\n## Releases\n\n'
            '| Date | Release | Status |\n'
            '|------|---------|--------|\n'
            '| 2026-01-01 | [2026.1](docs/releases/2026.1.md) '
            '| Complete |\n'
        )
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))
                + releases),
        ])
        result = self.check()
        details = result.get('details', '')
        self.assertNotIn('2026.1.md', details)
        self.assertNotIn('links nothing', details)
        self.assertNotIn('another repository', details)

    def test_a_dated_table_linking_outside_the_repository_reports_no_rows(self):
        # The same table with external links, which took the permalink
        # branch and landed in the cross-repository accounting: one
        # line per row of somebody's release table, under "naming a
        # plan in another repository".
        releases = (
            '\n## Releases\n\n'
            '| Date | Release | Status |\n'
            '|------|---------|--------|\n'
            '| 2026-01-01 | [2026.1](https://example.com/r/2026.1) '
            '| Complete |\n'
        )
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))
                + releases),
        ])
        result = self.check()
        self.assertNotIn('another repository', result.get('details', ''))

    def test_a_dated_table_linking_into_docs_plans_still_retires(self):
        """The bound must not take the finding #430 was filed for.

        A `| Date | Document |` table of point-in-time investigations
        is the case the policy is about: its cells link documents in
        `docs/plans/`, so they retire on the same clock as the plans
        above them. Containment is what the positional reading asks
        for, not a heading or a `PLAN-` prefix.
        """
        def documents(status):
            return (
                '\n## Investigations\n\n'
                '| Date | Document | Status |\n'
                '|------|----------|--------|\n'
                f'| 2026-01-01 | [Sizing](sizing.md) | {status} |\n'
            )
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))
                + documents('In progress')),
            (200, self.index(self.row('PLAN-a.md', 'In progress'))
                + documents('Complete')),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('sizing.md', result['details'])

    def test_a_positional_subject_written_from_the_repository_root(self):
        # The other spelling of the same containment: an index whose
        # links are written from the repository root rather than from
        # beside itself. plan_index_target_path takes both, so the
        # textual test here has to as well.
        def documents(status):
            return (
                '\n## Investigations\n\n'
                '| Date | Document | Status |\n'
                '|------|----------|--------|\n'
                f'| 2026-01-01 | [Sizing](docs/plans/sizing.md) '
                f'| {status} |\n'
            )
        self.history([
            (300, self.index(self.row('PLAN-a.md', 'In progress'))
                + documents('In progress')),
            (200, self.index(self.row('PLAN-a.md', 'In progress'))
                + documents('Complete')),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('sizing.md', result['details'])

    def test_a_positional_retirement_permalink_is_still_counted(self):
        # A permalink is its own proof of containment:
        # PLAN_RETIREMENT_PERMALINK_RE requires /docs/plans/ in the
        # path, which is what the local test asks for. So an
        # already-retired investigation is still counted out of a
        # positionally-read table rather than disappearing with the
        # bound.
        permalink = (
            'https://github.com/shakenfist/testrepo/blob/'
            + '0' * 40 + '/docs/plans/sizing.md')
        documents = (
            '\n## Investigations\n\n'
            '| Date | Document | Status |\n'
            '|------|----------|--------|\n'
            f'| 2026-01-01 | [Sizing]({permalink}) | Complete |\n'
        )
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))
                + documents),
        ])
        result = self.assert_pass(self.check())
        self.assertIn('1 row(s) already retired: sizing.md',
                      result['details'])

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
        # The capital is the assertion: the interpolation that stood
        # here could only ever produce the lower-cased heading, since
        # plan_table_columns folds the header and this branch is only
        # reached when it holds 'plan'.
        self.assertIn('its Plan cell links nothing', result.get('details', ''))

    def test_a_plan_column_link_outside_docs_plans_is_still_read(self):
        """Only the positional reading is held to containment.

        A heading that says `Plan` asserts its cells are plans, so a
        row linking one kept somewhere else is this criterion's to
        date as it always was. Pinned because the bound added for the
        positional reading sits two lines from this path, and applied
        to both it would stop naming plans a repository really has.
        """
        self.history([
            (300, self.index(self.row('../archive/PLAN-b.md',
                                      'In progress'))),
            (200, self.index(self.row('../archive/PLAN-b.md', 'Complete'))),
        ])
        result = self.assert_fail(self.check())
        self.assertIn('PLAN-b.md', result['details'])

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

    def test_a_positional_subject_s_own_status_vocabulary_is_reported(self):
        """The one branch the positional reading does not quieten.

        The no-link, cross-repository and off-root branches all drop
        their complaint for a positionally-found table, because its
        heading never claimed to hold documents. This one does not,
        and that asymmetry is the design: the row has already shown
        what it holds, because containment passed, and a document
        that retires with a status nothing can read is this
        criterion's business whatever the column over it is called.

        Pinned because the alternative reading -- gate it on
        `not positional` like its three siblings -- is a one-word
        change that looks like tidying up, and leaves a terminal
        investigation with an invented status unnamed by anything.
        """
        documents = (
            '\n## Investigations\n\n'
            '| Date | Document | Status |\n'
            '|------|----------|--------|\n'
            '| 2026-01-01 | [Sizing](sizing.md) | parked |\n'
        )
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))
                + documents),
        ])
        result = self.assert_pass(self.check())
        self.assertIn(
            '1 row(s) not read: line 13 (its status "parked" is not in '
            'the shared vocabulary)', result['details'])

    def test_a_positional_subject_table_with_no_status_column(self):
        # The unstatused bucket reached through the positional reading
        # rather than through a `Plan` heading. Containment makes the
        # row a subject, so the table is counted and named on a
        # passing result exactly as a plans table with no Status
        # column is -- the two paths must not report it differently.
        documents = (
            '\n## Investigations\n\n'
            '| Date | Document | Intent |\n'
            '|------|----------|--------|\n'
            '| 2026-01-01 | [Sizing](sizing.md) | Intent |\n'
        )
        self.history([
            (200, self.index(self.row('PLAN-a.md', 'In progress'))
                + documents),
        ])
        result = self.assert_pass(self.check())
        self.assertIn(
            '1 plan(s) in 1 table(s) with no Status column, which can '
            'never become eligible: sizing.md', result['details'])


if __name__ == '__main__':
    unittest.main()
