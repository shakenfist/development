#!/usr/bin/env python3

"""Deployment tests for the export-repo-config template and this repository's copy of it.

The criterion itself is tested in test_github_config.py.

Run with: python3 scripts/tests/test_github_config_export.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.base import repo_file, repo_text  # noqa: E402


class ExportRepoConfigDeploymentTest(unittest.TestCase):
    """The audit measures every adopter against the template, so the template is what these hold."""

    TEMPLATE = repo_text('templates', 'export-repo-config', 'export-repo-config.yml')

    def test_this_repositorys_copy_matches_the_template(self):
        self.assertEqual(
            repo_file('.github', 'workflows', 'export-repo-config.yml'),
            repo_file('templates', 'export-repo-config', 'export-repo-config.yml'),
        )

    def test_the_template_runs_daily_at_0030_utc(self):
        self.assertIn("    - cron: '30 00 * * *'\n", self.TEMPLATE)

    def test_the_template_asks_for_exactly_the_two_write_permissions(self):
        self.assertIn('permissions:\n  contents: write\n  pull-requests: write\n\n', self.TEMPLATE)


if __name__ == '__main__':
    unittest.main()
