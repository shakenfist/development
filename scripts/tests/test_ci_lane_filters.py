#!/usr/bin/env python3

"""Tests for the checks on what a CI lane skips, in audit/checks/ci_workflows.py.

The larger checks in that module have suites of their own, each named for what it tests.

Run with: python3 scripts/tests/test_ci_lane_filters.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import ci_workflows  # noqa: E402
from tests.base import CheckTestCase, REPO_ROOT, run_check  # noqa: E402
from tests.ci_review_fixtures import REVIEWER_WORKFLOW, template_workflow  # noqa: E402


class ExpensiveLanePathFilterTest(CheckTestCase):
    """Which expensive lanes are allowed to skip a path filter."""

    check_class = ci_workflows.ExpensiveLanePathFilter

    def test_a_workflow_with_no_jobs_is_not_a_scanner(self):
        self.assertFalse(
            ci_workflows.is_dedicated_scanner_workflow('on:\n  push:\n')
        )

    LINT_JOB = """  lint:
    runs-on: [self-hosted, vm, debian-12, s]
    steps:
      - run: tox -e pep8
"""
    SCAN_JOB = """  gitleaks:
    runs-on: [self-hosted, vm, debian-13, s]
    steps:
      - run: gitleaks detect
"""
    SKILLSAW_JOB = """  agent-context:
    runs-on: [self-hosted, vm]
    steps:
      - run: pre-commit run skillsaw --all-files
"""

    def test_an_empty_workflows_directory_does_not_apply(self):
        self.fixture.workflows({})
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No workflow files found')

    def _check(self, workflows):
        """The check over a repository made of these workflows.

        Every fixture carries a docs/ directory, because the filter
        this check demands has to exclude the repository's non-code
        content and a repository with no docs/ is a different case
        from the ones these tests are about.
        """
        self.fixture.write('docs/index.md', '# Docs\n')
        self.fixture.workflows(workflows)
        return self.check(has_workflows_dir=True)

    BOUND_JOB = (
        '  functional:\n'
        '    runs-on: [self-hosted, bound-debian-13, bound-s, '
        '"bind-${{ github.run_id }}-${{ github.run_attempt }}-functional"]\n'
        '    steps:\n'
        '      - run: make functional\n'
    )

    def test_a_bound_job_is_an_expensive_lane(self):
        # A job bound to its own runner names no 'vm' label, but it
        # runs on the same ephemeral VMs and must be filtered.
        result = self._check({'functional.yml': (
            'on:\n  pull_request:\njobs:\n' + self.BOUND_JOB
        )})
        self.assert_fail(result, containing='functional.yml')

    def test_a_filtered_bound_job_passes(self):
        result = self._check({'functional.yml': (
            'on:\n  pull_request:\n    paths-ignore:\n'
            "      - 'docs/**'\njobs:\n" + self.BOUND_JOB
        )})
        self.assert_pass(result)

    def test_dedicated_scanner_workflow_needs_no_filter(self):
        # Reading the text a filter would skip is the whole job.
        result = self._check({'gitleaks.yml': (
            'on:\n  pull_request:\njobs:\n' + self.SCAN_JOB
        )})
        self.assert_pass(result)

    def test_agent_context_lint_is_a_content_scanner(self):
        # skillsaw reads the text a filter would skip for the same
        # reason gitleaks does: a prompt aimed at an agent lands in a
        # document as readily as a credential.
        result = self._check({'supply-chain.yml': (
            'on:\n  pull_request:\njobs:\n' + self.SKILLSAW_JOB
        )})
        self.assert_pass(result)

    def test_a_scanner_and_a_context_lint_together_are_exempt(self):
        # The shape client-python arrived at: one ungated workflow
        # holding the credential scan and the context lint, and
        # nothing else.
        result = self._check({'supply-chain.yml': (
            'on:\n  pull_request:\njobs:\n'
            + self.SCAN_JOB + self.SKILLSAW_JOB
        )})
        self.assert_pass(result)

    def test_a_context_lint_does_not_exempt_the_lanes_beside_it(self):
        # Widening the scanner list must not widen the hole the
        # per-job rule exists to close.
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n'
            + self.SKILLSAW_JOB + self.LINT_JOB
        )})
        self.assert_fail(result, containing='beside it')

    def test_a_context_lint_named_only_in_a_comment_does_not_count(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n'
            + """  lint:
    # skillsaw runs in the supply chain workflow, not here.
    runs-on: [self-hosted, vm, debian-12, s]
    steps:
      - run: tox -e pep8
"""
        )})
        self.assert_fail(result)

    def test_a_scanner_does_not_exempt_the_lanes_beside_it(self):
        # shakenfist/actions ran lint, unit tests and the LLM
        # reviewer on ephemeral VMs for every documentation typo,
        # and passed this check, because a gitleaks job sat beside
        # them in the same unfiltered workflow.
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n'
            + self.SCAN_JOB + self.LINT_JOB
        )})
        self.assert_fail(result, containing='ci.yml')
        self.assertIn('beside it', result['details'])

    def test_a_scanner_named_only_in_a_comment_does_not_count(self):
        # Otherwise one comment in an unrelated lane makes a whole
        # workflow look like a dedicated scanner.
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n'
            + """  lint:
    # gitleaks-scan.sh is a separate workflow's business.
    runs-on: [self-hosted, vm, debian-12, s]
    steps:
      - run: tox -e pep8
"""
        )})
        self.assert_fail(result)

    def test_a_filtered_mixed_workflow_passes(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\n    paths-ignore:\n'
            "      - 'docs/**'\njobs:\n"
            + self.SCAN_JOB + self.LINT_JOB
        )})
        self.assert_pass(result)

    def test_an_unfiltered_lane_with_no_scanner_fails(self):
        result = self._check({'functional-tests.yml': (
            'on:\n  pull_request:\njobs:\n' + self.LINT_JOB
        )})
        self.assert_fail(result)

    def test_static_runner_lanes_are_not_expensive(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n'
            '  lint:\n'
            '    runs-on: [self-hosted, static]\n'
            '    steps:\n      - run: tox -e pep8\n'
        )})
        self.assert_pass(result)

    # The exclusions themselves, and where they are read from.

    IGNORING = ('on:\n  pull_request:\n    paths-ignore:\n'
                "      - 'docs/**'\n      - 'REVIEWS.md'\njobs:\n")

    def test_a_filter_not_excluding_docs_fails(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\n    paths-ignore:\n'
            "      - 'README.md'\njobs:\n" + self.LINT_JOB)})
        self.assert_fail(result, containing='does not exclude docs/')

    def test_a_filter_not_excluding_review_marks_fails(self):
        self.fixture.write('.vscode/review-scope.toml', '')
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\n    paths-ignore:\n'
            "      - 'docs/**'\njobs:\n" + self.LINT_JOB)})
        self.assert_fail(result, containing='does not exclude review marks')

    def test_a_filter_excluding_both_passes(self):
        self.fixture.write('.vscode/review-scope.toml', '')
        self.assert_pass(self._check({'ci.yml': self.IGNORING + self.LINT_JOB}))

    def test_an_inline_paths_ignore_list_is_read(self):
        result = self._check({'ci.yml': (
            "on:\n  pull_request:\n    paths-ignore: ['docs/**']\njobs:\n"
            + self.LINT_JOB)})
        self.assert_pass(result)

    def test_an_inclusion_list_passes(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\n    paths:\n'
            "      - 'src/**'\njobs:\n" + self.LINT_JOB)})
        self.assert_pass(result)

    def test_a_push_trigger_filter_does_not_filter_pull_requests(self):
        # The inclusion list applies to pushes only, so every pull
        # request still runs the lane unfiltered.
        for key in ('paths', 'paths-ignore'):
            with self.subTest(key=key):
                self.fresh_fixture()
                result = self._check({'ci.yml': (
                    f'on:\n  push:\n    branches: [main]\n    {key}:\n'
                    "      - 'docs/**'\n  pull_request:\njobs:\n"
                    + self.LINT_JOB)})
                self.assert_fail(result, containing='ci.yml (no path filtering)')

    def test_an_exclusion_named_only_in_a_comment_does_not_count(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\n    paths-ignore:\n'
            "      - 'README.md'  # TODO: also ignore docs/**\njobs:\n"
            + self.LINT_JOB)})
        self.assert_fail(result, containing='does not exclude docs/')

    def test_an_exclusion_on_the_push_trigger_does_not_count(self):
        result = self._check({'ci.yml': (
            "on:\n  push:\n    paths-ignore:\n      - 'docs/**'\n"
            "  pull_request:\n    paths-ignore:\n      - 'README.md'\n"
            'jobs:\n' + self.LINT_JOB)})
        self.assert_fail(result, containing='does not exclude docs/')

    def test_a_filter_job_named_only_in_a_comment_does_not_count(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\n'
            '# TODO: dorny/paths-filter, excluding docs/**\njobs:\n'
            + self.LINT_JOB)})
        self.assert_fail(result, containing='ci.yml (no path filtering)')

    def test_a_filter_job_is_judged_by_the_whole_file(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n'
            '  check_paths:\n    runs-on: [self-hosted, static]\n'
            '    steps:\n      - uses: dorny/paths-filter@v3\n'
            '        with:\n          filters: |\n            code:\n'
            "              - '!docs/**'\n" + self.LINT_JOB)})
        self.assert_pass(result)

    def test_the_marked_exception_passes(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\n'
            '# audit-ok: no-path-filter -- docs are the product here\n'
            'jobs:\n' + self.LINT_JOB)})
        self.assert_pass(result)

    def test_a_workflow_not_triggered_by_pull_requests_is_not_judged(self):
        result = self._check({'nightly.yml': (
            "on:\n  schedule:\n    - cron: '0 4 * * *'\njobs:\n"
            + self.LINT_JOB)})
        self.assert_pass(result)
        self.assertIn('No pull_request or merge_group workflow', result['details'])

    def test_nothing_to_exclude_does_not_apply(self):
        self.fixture.workflow('ci.yml', 'on:\n  pull_request:\njobs:\n' + self.LINT_JOB)
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='no non-code content')

    def test_without_workflows_it_does_not_apply(self):
        self.assert_skip(self.check(), containing='No .github/workflows/')


class ReviewScopeCiTest(CheckTestCase):
    """A pull request changing only the scope config reaches the reviewer."""

    check_class = ci_workflows.ReviewScopeCi

    REVIEW_STATE = ("      - 'REVIEWS.md'\n"
                    "      - '.vscode/*.weaudit'\n"
                    "      - '.vscode/*.weaudit-shas.json'\n")

    def _check(self, trigger, scope=True, extra=''):
        """The check over a repository whose reviewer workflow has this trigger."""
        if scope:
            self.fixture.write('.vscode/review-scope.toml', 'include = []\n')
        self.fixture.workflows({
            'ci.yml': f'on:\n  pull_request:\n{trigger}{REVIEWER_WORKFLOW}{extra}',
            'pr-re-review.yml': template_workflow('pr-re-review.yml'),
        })
        return self.check()

    def ignoring(self, *patterns):
        return '    paths-ignore:\n' + ''.join(f"      - '{p}'\n" for p in patterns)

    def test_not_applicable_without_review_tracking(self):
        self.assert_skip(self._check(self.ignoring('.vscode/review-scope.toml'), scope=False),
                         containing='review-scope.toml')

    def test_not_applicable_without_an_automated_reviewer(self):
        self.fixture.write('.vscode/review-scope.toml', 'include = []\n')
        self.fixture.workflows({
            'pr-re-review.yml': template_workflow('pr-re-review.yml'),
            'ci.yml': 'on:\n  pull_request:\njobs:\n  lint:\n    steps:\n      - run: tox\n',
        })
        self.assert_skip(self.check(), containing='No automated reviewer')

    CALLED_REVIEWER = ('on:\n  workflow_call:\njobs:\n  review:\n    steps:\n'
                       '      - uses: shakenfist/actions/review-pr-with-claude@main\n')

    def test_the_caller_of_a_local_reviewer_is_read(self):
        # shakenfist/actions calls its own reusable reviewer by a local
        # path, so the pull request that reaches it starts ci.yml.
        self.fixture.write('.vscode/review-scope.toml', 'include = []\n')
        caller = ('on:\n  pull_request:\n' + self.ignoring('.vscode/review-scope.toml')
                  + 'jobs:\n  automated_reviewer:\n    uses: ./.github/workflows/pr-auto-review.yml\n')
        self.fixture.workflows({'pr-auto-review.yml': self.CALLED_REVIEWER, 'ci.yml': caller})
        result = self.assert_fail(self.check(), containing='ci.yml (pull_request paths-ignore skips it)')
        self.assertNotIn('pr-auto-review.yml (', result['details'])
        self.fresh_fixture()
        self.fixture.write('.vscode/review-scope.toml', 'include = []\n')
        self.fixture.workflows({'pr-auto-review.yml': self.CALLED_REVIEWER,
                                'ci.yml': caller.replace("      - '.vscode/review-scope.toml'\n", '')})
        self.assertEqual(self.check()['details'],
                         'Changes to .vscode/review-scope.toml reach the automated reviewer in ci.yml')

    def test_a_reviewer_nothing_starts_on_a_pull_request_is_not_applicable(self):
        self.fixture.write('.vscode/review-scope.toml', 'include = []\n')
        self.fixture.workflows({'pr-auto-review.yml': self.CALLED_REVIEWER})
        self.assert_skip(self.check(), containing='runs on pull_request')

    def test_skipping_the_review_state_only_passes(self):
        result = self.assert_pass(self._check('    paths-ignore:\n' + self.REVIEW_STATE))
        self.assertIn('ci.yml', result['details'])

    def test_no_filter_passes(self):
        self.assert_pass(self._check(''))

    def test_paths_ignore_naming_the_scope_config_fails(self):
        self.assert_fail(self._check(self.ignoring('REVIEWS.md', '.vscode/review-scope.toml')),
                         containing='ci.yml (pull_request paths-ignore skips it)')

    def test_paths_ignore_globbing_the_scope_config_fails(self):
        # `**/` may match no directory at all.
        for pattern in ('.vscode/**', '.vscode/*', '**/*.toml', '.vscode/*.toml', '**',
                        '**/.vscode/review-scope.toml'):
            with self.subTest(pattern=pattern):
                self.assert_fail(self._check(self.ignoring(pattern)), containing='paths-ignore skips it')

    def test_paths_ignore_globs_that_miss_the_scope_config_pass(self):
        # `*` does not cross a directory, and the weAudit globs name
        # other files in the same directory.
        for pattern in ('*.toml', '.vscode/*.weaudit', 'docs/**', '.vscode/review-scope.toml.bak'):
            with self.subTest(pattern=pattern):
                self.assert_pass(self._check(self.ignoring(pattern)))

    def test_a_later_negation_puts_the_scope_config_back(self):
        self.assert_pass(self._check(self.ignoring('.vscode/**', '!.vscode/review-scope.toml')))

    def test_a_negation_before_the_ignore_does_not(self):
        self.assert_fail(self._check(self.ignoring('!.vscode/review-scope.toml', '.vscode/**')),
                         containing='paths-ignore skips it')

    def test_an_inline_paths_ignore_list_is_read(self):
        self.assert_fail(self._check("    paths-ignore: ['REVIEWS.md', '.vscode/review-scope.toml']\n"),
                         containing='paths-ignore skips it')

    def test_an_inclusion_list_missing_the_scope_config_fails(self):
        self.assert_fail(self._check("    paths:\n      - 'src/**'\n"),
                         containing='ci.yml (pull_request paths does not include it)')

    def test_a_negation_in_an_inclusion_list_is_read(self):
        self.assert_fail(self._check("    paths:\n      - '**'\n      - '!.vscode/review-scope.toml'\n"),
                         containing='pull_request paths does not include it')
        self.fresh_fixture()
        self.assert_pass(self._check("    paths:\n      - '!.vscode/review-scope.toml'\n      - '.vscode/**'\n"))

    def test_a_reviewer_run_only_by_the_merge_queue_is_not_applicable(self):
        self.fixture.write('.vscode/review-scope.toml', 'include = []\n')
        self.fixture.workflows({'ci.yml': 'on:\n  merge_group:\n' + REVIEWER_WORKFLOW})
        self.assert_skip(self.check(), containing='runs on pull_request')

    def test_every_pull_request_trigger_form_is_read(self):
        for on in ('on: [push, pull_request]\n', 'on: pull_request\n', 'on:\n  pull_request:\n    branches: [main]\n'):
            with self.subTest(on=on):
                self.fresh_fixture()
                self.fixture.write('.vscode/review-scope.toml', 'include = []\n')
                self.fixture.workflows({'ci.yml': on + REVIEWER_WORKFLOW})
                self.assert_pass(self.check())

    def test_pull_request_target_is_not_a_pull_request_trigger(self):
        self.fixture.write('.vscode/review-scope.toml', 'include = []\n')
        self.fixture.workflows({'ci.yml': 'on:\n  pull_request_target:\n' + REVIEWER_WORKFLOW})
        self.assert_skip(self.check(), containing='runs on pull_request')

    def test_an_inclusion_list_covering_the_scope_config_passes(self):
        self.assert_pass(self._check("    paths:\n      - 'src/**'\n      - '.vscode/review-scope.toml'\n"))

    FILTER_JOB = """  check_paths:
    steps:
      - uses: dorny/paths-filter@v4
        with:
          predicate-quantifier: 'every'
          filters: |
            code:
              - '**'
              - '!REVIEWS.md'
              - '!.vscode/*.weaudit'
              - '!.vscode/*.weaudit-shas.json'
"""

    def test_a_filter_job_excluding_the_review_state_passes(self):
        self.assert_pass(self._check('', extra=self.FILTER_JOB))

    def test_a_filter_job_excluding_the_scope_config_fails(self):
        self.assert_fail(
            self._check('', extra=self.FILTER_JOB + "              - '!.vscode/review-scope.toml'\n"),
            containing='ci.yml (its paths-filter excludes it)')

    def test_a_negated_pattern_without_a_filter_job_is_not_a_filter(self):
        other = ("  other:\n    steps:\n      - run: echo\n"
                 "        args:\n          - '!.vscode/review-scope.toml'\n")
        self.assert_pass(self._check('', extra=other))

    def test_a_comment_on_the_key_line_does_not_hide_the_list(self):
        self.assert_fail(self._check("    paths-ignore:  # review state only\n"
                                     "      - '.vscode/review-scope.toml'\n"),
                         containing='paths-ignore skips it')

    def test_a_comment_naming_the_scope_config_is_not_a_filter(self):
        self.assert_pass(self._check("    paths-ignore:\n      # - '.vscode/review-scope.toml'\n"
                                     + self.REVIEW_STATE))

    def test_the_developer_workflows_are_not_read(self):
        # pr-re-review.yml names the shared action, but runs on a
        # maintainer's comment rather than on every pull request.
        self.fixture.write('.vscode/review-scope.toml', 'include = []\n')
        self.fixture.workflows({
            'ci.yml': 'on:\n  pull_request:\n' + REVIEWER_WORKFLOW,
            'pr-re-review.yml': (template_workflow('pr-re-review.yml')
                                 + "# paths-ignore:\n#   - '.vscode/review-scope.toml'\n"),
        })
        self.assertEqual(self.check()['details'],
                         'Changes to .vscode/review-scope.toml reach the automated reviewer in ci.yml')

    def test_this_repository_passes(self):
        result = run_check(ci_workflows.ReviewScopeCi(), REPO_ROOT, name='development')
        self.assertEqual(result['status'], 'pass', result['details'])


if __name__ == '__main__':
    unittest.main()
