#!/usr/bin/env python3

"""Tests for how PlanAuditPhase reads phases written as headings.

The reading is in audit/text/plan_phases.py. The verdicts of the check that
uses it are tested in test_plan_audit_phase.py.

Run with: python3 scripts/tests/test_plan_audit_phase_headings.py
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

from audit.checks import plan_audit_phase  # noqa: E402
from tests.plan_audit_phase_fixtures import PlanAuditPhaseTestCase  # noqa: E402


class PlanAuditPhaseHeadingsTest(PlanAuditPhaseTestCase):
    """Which headings in a plan are phases, and which one is its last."""

    check_class = plan_audit_phase.PlanAuditPhase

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


if __name__ == '__main__':
    unittest.main()
