#!/usr/bin/env python3

"""Tests for the job, step and secrets readers in audit/text/workflows.py.

Run with: python3 scripts/tests/test_workflows.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import ci_workflows  # noqa: E402
from audit.text import workflows  # noqa: E402

is_dedicated_scanner_workflow = ci_workflows.is_dedicated_scanner_workflow
workflow_job_blocks = workflows.workflow_job_blocks


class WorkflowJobBlocksTest(unittest.TestCase):
    def test_jobs_are_split_at_top_level_keys(self):
        blocks = workflow_job_blocks(
            'name: CI\n'
            'on:\n  pull_request:\n'
            'jobs:\n'
            '  lint:\n    runs-on: a\n'
            '  test:\n    runs-on: b\n'
        )
        self.assertEqual([name for name, _ in blocks], ['lint', 'test'])
        self.assertIn('runs-on: a', blocks[0][1])
        self.assertIn('runs-on: b', blocks[1][1])

    def test_keys_outside_jobs_are_not_jobs(self):
        # 'pull_request:' under 'on:' is indented exactly like a job
        # key, so a naive split would invent a job called
        # pull_request and decide the workflow is not all scanners.
        blocks = workflow_job_blocks(
            'on:\n  pull_request:\n'
            'jobs:\n  lint:\n    runs-on: a\n'
        )
        self.assertEqual([name for name, _ in blocks], ['lint'])

    def test_a_workflow_with_no_jobs_is_not_a_scanner(self):
        self.assertFalse(
            is_dedicated_scanner_workflow('on:\n  push:\n')
        )

    # Each spelling GitHub Actions accepts for a job key. A job this
    # misses has no block, so every guard built on it passes the job.

    INHERITING = ('    uses: shakenfist/actions/.github/workflows/'
                  'pr-auto-review.yml@main\n'
                  '    secrets: inherit\n')

    def assert_one_job_seen(self, jobs):
        content = 'on:\n  pull_request:\njobs:\n' + jobs
        self.assertEqual(['review'], [name for name, _ in workflow_job_blocks(content)])
        self.assertTrue(workflows.calls_with_inherited_secrets(content, 'pr-auto-review.yml'))

    def test_a_job_key_carrying_a_comment_is_a_job(self):
        self.assert_one_job_seen('  review:  # automated review\n' + self.INHERITING)

    def test_a_quoted_job_key_is_a_job(self):
        for quote in ('"', "'"):
            with self.subTest(quote=quote):
                self.assert_one_job_seen(f'  {quote}review{quote}:\n' + self.INHERITING)

    def test_jobs_at_a_deeper_indentation_are_jobs(self):
        # The depth is the first job's; keys inside a job sit deeper.
        jobs = ('    review:\n'
                '      uses: shakenfist/actions/.github/workflows/'
                'pr-auto-review.yml@main\n'
                '      secrets: inherit\n'
                '    lint:\n      runs-on: a\n')
        content = 'jobs:\n' + jobs
        self.assertEqual(['review', 'lint'], [name for name, _ in workflow_job_blocks(content)])
        self.assertTrue(workflows.calls_with_inherited_secrets(content, 'pr-auto-review.yml'))

    def test_keys_inside_a_job_are_not_jobs(self):
        blocks = workflow_job_blocks(
            'jobs:\n  lint:\n    runs-on: a  # small\n    "env":\n      X: 1\n')
        self.assertEqual(['lint'], [name for name, _ in blocks])


class JobNeedsTest(unittest.TestCase):
    """Every spelling of `needs:`, and only the job's own."""

    def test_each_spelling(self):
        for needs, expected in (
                ('    needs: build\n', ['build']),
                ("    needs: 'build'\n", ['build']),
                ('    needs: [build, test-unit]\n', ['build', 'test-unit']),
                ('    needs: [\n      build,\n      test-unit\n    ]\n',
                 ['build', 'test-unit']),
                ('    needs:\n      - build\n      - "test-unit"\n',
                 ['build', 'test-unit']),
                ('    needs:\n      - build  # first\n'
                 '      # - commented-out\n      - test-unit\n',
                 ['build', 'test-unit']),
                ('    runs-on: ubuntu-latest\n', [])):
            with self.subTest(needs=needs):
                self.assertEqual(expected, workflows.job_needs(
                    needs + '    steps:\n      - run: echo hi\n'))

    def test_the_block_ends_at_the_next_job_key(self):
        body = ('    needs:\n      - build\n'
                '    if: always()\n'
                '    steps:\n      - run: echo test\n')
        self.assertEqual(['build'], workflows.job_needs(body))

    def test_a_needs_key_inside_a_step_is_not_the_jobs(self):
        # The job's own block comes after the step's here, so reading
        # the first `needs:` at any depth would answer with the step's.
        body = ('    runs-on: ubuntu-latest\n'
                '    steps:\n'
                '      - uses: some/action@v1\n'
                '        with:\n'
                '          needs:\n'
                '            - lint\n'
                '    needs:\n'
                '      - build\n')
        self.assertEqual(['build'], workflows.job_needs(body))
        self.assertEqual([], workflows.job_needs(body.split('    needs:')[0]))


class StepKeysTest(unittest.TestCase):
    """A step's own keys, not its inputs' or its script's."""

    def test_the_key_after_the_sequence_marker_is_a_step_key(self):
        step = ('      - name: Confirm\n'
                "        if: steps.ref.outputs.merged == 'true'\n"
                '        run: |\n'
                '          if [ x ]; then exit 1; fi\n')
        keys = workflows.step_keys(step)
        self.assertEqual("steps.ref.outputs.merged == 'true'", keys['if'])
        self.assertEqual('Confirm', keys['name'])

    def test_a_dash_alone_on_its_line_starts_a_step(self):
        body = ('    steps:\n'
                '      - name: First\n'
                '        run: true\n'
                '      -\n'
                '        name: Second\n'
                '        id: second\n'
                "        if: github.event_name == 'push'\n")
        steps = workflows.workflow_step_blocks(body)
        self.assertEqual(2, len(steps))
        keys = workflows.step_keys(steps[1])
        self.assertEqual('second', keys['id'])
        self.assertEqual("github.event_name == 'push'", keys['if'])
        self.assertNotIn('if', workflows.step_keys(steps[0]))

    def test_steps_written_level_with_their_key_are_found(self):
        # A block sequence may sit at its key's own indentation. Read
        # only as a deeper block, such a job has no steps at all, which
        # is indistinguishable from a job calling a reusable workflow --
        # so the whole job reads as running nothing.
        body = ('    runs-on: [self-hosted, static]\n'
                '    steps:\n'
                '    - uses: actions/checkout@v4\n'
                '    - run: make\n')
        steps = workflows.workflow_step_blocks(body)
        self.assertEqual(2, len(steps))
        self.assertEqual('actions/checkout', workflows.step_action(steps[0]))

    def test_a_comment_between_level_steps_does_not_end_the_list(self):
        body = ('    steps:\n'
                '    - uses: actions/checkout@v4\n'
                '    # Why the next step has to come second.\n'
                '    - run: make\n')
        self.assertEqual(2, len(workflows.workflow_step_blocks(body)))

    def test_level_steps_stop_at_the_next_job_level_key(self):
        body = ('    steps:\n'
                '    - run: make\n'
                '    timeout-minutes: 5\n')
        steps = workflows.workflow_step_blocks(body)
        self.assertEqual(1, len(steps))
        self.assertNotIn('timeout-minutes', steps[0])

    def test_a_trailing_comment_on_the_key_does_not_hide_the_steps(self):
        for indent in ('    ', '      '):
            with self.subTest(indent=len(indent)):
                body = ('    steps:  # the steps\n'
                        f'{indent}- uses: actions/checkout@v4\n'
                        f'{indent}- run: make\n')
                self.assertEqual(2, len(workflows.workflow_step_blocks(body)))

    def test_the_region_holds_the_whole_list_past_a_shallow_comment(self):
        body = ('    steps:\n'
                '    - uses: actions/checkout@v4\n'
                '# - run: commented out\n'
                '    - run: make\n')
        self.assertIn('make', workflows.steps_region(body))

    def test_a_nested_steps_key_in_a_caller_job_is_not_its_step_list(self):
        body = ('    uses: ./.github/workflows/build.yml\n'
                '    with:\n'
                '      steps:\n'
                '      - run: not a step\n')
        self.assertEqual([], workflows.workflow_step_blocks(body))

    def test_an_if_inside_the_script_is_not_a_step_key(self):
        step = ('      - name: Confirm\n'
                '        run: |\n'
                '          if: not a key\n')
        self.assertNotIn('if', workflows.step_keys(step))

    def test_a_block_header_is_not_part_of_the_value_in_either_order(self):
        # YAML takes the indentation and chomping indicators in either
        # order, and BLOCK_INDICATOR_RE is the one reading of them.
        for header in ('|', '>-', '|2', '|2-', '>-2', '|+'):
            with self.subTest(header=header):
                step = ('      - name: Confirm\n'
                        f'        if: {header}\n'
                        "          github.event_name == 'push'\n")
                self.assertEqual("github.event_name == 'push'",
                                 workflows.step_keys(step)['if'])


class JobsInheritingSecretsTest(unittest.TestCase):
    """Only a job-level uses: is a reusable workflow call."""

    def test_a_step_uses_is_not_a_call(self):
        # The second key of a step looks like a job key but for its
        # indentation, and a job with a step action and an inherit it
        # cannot legally carry must not be read as a call.
        content = (
            'jobs:\n'
            '  build:\n'
            '    runs-on: static\n'
            '    steps:\n'
            '      - name: Checkout\n'
            '        uses: actions/checkout@v7\n'
        )
        self.assertEqual([], workflows.jobs_inheriting_secrets(content))

    def test_local_and_remote_callees_are_both_named(self):
        content = (
            'jobs:\n'
            '  smoke:\n'
            '    uses: shakenfist/actions/.github/workflows/'
            'smoke-cluster.yml@main\n'
            '    secrets: inherit\n'
            '  fix:\n'
            "    uses: './.github/workflows/fix.yml'\n"
            '    secrets: inherit  # TODO\n'
        )
        self.assertEqual(
            [('smoke', 'shakenfist/actions/.github/workflows/smoke-cluster.yml@main'),
             ('fix', './.github/workflows/fix.yml')],
            workflows.jobs_inheriting_secrets(content))


if __name__ == '__main__':
    unittest.main()
