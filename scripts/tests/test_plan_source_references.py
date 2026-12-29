#!/usr/bin/env python3

"""Tests for the checks on plan references in source, in audit/checks/plan_references.py.

PlanSourceReferences reads the paths of plans and PlanHistoryInSource
their phase, step and decision numbers.

Run with: python3 scripts/tests/test_plan_source_references.py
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
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plan_references  # noqa: E402
from tests.base import CheckTestCase, REPO_ROOT, link_outside, oversize, run_check  # noqa: E402


def assert_found(case, result, location):
    """Assert result fails with location among its findings.

    The plan-reference checks put each location in findings, where an
    issue body renders it as a code span, rather than in details.
    """
    case.assert_fail(result)
    case.assertTrue(any(location in finding for finding in result['findings']), result['findings'])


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

    check_class = plan_references.PlanSourceReferences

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

    check_class = plan_references.PlanHistoryInSource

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

    def test_this_repository_passes(self):
        """A missing marker fails here instead of filing an issue a week later.

        CI's audit smoke run exercises this criterion but asserts no
        verdict, and a suite made of plan-shaped fixtures passes with or
        without its `audit-ok: phase-reference-file` marker.
        """
        result = run_check(plan_references.PlanHistoryInSource(), REPO_ROOT, name='development')
        self.assertEqual('pass', result['status'], (result['details'], result.get('findings')))


if __name__ == '__main__':
    unittest.main()
