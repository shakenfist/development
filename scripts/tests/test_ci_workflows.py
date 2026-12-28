#!/usr/bin/env python3

"""Tests for audit/checks/ci_workflows.py.

The larger checks in that module have suites of their own, each named
for what it tests.

Run with: python3 scripts/tests/test_ci_workflows.py
"""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import ci_workflows  # noqa: E402
from audit.github import CompletedCommand, FakeGitHub  # noqa: E402
from tests.base import CheckTestCase, repo_text  # noqa: E402


class WorkflowPermissionsTest(CheckTestCase):
    check_class = ci_workflows.WorkflowPermissions

    def test_without_workflows_it_does_not_apply(self):
        self.assert_skip(self.check(), containing='No .github/workflows/')

    def test_an_empty_workflow_directory_does_not_apply(self):
        os.makedirs(os.path.join(self.fixture.path, '.github', 'workflows'))
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No workflow files')

    def test_a_top_level_permissions_block_passes(self):
        self.fixture.workflow('ci.yml', 'permissions:\n  contents: read\n')
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_workflow_without_permissions_fails_and_names_it(self):
        self.fixture.workflow('ci.yml', 'on: push\n')
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='ci.yml')

    def test_a_nested_permissions_block_does_not_count(self):
        """Job-level permissions do not narrow the default token."""
        self.fixture.workflow(
            'ci.yml',
            'on: push\njobs:\n  a:\n    permissions:\n      contents: read\n')
        self.assert_fail(self.check(has_workflows_dir=True))


class PreCommitConfigTest(CheckTestCase):
    check_class = ci_workflows.PreCommitConfig

    def test_a_missing_config_fails(self):
        self.assert_fail(self.check(), containing='.pre-commit-config.yaml')

    def test_a_present_config_passes(self):
        self.fixture.write('.pre-commit-config.yaml', 'repos: []\n')
        self.assert_pass(self.check())


class DevpiFallbackTest(CheckTestCase):
    check_class = ci_workflows.DevpiFallback

    WITH_FALLBACK = (
        'jobs:\n'
        '  build:\n'
        '    env:\n'
        '      PIP_INDEX_URL: http://192.168.1.15:3141/root/pypi/+simple/\n'
        '      PIP_EXTRA_INDEX_URL: https://pypi.org/simple\n'
    )
    WITHOUT_FALLBACK = (
        'jobs:\n'
        '  build:\n'
        '    env:\n'
        '      PIP_INDEX_URL: http://192.168.1.15:3141/root/pypi/+simple/\n'
    )

    def test_without_workflows_it_does_not_apply(self):
        self.assert_skip(self.check(), containing='No .github/workflows/')

    def test_a_workflow_not_using_devpi_does_not_apply(self):
        self.fixture.workflow('ci.yml', 'on: push\n')
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No jobs use the local devpi cache')

    def test_a_fallback_beside_the_index_passes(self):
        self.fixture.workflow('ci.yml', self.WITH_FALLBACK)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_no_fallback_fails(self):
        """Without it a devpi outage stops every build."""
        self.fixture.workflow('ci.yml', self.WITHOUT_FALLBACK)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='ci.yml')

    def test_the_hostname_form_is_recognised_too(self):
        self.fixture.workflow('ci.yml', self.WITHOUT_FALLBACK.replace(
            '192.168.1.15:3141', 'devpi.home.stillhq.com'))
        self.assert_fail(self.check(has_workflows_dir=True))


class DevpiStaleIpTest(CheckTestCase):
    check_class = ci_workflows.DevpiStaleIp

    def test_without_workflows_it_does_not_apply(self):
        self.assert_skip(self.check(), containing='No .github/workflows/')

    def test_the_current_address_passes(self):
        self.fixture.workflow(
            'ci.yml',
            'env:\n  PIP_INDEX_URL: http://192.168.1.15:3141/\n')
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_the_retired_address_fails(self):
        self.fixture.workflow(
            'ci.yml',
            'env:\n  PIP_INDEX_URL: http://192.168.1.4:3141/\n')
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='ci.yml')

    def test_a_longer_address_starting_with_the_same_digits_passes(self):
        """192.168.1.45 is not 192.168.1.4."""
        self.fixture.workflow(
            'ci.yml',
            'env:\n  PIP_INDEX_URL: http://192.168.1.45:3141/\n')
        self.assert_pass(self.check(has_workflows_dir=True))


class SecretScanningCiTest(CheckTestCase):
    check_class = ci_workflows.SecretScanningCi

    def test_an_empty_workflows_directory_does_not_apply(self):
        self.fixture.workflows({})
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No workflow files found')

    def test_a_docs_only_repository_does_not_apply(self):
        self.assert_skip(self.check(is_docs_only=True),
                         containing='Documentation-only')

    def test_without_workflows_it_does_not_apply(self):
        self.assert_skip(self.check(), containing='No .github/workflows/')

    def test_a_gitleaks_step_passes(self):
        self.fixture.workflow(
            'scan.yml',
            'jobs:\n  scan:\n    steps:\n      - run: gitleaks detect\n')
        self.assert_pass(self.check(has_workflows_dir=True),)

    def test_an_alternative_scanner_passes(self):
        self.fixture.workflow(
            'scan.yml',
            'jobs:\n  scan:\n    steps:\n      - run: trufflehog git file://.\n')
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_no_scanner_anywhere_fails(self):
        self.fixture.workflow('ci.yml', 'on: push\njobs:\n  a:\n    steps: []\n')
        self.assert_fail(self.check(has_workflows_dir=True))


class ScheduledWorkflowHealthTest(CheckTestCase):
    """Unattended workflows that have failed and never succeeded."""

    check_class = ci_workflows.ScheduledWorkflowHealth

    BASE = 'repos/shakenfist/testrepo'
    RUNS_JQ = '[.workflow_runs[] | {event, conclusion, created_at, html_url}]'

    def setUp(self):
        super().setUp()
        self.responses = {
            f'api {self.BASE} --jq .default_branch': CompletedCommand(stdout='develop\n'),
        }
        self.registered = []

    def register(self, wid, name, successes, runs=None, state='active', path=None):
        """Script one workflow: its listing, its success count and its history."""
        self.registered.append({
            'id': wid, 'state': state,
            'path': path if path is not None else f'.github/workflows/{name}',
        })
        runs_path = f'{self.BASE}/actions/workflows/{wid}/runs?branch=develop'
        self.responses[f'api {runs_path}&status=success&per_page=1 --jq .total_count'] = (
            CompletedCommand(stdout=f'{successes}\n'))
        if runs is not None:
            self.responses[f'api {runs_path}&per_page=100 --jq {self.RUNS_JQ}'] = (
                CompletedCommand(stdout=json.dumps(runs)))

    def failed(self, event, count, conclusion='failure'):
        return [{'event': event, 'conclusion': conclusion,
                 'created_at': f'2026-09-{22 - i:02d}T06:00:00Z',
                 'html_url': f'https://github.com/shakenfist/testrepo/actions/runs/{100 - i}'}
                for i in range(count)]

    def run_check(self, workflows=None):
        self.fixture.workflows({name: 'on: push\n' for name in (workflows or {
            os.path.basename(w['path']) for w in self.registered
            if w['path'].startswith('.github/workflows/')})})
        self.responses[f'api {self.BASE}/actions/workflows?per_page=100'] = CompletedCommand(
            stdout=json.dumps({'total_count': len(self.registered), 'workflows': self.registered}))
        self.github = FakeGitHub(self.responses)
        return self.check(github=self.github, has_workflows_dir=True)

    def test_no_workflows_directory_is_not_applicable(self):
        self.assert_skip(self.check(has_workflows_dir=False))

    def test_a_workflow_that_has_succeeded_passes_without_reading_history(self):
        self.register(1, 'ci.yml', successes=25)
        self.assert_pass(self.run_check())
        self.assertFalse([c for c in self.github.calls if 'per_page=100 ' in c])

    def test_the_hunkydory_case_fails(self):
        """prune-reviews.yml: eight pushes to develop, eight failures, no success."""
        self.register(1, 'prune-reviews.yml', successes=0, runs=self.failed('push', 8))
        result = self.assert_fail(self.run_check(), containing='never once succeeded')
        self.assertEqual(len(result['findings']), 1)
        finding = result['findings'][0]
        self.assertIn('prune-reviews.yml: 8 push run(s) on develop', finding)
        self.assertIn('2026-09-22', finding)
        self.assertIn('actions/runs/100', finding)

    def test_scheduled_failures_count(self):
        self.register(1, 'renovate.yml', successes=0, runs=self.failed('schedule', 19))
        result = self.assert_fail(self.run_check())
        self.assertIn('renovate.yml: 19 schedule run(s)', result['findings'][0])

    def test_below_the_threshold_passes(self):
        """A first-run flake on a workflow installed an hour ago is not a pattern."""
        self.register(1, 'functional-tests.yml', successes=0,
                      runs=self.failed('push', ci_workflows.NEVER_SUCCEEDED_MIN_FAILURES - 1))
        self.assert_pass(self.run_check())

    def test_watched_failures_do_not_count(self):
        """A pull request or dispatch failure happened in front of somebody."""
        self.register(1, 'functional-tests.yml', successes=0,
                      runs=self.failed('workflow_dispatch', 5) + self.failed('pull_request', 5))
        self.assert_pass(self.run_check())

    def test_skipped_and_cancelled_runs_do_not_count(self):
        """The review automation skips every comment that is not a command."""
        self.register(1, 'pr-re-review.yml', successes=0,
                      runs=self.failed('schedule', 50, conclusion='skipped')
                      + self.failed('push', 5, conclusion='cancelled'))
        self.assert_pass(self.run_check())

    def test_startup_failures_and_timeouts_count(self):
        self.register(1, 'nightly.yml', successes=0,
                      runs=self.failed('schedule', 2, conclusion='startup_failure')
                      + self.failed('schedule', 1, conclusion='timed_out'))
        self.assert_fail(self.run_check())

    def test_a_workflow_that_never_fired_passes(self):
        """release.yml before the first release: zero runs is not zero successes."""
        self.register(1, 'release.yml', successes=0, runs=[])
        self.assert_pass(self.run_check())

    def test_workflows_without_a_file_are_ignored(self):
        """Deleted files and dynamic workflows are not the repository's to fix."""
        self.register(1, 'ci.yml', successes=4)
        self.register(2, 'deleted.yml', successes=0, runs=self.failed('schedule', 9))
        self.register(3, 'pages-build-deployment', successes=0,
                      runs=self.failed('push', 9), path='dynamic/pages/pages-build-deployment')
        self.assert_pass(self.run_check(workflows={'ci.yml'}))

    def test_disabled_workflows_are_ignored(self):
        self.register(1, 'old.yml', successes=0, runs=self.failed('schedule', 9),
                      state='disabled_manually')
        self.assert_pass(self.run_check())

    def test_every_finding_is_reported(self):
        self.register(1, 'a.yml', successes=0, runs=self.failed('schedule', 3))
        self.register(2, 'b.yml', successes=3)
        self.register(3, 'c.yml', successes=0, runs=self.failed('push', 4))
        result = self.assert_fail(self.run_check(), containing='2 workflow(s)')
        self.assertEqual([f.split(':')[0] for f in result['findings']], ['a.yml', 'c.yml'])

    def test_an_api_error_is_a_tool_failure_naming_the_reason(self):
        self.register(1, 'ci.yml', successes=0)
        self.responses[f'api {self.BASE}/actions/workflows/1/runs?branch=develop'
                       f'&status=success&per_page=1 --jq .total_count'] = CompletedCommand(
            returncode=1, stderr='HTTP 403: Resource not accessible\n')
        self.assert_tool_failure(self.run_check, containing='the runs of ci.yml: HTTP 403')

    def test_a_timeout_is_a_tool_failure(self):
        self.register(1, 'ci.yml', successes=1)
        self.responses[f'api {self.BASE} --jq .default_branch'] = subprocess.TimeoutExpired('gh', 30)
        self.assert_tool_failure(self.run_check, containing='the default branch: timed out')

    def test_a_failed_default_branch_lookup_is_a_tool_failure(self):
        self.register(1, 'ci.yml', successes=1)
        self.responses[f'api {self.BASE} --jq .default_branch'] = CompletedCommand(
            returncode=1, stderr='HTTP 401\n')
        self.assert_tool_failure(self.run_check, containing='the default branch: HTTP 401')

    def test_a_failed_workflow_listing_is_a_tool_failure(self):
        self.fixture.workflows({'ci.yml': 'on: push\n'})
        self.responses[f'api {self.BASE}/actions/workflows?per_page=100'] = CompletedCommand(
            returncode=1, stderr='HTTP 502\n')
        self.assert_tool_failure(
            lambda: self.check(github=FakeGitHub(self.responses), has_workflows_dir=True),
            containing='workflows: HTTP 502')

    def test_an_unparseable_workflow_listing_is_a_tool_failure(self):
        self.fixture.workflows({'ci.yml': 'on: push\n'})
        for body in ('not json', '[]', '{}', '{"workflows": {}}', '{"workflows": [{"path": "x"}]}'):
            with self.subTest(body=body):
                self.responses[f'api {self.BASE}/actions/workflows?per_page=100'] = (
                    CompletedCommand(stdout=body))
                self.assert_tool_failure(
                    lambda: self.check(github=FakeGitHub(self.responses), has_workflows_dir=True),
                    containing='Could not parse the workflows response')

    def test_a_failed_history_query_is_a_tool_failure(self):
        self.register(1, 'ci.yml', successes=0)
        self.assert_tool_failure(self.run_check, containing='the runs of ci.yml')

    def test_an_unparseable_history_is_a_tool_failure(self):
        self.register(1, 'ci.yml', successes=0)
        runs_path = f'{self.BASE}/actions/workflows/1/runs?branch=develop'
        for body in ('not json', '{}', '["schedule"]'):
            with self.subTest(body=body):
                self.responses[f'api {runs_path}&per_page=100 --jq {self.RUNS_JQ}'] = (
                    CompletedCommand(stdout=body))
                self.assert_tool_failure(self.run_check, containing='Could not parse the runs of ci.yml')

    def test_the_threshold_matches_the_specification(self):
        spec = repo_text('docs', 'audits', 'scheduled-workflow-health.md')
        words = {3: 'three'}
        self.assertIn(f'at least {words[ci_workflows.NEVER_SUCCEEDED_MIN_FAILURES]} times', spec)
        for conclusion in ci_workflows.FAILED_CONCLUSIONS:
            self.assertIn(f'`{conclusion}`', spec)


class ReusableWorkflowSecretsTest(CheckTestCase):
    """No job hands a reusable workflow every secret the repository holds."""

    check_class = ci_workflows.ReusableWorkflowSecrets

    SMOKE = (
        '  smoke:\n'
        '    uses: shakenfist/actions/.github/workflows/'
        'smoke-cluster.yml@main\n'
    )
    FIX = (
        '  fix:\n'
        '    needs: trigger\n'
        '    uses: ./.github/workflows/fix.yml\n'
        '    with:\n'
        "      max_turns: '50'\n"
    )

    def run_check(self, workflows):
        self.fixture.workflows(workflows)
        return self.check(has_workflows_dir=True)

    def test_no_workflows_is_not_applicable(self):
        self.assert_skip(self.check(has_workflows_dir=False))

    def test_a_call_without_inherit_passes(self):
        self.assert_pass(self.run_check({'ci.yml': 'jobs:\n' + self.SMOKE}))

    def test_a_named_secret_passes(self):
        named = self.SMOKE + (
            '    secrets:\n'
            '      PYPI_TOKEN: ${{ secrets.PYPI_TOKEN }}\n')
        self.assert_pass(self.run_check({'ci.yml': 'jobs:\n' + named}))

    def test_a_remote_callee_inheriting_fails(self):
        result = self.run_check({
            'functional-tests.yml': 'jobs:\n' + self.SMOKE + '    secrets: inherit\n'})
        self.assert_fail(result, containing='secrets: inherit')
        self.assertEqual(
            ['functional-tests.yml: job smoke calls '
             'shakenfist/actions/.github/workflows/smoke-cluster.yml@main'],
            result['findings'])

    def test_a_local_callee_inheriting_fails(self):
        # The moving-ref half of #153 does not apply, but the rule does.
        result = self.run_check({
            'caller.yml': 'jobs:\n' + self.FIX + '    secrets: inherit\n'})
        self.assert_fail(result)
        self.assertIn('caller.yml: job fix calls ./.github/workflows/fix.yml',
                      result['findings'])

    def test_a_commented_out_inherit_passes(self):
        self.assert_pass(self.run_check({
            'ci.yml': 'jobs:\n' + self.SMOKE + '    # secrets: inherit\n'}))

    def test_callees_with_their_own_criterion_are_left_to_it(self):
        # export-repo-config and ci-review-automation each report their
        # own callee's inherit. A second issue for the same line is noise.
        self.assert_pass(self.run_check({
            'export-repo-config.yml': (
                'jobs:\n  export-config:\n'
                '    uses: shakenfist/actions/.github/workflows/'
                'export-repo-config.yml@main\n'
                '    secrets: inherit\n'),
            'ci.yml': (
                'jobs:\n  automated_reviewer:\n'
                '    uses: shakenfist/actions/.github/workflows/'
                'pr-auto-review.yml@main\n'
                "    secrets: 'inherit'\n"),
        }))

    def test_findings_are_sorted_by_workflow(self):
        inherits = 'jobs:\n' + self.SMOKE + '    secrets: inherit\n'
        result = self.run_check({'z.yml': inherits, 'a.yml': inherits})
        self.assertEqual(['a.yml', 'z.yml'],
                         [f.split(':')[0] for f in result['findings']])


if __name__ == '__main__':
    unittest.main()
