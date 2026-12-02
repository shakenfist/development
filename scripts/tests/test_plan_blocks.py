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
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plan_blocks  # noqa: E402
from audit.text.shared_blocks import extract_shared_blocks  # noqa: E402
from audit.checks.plans import PLAN_STATUSES, PLAN_TERMINAL_STATUSES  # noqa: E402
from audit.repo import READ_MAX_BYTES  # noqa: E402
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

    def test_an_unreadable_index_is_a_finding_not_not_applicable(self):
        # repo.read() answers None for a directory at the path exactly
        # as it does for an absent file, and a not_applicable closes
        # this criterion's open issue as though the repository had
        # stopped planning this way. The same case plan-index keeps.
        plans_dir = os.path.join(self.fixture.path, 'docs', 'plans')
        os.makedirs(os.path.join(plans_dir, 'index.md'))
        result = self.check(check_args={'blocks_dir': self.blocks_dir})
        self.assert_fail(result, containing='could not be read')

    def test_a_plans_directory_linked_out_of_the_clone_is_still_skipped(self):
        """The one unreadable shape that stays not_applicable.

        plan-index decides that a docs/plans which is itself a link out
        of the clone is not a directory this audit has, so an index
        inside one is *absent* rather than unreadable --
        plan_index_unreadable_detail exists to make the two criteria
        reading the same index say the same thing about it. Reading it
        through unreadable_file_detail instead skipped one criterion
        and filed an issue from the other off one broken shape.
        """
        elsewhere = self.tempdir()
        with open(os.path.join(elsewhere, 'index.md'), 'w') as f:
            f.write(INDEX_HEADER)
        os.makedirs(os.path.join(self.fixture.path, 'docs'))
        os.symlink(elsewhere,
                   os.path.join(self.fixture.path, 'docs', 'plans'))
        result = self.check(check_args={'blocks_dir': self.blocks_dir})
        self.assert_skip(result, containing='No docs/plans/index.md')

    def test_live_plans_whose_files_are_all_unreadable_say_so(self):
        """The skip must not claim the index has no live rows.

        `live` counts plans whose markers were read, so an index
        linking live plans whose files are all missing skipped with
        "No plan in a live status" -- untrue about the index, and it
        closes this criterion's issue on the strength of it. Which
        plan is unreadable stays plan-index's finding; that there were
        rows at all is this criterion's to admit.
        """
        result = self._check(
            INDEX_HEADER
            + self._row('PLAN-gone.md', 'In progress')
            + self._row('PLAN-also-gone.md', 'In progress'),
        )
        self.assert_skip(result, containing='No readable plan in a live')
        self.assertIn('2 linked plan(s) could not be read',
                      result['details'])

    def test_an_oversize_live_plan_is_counted_as_unread(self):
        """The other half of the count, reached by a different shape.

        Above, the link resolves to nothing. Here it resolves to a
        real file that `repo.read()` declines: plan_index_target_path
        asks `os.path.isfile`, so a directory or a dangling link at
        the path never gets as far as the read, and the only shape
        that does is a plan over the 2 MB cap. Without a case for it
        the second increment is unreachable by any test, which a
        mutant removing it proved.
        """
        result = self._check(
            INDEX_HEADER + self._row('PLAN-huge.md', 'In progress'),
            {'docs/plans/PLAN-huge.md':
                'x' * (READ_MAX_BYTES + 1)},
        )
        self.assert_skip(result, containing='No readable plan in a live')
        self.assertIn('1 linked plan(s) could not be read',
                      result['details'])

    def test_an_index_recording_no_status_says_so(self):
        """The other skip that must not claim the index has no rows.

        A row whose status is None is dropped before the live count,
        exactly as an unreadable file is, so an index that records no
        status for anything -- a bullet list, or a table with no
        `Status` column, both shapes plan_index_entries describes --
        skipped with "No plan in a live status" alone. The plans are
        there; what is missing is the statement that would judge them.
        """
        result = self._check(
            '# Plans index\n\n'
            '- [PLAN-a.md](PLAN-a.md)\n'
            '- [PLAN-b.md](PLAN-b.md)\n',
            {
                'docs/plans/PLAN-a.md':
                    self._block('plan-file-conventions', '1'),
                'docs/plans/PLAN-b.md':
                    self._block('plan-file-conventions', '1'),
            },
        )
        self.assert_skip(result, containing='No plan in a live status')
        self.assertIn('2 linked plan(s) record no status',
                      result['details'])

    def test_both_kinds_of_passed_over_row_are_named(self):
        # One clause each, because an index can hold some of both and
        # naming only the first would say the rest were judged. The
        # lead stays "No readable plan" while anything was unreadable.
        result = self._check(
            '# Plans index\n\n'
            '- [PLAN-nostatus.md](PLAN-nostatus.md)\n\n'
            + INDEX_HEADER
            + self._row('PLAN-gone.md', 'In progress'),
            {'docs/plans/PLAN-nostatus.md':
                self._block('plan-file-conventions', '1')},
        )
        self.assert_skip(result, containing='No readable plan in a live')
        self.assertIn('1 linked plan(s) could not be read',
                      result['details'])
        self.assertIn('1 linked plan(s) record no status',
                      result['details'])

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

    def test_the_hint_names_the_directory_when_two_blocks_are_behind(self):
        """One hint per repository, and it has to cover every finding.

        A single-file hint chosen from the first stale block sends a
        maintainer to one of the blocks the detail just listed and
        leaves the rest to be inferred. Behind on two blocks at once is
        what this repository's own starting state looked like.
        """
        result = self._check(
            INDEX_HEADER
            + self._row('PLAN-one.md', 'In progress')
            + self._row('PLAN-two.md', 'In progress'),
            {
                'docs/plans/PLAN-one.md':
                    self._block('plan-file-conventions', '1'),
                'docs/plans/PLAN-two.md':
                    self._block('plan-closeout-sections', '0'),
            },
        )
        self.assert_fail(result)
        self.assertIn('Copy each verbatim', result['details'])
        self.assertIn('templates/shared-blocks/', result['details'])
        # Not one of the two names, which would be the arbitrary pick.
        self.assertNotIn('plan-file-conventions.md', result['details'])
        self.assertNotIn('plan-closeout-sections.md', result['details'])

    def test_the_hint_names_the_file_when_one_block_is_behind(self):
        # The single-block case keeps the more useful hint: the exact
        # file to copy, which is what closes the issue.
        result = self._check(
            INDEX_HEADER
            + self._row('PLAN-one.md', 'In progress')
            + self._row('PLAN-two.md', 'In progress'),
            {
                'docs/plans/PLAN-one.md':
                    self._block('plan-file-conventions', '1'),
                'docs/plans/PLAN-two.md':
                    self._block('plan-file-conventions', '2'),
            },
        )
        self.assert_fail(result)
        self.assertIn('plan-file-conventions.md', result['details'])
        self.assertNotIn('Copy each verbatim', result['details'])
        # A sentence, like the multi-block branch beside it:
        # copy_hint's own wording is a lower-case unpunctuated clause
        # because its other callers parenthesise it, and used raw here
        # it read ". copy it verbatim from ..." in an issue body.
        self.assertIn('. Copy it verbatim from', result['details'])
        self.assertTrue(
            result['details'].endswith('.'),
            f"the hint is not a finished sentence: {result['details']}")

    def test_a_fenced_stale_marker_in_a_live_plan_passes(self):
        # The whole-check path for the fence rule, not only
        # stale_blocks': a live plan quoting an old version passes.
        result = self._check(
            INDEX_HEADER + self._row('PLAN-live.md', 'In progress'),
            {'docs/plans/PLAN-live.md':
                '```markdown\n'
                + self._block('plan-file-conventions', '1')
                + '```\n'},
        )
        self.assert_pass(result)

    def test_more_than_five_stale_copies_are_summarised(self):
        """The '+N more' truncation, which the bound exists for.

        An issue body is read by a person, so the detail names five
        and counts the rest. Untested, a change to the bound or to the
        join would show up as a wall of text in somebody's issue.
        """
        rows = ''.join(
            self._row(f'PLAN-{n}.md', 'In progress') for n in range(7))
        plans = {
            f'docs/plans/PLAN-{n}.md':
                self._block('plan-file-conventions', '1')
            for n in range(7)
        }
        result = self._check(INDEX_HEADER + rows, plans)
        self.assert_fail(result)
        self.assertIn('(+2 more)', result['details'])
        # Both halves of the bound: five named, and the count of what
        # was dropped. Asserting the '+N more' alone passes on a
        # detail that names all seven and then says two were held
        # back, which is the wall of text the bound exists to avoid.
        named = [n for n in range(7)
                 if f'PLAN-{n}.md' in result['details']]
        self.assertEqual(5, len(named), result['details'])
        # The findings list is where the per-file detail lives, and it
        # is not truncated: an issue body renders all of it.
        self.assertEqual(7, len(result['findings']))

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
        # The last line puts two begin markers on one line, which is
        # the shape that told the two readers apart: the extractor's
        # finditer runs over the document, so it always saw both.
        content = (
            '<!-- shared-block: thing v4 -->\nBody.\n'
            '<!-- shared-block-end -->\n'
            '<!-- shared-block: other v12 -->\nBody.\n'
            '<!-- shared-block-end -->\n'
            '<!-- shared-block: third v1 --><!-- shared-block: fourth v2 -->\n'
        )
        self.assertEqual(
            [(name, version) for name, version, _text
             in extract_shared_blocks(content)],
            [(name, version) for _lineno, name, version
             in plan_blocks.block_markers(content)],
        )

    def test_two_markers_on_one_line_are_both_found(self):
        # block_markers scans line by line for the line number, so a
        # `search` there saw one marker where extract_shared_blocks'
        # finditer over the whole document sees two -- and the one it
        # dropped is the one no version gets compared for. Nothing in
        # the tree writes two markers on a line; that is the reason to
        # pin it rather than to wait for one.
        content = '<!-- shared-block: thing v3 --><!-- shared-block: other v1 -->\n'
        self.assertEqual(
            [(1, 'thing', 3), (1, 'other', 1)],
            plan_blocks.block_markers(content),
        )

    def test_the_same_stale_block_twice_is_reported_once(self):
        self.assertEqual(
            [(1, 'thing', 3, 4)],
            self._stale(
                '<!-- shared-block: thing v3 -->\n'
                '<!-- shared-block: thing v3 -->\n'
            ),
        )

    def test_a_fenced_marker_at_a_stale_version_is_not_reported(self):
        """A fenced marker is sample text, like every other reader here.

        A plan drafts a block before it is canonical, or quotes an
        older version on purpose to reason about what changed.
        `PLAN-review-unit-size.md` fences its draft of
        `source-file-size` v1 and says in its prose why. Reporting it
        offers one fix -- overwrite the quotation -- which destroys the
        record the fence exists to keep.
        """
        self.assertEqual([], self._stale(
            'Draft block, fenced because it carries its own markers:\n'
            '\n'
            '```markdown\n'
            '<!-- shared-block: thing v3 -->\n'
            'Wording as it stood.\n'
            '<!-- shared-block-end -->\n'
            '```\n'
        ))

    def test_a_tilde_fence_hides_a_marker_too(self):
        # iter_lines_outside_fences reads both fence characters, so
        # asserting only the backtick form would leave the other
        # depending on a helper this test never exercises.
        self.assertEqual([], self._stale(
            '~~~markdown\n'
            '<!-- shared-block: thing v3 -->\n'
            '~~~\n'
        ))

    def test_an_embedded_marker_after_a_fence_is_still_read(self):
        """The fence must close rather than swallow the rest of the file.

        A plan that quotes a block and then carries one is the shape
        where blanking too much looks exactly like passing: the
        criterion would report nothing and read as compliant.
        """
        self.assertEqual(
            [(6, 'thing', 2, 4)],
            self._stale(
                '```markdown\n'
                '<!-- shared-block: thing v3 -->\n'
                '```\n'
                '\n'
                'And the copy this plan actually carries:\n'
                '<!-- shared-block: thing v2 -->\n'
            ),
        )

    def test_a_cache_the_caller_keeps_gives_the_same_answer(self):
        """The hoisted canonical cache is an optimisation and nothing more.

        `run()` builds one dict and passes it to every plan, so the
        canonical files are opened once per run rather than once per
        plan. A cache that changed an answer -- by treating a name it
        has not loaded as absent, say -- would silently stop reporting
        a block.
        """
        shared = {}
        first = plan_blocks.stale_blocks(
            '<!-- shared-block: thing v3 -->',
            blocks_dir=self.blocks_dir, canonical_blocks=shared)
        self.assertEqual([(1, 'thing', 3, 4)], first)
        self.assertIn('thing', shared)
        second = plan_blocks.stale_blocks(
            '<!-- shared-block: thing v2 -->',
            blocks_dir=self.blocks_dir, canonical_blocks=shared)
        self.assertEqual([(1, 'thing', 2, 4)], second)
        uncached = plan_blocks.stale_blocks(
            '<!-- shared-block: thing v2 -->', blocks_dir=self.blocks_dir)
        self.assertEqual(uncached, second)

    def test_an_unterminated_fence_hides_the_rest_of_the_file(self):
        """Pinned, not endorsed: a stray fence blanks what follows.

        `iter_lines_outside_fences` reads an unterminated fence as
        blanking the document from the stray marker on, which is what
        the heading scan and every other structure reader here already
        do -- a malformed file reads as having no structure rather than
        as having structure invented from its code. For this criterion
        that means a plan with an unbalanced fence stops being checked
        and passes, which is a silent skip rather than a wrong answer,
        and the alternative is worse: guessing where the fence should
        have closed.

        Asserted so the behaviour is a decision somebody made. If this
        ever matters, the fix is a criterion that reports unbalanced
        fences, not a second guess inside this one.
        """
        self.assertEqual([], self._stale(
            '```markdown\n'
            'An example, and the fence is never closed.\n'
            '\n'
            '<!-- shared-block: thing v3 -->\n'
        ))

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
        #
        # 'pass' and not "not fail": a not_applicable passes the weaker
        # assertion, and not_applicable is what every way of the
        # criterion ceasing to look at this repository produces -- the
        # index path moving, every plan here going terminal, the
        # directory test above answering no. Those are exactly the
        # cases this guard exists to catch, so it has to name the
        # status it wants.
        from audit.repo import Repo
        repo = Repo(REPO_ROOT, 'development')
        result = plan_blocks.PlanSharedBlocks().run(repo)
        self.assertEqual(
            'pass', result['status'],
            f"this repository does not pass plan-shared-blocks: "
            f"{result.get('details')}")


class PlanRunbookParagraphTest(unittest.TestCase):
    """The per-repository paragraph beside the block, kept in step.

    `plan-shared-blocks` closes the blind spot where a live plan
    carries a stale copy of a *block*. The paragraph immediately after
    the `plan-push-audit-phase` block is not a block -- it is each
    repository's own account of its runbook -- so no criterion can
    compare it with anything, and thirteen plans here went on saying
    `PUSH-AUDIT.md`'s diff commands were written against a bare
    `main...HEAD` for as long as it took somebody to read one. That is
    the same failure one layer out, and the thing a planner is misled
    by is the same: a range that silently audits nothing.

    So the claim is checked against the runbook rather than against a
    fixed wording. Where `PUSH-AUDIT.md` takes its range from
    `AUDIT_RANGE`, a plan that describes the range at all has to say
    so; how it says it is its own business, which is why this asserts
    the variable's name and not a sentence.

    Every plan in `docs/plans/`, not the live ones. The criterion
    carves terminal plans out because a *version bump* would otherwise
    sweep every plan every repository has ever closed, every time, and
    that sweep is prose. This is not a version: it is one false
    sentence about this repository's own runbook, wrong in a finished
    plan exactly as it is in a live one, and fixed once. Binding only
    the live plans left six terminal files saying it -- with their
    block bumped to v5 beside the paragraph that contradicted v5 --
    and nothing to notice.
    """

    #: The paragraph's opening, which is template text and so is the
    #: one part every copy shares.
    OPENING = '**In this repository.** `PUSH-AUDIT.md`'

    def _plans(self):
        """Every master plan file in docs/plans/, by name.

        The directory rather than the index, because a plan the index
        does not link still carries the paragraph and still misleads
        whoever opens it; an unindexed plan is `plan-index`'s finding
        under its own title, not a reason to stop reading the file.
        """
        plans_dir = os.path.join(REPO_ROOT, 'docs', 'plans')
        found = []
        for name in sorted(os.listdir(plans_dir)):
            if not name.startswith('PLAN-') or not name.endswith('.md'):
                continue
            found.append((name, os.path.join(plans_dir, name)))
        self.assertTrue(found, 'no plan files found in docs/plans/')
        return found

    def test_the_runbook_takes_its_range_from_the_variable(self):
        # The premise the assertion below rests on. Were the runbook
        # to go back to a literal range, that test would be demanding
        # the wrong thing of every plan rather than failing here.
        runbook = repo_text('PUSH-AUDIT.md')
        self.assertIn('AUDIT_RANGE', runbook)

    def test_every_plan_describes_the_runbook_s_range_correctly(self):
        stale = []
        for name, path in self._plans():
            with open(path) as f:
                content = f.read()
            if self.OPENING not in content:
                continue
            start = content.index(self.OPENING)
            end = content.find('\n\n', start)
            paragraph = content[start:end if end != -1 else len(content)]
            if 'AUDIT_RANGE' not in paragraph:
                stale.append(f'{name}: {" ".join(paragraph.split())[:120]}')
        self.assertEqual(
            [], stale,
            'a plan describes PUSH-AUDIT.md\'s diff range without naming '
            'AUDIT_RANGE, so a planner reading it would not learn to set '
            'the variable for an already-landed phase: '
            + '; '.join(stale))


if __name__ == '__main__':
    unittest.main()
