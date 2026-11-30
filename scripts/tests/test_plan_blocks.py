#!/usr/bin/env python3

"""Tests for audit/checks/plan_blocks.py.

Run with: python3 scripts/tests/test_plan_blocks.py
"""

# audit-ok: plan-reference-file
#
# The PLAN- paths below are fixtures, not pointers. This criterion is
# tested by naming plans whose only content is a shared-block marker,
# so the marker belongs to the file rather than to any one line of it.

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plan_blocks  # noqa: E402
from audit.text.shared_blocks import extract_shared_blocks  # noqa: E402
from audit.checks.plans import PLAN_STATUSES, PLAN_TERMINAL_STATUSES  # noqa: E402
from tests.base import REPO_ROOT, CheckTestCase, repo_text  # noqa: E402


INDEX_HEADER = (
    '# Plans index\n\n'
    '| Date | Plan | Intent | Status |\n'
    '|------|------|--------|--------|\n'
)


class PlanSharedBlocksTest(CheckTestCase):
    """Tests for PlanSharedBlocks.

    The canonical blocks are a private fixture directory rather than
    the real templates/shared-blocks/, for the reason PlanTemplateTest
    keeps one: a case that asserts a version would otherwise have to
    be edited every time a real block is bumped, which is the reflex
    that makes a tripwire useless.
    """

    check_class = plan_blocks.PlanSharedBlocks

    def setUp(self):
        super().setUp()
        self.blocks_dir = self.tempdir()
        self._write_canonical('plan-file-conventions', '3')
        self._write_canonical('plan-closeout-sections', '1')

    def _write_canonical(self, name, version):
        with open(os.path.join(self.blocks_dir, f'{name}.md'), 'w') as f:
            f.write(
                f'<!-- shared-block: {name} v{version} -->\n'
                f'Canonical {name} wording.\n'
                '<!-- shared-block-end -->\n'
            )

    def _block(self, name, version, body=None):
        return (
            f'<!-- shared-block: {name} v{version} -->\n'
            f'{body or f"Canonical {name} wording."}\n'
            '<!-- shared-block-end -->\n'
        )

    def _row(self, name, status):
        return f'| 2026-01-01 | [{name}]({name}) | Doing a thing | {status} |\n'

    def _check(self, index, plans=None):
        files = {'docs/plans/index.md': index}
        files.update(plans or {})
        self.fixture.write_all(files)
        return self.check(check_args={'blocks_dir': self.blocks_dir})

    # --- Applicability ---

    def test_without_an_index_it_does_not_apply(self):
        self.fixture.write('README.md', '# Thing\n')
        result = self.check(check_args={'blocks_dir': self.blocks_dir})
        self.assert_skip(result, containing='No docs/plans/index.md')

    def test_an_index_with_no_live_plan_does_not_apply(self):
        result = self._check(
            INDEX_HEADER + self._row('PLAN-done.md', 'Complete'),
            {'docs/plans/PLAN-done.md':
                self._block('plan-file-conventions', '1')},
        )
        self.assert_skip(result, containing='No plan in a live status')

    # --- The verdict ---

    def test_a_live_plan_at_the_current_version_passes(self):
        result = self._check(
            INDEX_HEADER + self._row('PLAN-live.md', 'In progress'),
            {'docs/plans/PLAN-live.md':
                self._block('plan-file-conventions', '3')},
        )
        self.assert_pass(result)

    def test_a_live_plan_with_no_blocks_at_all_passes(self):
        # A plan predating the blocks is not required to acquire one:
        # this criterion is about the version in a marker, and
        # plan-template owns which blocks must exist.
        result = self._check(
            INDEX_HEADER + self._row('PLAN-live.md', 'In progress'),
            {'docs/plans/PLAN-live.md': '# Live\n\nNo blocks here.\n'},
        )
        self.assert_pass(result)

    def test_a_stale_block_in_a_live_plan_fails_and_names_it(self):
        result = self._check(
            INDEX_HEADER + self._row('PLAN-live.md', 'In progress'),
            {'docs/plans/PLAN-live.md':
                self._block('plan-file-conventions', '1')},
        )
        self.assert_fail(result, containing='PLAN-live.md')
        self.assertIn('plan-file-conventions v1', result['details'])
        self.assertIn('v3 current', result['details'])

    def test_the_detail_says_where_to_copy_the_block_from(self):
        result = self._check(
            INDEX_HEADER + self._row('PLAN-live.md', 'In progress'),
            {'docs/plans/PLAN-live.md':
                self._block('plan-file-conventions', '1')},
        )
        self.assert_fail(result)
        self.assertIn('templates/shared-blocks', result['details'])

    def test_every_stale_copy_is_listed_in_the_result(self):
        result = self._check(
            INDEX_HEADER
            + self._row('PLAN-one.md', 'In progress')
            + self._row('PLAN-two.md', 'Blocked'),
            {
                'docs/plans/PLAN-one.md':
                    self._block('plan-file-conventions', '1'),
                'docs/plans/PLAN-two.md':
                    self._block('plan-closeout-sections', '0'),
            },
        )
        self.assert_fail(result)
        self.assertEqual(2, len(result['findings']))
        for finding in result['findings']:
            # path:line: message, the shape the issue body renders.
            self.assertRegex(finding, r'^docs/plans/PLAN-\w+\.md:\d+: ')

    # --- What it deliberately does not report ---

    def test_a_stale_block_in_a_terminal_plan_is_not_reported(self):
        # The same carve-out plan-audit-phase makes: nobody plans a
        # phase from a finished plan, and binding them would make
        # every version bump a sweep over every closed plan.
        result = self._check(
            INDEX_HEADER
            + self._row('PLAN-live.md', 'In progress')
            + self._row('PLAN-old.md', 'Complete'),
            {
                'docs/plans/PLAN-live.md':
                    self._block('plan-file-conventions', '3'),
                'docs/plans/PLAN-old.md':
                    self._block('plan-file-conventions', '1'),
            },
        )
        self.assert_pass(result)

    def test_every_terminal_status_carves_a_plan_out(self):
        for status in PLAN_TERMINAL_STATUSES:
            with self.subTest(status=status):
                self.fresh_fixture()
                result = self._check(
                    INDEX_HEADER
                    + self._row('PLAN-live.md', 'In progress')
                    + self._row('PLAN-old.md', status),
                    {
                        'docs/plans/PLAN-live.md':
                            self._block('plan-file-conventions', '3'),
                        'docs/plans/PLAN-old.md':
                            self._block('plan-file-conventions', '1'),
                    },
                )
                self.assert_pass(result)

    def test_every_live_status_binds_a_plan(self):
        live = [s for s in PLAN_STATUSES if s not in PLAN_TERMINAL_STATUSES]
        self.assertTrue(live)
        for status in live:
            with self.subTest(status=status):
                self.fresh_fixture()
                result = self._check(
                    INDEX_HEADER + self._row('PLAN-live.md', status),
                    {'docs/plans/PLAN-live.md':
                        self._block('plan-file-conventions', '1')},
                )
                self.assert_fail(result, containing='PLAN-live.md')

    def test_filled_in_placeholders_are_not_drift(self):
        # The design constraint behind the whole criterion.
        # plan-closeout-sections ships `...` placeholders each plan is
        # meant to replace, with the end marker after them, so a plan
        # that has done what the block asks differs from the canonical
        # wording. Comparing bodies would fail it for complying.
        result = self._check(
            INDEX_HEADER + self._row('PLAN-live.md', 'In progress'),
            {'docs/plans/PLAN-live.md': self._block(
                'plan-closeout-sections', '1',
                body='## Future work\n\nWe will do the other thing.\n')},
        )
        self.assert_pass(result)

    def test_a_block_with_no_canonical_copy_is_not_reported(self):
        # plan-template and push-audit report an unknown block where it
        # matters. Reporting it here too would fail two criteria for
        # one cause, and a plan naming a block this repository never
        # shipped is a different complaint from a stale one.
        result = self._check(
            INDEX_HEADER + self._row('PLAN-live.md', 'In progress'),
            {'docs/plans/PLAN-live.md': self._block('invented-block', '9')},
        )
        self.assert_pass(result)

    def test_a_plan_the_index_does_not_link_is_not_read(self):
        # An unindexed plan is plan-index's finding, under its own
        # title.
        result = self._check(
            INDEX_HEADER + self._row('PLAN-live.md', 'In progress'),
            {
                'docs/plans/PLAN-live.md':
                    self._block('plan-file-conventions', '3'),
                'docs/plans/PLAN-unlisted.md':
                    self._block('plan-file-conventions', '1'),
            },
        )
        self.assert_pass(result)

    def test_a_linked_plan_with_no_file_is_left_to_plan_index(self):
        # A broken link has no marker to read, so failing for it would
        # make one defect fail two criteria.
        result = self._check(
            INDEX_HEADER
            + self._row('PLAN-live.md', 'In progress')
            + self._row('PLAN-missing.md', 'In progress'),
            {'docs/plans/PLAN-live.md':
                self._block('plan-file-conventions', '3')},
        )
        self.assert_pass(result)

    def test_a_row_with_no_status_is_not_judged(self):
        result = self._check(
            INDEX_HEADER
            + self._row('PLAN-live.md', 'In progress')
            + '| 2026-01-01 | [PLAN-odd.md](PLAN-odd.md) | A thing | |\n',
            {
                'docs/plans/PLAN-live.md':
                    self._block('plan-file-conventions', '3'),
                'docs/plans/PLAN-odd.md':
                    self._block('plan-file-conventions', '1'),
            },
        )
        self.assert_pass(result)


class StaleBlocksTest(unittest.TestCase):
    """The comparison itself, without a repository around it."""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.blocks_dir = self._tmp.name
        with open(os.path.join(self.blocks_dir, 'thing.md'), 'w') as f:
            f.write(
                '<!-- shared-block: thing v4 -->\nWording.\n'
                '<!-- shared-block-end -->\n'
            )

    def _stale(self, content):
        return plan_blocks.stale_blocks(content, blocks_dir=self.blocks_dir)

    def test_a_current_version_is_not_stale(self):
        self.assertEqual([], self._stale('<!-- shared-block: thing v4 -->'))

    def test_an_older_version_is_stale(self):
        self.assertEqual(
            [(1, 'thing', 3, 4)],
            self._stale('<!-- shared-block: thing v3 -->'),
        )

    def test_a_newer_version_is_stale_too(self):
        # A copy ahead of the canonical file is as wrong as one
        # behind, and it is the shape a bump reverted in the wrong
        # order leaves.
        self.assertEqual(
            [(1, 'thing', 5, 4)],
            self._stale('<!-- shared-block: thing v5 -->'),
        )

    def test_the_line_number_is_the_marker_s_own(self):
        # The useful half of a finding: which line to copy over.
        self.assertEqual(
            [(3, 'thing', 3, 4)],
            self._stale('# A plan\n\n<!-- shared-block: thing v3 -->\n'),
        )

    def test_versions_come_back_as_the_ints_both_sides_are_read_as(self):
        # The bug this guards: reading the embedded marker as the
        # regex's string while the canonical side is an int makes
        # every block compare unequal, so the criterion fails every
        # repository for nothing.
        _lineno, _name, version, canonical = self._stale(
            '<!-- shared-block: thing v3 -->')[0]
        self.assertIsInstance(version, int)
        self.assertIsInstance(canonical, int)

    def test_the_markers_agree_with_the_shared_block_extractor(self):
        # block_markers repeats the extractor's scan to get a line
        # number, so the two must not drift about what a marker says.
        content = (
            '<!-- shared-block: thing v4 -->\nBody.\n'
            '<!-- shared-block-end -->\n'
            '<!-- shared-block: other v12 -->\nBody.\n'
            '<!-- shared-block-end -->\n'
        )
        self.assertEqual(
            [(name, version) for name, version, _text
             in extract_shared_blocks(content)],
            [(name, version) for _lineno, name, version
             in plan_blocks.block_markers(content)],
        )

    def test_the_same_stale_block_twice_is_reported_once(self):
        self.assertEqual(
            [(1, 'thing', 3, 4)],
            self._stale(
                '<!-- shared-block: thing v3 -->\n'
                '<!-- shared-block: thing v3 -->\n'
            ),
        )

    def test_a_block_with_no_canonical_file_is_skipped(self):
        self.assertEqual([], self._stale('<!-- shared-block: other v1 -->'))

    def test_no_markers_is_no_findings(self):
        self.assertEqual([], self._stale('# A plan\n\nProse only.\n'))


class PlanSharedBlocksDeploymentTest(unittest.TestCase):
    """The criterion spans six files, and this is the cross-file guard.

    PLAN-TEMPLATE.md's own Success criteria list says a criterion is
    six files in step. Two of the six -- the specification and its row
    in the spec index -- are prose nothing else reads, so a criterion
    that silently lost one would still run and still file issues
    naming a page that says nothing about it.
    """

    def test_the_check_is_registered(self):
        from audit.registry import CHECKS
        ids = [check.id for check in CHECKS]
        self.assertIn('plan-shared-blocks', ids)

    def test_the_specification_exists_and_names_the_criterion(self):
        spec = repo_text('docs', 'audits', 'plan-shared-blocks.md')
        self.assertIn('plan-shared-blocks', spec)

    def test_the_specification_is_in_the_index(self):
        index = repo_text('docs', 'audits', 'README.md')
        self.assertIn('plan-shared-blocks.md', index)

    def test_the_specification_says_versions_not_wording(self):
        # The one decision a reader of the spec most needs, and the
        # one a later edit is most likely to tidy away.
        spec = repo_text('docs', 'audits', 'plan-shared-blocks.md')
        flat = ' '.join(spec.split())
        self.assertIn('plan-closeout-sections', flat)
        self.assertIn('version', flat)

    def test_the_specification_says_live_plans_only(self):
        spec = repo_text('docs', 'audits', 'plan-shared-blocks.md')
        flat = ' '.join(spec.split())
        for status in PLAN_TERMINAL_STATUSES:
            with self.subTest(status=status):
                self.assertIn(status, flat)

    def test_this_repository_passes_its_own_criterion(self):
        # The committed state, not a fixture: this repository is the
        # source of the canonical blocks, so a stale copy here is the
        # one instance nobody can excuse. #477 was exactly this.
        from audit.repo import Repo
        repo = Repo(REPO_ROOT, 'development')
        result = plan_blocks.PlanSharedBlocks().run(repo)
        self.assertNotEqual(
            'fail', result['status'],
            f"this repository fails plan-shared-blocks: "
            f"{result.get('details')}")


if __name__ == '__main__':
    unittest.main()
