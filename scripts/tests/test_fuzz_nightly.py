#!/usr/bin/env python3

"""Tests for what FuzzNightlyReporting counts as a scheduled fuzz lane.

The check is in audit/checks/ci_workflows.py. Whether a lane can file an
issue is tested in test_fuzz_nightly_reporter.py.

Run with: python3 scripts/tests/test_fuzz_nightly.py
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import ci_workflows  # noqa: E402
from tests.fuzz_nightly_fixtures import FuzzNightlyTestCase, GOOD_NIGHTLY  # noqa: E402

SCHEDULING_CALLER = """\
on:
  schedule:
    - cron: '0 4 * * *'
jobs:
  call:
    uses: ./.github/workflows/fuzz-run.yml
"""


class FuzzNightlyScheduleTest(FuzzNightlyTestCase):
    """Which repositories fuzz, and whether a schedule runs it off the merge queue."""

    check_class = ci_workflows.FuzzNightlyReporting

    def _callee(self, trigger):
        """GOOD_NIGHTLY as a reusable workflow, triggered as given."""
        return GOOD_NIGHTLY.replace(
            "  schedule:\n    - cron: '0 4 * * *'", trigger)

    def _queue_gated(self, marked):
        """The nightly, also triggered by the merge queue.

        The marker goes on its own comment line: a trailing one on the
        trigger would be honoured too, but it would leave the test
        unable to tell the marker from a trigger it never saw.
        """
        marker = ('  # audit-ok: fuzz-in-merge-queue -- required check\n'
                  if marked else '')
        return GOOD_NIGHTLY.replace(
            '  schedule:', marker + '  merge_group:\n  schedule:')

    def test_without_workflows_or_targets_it_does_not_apply(self):
        self.assert_skip(self.check(), containing='No fuzz targets')

    def test_targets_and_no_workflows_directory_fail(self):
        """An absent directory runs the targets no more than an empty one."""
        self._targets()
        self.assert_fail(self.check(), containing='no workflow runs them')
        self.fixture.workflows({})
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='no workflow runs them')

    def test_a_repository_with_no_fuzz_targets_does_not_apply(self):
        self.fixture.workflow('ci.yml', 'on: push\njobs:\n  a:\n    steps: []\n')
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No fuzz targets')

    def test_the_reference_shape_passes(self):
        self._targets()
        self._reporter()
        self.fixture.workflow('coverage-fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_targets_with_no_workflow_running_them_fails(self):
        self._targets()
        self.fixture.workflow('ci.yml', 'on: push\njobs:\n  a:\n    steps: []\n')
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='no workflow runs them')

    def test_fuzzing_only_on_merge_group_fails(self):
        """The shape that evicted ryll PRs from its own merge queue."""
        self._targets()
        self.fixture.workflow(
            'ci.yml',
            'on:\n  merge_group:\njobs:\n  fuzz:\n'
            '    steps:\n      - run: make fuzz-build-parse\n')
        result = self.assert_fail(self.check(has_workflows_dir=True),
                                  containing='merge_group')
        self.assertIn('no schedule trigger', result['details'])

    def test_a_scheduled_lane_that_also_gates_the_queue_fails(self):
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace('  schedule:', '  merge_group:\n  schedule:'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='merge_group')

    QUEUE_CALLER = (
        'on:\n  pull_request:\n  merge_group:\njobs:\n'
        '  fuzz:\n    uses: ./.github/workflows/fuzz-run.yml\n')

    def test_a_callee_invoked_from_a_merge_group_workflow_fails(self):
        """The callee inherits its caller's event, and so its queue.

        The schedule side of the criterion follows a callee to its
        caller; the queue side has to as well, or splitting the lane
        across two files hides it from the merge queue rule.
        """
        self._targets()
        self._reporter()
        self.fixture.workflow('fuzz-nightly.yml', SCHEDULING_CALLER)
        self.fixture.workflow('ci.yml', self.QUEUE_CALLER)
        self.fixture.workflow('fuzz-run.yml', self._callee('  workflow_call:'))
        self.assert_fail(
            self.check(has_workflows_dir=True),
            containing='fuzz-run.yml (called from a merge_group workflow)')

    def test_a_marked_queue_caller_is_honoured(self):
        self._targets()
        self._reporter()
        self.fixture.workflow('fuzz-nightly.yml', SCHEDULING_CALLER)
        self.fixture.workflow(
            'ci.yml',
            '# audit-ok: fuzz-in-merge-queue -- required check\n'
            + self.QUEUE_CALLER)
        self.fixture.workflow('fuzz-run.yml', self._callee('  workflow_call:'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_the_merge_queue_exception_marker_is_honoured(self):
        self._targets()
        self._reporter()
        self.fixture.workflow('fuzz.yml', self._queue_gated(marked=True))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_the_same_workflow_without_the_marker_fails(self):
        """The pair pins the marker as what makes the difference."""
        self._targets()
        self._reporter()
        self.fixture.workflow('fuzz.yml', self._queue_gated(marked=False))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='merge_group')

    def test_a_trigger_line_carrying_a_comment_is_still_a_trigger(self):
        """A trailing comment must not hide the queue trigger."""
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                '  schedule:',
                '  merge_group:  # the merge tier\n  schedule:'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='merge_group')

    def test_a_flow_style_queue_trigger_is_found(self):
        """`on: [merge_group]` is the same lane written differently."""
        self._targets()
        self._reporter()
        self.fixture.workflow('coverage-fuzz.yml', GOOD_NIGHTLY)
        self.fixture.workflow(
            'fuzz-queue.yml',
            'on: [merge_group]\njobs:\n  fuzz:\n'
            '    steps:\n      - run: cargo fuzz run $TARGET\n')
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='fuzz-queue.yml')

    def test_a_build_only_lane_on_the_queue_is_still_a_finding(self):
        """Building the targets in the queue costs what running them costs.

        The lane that evicted ryll's pull requests three times in eight
        days was a build-and-smoke matrix, not a campaign: what the
        queue pays for is four runners held while its clock runs. A
        repository that needs a fuzz status check to report on
        merge_group reports it from an aggregate gate job, the way
        ryll's `Can merge` does, rather than putting the fuzz job in
        the queue.
        """
        self._targets()
        self._reporter()
        self.fixture.workflow('coverage-fuzz.yml', GOOD_NIGHTLY)
        self.fixture.workflow(
            'fuzz-smoke.yml',
            'on:\n  pull_request:\n  merge_group:\njobs:\n  smoke:\n'
            '    steps:\n      - run: cargo fuzz build\n')
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='fuzz-smoke.yml')

    def test_a_dispatch_only_lane_fails(self):
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace("  schedule:\n    - cron: '0 4 * * *'",
                                 '  workflow_dispatch:'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='no schedule trigger')

    def test_a_pr_smoke_lane_beside_the_nightly_is_fine(self):
        """A short build-and-smoke on PRs is good practice, not a finding."""
        self._targets()
        self._reporter()
        self.fixture.workflow('coverage-fuzz.yml', GOOD_NIGHTLY)
        self.fixture.workflow(
            'fuzz-smoke.yml',
            'on:\n  pull_request:\njobs:\n  smoke:\n'
            '    steps:\n      - run: cargo fuzz build\n')
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_schedule_on_the_caller_of_a_reusable_workflow_passes(self):
        """The nightly may be split across a caller and its callee."""
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz-nightly.yml',
            "on:\n  schedule:\n    - cron: '0 4 * * *'\njobs:\n"
            '  call:\n    uses: ./.github/workflows/fuzz-run.yml\n')
        self.fixture.workflow(
            'fuzz-run.yml',
            GOOD_NIGHTLY.replace(
                "  schedule:\n    - cron: '0 4 * * *'", '  workflow_call:'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_reusable_fuzz_workflow_nobody_schedules_fails(self):
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz-run.yml',
            GOOD_NIGHTLY.replace(
                "  schedule:\n    - cron: '0 4 * * *'", '  workflow_call:'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='no schedule trigger')

    def test_installing_cargo_fuzz_is_not_running_it(self):
        """A toolchain setup step must not pull a repository into scope."""
        self.fixture.workflow(
            'ci.yml',
            'on:\n  pull_request:\n  merge_group:\njobs:\n  build:\n'
            '    steps:\n      - run: cargo install cargo-fuzz --locked\n')
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No fuzz targets')

    def test_a_make_target_that_merely_starts_with_fuzz_is_not_fuzzing(self):
        self.fixture.workflow(
            'ci.yml',
            'on:\n  pull_request:\n  merge_group:\njobs:\n  test:\n'
            '    steps:\n      - run: make fuzzy-logic-tests\n')
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No fuzz targets')

    def test_a_make_build_target_is_still_fuzzing(self):
        """ryll's lane, which is the shape the criterion came from."""
        self._targets()
        self.fixture.workflow(
            'ci.yml',
            'on:\n  merge_group:\njobs:\n  fuzz:\n'
            '    steps:\n      - run: make fuzz-build-${{ matrix.target }}\n')
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='merge_group')

    def test_a_pinned_toolchain_invocation_counts(self):
        """cargo-fuzz needs nightly, so `cargo +nightly fuzz run` is common."""
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace('cargo fuzz run $TARGET',
                                 'cargo +nightly fuzz run $TARGET'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_header_comment_mentioning_fuzzing_does_not_count(self):
        """A workflow saying fuzzing moved away is not running it."""
        self.fixture.workflow(
            'ci.yml',
            '# The cargo fuzz matrix moved to fuzz.yml.\n'
            'on: push\njobs:\n  a:\n    steps: []\n')
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No fuzz targets')

    def test_a_vendored_fuzz_target_directory_is_ignored(self):
        self.fixture.write(
            'target/debug/dep/fuzz_targets/x.rs', '// not ours\n')
        self.fixture.workflow('ci.yml', 'on: push\njobs:\n  a:\n    steps: []\n')
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No fuzz targets')

    #: Written out rather than read from FUZZ_WALK_SKIP: a test that
    #: iterates the constant it is testing shrinks when the constant
    #: does, so deleting an entry would pass. This list has to be
    #: edited alongside it, which is the point.
    SKIPPED_DIRECTORIES = (
        '.cargo-cache', '.git', '.tox', '.venv', 'build', 'dist',
        'node_modules', 'target', 'third_party', 'vendor', 'venv',
    )

    def test_a_repository_with_a_fuzz_lane_is_never_walked(self):
        """The checkout walk is the expensive half, and is avoidable.

        A repository recognised by its fuzz workflow does not need the
        target search at all: `applies()` can say yes from the cheap
        cached read, and the only branch of `run()` that names where
        the targets are is the one where no workflow runs them. Pinned
        because it is invisible -- reintroducing the walk changes no
        verdict, only 100ms per fuzzing repository per nightly.
        """
        self._targets()
        self._reporter()
        self.fixture.workflow('coverage-fuzz.yml', GOOD_NIGHTLY)

        walked = []
        real = ci_workflows.repo_fuzz_target_dirs

        def counting(path):
            walked.append(path)
            return real(path)

        ci_workflows.repo_fuzz_target_dirs = counting
        try:
            self.assert_pass(self.check(has_workflows_dir=True))
        finally:
            ci_workflows.repo_fuzz_target_dirs = real
        self.assertEqual([], walked)

    def test_every_skipped_directory_hides_a_fuzz_target(self):
        """`target/` is the realistic case; the rest reach it another way."""
        self.assertEqual(set(self.SKIPPED_DIRECTORIES),
                         set(ci_workflows.FUZZ_WALK_SKIP))
        for skipped in self.SKIPPED_DIRECTORIES:
            with self.subTest(directory=skipped):
                with tempfile.TemporaryDirectory() as path:
                    os.makedirs(os.path.join(path, skipped, 'dep',
                                             'fuzz_targets'))
                    self.assertEqual(
                        [], ci_workflows.repo_fuzz_target_dirs(path))
        with tempfile.TemporaryDirectory() as path:
            os.makedirs(os.path.join(path, 'src', 'fuzz', 'fuzz_targets'))
            self.assertEqual(['src/fuzz/fuzz_targets'],
                             ci_workflows.repo_fuzz_target_dirs(path))

    def test_a_schedule_line_carrying_a_comment_is_still_a_schedule(self):
        """The mirror of the merge_group case, failing the other way.

        A blind spot here fails a repository whose nightly is exactly
        right, and the audit files that finding as an issue against
        somebody else's project.
        """
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace('  schedule:',
                                 '  schedule:  # nightly at 04:00'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_workflow_call_line_carrying_a_comment_is_still_a_trigger(self):
        self._targets()
        self._reporter()
        self.fixture.workflow('fuzz-nightly.yml', SCHEDULING_CALLER)
        self.fixture.workflow('fuzz-run.yml',
                              self._callee('  workflow_call:  # reusable'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_flow_style_workflow_call_is_found(self):
        """`on: [workflow_call]` needs no sub-keys, so it is written."""
        self._targets()
        self._reporter()
        self.fixture.workflow('fuzz-nightly.yml', SCHEDULING_CALLER)
        self.fixture.workflow(
            'fuzz-run.yml',
            GOOD_NIGHTLY.replace(
                "on:\n  schedule:\n    - cron: '0 4 * * *'",
                'on: [workflow_call]'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_caller_of_another_project_s_workflow_does_not_count(self):
        """`uses:` naming another repository schedules that one, not this.

        The callee here is the local fuzz-run.yml; the caller
        schedules a same-named workflow belonging to somebody else,
        which leaves this repository's targets running only on
        dispatch.
        """
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz-nightly.yml',
            SCHEDULING_CALLER.replace(
                'uses: ./.github/workflows/fuzz-run.yml',
                'uses: other-org/other-repo/.github/workflows/'
                'fuzz-run.yml@main'))
        self.fixture.workflow('fuzz-run.yml', self._callee('  workflow_call:'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='no schedule trigger')

    def test_a_caller_naming_this_repository_in_full_counts(self):
        """The other spelling of a local callee, `owner/repo/...@ref`."""
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz-nightly.yml',
            SCHEDULING_CALLER.replace(
                'uses: ./.github/workflows/fuzz-run.yml',
                'uses: shakenfist/testrepo/.github/workflows/'
                'fuzz-run.yml@main'))
        self.fixture.workflow('fuzz-run.yml', self._callee('  workflow_call:'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_trailing_comment_mentioning_fuzz_does_not_pull_a_repo_in(self):
        """The mirror of the header-comment guard, on one line.

        A repository that has never fuzzed anything must not be
        measured, let alone failed, because a build step carries a
        comment about a make target that used to exist.
        """
        self.fixture.workflow(
            'ci.yml',
            'on:\n  pull_request:\n  merge_group:\njobs:\n  build:\n'
            '    steps:\n      - run: make build  '
            '# replaces the old make fuzz-all target\n')
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No fuzz targets')


if __name__ == '__main__':
    unittest.main()
