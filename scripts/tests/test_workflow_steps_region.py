"""Tests for the same-indentation `steps:` form in audit/text/workflows.py.

Run with: python3 scripts/tests/test_workflow_steps_region.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from audit.text import workflows  # noqa: E402


class LevelStepsTest(unittest.TestCase):

    def blocks(self, body):
        return workflows.workflow_step_blocks(body)

    def test_a_trailing_comment_on_the_key_does_not_hide_the_steps(self):
        body = ('    steps:  # the steps\n'
                '    - uses: actions/checkout@v4\n'
                '    - run: make\n')
        self.assertEqual(2, len(self.blocks(body)))

    def test_a_trailing_comment_on_an_indented_key_does_not_hide_the_steps(self):
        body = ('    steps:  # the steps\n'
                '      - uses: actions/checkout@v4\n'
                '      - run: make\n')
        self.assertEqual(2, len(self.blocks(body)))

    def test_a_shallow_comment_inside_the_list_does_not_truncate_it(self):
        body = ('    steps:\n'
                '    - uses: actions/checkout@v4\n'
                '# - run: commented out\n'
                '    - run: make\n')
        self.assertEqual(2, len(self.blocks(body)))

    def test_the_region_itself_holds_the_whole_list_past_a_shallow_comment(self):
        body = ('    steps:\n'
                '    - uses: actions/checkout@v4\n'
                '# - run: commented out\n'
                '    - run: make\n')
        self.assertIn('make', workflows.steps_region(body))


if __name__ == '__main__':
    unittest.main()
