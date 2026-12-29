#!/usr/bin/env python3

"""Tests for the PlanRetirement check's clock, in audit/checks/plan_retirement.py.

The rows it reads are tested in test_plan_retirement.py.

Run with: python3 scripts/tests/test_plan_retirement_clock.py
"""

# audit-ok: plan-reference-file
#
# The PLAN- paths below are fixtures, not pointers. These
# criteria are tested by naming plans that do not resolve,
# so the marker belongs to the file rather than to any one
# line of it.

import locale
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plan_retirement  # noqa: E402
from audit.repo import READ_MAX_BYTES  # noqa: E402
from tests.base import FixtureRepo, repo_text  # noqa: E402
from tests.plan_retirement_fixtures import PlanRetirementTestCase  # noqa: E402


class PlanRetirementClockTest(PlanRetirementTestCase):
    """When a row went terminal.

    And what git has to answer for that to be known. The criterion's
    whole subject is what the index said on an earlier day, so a fixture
    with no history would be testing the row reader and calling it the
    clock.
    """

    check_class = plan_retirement.PlanRetirement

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
        original = plan_retirement.PLAN_RETIREMENT_WALK_BUDGET
        plan_retirement.PLAN_RETIREMENT_WALK_BUDGET = 0
        self.addCleanup(
            setattr, plan_retirement, 'PLAN_RETIREMENT_WALK_BUDGET', original)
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
        original = plan_retirement.PLAN_RETIREMENT_SHOW_TIMEOUT
        plan_retirement.PLAN_RETIREMENT_SHOW_TIMEOUT = 0
        self.addCleanup(
            setattr, plan_retirement, 'PLAN_RETIREMENT_SHOW_TIMEOUT', original)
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
        self.assertEqual(plan_retirement.PLAN_RETIREMENT_WALK_BUDGET, 300)
        self.assertIn(
            'five-minute',
            repo_text('docs', 'audits', 'plan-retirement.md'))

    def test_the_specification_states_the_threshold(self):
        # The page people read to decide whether a finding is right has
        # to carry the number the code applies.
        spec = repo_text('docs', 'audits', 'plan-retirement.md')
        self.assertIn(f'{plan_retirement.RETIREMENT_AGE_DAYS} days', spec)
        self.assertIn('retire-plans', spec)


if __name__ == '__main__':
    unittest.main()
