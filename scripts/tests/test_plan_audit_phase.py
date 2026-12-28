#!/usr/bin/env python3

"""Tests for the verdicts of the check in audit/checks/plan_audit_phase.py.

Phases written as headings are tested in
test_plan_audit_phase_headings.py, and what the index says of a plan in
test_plan_audit_phase_index.py.

Run with: python3 scripts/tests/test_plan_audit_phase.py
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

from audit import plan_files  # noqa: E402
from audit.checks import plan_audit_phase  # noqa: E402
from audit.repo import READ_MAX_BYTES  # noqa: E402
from audit.text import plan_index  # noqa: E402
from tests.base import FixtureRepo  # noqa: E402
from tests.plan_audit_phase_fixtures import PlanAuditPhaseTestCase  # noqa: E402

PLAN_STATUSES = plan_index.PLAN_STATUSES


class PlanAuditPhaseTest(PlanAuditPhaseTestCase):
    """Master plans ending with a phase that runs PUSH-AUDIT.md."""

    check_class = plan_audit_phase.PlanAuditPhase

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
        from audit.text.plan_index import PLAN_LINK_MAX_CHARS, PLAN_LINK_RE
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
        self.assertIsNone(plan_files.plan_index_target_path(
            repo, plans_dir, 'PLAN-leak.md', 'PLAN-leak.md',
            plan_files.plan_file_paths(plans_dir)))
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
            set(plan_index.PLAN_TERMINAL_STATUSES) <= set(PLAN_STATUSES))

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


if __name__ == '__main__':
    unittest.main()
