#!/usr/bin/env python3

"""Tests for the security-policy criterion in audit/checks/github_config.py.

The rest of that module's checks are tested in test_github_config.py.

Run with: python3 scripts/tests/test_github_config_security_policy.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import github_config  # noqa: E402
from audit.github import CompletedCommand, FakeGitHub  # noqa: E402
from audit.repo import Repo  # noqa: E402
from tests.base import run_check  # noqa: E402

# GithubConfigTestCase stays in test_github_config.py, where other classes use it too.
from tests.test_github_config import GithubConfigTestCase  # noqa: E402


class SecurityPolicyTest(GithubConfigTestCase):
    check_class = github_config.SecurityPolicy

    with open(os.path.join(github_config.DEVELOPMENT_ROOT, github_config.SECURITY_POLICY_TEMPLATE)) as f:
        TEMPLATE = f.read()
    #: The template as a repository named testrepo copies it.
    COPY = TEMPLATE.replace('{{REPO}}', 'testrepo')

    def responses(self, private='false', reporting='true'):
        return {
            self.api('.private'): CompletedCommand(stdout=f'{private}\n'),
            f'api {self.REPO_PATH}/private-vulnerability-reporting --jq .enabled':
                CompletedCommand(stdout=f'{reporting}\n'),
        }

    def test_the_template_copied_with_reporting_enabled_passes(self):
        self.fixture.write('SECURITY.md', self.COPY)
        self.assert_pass(self.run_with(self.responses()))

    def test_the_per_repository_section_may_say_anything(self):
        """It is where each repository states its versions and scope."""
        start = self.COPY.index('<!-- per-repository section: begin -->\n') + len(
            '<!-- per-repository section: begin -->\n')
        end = self.COPY.index('<!-- per-repository section: end -->')
        self.fixture.write('SECURITY.md', self.COPY[:start] + '## Scope\n\nAnything at all.\n' + self.COPY[end:])
        self.assert_pass(self.run_with(self.responses()))

    def test_a_missing_file_fails_and_says_what_to_copy(self):
        result = self.run_with(self.responses())
        self.assert_fail(result, containing='No SECURITY.md')
        self.assertIn('templates/security-policy/SECURITY.md', result['details'])

    def test_a_policy_elsewhere_fails_and_names_where_it_is(self):
        """GitHub would publish it, but it is not where the fleet keeps one."""
        self.fixture.write('.github/SECURITY.md', self.COPY)
        self.assert_fail(self.run_with(self.responses()), containing='.github/SECURITY.md')

    def test_an_unfilled_placeholder_fails(self):
        self.fixture.write('SECURITY.md', self.TEMPLATE)
        self.assert_fail(self.run_with(self.responses()), containing='placeholder')

    def test_another_repositorys_copy_fails(self):
        """Its reporting link would send reports to the wrong repository."""
        self.fixture.write('SECURITY.md', self.TEMPLATE.replace('{{REPO}}', 'otherrepo'))
        self.assert_fail(self.run_with(self.responses()), containing='differs')

    def test_a_change_outside_the_section_fails(self):
        self.fixture.write('SECURITY.md', self.COPY.replace('five business days', 'two days', 1))
        self.assert_fail(self.run_with(self.responses()), containing='differs')

    def test_missing_markers_fail(self):
        self.fixture.write('SECURITY.md', self.COPY.replace('<!-- per-repository section: end -->\n', ''))
        self.assert_fail(self.run_with(self.responses()), containing='markers')

    def test_reporting_disabled_fails_even_with_a_good_file(self):
        """The file's link answers 404 to outsiders while the setting is off."""
        self.fixture.write('SECURITY.md', self.COPY)
        self.assert_fail(self.run_with(self.responses(reporting='false')), containing='not enabled')

    def test_both_findings_are_reported_together(self):
        result = self.run_with(self.responses(reporting='false'))
        self.assert_fail(result, containing='No SECURITY.md')
        self.assertIn('not enabled', result['details'])

    def test_a_private_repository_is_not_applicable_and_is_not_asked_further(self):
        github = FakeGitHub(self.responses(private='true'))
        result = run_check(self.check_class(), self.fixture.path, {}, github=github)
        self.assert_skip(result, containing='Private repository')
        self.assertEqual([self.api('.private')], github.calls)

    def test_an_unanswered_visibility_is_a_tool_failure(self):
        self.assert_tool_failure(lambda: self.run_with({
            self.api('.private'): CompletedCommand(returncode=1, stderr='HTTP 502: Bad Gateway'),
        }), containing='Bad Gateway')

    def test_an_unreadable_visibility_is_a_tool_failure(self):
        self.assert_tool_failure(lambda: self.run_with({
            self.api('.private'): CompletedCommand(stdout='null\n'),
        }), containing='private')

    def test_an_unanswered_reporting_setting_is_a_tool_failure(self):
        """Read as off it would file an issue for our outage; read as on it would pass unseen."""
        self.fixture.write('SECURITY.md', self.COPY)
        responses = self.responses()
        responses[f'api {self.REPO_PATH}/private-vulnerability-reporting --jq .enabled'] = CompletedCommand(
            returncode=1, stderr='HTTP 403: Resource not accessible by personal access token')
        self.assert_tool_failure(lambda: self.run_with(responses), containing='403')


class SecurityPolicyDeploymentTest(unittest.TestCase):
    """This repository's SECURITY.md must match the template outside its per-repository section.

    The audit cannot hold it there on a pull request: run() asks the API for the repository's
    visibility before it reaches the file, and the CI smoke run has no token to answer with. So
    this runs file_issues(), the comparison the fleet run makes, on the real pair of files.
    """

    def test_this_repositorys_copy_matches_the_template(self):
        repo = Repo(github_config.DEVELOPMENT_ROOT, 'development', github=FakeGitHub(), props={})
        self.assertEqual([], github_config.SecurityPolicy().file_issues(repo))


if __name__ == '__main__':
    unittest.main()
