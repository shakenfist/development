#!/usr/bin/env python3

"""Tests for audit/checks/ci_workflows.py.

Run with: python3 scripts/tests/test_ci_workflows.py
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.check import ToolFailure  # noqa: E402
from audit.checks import ci_workflows  # noqa: E402
from audit.github import CompletedCommand, FakeGitHub  # noqa: E402
from audit.repo import Repo  # noqa: E402
from audit.text import workflows  # noqa: E402
from tests.base import CheckTestCase, FixtureRepo, REPO_ROOT, repo_text, run_check  # noqa: E402
from tests.test_fork_lane_survey import load_tool  # noqa: E402

CI_REVIEW_DEVELOPER_WORKFLOWS = ci_workflows.CI_REVIEW_DEVELOPER_WORKFLOWS
CI_REVIEW_FORK_GATED_WORKFLOWS = ci_workflows.CI_REVIEW_FORK_GATED_WORKFLOWS
CI_REVIEW_SHARED_ACTION = ci_workflows.CI_REVIEW_SHARED_ACTION
CI_REVIEW_REUSABLE_WORKFLOW = ci_workflows.CI_REVIEW_REUSABLE_WORKFLOW
CI_REVIEW_TRIGGER_ACTION = ci_workflows.CI_REVIEW_TRIGGER_ACTION
CI_REVIEW_REF_ACTION = ci_workflows.CI_REVIEW_REF_ACTION
RETIRED_ADDRESSER_SCRIPTS = ci_workflows.RETIRED_ADDRESSER_SCRIPTS
RETIRED_ADDRESSER_WORKFLOW = ci_workflows.RETIRED_ADDRESSER_WORKFLOW
is_dedicated_scanner_workflow = ci_workflows.is_dedicated_scanner_workflow
workflow_job_blocks = workflows.workflow_job_blocks


def template_workflow(wf):
    """The canonical copy of a ci-review-automation workflow.

    The fixture for a compliant deployment. A stub would pass only the
    requirements it was written for, and the next one added to the
    criterion would turn every test built on it into a failure about
    something else; the template is what adopters copy, so it is also
    what the criterion has to accept.
    """
    return repo_text('templates', 'ci-review-automation', wf)


# The automatic reviewer a compliant deployment adds to its own CI, as
# templates/ci-review-automation/README.md gives it. It is not a
# template file -- the needs: list differs per project -- so the
# fixtures carry this copy. Without it a repository holding only
# pr-re-review.yml is one with no automatic reviewer, which the
# criterion fails.
REVIEWER_WORKFLOW = (
    'jobs:\n'
    '  automated_reviewer:\n'
    '    name: "Automated reviewer"\n'
    '    needs: [sanity_checks]\n'
    '    permissions:\n'
    '      contents: read\n'
    '      pull-requests: write\n'
    '    uses: shakenfist/actions/.github/workflows/pr-auto-review.yml@main\n'
)


class CiReviewAutomationSpecTest(unittest.TestCase):
    """The check and its spec page name the same requirements.

    A rewrite of the page condensed the "What we check" list and
    dropped review-pr-with-claude@main from it, while the check went
    on filing "No workflow uses shared action
    review-pr-with-claude@main" against repositories -- so a
    maintainer following the issue link landed on a page that did not
    state the thing they were being measured against. Deriving the
    agreement is what stops that recurring in a new guise.
    """

    def _measured(self):
        # The "Measured" subsection only. Asserting against the whole
        # page passes on the strength of the auto-generated compliance
        # table at the bottom, which quotes the issue message verbatim
        # -- so the assertion would hold precisely while a repository
        # was being failed for a requirement the page never states.
        # And asserting against all of "What we check" would let a
        # requirement satisfy it from the list the check does *not*
        # measure, which is the opposite claim.
        with open(os.path.join(
                REPO_ROOT, 'docs', 'audits',
                'ci-review-automation.md')) as f:
            spec = f.read()
        start = spec.index('### Measured')
        return spec[start:spec.index('\n### ', start + 1)]

    def test_the_spec_names_every_requirement(self):
        spec = self._measured()
        for requirement in (
            CI_REVIEW_DEVELOPER_WORKFLOWS
            + CI_REVIEW_FORK_GATED_WORKFLOWS
            + (CI_REVIEW_SHARED_ACTION,
               CI_REVIEW_REUSABLE_WORKFLOW,
               CI_REVIEW_TRIGGER_ACTION,
               CI_REVIEW_REF_ACTION)
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, spec)


class ExpensiveLanePathFilterTest(CheckTestCase):
    """Which expensive lanes are allowed to skip a path filter."""

    check_class = ci_workflows.ExpensiveLanePathFilter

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


class RetiredCommentAddresserTest(CheckTestCase):
    """The comment addresser is retired and must not still be deployed.

    It was never used -- review items are worked through interactively
    instead -- and what it leaves behind is a workflow triggered by
    issue_comment holding contents: write on the pull request branch.
    The scripts go with it: address-comments-with-claude.sh was its only
    entry point, and render-review.py plus review-schema.json were only
    ever there for that script to call.
    """

    check_class = ci_workflows.CiReviewAutomation

    def _check(self, leftovers=(), docs_only=False):
        """The check over a clean repository plus the named leftovers.

        A fresh fixture per call, via CheckTestCase.fresh_fixture,
        because the case which separates the installed workflow from a
        template copy runs the check twice, and the first call's
        leftovers would be findings in the second.
        """
        self.fresh_fixture()
        self.fixture.workflows({
            wf: template_workflow(wf)
            for wf in CI_REVIEW_DEVELOPER_WORKFLOWS
        })
        self.fixture.workflow('ci.yml', REVIEWER_WORKFLOW)
        self.fixture.write_all({path: 'x\n' for path in leftovers})
        return self.check(is_docs_only=docs_only)

    def test_a_repository_without_the_addresser_passes(self):
        self.assert_pass(self._check())

    def test_the_workflow_alone_fails(self):
        result = self._check(
            ['.github/workflows/pr-address-comments.yml']
        )
        self.assert_fail(result, containing='pr-address-comments.yml')

    def test_the_scripts_alone_fail(self):
        # Deleting the trigger but keeping the scripts is a half-done
        # job, and the scripts are what the next person copies.
        result = self._check(['tools/address-comments-with-claude.sh'])
        self.assert_fail(result,
                         containing='address-comments-with-claude.sh')

    def test_render_review_and_its_schema_are_reaped_too(self):
        # Nothing else in a project calls render-review.py: the reviewer
        # uses the copy inside shakenfist/actions.
        result = self._check(
            ['tools/render-review.py', 'tools/review-schema.json']
        )
        self.assert_fail(result, containing='render-review.py')
        self.assertIn('review-schema.json', result['details'])

    def test_the_whole_chain_is_one_finding(self):
        chain = [RETIRED_ADDRESSER_WORKFLOW] + [
            'tools/%s' % name
            for name in RETIRED_ADDRESSER_SCRIPTS
        ]
        result = self._check(chain)
        self.assert_fail(result)
        self.assertEqual(result['details'].count('still deployed'), 1)
        for path in chain:
            self.assertIn(os.path.basename(path), result['details'])

    def test_scripts_outside_tools_are_found_too(self):
        # tools/ is the canonical home, but deployments put them
        # elsewhere; the check this replaced found a contrib/ copy.
        result = self._check(['contrib/render-review.py'])
        self.assert_fail(result, containing='contrib/render-review.py')

    def test_the_git_directory_is_not_walked(self):
        # .git can hold checked-out state from another branch. Findings
        # from in there are not actionable.
        self.assert_pass(self._check(['.git/stash/render-review.py']))

    def test_a_crate_cache_is_not_walked(self):
        # The shape that was reported: a kerbside developer clone's
        # gitignored crate cache held a git checkout of ryll from before
        # ryll removed the addresser, and every file in it was named as
        # kerbside's own deployment.
        checkout = ('rust/kerbside-proxy/.cargo-cache/git/checkouts/'
                    'ryll-8b6fc74ccb01fb3d/5f986e9/')
        self.assert_pass(self._check([
            checkout + '.github/workflows/pr-address-comments.yml',
            checkout + 'tools/address-comments-with-claude.sh',
            checkout + 'tools/render-review.py',
        ]))

    def test_a_cargo_config_directory_is_still_walked(self):
        # instar tracks .cargo/ directories of its own configuration, so
        # the skip is the cache's exact name rather than a prefix.
        result = self._check(['src/core/.cargo/render-review.py'])
        self.assert_fail(result, containing='render-review.py')

    def test_a_docs_only_project_is_checked_too(self):
        # cloudgood is exempt from most of this audit, but a workflow
        # holding contents: write is not a documentation concern.
        result = self._check(
            ['.github/workflows/pr-address-comments.yml'], docs_only=True
        )
        self.assert_fail(result, containing='pr-address-comments.yml')

    def test_the_reviewer_actions_own_copies_are_not_leftovers(self):
        # shakenfist/actions is in the matrix and is where
        # render-review.py and its schema actually live -- the copies
        # every project's reviewer runs, and the ones this retirement
        # sends projects to instead of their own. The finding says to
        # remove the whole chain in one commit, so reporting these would
        # be telling the maintainer to delete the renderer out from
        # under the reviewer in every repository at once.
        self.assert_pass(self._check([
            'review-pr-with-claude/action.yml',
            'review-pr-with-claude/render-review.py',
            'review-pr-with-claude/review-schema.json',
        ]))

    def test_the_exemption_does_not_cover_the_rest_of_the_repository(self):
        # shakenfist/actions carries genuine leftovers of its own next
        # to the action. Exempting the action's directory must not
        # exempt the repository, or the one repository that hosts the
        # replacement is the one that never gets told to clean up.
        result = self._check([
            'review-pr-with-claude/action.yml',
            'review-pr-with-claude/render-review.py',
            '.github/workflows/pr-address-comments.yml',
            'tools/address-comments-with-claude.sh',
        ])
        self.assert_fail(result, containing='pr-address-comments.yml')
        self.assertIn('address-comments-with-claude.sh', result['details'])
        self.assertNotIn('review-pr-with-claude', result['details'])

    def test_any_composite_action_is_exempt_not_just_the_reviewer(self):
        # The exemption keys on action.yml rather than on the reviewer's
        # directory name, so a second action which vendors a renderer of
        # its own does not have to be added here to avoid a false
        # finding. Hardcoding the one name we know about today is how a
        # check acquires a maintenance burden nobody remembers.
        self.assert_pass(self._check([
            'some-other-action/action.yml',
            'some-other-action/render-review.py',
        ]))

    def test_the_yaml_spelling_of_the_manifest_counts(self):
        # Actions accepts action.yaml as readily as action.yml. Missing
        # the spelling produces the exact false finding the exemption
        # exists to prevent, and the finding says to delete everything
        # it names.
        self.assert_pass(self._check([
            'vendored-action/action.yaml',
            'vendored-action/render-review.py',
        ]))

    def test_a_template_copy_of_the_workflow_is_named(self):
        # The workflow is matched by name anywhere, not only at
        # .github/workflows/. A template directory's copy does not run,
        # but it is the one the next project installs, and the
        # remediation is "remove everything the finding names in one
        # commit" -- so a finding which skipped it would have the
        # maintainer delete the scripts, leave the template, and pass
        # the audit from then on while still propagating the chain.
        result = self._check(
            ['templates/ci-review-automation/pr-address-comments.yml']
        )
        self.assert_fail(
            result,
            containing='templates/ci-review-automation/'
                       'pr-address-comments.yml')

    def test_only_the_installed_workflow_claims_contents_write(self):
        # The finding is the whole content of an auto-filed issue on
        # another repository. Only .github/workflows/ actually runs, so
        # asserting a privileged workflow for a template copy sends the
        # maintainer hunting for one that is not there.
        installed = self._check(
            ['.github/workflows/pr-address-comments.yml']
        )
        self.assertIn('contents: write', installed['details'])
        template = self._check(
            ['templates/ci-review-automation/pr-address-comments.yml']
        )
        self.assertNotIn('contents: write', template['details'])
        self.assertIn('dead weight', template['details'])

    def test_leftover_scripts_alone_do_not_claim_contents_write(self):
        # The normal state after a partial cleanup: the workflow is
        # gone, the scripts are not.
        result = self._check(['tools/render-review.py'])
        self.assert_fail(result)
        self.assertNotIn('contents: write', result['details'])

    def test_the_schema_alone_is_found(self):
        # review-schema.json is only ever exercised beside
        # render-review.py elsewhere in this suite, so a regression
        # which matched only the .py suffix would pass. It is dead on
        # its own too: nothing else in a project reads it.
        result = self._check(['tools/review-schema.json'])
        self.assert_fail(result, containing='review-schema.json')

    def test_a_docs_only_project_is_checked_for_scripts_too(self):
        # The docs-only branch returns early on the addresser finding.
        # The workflow leftover pins that branch elsewhere; a script
        # leftover takes the same return and had nothing holding it.
        result = self._check(['tools/render-review.py'], docs_only=True)
        self.assert_fail(result, containing='render-review.py')

    def test_the_exemption_is_the_directory_not_the_name(self):
        # An action.yml exempts the directory it sits in and nothing
        # below it, so a leftover parked one level down is still found.
        result = self._check([
            'review-pr-with-claude/action.yml',
            'review-pr-with-claude/old/render-review.py',
        ])
        self.assert_fail(
            result, containing='review-pr-with-claude/old/render-review.py')


class PrReReviewTriggerTest(CheckTestCase):
    """pr-re-review.yml must use pr-bot-trigger, not hand-rolled shell.

    The shared action refuses fork pull requests. Its pr-ref output is
    .head.ref -- a branch name in the head repository, with nothing to
    say which repository that is -- and callers check that name out and
    push to it in their own. A fork pull request opened from the fork's
    default branch names "main". A hand-rolled copy of the trigger
    handling does not get that guard, and did not get any of the other
    fixes made to the action either.
    """

    check_class = ci_workflows.CiReviewAutomation

    INLINE = (
        'name: PR Re-review\n'
        'on:\n  issue_comment:\n    types: [created]\n'
        'jobs:\n  check_and_review:\n'
        '    runs-on: [self-hosted, claude-code]\n'
        '    steps:\n'
        '      - name: Check commenter permissions\n'
        '        run: gh api repos/x/collaborators/y/permission\n'
    )
    USES_ACTION = template_workflow('pr-re-review.yml')

    def _check(self, re_review_body=None, docs_only=False):
        """The check over a repository whose pr-re-review.yml is this.

        A body of None means the workflow is absent, which is a case of
        its own rather than an empty one.
        """
        self.fixture.workflow('ci.yml', REVIEWER_WORKFLOW)
        if re_review_body is not None:
            self.fixture.workflow('pr-re-review.yml', re_review_body)
        return self.check(is_docs_only=docs_only)

    def test_using_the_shared_action_passes(self):
        self.assert_pass(self._check(self.USES_ACTION))

    def test_hand_rolled_trigger_handling_fails(self):
        result = self._check(self.INLINE)
        self.assert_fail(result, containing='pr-bot-trigger@main')
        self.assertIn('fork', result['details'])

    def test_an_absent_workflow_is_reported_once_not_twice(self):
        # Its absence is already a finding. Saying "missing" and "does
        # not use the action" about the same missing file is two
        # findings for one problem.
        result = self._check(None)
        self.assert_fail(result, containing='Missing pr-re-review.yml')
        self.assertNotIn('pr-bot-trigger@main', result['details'])

    def test_the_docs_only_path_checks_it_too(self):
        # cloudgood takes a different branch through this check, and a
        # guard that only covers one branch is a guard with a hole.
        result = self._check(self.INLINE, docs_only=True)
        self.assert_fail(result, containing='pr-bot-trigger@main')

    def test_the_docs_only_path_passes_when_the_action_is_used(self):
        self.assert_pass(self._check(self.USES_ACTION, docs_only=True))

    def test_the_docs_only_path_fails_a_missing_workflow(self):
        # The one requirement that branch exists to enforce.
        result = self._check(None, docs_only=True)
        self.assert_fail(result, containing='Missing workflows: pr-re-review.yml')
        self.assertEqual(result['missing'], ['pr-re-review.yml'])

    def test_the_docs_only_path_reports_every_finding(self):
        # One per run would take a repository a week per finding.
        self.fixture.write('tools/address-comments-with-claude.sh', 'x\n')
        result = self._check(self.INLINE, docs_only=True)
        self.assert_fail(result, containing='pr-bot-trigger@main')
        self.assertIn('address-comments-with-claude.sh', result['details'])


class AutomatedReviewerTest(CheckTestCase):
    """Some workflow besides pr-re-review.yml reviews through the action.

    The check once passed when any workflow at all named
    review-pr-with-claude@main. pr-re-review.yml names it, so every
    repository carrying that workflow passed whatever its automatic
    reviewer was, and two passed with none -- while a repository whose
    reviewer called the reusable pr-auto-review.yml, as the spec says
    is enough, failed (shakenfist/development#233).
    """

    check_class = ci_workflows.CiReviewAutomation

    HAND_WRITTEN = (
        'jobs:\n'
        '  automated_reviewer:\n'
        '    steps:\n'
        '      - uses: shakenfist/actions/review-pr-with-claude@main\n'
    )

    def _check(self, ci=None, docs_only=False):
        """A compliant repository whose ci.yml is this; None means absent."""
        self.fixture.workflows({
            wf: template_workflow(wf)
            for wf in CI_REVIEW_DEVELOPER_WORKFLOWS
        })
        if ci is not None:
            self.fixture.workflow('ci.yml', ci)
        return self.check(is_docs_only=docs_only)

    def test_calling_the_reusable_workflow_passes(self):
        self.assert_pass(self._check(REVIEWER_WORKFLOW))

    def test_using_the_action_directly_passes(self):
        self.assert_pass(self._check(self.HAND_WRITTEN))

    def test_the_developer_workflow_alone_fails(self):
        # pr-re-review.yml names the shared action. That is a maintainer
        # asking for a review, not every pull request getting one.
        self.assertIn(CI_REVIEW_SHARED_ACTION,
                      template_workflow('pr-re-review.yml'))
        self.assert_fail(self._check(None), containing='No automated reviewer')

    def test_the_reviewer_may_live_in_any_other_workflow(self):
        self.fixture.workflow('functional-tests.yml', REVIEWER_WORKFLOW)
        self.assert_pass(self._check(None))

    def test_a_commented_out_reviewer_fails(self):
        commented = ''.join(
            '# ' + line for line in REVIEWER_WORKFLOW.splitlines(keepends=True))
        self.assert_fail(self._check(commented), containing='No automated reviewer')

    def test_the_reusable_workflow_at_another_ref_fails(self):
        result = self._check(REVIEWER_WORKFLOW.replace(
            'pr-auto-review.yml@main', 'pr-auto-review.yml@v1'))
        self.assert_fail(result, containing='No automated reviewer')

    def test_a_developer_workflow_calling_the_reusable_one_does_not_count(self):
        # The exclusion is by file, not by which reference it carries.
        self.fixture.workflow(
            'pr-re-review.yml',
            template_workflow('pr-re-review.yml') + REVIEWER_WORKFLOW.replace('jobs:\n', ''))
        self.assert_fail(self._check(None), containing='No automated reviewer')

    def test_a_per_project_script_fails(self):
        result = self._check(
            'jobs:\n  automated_reviewer:\n    steps:\n'
            '      - run: tools/review-pr-with-claude.sh\n')
        self.assert_fail(result, containing='No automated reviewer')

    def test_the_docs_only_path_does_not_require_one(self):
        # cloudgood carries pr-re-review.yml and nothing that tests a
        # pull request, so there is nothing for a reviewer to wait on.
        self.fixture.workflow('pr-re-review.yml',
                              template_workflow('pr-re-review.yml'))
        self.assert_pass(self.check(is_docs_only=True))


class ForkGateAndConfirmStepTest(CheckTestCase):
    """Deployed copies must carry the fork gate and the confirm step.

    Both were fixed in the templates (shakenfist/development#172, #174),
    and every adopter had copied the earlier versions verbatim, so the
    fix reaches the fleet only if the criterion measures it. Each case
    below is a mutation of the real template, so a template edit that
    the criterion no longer accepts fails here rather than in twenty
    repositories on the next scheduled run.
    """

    check_class = ci_workflows.CiReviewAutomation

    SAME_REPO_OUTPUT = '      same_repo: ${{ steps.trigger.outputs.same-repo }}\n'
    FORK_GATE = (
        "needs.trigger-re-review.outputs.confirmed == 'true' &&\n"
        "      needs.trigger-re-review.outputs.same_repo == 'true'")
    CONFIRM_STEP = '      - name: Confirm the checkout is the validated commit\n'
    TRIGGER_STEP = '      - name: Handle trigger\n        id: trigger\n'

    def _mutate(self, wf, old, new):
        body = template_workflow(wf)
        self.assertIn(old, body, f'the {wf} template no longer carries '
                      f'the text this mutation replaces')
        return body.replace(old, new)

    def _check(self, re_review=None, docs_only=False):
        self.fixture.workflows({
            'pr-re-review.yml': re_review or template_workflow('pr-re-review.yml'),
            'ci.yml': REVIEWER_WORKFLOW,
        })
        return self.check(is_docs_only=docs_only)

    def test_the_template_passes(self):
        self.assert_pass(self._check())

    #: The jobs of the retired pr-retest.yml, as an adopter which has not
    #: deleted its copy still runs them.
    RETIRED_RETEST = """\
on:
  issue_comment:
jobs:
  trigger-retest:
    outputs:
      authorized: ${{ steps.trigger.outputs.authorized }}
      same_repo: ${{ steps.trigger.outputs.same-repo }}
    steps:
      - id: trigger
        uses: shakenfist/actions/pr-bot-trigger@main
  retest:
    needs: trigger-retest
    if: >-
      needs.trigger-retest.outputs.authorized == 'true' &&
      needs.trigger-retest.outputs.same_repo == 'true'
    steps:
      - run: gh workflow run functional-tests.yml
"""

    def test_a_retired_retest_workflow_is_not_a_finding(self):
        # Adopters delete pr-retest.yml at their own pace.
        self.assert_pass(self._check_with_retest(self.RETIRED_RETEST))

    def test_a_retired_retest_workflow_without_its_fork_gate_fails(self):
        # An undeleted copy still dispatches with a write-scoped token.
        gate = " &&\n      needs.trigger-retest.outputs.same_repo == 'true'"
        self.assertIn(gate, self.RETIRED_RETEST)
        self.assert_fail(
            self._check_with_retest(self.RETIRED_RETEST.replace(gate, '')),
            containing='pr-retest.yml: job retest does not require '
                       'needs.trigger-retest.outputs.same_repo')

    def test_a_retired_retest_workflow_without_the_trigger_action_fails(self):
        trigger = '        uses: shakenfist/actions/pr-bot-trigger@main\n'
        self.assertIn(trigger, self.RETIRED_RETEST)
        self.assert_fail(
            self._check_with_retest(self.RETIRED_RETEST.replace(trigger, '')),
            containing='pr-retest.yml has no shakenfist/actions/pr-bot-trigger@main step')

    def test_a_retired_retest_workflow_without_the_same_repo_export_fails(self):
        # The `if:` still names same_repo, but it now reads empty.
        export = '      same_repo: ${{ steps.trigger.outputs.same-repo }}\n'
        self.assertIn(export, self.RETIRED_RETEST)
        self.assert_fail(
            self._check_with_retest(self.RETIRED_RETEST.replace(export, '')),
            containing="pr-retest.yml: job trigger-retest does not export "
                       "pr-bot-trigger's same-repo output")

    def _check_with_retest(self, retest):
        self.fixture.workflows({
            'pr-re-review.yml': template_workflow('pr-re-review.yml'),
            'pr-retest.yml': retest,
            'ci.yml': REVIEWER_WORKFLOW,
        })
        return self.check()

    def test_re_review_without_the_same_repo_export_fails(self):
        # The half the round-two review of #180 found unguarded: the
        # `if:` still names same_repo, but it now reads empty.
        re_review = self._mutate('pr-re-review.yml', self.SAME_REPO_OUTPUT, '')
        self.assert_fail(self._check(re_review=re_review), containing=(
            "pr-re-review.yml: job trigger-re-review does not export "
            "pr-bot-trigger's same-repo output"))

    def test_re_review_gated_on_confirmed_alone_fails(self):
        re_review = self._mutate(
            'pr-re-review.yml', self.FORK_GATE,
            "needs.trigger-re-review.outputs.confirmed == 'true'")
        self.assert_fail(self._check(re_review=re_review), containing=(
            'pr-re-review.yml: job re-review does not require '
            'needs.trigger-re-review.outputs.same_repo'))

    def test_a_gate_only_quoted_in_a_comment_fails(self):
        # The comments above each `if:` quote the expression they
        # explain, so the gate has to be read from the key itself.
        re_review = self._mutate(
            'pr-re-review.yml', self.FORK_GATE,
            "needs.trigger-re-review.outputs.confirmed == 'true'\n"
            "    # needs.trigger-re-review.outputs.same_repo == 'true'")
        self.assert_fail(self._check(re_review=re_review),
                         containing='job re-review does not require')

    def test_renamed_jobs_are_followed_by_role(self):
        # Jobs are found by what they do, so a repository which renamed
        # them is measured on the same property, not failed on a name.
        re_review = template_workflow('pr-re-review.yml').replace(
            'trigger-re-review', 'handle-comment')
        self.assert_pass(self._check(re_review=re_review))

    def test_a_work_job_which_no_longer_needs_the_trigger_fails(self):
        # Nothing to follow the gate into is not the same as a gate.
        re_review = self._mutate(
            'pr-re-review.yml', '    needs: trigger-re-review\n', '')
        self.assert_fail(self._check(re_review=re_review), containing=(
            'pr-re-review.yml: no job needs trigger-re-review'))

    def test_every_spelling_of_needs_is_followed(self):
        # The round-three review of #180 found the block sequence read
        # as no dependency at all, which reported "no job needs" on a
        # workflow whose gate was completely wired.
        for spelling in ('    needs: [trigger-re-review]\n',
                         "    needs: ['trigger-re-review']\n",
                         '    needs:\n      - trigger-re-review\n',
                         '    needs:\n      # the trigger\n'
                         '      - trigger-re-review  # the one\n'):
            with self.subTest(spelling=spelling):
                self.fresh_fixture()
                re_review = self._mutate(
                    'pr-re-review.yml', '    needs: trigger-re-review\n', spelling)
                self.assert_pass(self._check(re_review=re_review))

    def test_an_ungated_job_with_a_block_sequence_needs_fails(self):
        # Reading the block form must count the job in, not merely stop
        # the "no job needs" finding: an ungated dependant still fails.
        re_review = self._mutate(
            'pr-re-review.yml', '    needs: trigger-re-review\n',
            '    needs:\n      - trigger-re-review\n')
        re_review = re_review.replace(
            self.FORK_GATE,
            "needs.trigger-re-review.outputs.confirmed == 'true'")
        self.assert_fail(self._check(re_review=re_review), containing=(
            'pr-re-review.yml: job re-review does not require '
            'needs.trigger-re-review.outputs.same_repo'))

    def test_a_workflow_without_the_trigger_action_has_no_fork_gate(self):
        # Asked of the helper directly: through the check, a hand-rolled
        # trigger is reported as that and this finding is suppressed.
        re_review = self._mutate(
            'pr-re-review.yml',
            'uses: shakenfist/actions/pr-bot-trigger@main',
            'run: echo hand-rolled')
        findings = ci_workflows.fork_gate_findings('pr-re-review.yml', re_review)
        self.assertEqual(1, len(findings))
        self.assertIn('pr-re-review.yml has no '
                      'shakenfist/actions/pr-bot-trigger@main step', findings[0])

    def test_a_hand_rolled_re_review_is_reported_once(self):
        re_review = self._mutate(
            'pr-re-review.yml',
            'uses: shakenfist/actions/pr-bot-trigger@main',
            'run: echo hand-rolled')
        result = self._check(re_review=re_review)
        self.assert_fail(result, containing='does not use')
        self.assertNotIn('has no shakenfist/actions/pr-bot-trigger@main',
                         result['details'])

    def test_a_conditional_confirm_step_fails(self):
        # The shape every adopter copied before #172.
        re_review = self._mutate(
            'pr-re-review.yml', self.CONFIRM_STEP,
            self.CONFIRM_STEP
            + "        if: steps.ref.outputs.merged == 'true'\n")
        self.assert_fail(self._check(re_review=re_review), containing=(
            "confirm step is conditional "
            "(if: steps.ref.outputs.merged == 'true')"))

    def test_a_conditional_confirm_step_with_the_dash_alone_fails(self):
        # With the dash on its own line the step used to merge into the
        # one before it, and its `if:` went unread.
        re_review = self._mutate(
            'pr-re-review.yml', self.CONFIRM_STEP,
            '      -\n' + self.CONFIRM_STEP.replace('      - ', '        ')
            + "        if: steps.ref.outputs.merged == 'true'\n")
        self.assert_fail(self._check(re_review=re_review),
                         containing='confirm step is conditional')

    def test_a_trigger_step_with_the_dash_alone_passes(self):
        re_review = self._mutate(
            'pr-re-review.yml', self.TRIGGER_STEP,
            '      -\n' + self.TRIGGER_STEP.replace('      - ', '        '))
        self.assert_pass(self._check(re_review=re_review))

    def test_a_trigger_step_without_an_id_fails(self):
        re_review = self._mutate(
            'pr-re-review.yml', self.TRIGGER_STEP,
            self.TRIGGER_STEP.replace('        id: trigger\n', ''))
        self.assert_fail(self._check(re_review=re_review), containing=(
            'pr-re-review.yml: the shakenfist/actions/pr-bot-trigger@main '
            'step in job trigger-re-review has no id:'))

    # The confirm step as copies made before pr-review-ref carry it:
    # inline shell, which the criterion still accepts so that a working
    # copy is not filed against. Trimmed to the lines the criterion
    # reads; the fleet's copies also carry the messages.
    INLINE_CONFIRM_STEP = (
        '      - name: Confirm the checkout is the validated commit\n'
        '        id: confirm\n'
        '        env:\n'
        '          HEAD_SHA: ${{ steps.ref.outputs.head_sha }}\n'
        '          MERGED: ${{ steps.ref.outputs.merged }}\n'
        '        run: |\n'
        '          case "${MERGED}" in\n'
        '            true)\n'
        '              if ! reviewed=$(git rev-parse HEAD^2 2>/dev/null); then\n'
        '                exit 1\n'
        '              fi\n'
        '              ;;\n'
        '            false)\n'
        '              if ! reviewed=$(git rev-parse HEAD 2>/dev/null); then\n'
        '                exit 1\n'
        '              fi\n'
        '              ;;\n'
        '            *)\n'
        '              exit 1\n'
        '              ;;\n'
        '          esac\n'
        '          if [ "${reviewed}" != "${HEAD_SHA}" ]; then\n'
        '            echo "cause=moved" >> "${GITHUB_OUTPUT}"\n'
        '            exit 1\n'
        '          fi\n'
        '\n')
    SHARED_CONFIRM = (
        '        uses: shakenfist/actions/pr-review-ref@main\n'
        '        with:\n'
        '          mode: confirm\n')

    # The template's resolve call. Moving it out of resolve mode stands
    # in for the inline resolve step of an old copy: what the criterion
    # needs to know is only that the action is not resolving.
    SHARED_RESOLVE_MODE = '          mode: resolve\n'

    def _inline(self, old=None, new=None, resolve_inline=True):
        """The template with its confirm step written out as inline shell.

        With resolve_inline, the resolve step is not the action either,
        as in a copy made before the action existed. Without it, the
        copy is half re-synced: the action resolves and the old inline
        step confirms.
        """
        body = template_workflow('pr-re-review.yml')
        start = body.index(self.CONFIRM_STEP)
        end = body.index('      # Which ref was reviewed', start)
        step = self.INLINE_CONFIRM_STEP
        if old is not None:
            self.assertIn(old, step)
            step = step.replace(old, new)
        body = body[:start] + step + body[end:]
        if resolve_inline:
            self.assertEqual(1, body.count(self.SHARED_RESOLVE_MODE))
            body = body.replace(self.SHARED_RESOLVE_MODE, '          mode: inline\n')
        return body

    def test_an_inline_confirm_step_passes(self):
        self.assert_pass(self._check(re_review=self._inline()))

    def test_an_inline_confirm_step_after_a_shared_resolve_fails(self):
        # Half re-synced the other way round: the action resolves and
        # sets head-sha, and the inline step reads head_sha, which is
        # empty, so every run reports that the pull request moved.
        result = self._check(re_review=self._inline(resolve_inline=False))
        self.assert_fail(result, containing=(
            'reads steps.ref.outputs.head_sha, which '
            'shakenfist/actions/pr-review-ref@main does not set in resolve mode'))

    def test_an_inline_confirm_step_reading_the_action_outputs_passes(self):
        # A half re-sync done with care: the inline step reads the
        # action's own output names, and so confirms what it resolved.
        re_review = self._inline(
            'steps.ref.outputs.head_sha', 'steps.ref.outputs.head-sha',
            resolve_inline=False)
        self.assert_pass(self._check(re_review=re_review))

    def test_any_step_reading_an_undeclared_resolve_output_fails(self):
        # The fallback notice, not the confirm step: an undeclared
        # output reads as empty, and the notice has a generic arm.
        re_review = self._mutate(
            'pr-re-review.yml', 'steps.ref.outputs.reason }}',
            'steps.ref.outputs.fallback_reason }}')
        self.assert_fail(self._check(re_review=re_review),
                         containing='reads steps.ref.outputs.fallback_reason')

    def test_a_conditional_inline_confirm_step_fails(self):
        re_review = self._inline(
            self.CONFIRM_STEP,
            self.CONFIRM_STEP + "        if: steps.ref.outputs.merged == 'true'\n")
        self.assert_fail(self._check(re_review=re_review),
                         containing='confirm step is conditional')

    def test_a_confirm_step_without_the_head_comparison_fails(self):
        re_review = self._inline(
            'if ! reviewed=$(git rev-parse HEAD 2>/dev/null); then',
            'if ! reviewed=$(echo "${HEAD_SHA}"); then')
        self.assert_fail(self._check(re_review=re_review),
                         containing='merge path only')

    def test_a_quoted_confirm_mode_passes(self):
        re_review = self._mutate(
            'pr-re-review.yml', self.SHARED_CONFIRM,
            self.SHARED_CONFIRM.replace('mode: confirm', "mode: 'confirm'"))
        self.assert_pass(self._check(re_review=re_review))

    def test_the_shared_action_resolving_is_not_a_confirm_step(self):
        # The template calls pr-review-ref twice, and only the second
        # call confirms anything.
        re_review = self._mutate(
            'pr-re-review.yml', self.SHARED_CONFIRM,
            self.SHARED_CONFIRM.replace('mode: confirm', 'mode: resolve'))
        self.assert_fail(self._check(re_review=re_review),
                         containing='does not confirm that the tree')

    def test_an_action_of_the_same_name_elsewhere_is_not_a_confirm_step(self):
        re_review = self._mutate(
            'pr-re-review.yml', self.SHARED_CONFIRM,
            self.SHARED_CONFIRM.replace('shakenfist/actions/', 'someone/actions/'))
        self.assert_fail(self._check(re_review=re_review),
                         containing='does not confirm that the tree')

    CONFIRM_INPUTS = (
        '          head-sha: ${{ steps.ref.outputs.head-sha }}\n'
        '          merged: ${{ steps.ref.outputs.merged }}\n')

    def test_quoted_shared_confirm_inputs_pass(self):
        re_review = self._mutate(
            'pr-re-review.yml', self.CONFIRM_INPUTS,
            "          head-sha: '${{ steps.ref.outputs.head-sha }}'\n"
            '          merged: "${{ steps.ref.outputs.merged }}"\n')
        self.assert_pass(self._check(re_review=re_review))

    def test_a_shared_confirm_step_without_its_inputs_fails(self):
        re_review = self._mutate(
            'pr-re-review.yml', self.SHARED_CONFIRM + self.CONFIRM_INPUTS,
            self.SHARED_CONFIRM)
        self.assert_fail(self._check(re_review=re_review),
                         containing="head-sha input is not set")

    def test_a_shared_confirm_step_fed_the_inline_output_name_fails(self):
        # The hand re-sync from the inline shape: its resolve step wrote
        # head_sha, which the action does not set.
        re_review = self._mutate(
            'pr-re-review.yml', 'steps.ref.outputs.head-sha }}',
            'steps.ref.outputs.head_sha }}')
        self.assert_fail(self._check(re_review=re_review),
                         containing='reads steps.ref.outputs.head_sha, which')

    def test_a_shared_confirm_step_without_merged_fails(self):
        re_review = self._mutate(
            'pr-re-review.yml', self.CONFIRM_INPUTS,
            self.CONFIRM_INPUTS.splitlines(keepends=True)[0])
        self.assert_fail(self._check(re_review=re_review),
                         containing='merged input is not set')

    def test_a_shared_confirm_step_fed_by_another_step_fails(self):
        # Fed by a step that is not the action resolving: an inline
        # resolve step left in place, say.
        re_review = self._mutate(
            'pr-re-review.yml', self.CONFIRM_INPUTS,
            self.CONFIRM_INPUTS.replace('steps.ref.', 'steps.other.'))
        self.assert_fail(self._check(re_review=re_review),
                         containing='head-sha input is')

    def test_a_shared_confirm_step_with_an_inline_resolve_fails(self):
        re_review = self._mutate(
            'pr-re-review.yml',
            '          mode: resolve\n', '          mode: inline\n')
        self.assert_fail(self._check(re_review=re_review),
                         containing='head-sha input is')

    def test_no_confirm_step_fails(self):
        body = template_workflow('pr-re-review.yml')
        start = body.index(self.CONFIRM_STEP)
        end = body.index('\n      # Which ref was reviewed', start)
        result = self._check(re_review=body[:start] + body[end + 1:])
        self.assert_fail(result, containing=(
            'pr-re-review.yml does not confirm that the tree it checked '
            'out is the commit it resolved'))

    def test_the_docs_only_path_checks_it_too(self):
        re_review = self._mutate('pr-re-review.yml', self.SAME_REPO_OUTPUT, '')
        self.fixture.workflow('pr-re-review.yml', re_review)
        self.assert_fail(self.check(is_docs_only=True),
                         containing='does not export')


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


class PrAutoReviewSecretsInheritTest(CheckTestCase):
    """The reviewer job must not pass "secrets: inherit".

    pr-auto-review.yml reads no secrets -- it and review-pr-with-claude
    authenticate with github.token from the caller's permissions block
    -- so inheriting buys nothing and hands every secret the calling
    repository holds, publishing tokens included, to a workflow in
    another repository.
    """

    check_class = ci_workflows.CiReviewAutomation

    REVIEWER = (
        '  automated_reviewer:\n'
        '    permissions:\n'
        '      contents: read\n'
        '    uses: shakenfist/actions/.github/workflows/'
        'pr-auto-review.yml@main\n'
    )
    INHERITS = REVIEWER + '    secrets: inherit\n'
    # Another callee inheriting is reusable-workflow-secrets' finding,
    # not this criterion's, so only the reviewer job is reported here.
    SMOKE_INHERITS = (
        '  smoke:\n'
        '    uses: shakenfist/actions/.github/workflows/'
        'smoke-cluster.yml@main\n'
        '    secrets: inherit\n'
    )

    def _check(self, reviewer_job, docs_only=False, extra=None):
        # A compliant repository apart from whatever the reviewer job
        # under test does: the required workflow present, the shared
        # trigger action used, and none of the retired addresser's
        # files deployed. Anything else here shows up as an unrelated
        # finding and masks the one being tested.
        #
        # A fresh fixture per call, via CheckTestCase.fresh_fixture,
        # because the quoted-inherit case runs this once per spelling
        # in a loop, and an `extra` workflow from one iteration would
        # answer for the next.
        self.fresh_fixture()
        self.fixture.workflows({
            'pr-re-review.yml': template_workflow('pr-re-review.yml'),
            'ci.yml': 'jobs:\n' + reviewer_job,
        })
        self.fixture.workflows(extra or {})
        return self.check(is_docs_only=docs_only)

    def test_a_reviewer_without_inherit_passes(self):
        self.assert_pass(self._check(self.REVIEWER))

    def test_a_reviewer_which_inherits_fails(self):
        result = self._check(self.INHERITS)
        self.assert_fail(result, containing='secrets: inherit')
        self.assertIn('ci.yml', result['details'])

    def test_other_callers_are_not_this_criterions_finding(self):
        # ReusableWorkflowSecrets reports them. Reporting them here too
        # would file two issues for one line.
        self.assert_pass(self._check(self.REVIEWER + self.SMOKE_INHERITS))

    def test_a_commented_out_inherit_is_not_a_finding(self):
        commented = self.REVIEWER + '    # secrets: inherit\n'
        self.assert_pass(self._check(commented))

    def test_a_trailing_comment_does_not_hide_it(self):
        # The realistic evasion. Someone who reads the template text or
        # receives the audit issue is likelier to annotate the line than
        # to delete it, and Actions treats this as plain inherit.
        annotated = self.REVIEWER + (
            '    secrets: inherit  # TODO: drop once migrated\n')
        self.assert_fail(self._check(annotated), containing='ci.yml')

    def test_a_quoted_inherit_does_not_hide_it(self):
        for quoted in ("    secrets: 'inherit'\n",
                       '    secrets: "inherit"\n'):
            # subTest carries the spelling under test, which the failure
            # message on the status assertion used to carry.
            with self.subTest(quoted=quoted):
                result = self._check(self.REVIEWER + quoted)
                self.assert_fail(result, containing='ci.yml')

    def test_a_named_secret_is_not_inherit(self):
        # The explicit mapping form passes only what it names, which is
        # the false positive worth declining.
        named = self.REVIEWER + (
            '    secrets:\n      MY_TOKEN: ${{ secrets.MY_TOKEN }}\n')
        self.assert_pass(self._check(named))

    def test_the_docs_only_path_checks_it_too(self):
        # cloudgood takes a different branch through this check, and a
        # guard that only covers one branch is a guard with a hole.
        result = self._check(self.INHERITS, docs_only=True)
        self.assert_fail(result, containing='secrets: inherit')

    def test_every_offending_workflow_is_named(self):
        # Most projects carry the reviewer job in functional-tests.yml
        # rather than ci.yml, so the finding has to name whichever file
        # it found rather than the one the fixtures happen to use. Two
        # at once also exercises the sorted join, which is what the
        # audit issue body shows the person doing the work.
        result = self._check(self.INHERITS, extra={
            'functional-tests.yml': 'jobs:\n' + self.INHERITS,
        })
        self.assert_fail(result, containing='ci.yml')
        self.assertIn('functional-tests.yml', result['details'])
        self.assertLess(result['details'].index('ci.yml'),
                        result['details'].index('functional-tests.yml'))

    def test_a_workflow_with_no_jobs_key_is_skipped(self):
        # workflow_job_blocks finds nothing in a file with no top-level
        # jobs: key. That must skip the file rather than throw, or one
        # malformed workflow stops the check measuring the rest of the
        # repository -- and a check which does not run reports pass.
        result = self._check(self.INHERITS, extra={
            'dependabot-notes.yml': 'on:\n  push:\n',
        })
        self.assert_fail(result, containing='ci.yml')
        self.assertNotIn('dependabot-notes.yml', result['details'])


class MergeQueueIsSerialTest(unittest.TestCase):
    """The GitHub half of merge-group-cancellation's queue question.

    MergeGroupCancellationTest answers for it, to stay offline; this is
    where its own answers are held, and in particular where GitHub not
    answering is kept apart from a branch that has no queue.
    """

    BRANCH = 'api repos/shakenfist/testrepo --jq .default_branch'
    RULES = 'api repos/shakenfist/testrepo/rules/branches/develop'

    def ask(self, responses):
        return ci_workflows.merge_queue_is_serial(
            'testrepo', 'shakenfist', FakeGitHub(responses))

    def rules(self, *builds):
        return CompletedCommand(stdout=json.dumps([
            {'type': 'merge_queue', 'parameters': {'max_entries_to_build': b}}
            for b in builds]))

    def test_a_serial_queue_is_true(self):
        self.assertIs(self.ask({
            self.BRANCH: CompletedCommand(stdout='develop\n'),
            self.RULES: self.rules(1)}), True)

    def test_a_stacking_queue_is_false(self):
        self.assertIs(self.ask({
            self.BRANCH: CompletedCommand(stdout='develop\n'),
            self.RULES: self.rules(1, 3)}), False)

    def test_no_queue_is_none(self):
        self.assertIsNone(self.ask({
            self.BRANCH: CompletedCommand(stdout='develop\n'),
            self.RULES: CompletedCommand(stdout='[]')}))

    def test_github_not_answering_is_a_tool_failure_not_no_queue(self):
        cases = {
            'branch error': {self.BRANCH: CompletedCommand(returncode=1, stderr='HTTP 401')},
            'branch timeout': {self.BRANCH: subprocess.TimeoutExpired('gh', 30)},
            'rules error': {self.BRANCH: CompletedCommand(stdout='develop\n'),
                            self.RULES: CompletedCommand(returncode=1, stderr='HTTP 403')},
            'rules unparseable': {self.BRANCH: CompletedCommand(stdout='develop\n'),
                                  self.RULES: CompletedCommand(stdout='not json')},
            'rules not a list': {self.BRANCH: CompletedCommand(stdout='develop\n'),
                                 self.RULES: CompletedCommand(stdout='{"message": "x"}')},
            'rules not objects': {self.BRANCH: CompletedCommand(stdout='develop\n'),
                                  self.RULES: CompletedCommand(stdout='["merge_queue"]')},
        }
        for name, responses in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(ToolFailure):
                    self.ask(responses)


class MergeGroupCancellationTest(CheckTestCase):
    """Which merge group jobs must be able to cancel each other."""

    check_class = ci_workflows.MergeGroupCancellation

    QUEUE_REF_KEY = """    concurrency:
      group: ${{ github.workflow }}-${{ github.ref }}-cluster
      cancel-in-progress: true
"""

    STABLE_KEY = """    concurrency:
      group: >-
        ${{ github.workflow }}-cluster-${{
        github.event_name == 'merge_group'
        && format('merge_group-{0}', github.event.merge_group.base_ref)
        || github.ref }}
      cancel-in-progress: true
"""

    def test_an_empty_workflows_directory_does_not_apply(self):
        self.fixture.workflows({})
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No workflow files found')

    def _job(self, concurrency='', runs_on='[self-hosted, vm, debian-12, l]',
             condition=''):
        return (
            '  cluster:\n'
            f'    runs-on: {runs_on}\n'
            + (f'    if: {condition}\n' if condition else '')
            + concurrency
            + '    steps:\n      - run: deploy.sh\n'
        )

    # Whether the repository's merge queue builds one entry at a
    # time. The check asks GitHub; these tests answer for it, both to
    # stay offline and because the interesting case -- a queue that
    # stacks speculatively, where the base_ref key would cancel a live
    # entry -- does not exist in the fleet to point at.
    serial_queue = True

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, ci_workflows, 'merge_queue_is_serial',
                        ci_workflows.merge_queue_is_serial)
        ci_workflows.merge_queue_is_serial = (
            lambda repo_name, org, github=None: self.serial_queue
        )

    def _check(self, workflows):
        """The check over a repository made of these workflows.

        The name and organisation are named rather than left to the
        default because the check hands them to merge_queue_is_serial,
        so they are part of what each case sets up.

        A fresh fixture per call, via CheckTestCase.fresh_fixture,
        because the matrix case runs the check twice in one method, and
        workflows written by the first call would otherwise still be on
        disk for the second.
        """
        self.fresh_fixture()
        self.fixture.workflows(workflows)
        return self.check(name='testrepo', org='shakenfist',
                          has_workflows_dir=True)

    def _merge_group_workflow(self, job):
        return 'on:\n  pull_request:\n  merge_group:\njobs:\n' + job

    def test_a_queue_ref_key_fails(self):
        # The bug this audit exists for: on merge_group github.ref is
        # gh-readonly-queue/<base>/pr-N-<SHA>, unique per rebuild, so
        # cancel-in-progress never matches.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.QUEUE_REF_KEY))})
        self.assert_fail(result, containing='per-attempt queue ref')

    def test_a_merge_group_aware_key_passes(self):
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.STABLE_KEY))})
        self.assert_pass(result)

    def test_no_concurrency_block_at_all_fails(self):
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job())})
        self.assert_fail(result, containing='no concurrency block')

    def test_a_bound_job_holds_a_scarce_runner(self):
        # A bound job names no 'vm' and its bind- element is an
        # expression, but it holds an ephemeral VM all the same.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(runs_on=(
                '[self-hosted, bound-debian-13, bound-s, '
                '"bind-${{ github.run_id }}-${{ github.run_attempt }}-x"]'
            )))})
        self.assert_fail(result, containing='no concurrency block')

    def test_cancel_in_progress_must_be_on(self):
        # A stable key that queues instead of cancelling still leaves
        # the superseded run holding the runner.
        block = """    concurrency:
      group: ${{ github.workflow }}-merge
      cancel-in-progress: false
"""
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(block))})
        self.assert_fail(result, containing='cancel-in-progress is not true')

    def test_a_workflow_level_block_covers_a_bare_job(self):
        content = (
            'on:\n  merge_group:\n'
            'concurrency:\n'
            "  group: ${{ github.workflow }}-${{ github.event_name =="
            " 'merge_group' && 'queue' || github.ref }}\n"
            '  cancel-in-progress: true\n'
            'jobs:\n' + self._job()
        )
        result = self._check({'ci.yml': content})
        self.assert_pass(result)

    def test_a_job_that_cannot_run_on_merge_group_is_out_of_scope(self):
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.QUEUE_REF_KEY,
                      condition="github.event_name != 'merge_group'"))})
        self.assert_pass(result)

    def test_the_static_pool_is_out_of_scope(self):
        # Gate jobs and path filters are seconds long on an
        # always-on shared pool; there is nothing to starve.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.QUEUE_REF_KEY,
                      runs_on='[self-hosted, static]'))})
        self.assert_pass(result)

    def test_the_persistent_label_stays_out_of_scope(self):
        # 'persistent' narrows 'static' to the VMs rather than naming
        # a pool of its own, so there is still nothing ephemeral for an
        # abandoned entry to hold. Reading it as another self-hosted
        # pool would put every PyPI publish job in scope.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.QUEUE_REF_KEY,
                      runs_on='[self-hosted, static, persistent]'))})
        self.assert_pass(result)

    def test_persistent_without_static_is_the_same_pool(self):
        # Only the static VMs advertise 'persistent', so the label
        # alone still names the always-on pool.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.QUEUE_REF_KEY,
                      runs_on='[self-hosted, persistent]'))})
        self.assert_pass(result)

    def test_persistent_beside_an_ephemeral_pool_is_in_scope(self):
        # 'persistent' exempts nothing on its own account: the set
        # difference leaves 'vm' behind, so the job still holds an
        # ephemeral VM. Short-circuiting on the label would exempt
        # every cloud build that happened to carry it.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.QUEUE_REF_KEY,
                      runs_on='[self-hosted, vm, persistent]'))})
        self.assert_fail(result, containing='per-attempt queue ref')

    def test_a_self_hosted_pool_without_the_vm_label_is_in_scope(self):
        # instar's ephemeral runners are [self-hosted, debian-12, xl].
        # The sibling path-filter audit's 'vm' test would miss them
        # while an abandoned merge group holds one for two hours.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.QUEUE_REF_KEY,
                      runs_on='[self-hosted, debian-12, xl]'))})
        self.assert_fail(result)

    def test_a_github_hosted_runner_is_out_of_scope(self):
        # No fleet runner to starve, so the workflow is examined and
        # reports nothing rather than being skipped entirely.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.QUEUE_REF_KEY, runs_on='ubuntu-latest'))})
        self.assert_pass(result)
        self.assertIn('0 job(s)', result['details'])

    def test_an_unresolvable_runs_on_expression_is_out_of_scope(self):
        # ryll's cross-platform build matrix is runs-on:
        # ${{ matrix.os }}; there is nothing to resolve it against.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.QUEUE_REF_KEY,
                      runs_on='${{ matrix.os }}'))})
        self.assert_pass(result)
        self.assertIn('0 job(s)', result['details'])

    def test_a_reusable_workflow_is_audited(self):
        # It inherits the caller's event, and a callee published for
        # the fleet cannot know what that event is. This is
        # shakenfist/actions' smoke-cluster.yml.
        result = self._check({'smoke-cluster.yml': (
            'on:\n  workflow_call:\njobs:\n'
            + self._job(self.QUEUE_REF_KEY)
        )})
        self.assert_fail(result)

    def test_a_flow_style_reusable_workflow_is_audited(self):
        # `on: [workflow_call]` is as reusable as the block form, and
        # was read as no trigger at all.
        result = self._check({'smoke-cluster.yml': (
            'on: [workflow_call]\njobs:\n'
            + self._job(self.QUEUE_REF_KEY)
        )})
        self.assert_fail(result, containing='smoke-cluster.yml:cluster')

    def test_a_trigger_name_below_jobs_is_not_a_trigger(self):
        # A job id that happens to be a trigger's name sits at a
        # trigger's indentation; only the header holds triggers.
        result = self._check({'ci.yml': (
            'on:\n  push:\njobs:\n'
            + self._job(self.QUEUE_REF_KEY).replace(
                '  cluster:', '  merge_group:')
        )})
        self.assert_skip(result, containing='No merge_group or reusable')

    def test_a_reusable_workflow_is_audited_despite_an_in_repo_caller(self):
        # Inferring reachability from in-repo callers exempted
        # smoke-cluster.yml on the strength of a scheduled canary
        # calling it, while every shakenfist merge group ran four
        # nested clusters through it from another repository.
        result = self._check({
            'smoke-cluster.yml': (
                'on:\n  workflow_call:\njobs:\n'
                + self._job(self.QUEUE_REF_KEY)
            ),
            'canary.yml': (
                'on:\n  schedule:\n    - cron: "0 3 * * *"\njobs:\n'
                '  canary:\n'
                '    uses: ./.github/workflows/smoke-cluster.yml\n'
            ),
        })
        self.assert_fail(result, containing='smoke-cluster.yml:cluster')

    def test_calling_a_reusable_workflow_is_out_of_scope(self):
        # The caller job has no runner of its own; the group that
        # matters is in the callee, audited where it is defined.
        result = self._check({'ci.yml': (
            'on:\n  merge_group:\njobs:\n'
            '  cluster:\n'
            '    runs-on: [self-hosted, vm, debian-12, l]\n'
            '    uses: shakenfist/actions/.github/workflows/'
            'smoke-cluster.yml@main\n'
        )})
        self.assert_pass(result)

    def test_a_trigger_line_carrying_a_comment_is_audited(self):
        # `merge_group:  # note` is a merge queue trigger, and used to
        # read as an absence of one -- the workflow was skipped whole.
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\n  merge_group:  # the merge tier\n'
            'jobs:\n' + self._job())})
        self.assert_fail(result, containing='no concurrency block')

    def test_a_marked_exception_is_allowed(self):
        result = self._check({'called-on-comment.yml': (
            'on:\n  workflow_call:\n'
            '# audit-ok: merge-group-cancellation -- issue_comment only\n'
            'jobs:\n' + self._job(self.QUEUE_REF_KEY)
        )})
        self.assert_pass(result)

    def test_a_comment_quoting_the_bad_key_does_not_count(self):
        # Every fixed workflow explains itself with a comment naming
        # github.ref directly above the corrected key.
        block = """    # github.ref is wrong here on merge_group.
    concurrency:
      group: ${{ github.workflow }}-merge-queue
      cancel-in-progress: true
"""
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(block))})
        self.assert_pass(result)

    def test_a_github_sha_key_fails(self):
        # The same defect wearing a different name: on merge_group
        # github.sha is the per-attempt merge commit, not the pull
        # request head, so it is minted afresh on every rebuild.
        block = """    concurrency:
      group: ${{ github.workflow }}-${{ github.sha }}-cluster
      cancel-in-progress: true
"""
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(block))})
        self.assert_fail(result, containing='per-attempt queue ref')

    def _matrix_job(self, concurrency, key='${{ matrix.topology }}'):
        return (
            '  cluster:\n'
            '    runs-on: [self-hosted, vm, debian-12, l]\n'
            '    strategy:\n'
            '      matrix:\n'
            '        topology: [slim-primary, slim-tier]\n'
            + concurrency
            + '    steps:\n      - run: deploy.sh\n'
        )

    def test_matrix_lanes_sharing_one_group_fails(self):
        # The expensive half of getting this wrong: the lanes cancel
        # each other inside a single run, the queue sees a cancelled
        # required check, and the pull request is ejected.
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._matrix_job(self.STABLE_KEY))})
        self.assert_fail(result, containing='lanes cancel each other')

    def test_a_matrix_key_in_the_group_passes(self):
        block = """    concurrency:
      group: >-
        ${{ github.workflow }}-cluster-${{ matrix.topology }}-${{
        github.event_name == 'merge_group'
        && format('merge_group-{0}', github.event.merge_group.base_ref)
        || github.ref }}
      cancel-in-progress: true
"""
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._matrix_job(block))})
        self.assert_pass(result)

    def test_a_matrix_of_self_hosted_runners_is_in_scope(self):
        # runs-on: ${{ matrix.runner }} is only unresolvable in the
        # sense that a regex cannot read it. The matrix says what it
        # resolves to, and a whole matrix of cloud builds should not
        # drop out of the audit because of the indirection.
        job = (
            '  cluster:\n'
            '    strategy:\n'
            '      matrix:\n'
            '        runner: [[self-hosted, vm, debian-12, l],\n'
            '                 [self-hosted, vm, debian-12, xl]]\n'
            '    runs-on: ${{ matrix.runner }}\n'
            + self.QUEUE_REF_KEY
            + '    steps:\n      - run: deploy.sh\n'
        )
        result = self._check({'ci.yml': self._merge_group_workflow(job)})
        self.assert_fail(result, containing='per-attempt queue ref')

    def test_a_one_lane_matrix_of_self_hosted_runners_is_in_scope(self):
        # The test above passes on its second lane: the matrix reader
        # used to match from the outer bracket of the nested list, so
        # the first lane arrived with a '[' glued to 'self-hosted' and
        # was skipped. One lane leaves nothing to rescue the job, so
        # the whole matrix dropped out of this audit and the defect it
        # looks for went unreported. instar writes one-lane matrices.
        job = (
            '  cluster:\n'
            '    strategy:\n'
            '      matrix:\n'
            '        runner: [[self-hosted, vm, debian-12, l]]\n'
            '    runs-on: ${{ matrix.runner }}\n'
            + self.QUEUE_REF_KEY
            + '    steps:\n      - run: deploy.sh\n'
        )
        result = self._check({'ci.yml': self._merge_group_workflow(job)})
        self.assert_fail(result, containing='per-attempt queue ref')

    def _persistent_matrix_job(self, lanes):
        return (
            '  publish:\n'
            '    strategy:\n'
            '      matrix:\n'
            f'        runner: [{lanes}]\n'
            '    runs-on: ${{ matrix.runner }}\n'
            + self.QUEUE_REF_KEY
            + '    steps:\n      - run: publish.sh\n'
        )

    def test_a_matrix_of_persistent_static_runners_is_out_of_scope(self):
        # The matrix path subtracts the same set as the literal one.
        # The persistent lane is first, which is the position the
        # matrix reader used to be unable to see: when this was
        # written the lane had to go last or it passed without being
        # read at all.
        job = self._persistent_matrix_job(
            '[self-hosted, static, persistent], [self-hosted, static]')
        result = self._check({'ci.yml': self._merge_group_workflow(job)})
        self.assert_pass(result)

    def test_a_persistent_matrix_lane_beside_a_vm_lane_is_in_scope(self):
        job = self._persistent_matrix_job(
            '[self-hosted, static, persistent], [self-hosted, vm, persistent]')
        result = self._check({'ci.yml': self._merge_group_workflow(job)})
        self.assert_fail(result, containing='per-attempt queue ref')

    REUSABLE_HEAD = (
        'on:\n'
        '  workflow_call:\n'
        '    inputs:\n'
        '      concurrency_key:\n'
        '        type: string\n'
        '        default: \'\'\n'
        'jobs:\n'
    )

    def test_a_callee_group_made_only_of_caller_contexts_fails(self):
        # Every invocation on one ref renders the same group, so a
        # matrix of four callers cancels itself down to one.
        block = """    concurrency:
      group: >-
        smoke-cluster-${{
        github.event_name == 'merge_group'
        && format('merge_group-{0}', github.event.merge_group.base_ref)
        || github.ref }}
      cancel-in-progress: true
"""
        result = self._check({
            'smoke-cluster.yml': self.REUSABLE_HEAD + self._job(block),
        })
        self.assert_fail(result, containing='every invocation on a ref')

    def test_a_callee_keyed_on_an_input_passes(self):
        block = """    concurrency:
      group: >-
        smoke-cluster-${{ inputs.concurrency_key }}-${{
        github.event_name == 'merge_group'
        && format('merge_group-{0}', github.event.merge_group.base_ref)
        || github.ref }}
      cancel-in-progress: true
"""
        result = self._check({
            'smoke-cluster.yml': self.REUSABLE_HEAD + self._job(block),
        })
        self.assert_pass(result)

    def _caller(self, name, extra_with='', matrix=''):
        return (
            f'  {name}:\n'
            + matrix
            + '    uses: shakenfist/actions/.github/workflows/'
            'smoke-cluster.yml@main\n'
            '    with:\n'
            '      component: shakenfist\n'
            + extra_with
        )

    def test_two_invocations_of_one_callee_need_distinct_keys(self):
        result = self._check({'ci.yml': (
            'on:\n  merge_group:\njobs:\n'
            + self._caller('merge_tier')
            + self._caller('ansible_modules')
        )})
        self.assert_fail(result, containing='more than once per ref')

    def test_distinct_concurrency_keys_pass(self):
        result = self._check({'ci.yml': (
            'on:\n  merge_group:\njobs:\n'
            + self._caller(
                'merge_tier', '      concurrency_key: merge-tier\n')
            + self._caller(
                'ansible_modules',
                '      concurrency_key: ansible-modules\n')
        )})
        self.assert_pass(result)

    def test_the_same_concurrency_key_twice_fails(self):
        result = self._check({'ci.yml': (
            'on:\n  merge_group:\njobs:\n'
            + self._caller('merge_tier', '      concurrency_key: full\n')
            + self._caller(
                'ansible_modules', '      concurrency_key: full\n')
        )})
        self.assert_fail(result, containing='passes the same concurrency_key')

    def test_a_key_differing_only_in_its_comment_is_the_same_key(self):
        # The comment is not part of the value GitHub passes, so the
        # two invocations land in one group and cancel each other.
        result = self._check({'ci.yml': (
            'on:\n  merge_group:\njobs:\n'
            + self._caller(
                'merge_tier', '      concurrency_key: full  # merge tier\n')
            + self._caller(
                'ansible_modules',
                '      concurrency_key: full  # ansible modules\n')
        )})
        self.assert_fail(result, containing='passes the same concurrency_key')

    def test_a_matrix_caller_must_vary_its_key(self):
        # shakenfist runs four nested clusters through one callee from
        # a single matrix job. Varying topology and base image is not
        # enough: the callee keys its group on concurrency_key, and
        # what does not vary there does not separate the lanes.
        matrix = (
            '    strategy:\n'
            '      matrix:\n'
            '        topology: [slim-primary, slim-tier]\n'
        )
        result = self._check({'ci.yml': (
            'on:\n  merge_group:\njobs:\n'
            + self._caller(
                'merge_tier',
                '      topology: ${{ matrix.topology }}\n'
                '      concurrency_key: full\n',
                matrix=matrix)
        )})
        self.assert_fail(result, containing='same for every matrix lane')

        result = self._check({'ci.yml': (
            'on:\n  merge_group:\njobs:\n'
            + self._caller(
                'merge_tier',
                '      concurrency_key: ${{ matrix.topology }}\n',
                matrix=matrix)
        )})
        self.assert_pass(result)

    def test_a_callee_outside_the_fleet_is_reported(self):
        # Nothing here can see its concurrency group, and the caller
        # cannot fix it either.
        result = self._check({'ci.yml': (
            'on:\n  merge_group:\njobs:\n'
            '  cluster:\n'
            '    uses: someone-else/ci/.github/workflows/build.yml@v1\n'
        )})
        self.assert_fail(result, containing='outside the audited fleet')

    def test_a_marked_exception_only_exempts_its_own_job(self):
        # The marker used to be read against the whole file, so one
        # job's stated exception silently stopped the other fourteen
        # in an eight hundred line workflow being measured.
        exempt = (
            '  drift:\n'
            '    # audit-ok: merge-group-cancellation -- comment only\n'
            '    runs-on: [self-hosted, vm, debian-12, l]\n'
            + self.QUEUE_REF_KEY
            + '    steps:\n      - run: drift.sh\n'
        )
        result = self._check({'ci.yml': self._merge_group_workflow(
            exempt + self._job(self.QUEUE_REF_KEY))})
        self.assert_fail(result, containing='ci.yml:cluster')
        self.assertNotIn('ci.yml:drift', result['details'])

    def test_a_stacking_merge_queue_makes_the_base_ref_key_unsafe(self):
        # The pattern this audit requires aliases every live entry in
        # the queue. That is only safe while the queue builds one at a
        # time, which merge-queue-config is what enforces -- so the
        # precondition is checked rather than left as a note.
        self.serial_queue = False
        result = self._check({'ci.yml': self._merge_group_workflow(
            self._job(self.STABLE_KEY))})
        self.assert_fail(result, containing='aliases live entries')

    def test_a_repo_with_no_merge_group_is_not_applicable(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n'
            + self._job(self.QUEUE_REF_KEY)
        )})
        self.assert_skip(result)

    def github_not_answering(self):
        def ask(repo_name, org, github=None):
            raise ToolFailure('Could not query GitHub for branch rules: HTTP 502')
        ci_workflows.merge_queue_is_serial = ask

    def test_github_not_answering_keeps_a_fail_the_files_already_give(self):
        # A finding resting on what is on disk is one whatever the queue
        # is set to, and merge-queue-config reports the outage itself.
        self.github_not_answering()
        result = self._check({
            'ci.yml': self._merge_group_workflow(self._job(self.STABLE_KEY)),
            'other.yml': self._merge_group_workflow(self._job(self.QUEUE_REF_KEY)),
        })
        self.assert_fail(result, containing='per-attempt queue ref')
        self.assertNotIn('aliases live entries', result['details'])

    def test_github_not_answering_is_a_tool_failure_when_the_files_pass(self):
        # Here the queue is the only thing left to decide the verdict.
        self.github_not_answering()
        self.assert_tool_failure(
            lambda: self._check({'ci.yml': self._merge_group_workflow(self._job(self.STABLE_KEY))}),
            containing='HTTP 502')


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


GOOD_NIGHTLY = """\
name: Fuzz
on:
  schedule:
    - cron: '0 4 * * *'
permissions:
  contents: read
  issues: write
jobs:
  fuzz:
    steps:
      - run: cargo fuzz run $TARGET
      - run: tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"
"""


SCHEDULING_CALLER = """\
on:
  schedule:
    - cron: '0 4 * * *'
jobs:
  call:
    uses: ./.github/workflows/fuzz-run.yml
"""


class FuzzNightlyReportingTest(CheckTestCase):
    check_class = ci_workflows.FuzzNightlyReporting

    def _targets(self):
        """Give the fixture a cargo-fuzz layout."""
        self.fixture.write('src/fuzz/fuzz_targets/fuzz_parse.rs', '// target\n')

    def _reporter(self):
        self.fixture.write('tools/ci/report-fuzz-crash.sh',
                           '#!/bin/bash\ngh issue create --title x\n')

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

    def test_an_inline_gh_issue_create_passes(self):
        """The script indirection is recommended, not required."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"',
                'gh issue create --title "crash"'))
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

    def test_a_nightly_that_cannot_file_an_issue_fails(self):
        """Nobody reads a scheduled workflow's result."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                '      - run: tools/ci/report-fuzz-crash.sh '
                '"$TARGET" "$CRASH" "$LOG"\n', ''))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_issues_write_without_a_reporter_fails(self):
        """The permission alone tells nobody anything."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"',
                'echo "crashed"'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_without_issues_write_fails(self):
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz.yml', GOOD_NIGHTLY.replace('  issues: write\n', ''))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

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

    def test_a_reporter_only_mentioned_in_a_yaml_comment_fails(self):
        """A TODO describes reporting rather than doing it."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                '      - run: tools/ci/report-fuzz-crash.sh '
                '"$TARGET" "$CRASH" "$LOG"',
                '      # TODO: gh issue create for crashes'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_script_that_only_comments_about_filing_fails(self):
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\n# TODO: gh issue create --title x\necho crashed\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_script_that_is_not_in_the_repository_fails(self):
        """The workflow names a script the checkout does not have."""
        self._targets()
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_script_path_reaching_outside_the_checkout_is_never_read(self):
        """An audited repository's YAML does not get to pick the file.

        Asserted on the reads rather than on the result: the file is
        not there either way, so a check that walked out of the clone
        and found nothing would look exactly like one that refused to.
        """
        requested = []

        class RecordingRepo:
            def read(self, path):
                requested.append(path)
                return None

        for escape in ('tools/../../../../etc/report-fuzz-crash.sh',
                       '../../etc/report-fuzz-crash.sh',
                       '/etc/report-fuzz-crash.sh'):
            content = GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh', escape)
            self.assertFalse(
                ci_workflows.reaches_issue_filing(RecordingRepo(), content),
                escape)
            self.assertEqual([], requested, escape)

    def test_a_reporter_that_splits_into_two_scripts_passes(self):
        """The walker and the filer are allowed to be separate files.

        This is ryll's shape: the workflow names a script that walks
        the crash markers, and that script hands each one to a second
        script that decides what the issue says. Stopping at the first
        script failed a repository for splitting a reporter that the
        criterion asked to be testable in the first place.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\nfor c in "$@"; do\n'
            '  tools/ci/file-fuzz-issue.sh "$c"\ndone\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_sibling_named_through_a_variable_is_followed(self):
        """`${SCRIPT_DIR}/helper.sh` is how a script finds its helper.

        The literal text a pattern can see there begins at the `/`,
        which reads as an absolute path and would be refused. ryll's
        report-fuzz-run.sh defaults its reporter exactly that way.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\nSCRIPT_DIR="$(dirname "$0")"\n'
            'REPORTER="${REPORTER:-${SCRIPT_DIR}/file-fuzz-issue.sh}"\n'
            '"${REPORTER}" "$1"\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_chain_of_scripts_that_never_files_fails(self):
        """Following further must not turn silence into a pass."""
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\ntools/ci/file-fuzz-issue.sh "$1"\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\necho "would have filed"\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_scripts_that_name_each_other_terminate(self):
        """A cycle is a repository's own file naming its own caller."""
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\ntools/ci/file-fuzz-issue.sh "$1"\n')
        self.fixture.write(
            'tools/ci/file-fuzz-issue.sh',
            '#!/bin/bash\ntools/ci/report-fuzz-crash.sh "$1"\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_deeper_than_the_depth_limit_fails(self):
        """The bound is real, so a repository cannot be walked forever."""
        self._targets()
        self.fixture.write('tools/ci/report-fuzz-crash.sh',
                           '#!/bin/bash\ntools/ci/a.sh\n')
        self.fixture.write('tools/ci/a.sh', '#!/bin/bash\ntools/ci/b.sh\n')
        self.fixture.write('tools/ci/b.sh', '#!/bin/bash\ntools/ci/c.sh\n')
        self.fixture.write('tools/ci/c.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_taking_gh_from_a_variable_passes(self):
        """`GH="${GH:-gh}"` is a test seam, not an evasion.

        ryll spells the call that way so that
        tools/test-report-fuzz-failure.sh can stub `gh` and assert on
        what the reporter would have filed. Requiring the literal
        command name fails a repository for making its reporter
        testable, which is what this criterion asked of it.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\nGH="${GH:-gh}"\n'
            '"${GH}" issue create --title x --body-file b\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_prose_about_creating_an_issue_is_not_a_call(self):
        """Only a variable expansion stands in for the command."""
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\necho "somebody should issue create for this"\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_variable_at_the_end_of_a_line_is_not_a_call(self):
        """A command and its sub-commands sit on a single line.

        Whitespace that spans the newline between them would take a
        usage heredoc ending a line in an expansion, and beginning the
        next with the words, for a call -- and so would a `${x:-y}`
        default allowed to run past the line it is written on.
        Asserted against the pattern because each of these shapes
        would otherwise cost a whole check to drive from a fixture,
        and it is the set of them that pins the property.
        """
        for prose in ('echo "$MSG"\nissue create is the plan\n',
                      'echo $FOO\n  issue create would be nice\n',
                      'TMP=$DIR:-fallback\necho "issue create something"\n',
                      'cat <<EOF\nusage: $PROG\nissue create <title>\nEOF\n'):
            self.assertIsNone(
                ci_workflows.FILES_AN_ISSUE_RE.search(prose), prose)
        # The seam the alternative exists for still reads as a call.
        self.assertIsNotNone(ci_workflows.FILES_AN_ISSUE_RE.search(
            'GH="${GH:-gh}"\n"${GH}" issue create --title x\n'))

    def test_the_variable_standing_in_for_the_command_is_an_expansion(self):
        """What that alternative holds, and what it does not.

        It holds that the position is a balanced expansion: `${GH` and
        `$GH}` are not shell and are not calls. It does not hold that
        the expansion is the command -- any expansion sharing the line
        with the words matches, so a usage message naming its own
        program through a variable reads as a call. That is the
        permissive direction the rest of this module takes, and the
        spec page says so; it is asserted here so that a later tighten
        of the pattern is a deliberate change rather than a surprise.
        """
        for unbalanced in ('${GH issue create --title x\n',
                           '$GH} issue create --title x\n'):
            with self.subTest(unbalanced=unbalanced):
                self.assertIsNone(
                    ci_workflows.FILES_AN_ISSUE_RE.search(unbalanced))
        for accepted in ('echo "usage: $PROG issue create <title>"\n',
                         'echo "we should $TOOL issue create later"\n'):
            with self.subTest(accepted=accepted):
                self.assertIsNotNone(
                    ci_workflows.FILES_AN_ISSUE_RE.search(accepted))

    def test_a_caller_reaches_a_reporter_two_scripts_deep(self):
        """The caller side is walked as far as the callee side.

        lane_can_report runs the walk twice, once per side, with a
        visited set each. Every other multi-level test drives the side
        the schedule is on, so a walk that went deep on one side only
        would pass all of them.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\ntools/ci/file-fuzz-issue.sh "$1"\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow(
            'fuzz-nightly.yml',
            "on:\n  schedule:\n    - cron: '0 4 * * *'\n"
            'permissions:\n  issues: write\njobs:\n'
            '  call:\n    uses: ./.github/workflows/fuzz-run.yml\n'
            '  report:\n    needs: [call]\n    steps:\n'
            '      - run: tools/ci/report-fuzz-crash.sh "$TARGET"\n')
        self.fixture.workflow(
            'fuzz-run.yml',
            GOOD_NIGHTLY.replace(
                "  schedule:\n    - cron: '0 4 * * *'", '  workflow_call:')
            .replace('  issues: write\n', '')
            .replace('      - run: tools/ci/report-fuzz-crash.sh '
                     '"$TARGET" "$CRASH" "$LOG"\n',
                     '      - uses: actions/upload-artifact@v4\n'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_reporter_named_under_a_workspace_variable_is_followed(self):
        """`${{ github.workspace }}/tools/ci/x.sh` names a path.

        The directories between the variable and the file are part of
        the reference. Keeping only the basename looks for the
        reporter at the repository root, where it is not, and fails a
        repository for a spelling `run:` blocks use routinely.
        """
        self._targets()
        for rooted in ('${{ github.workspace }}/tools/ci/report-fuzz-crash.sh',
                       '$GITHUB_WORKSPACE/tools/ci/report-fuzz-crash.sh'):
            with self.subTest(rooted=rooted):
                self._reporter()
                self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY.replace(
                    'tools/ci/report-fuzz-crash.sh', rooted))
                self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_reporter_at_the_depth_limit_passes(self):
        """Three scripts from the workflow is inside the bound.

        The limit is only pinned from one side by the test above it: a
        walk that stopped one short would still fail that one, and
        nothing here would notice.
        """
        self._targets()
        self.fixture.write('tools/ci/report-fuzz-crash.sh',
                           '#!/bin/bash\ntools/ci/a.sh\n')
        self.fixture.write('tools/ci/a.sh', '#!/bin/bash\ntools/ci/b.sh\n')
        self.fixture.write('tools/ci/b.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_python_reporter_is_followed_past_the_first_script(self):
        """.py is one of the two extensions, at every depth.

        The shell leg carries the multi-level tests, so a walk that
        only followed .sh past the first script would pass all of
        them.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\npython3 tools/ci/file_fuzz_issue.py "$1"\n')
        self.fixture.write(
            'tools/ci/file_fuzz_issue.py',
            'import subprocess\n'
            "subprocess.run(['gh', 'issue', 'create', '--title', 'x'])\n")
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_reference_from_a_nested_script_cannot_leave_the_checkout(self):
        """The guard holds for the directory-relative resolution too.

        The escape test above drives the workflow, whose references
        are resolved against the repository root. Resolving against a
        referring script's own directory is a second way into the same
        guard, and joining a base onto the reference is exactly the
        step that would defeat it.

        Each case names what it yields rather than asserting inside a
        loop over it. Three of the four yield nothing, so a loop body
        would not run at all, and the whole test would be satisfied by
        a referenced_scripts that yielded nothing for anything -- which
        is a real failure mode for a guard written this way and not one
        a test pinning the guard should be blind to. The positive
        control is here for the same reason.
        """
        cases = (
            # Refused outright: absolute, or climbing from the base.
            ('/etc/x.sh', []),
            ('../../../../etc/x.sh', []),
            # Variable-rooted, but the tail climbs: the sibling reading
            # is not offered for a tail containing `..`, and the two
            # path readings both leave the clone.
            ('"${SCRIPT_DIR}/../../../../etc/x.sh"', []),
            # The base absorbs the climb, so this one stays inside --
            # at a path the repository did name.
            ('tools/../../../etc/x.sh', ['etc/x.sh']),
            # Positive control: the shape the walk exists to follow.
            ('${SCRIPT_DIR}/helper.sh', ['tools/ci/helper.sh', 'helper.sh']),
        )
        for reference, expected in cases:
            with self.subTest(reference=reference):
                self.assertEqual(
                    expected,
                    list(ci_workflows.referenced_scripts(
                        reference, 'tools/ci')))

    def test_a_quoted_expansion_before_the_separator_is_followed(self):
        """`"${SCRIPT_DIR}"/helper.sh` is the same reference.

        Quoting the expansion and leaving the rest of the path outside
        it is as common as quoting the whole path, and `"$(dirname
        "$0")"/helper.sh` computes the same thing inline. Reading the
        single character before the reference finds the quote rather
        than the `}` or `)`, and the reference then resolves to
        nothing at all -- so a repository that split its reporter the
        way this criterion recommends would fail the check.
        """
        for spelling in ('"${SCRIPT_DIR}"/helper.sh "$1"',
                         "'${SCRIPT_DIR}'/helper.sh",
                         '"$(dirname "$0")"/helper.sh'):
            with self.subTest(spelling=spelling):
                self.assertEqual(
                    ['tools/ci/helper.sh', 'helper.sh'],
                    list(ci_workflows.referenced_scripts(
                        spelling, 'tools/ci')))
        # A quote does not make an absolute path relative.
        self.assertEqual(
            [], list(ci_workflows.referenced_scripts(
                'echo "/etc/x.sh"', 'tools/ci')))

    def test_a_quoted_expansion_reaches_the_reporter(self):
        """The same spelling, driven through the check."""
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\nSCRIPT_DIR="$(dirname "$0")"\n'
            '"${SCRIPT_DIR}"/file-fuzz-issue.sh "$1"\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_variable_rooted_tail_with_directories_names_no_sibling(self):
        """A tail that names directories means them.

        The sibling reading exists because a script computing a
        directory is nearly always computing its own, which is only
        the case where nothing follows the variable but a file name.
        Offering the basename for a tail that names directories --
        whether it climbs out of the referring file's directory or
        descends past it -- fabricates a path the repository never
        named, and can hand the walk an unrelated file of the right
        name and turn a repository that files nothing into a pass.
        """
        for reference, expected in (
                ('"${TOOLS}/../shared/report.sh"',
                 ['tools/shared/report.sh']),
                ('"${SCRIPT_DIR}/sub/dir/report.sh"',
                 ['tools/ci/sub/dir/report.sh', 'sub/dir/report.sh']),
                # Nothing but a file name after the variable, so the
                # sibling is what was meant.
                ('${SCRIPT_DIR}/report.sh',
                 ['tools/ci/report.sh', 'report.sh'])):
            with self.subTest(reference=reference):
                self.assertEqual(
                    expected,
                    list(ci_workflows.referenced_scripts(
                        reference, 'tools/ci')))

    def test_a_bare_sibling_is_resolved_against_its_own_directory(self):
        """`helper.sh "$1"` inside tools/ci means tools/ci/helper.sh.

        The reading relative to the repository root is offered too,
        because a script run from the root may well name a path from
        there, but the sibling is the one a script writing a bare name
        means.
        """
        self.assertEqual(
            ['tools/ci/helper.sh', 'helper.sh'],
            list(ci_workflows.referenced_scripts('helper.sh "$1"',
                                                 'tools/ci')))

    def test_filing_the_issue_with_an_action_passes(self):
        """`gh issue create` is the fleet's spelling, not the criterion."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                '      - run: tools/ci/report-fuzz-crash.sh '
                '"$TARGET" "$CRASH" "$LOG"',
                '      - uses: peter-evans/create-issue-from-file@v5'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_filing_the_issue_through_the_rest_api_passes(self):
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"',
                'gh api repos/${{ github.repository }}/issues -f title=crash'))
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

    def test_a_reporter_on_the_scheduling_caller_passes(self):
        """The callee may fuzz and upload while the caller files."""
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz-nightly.yml',
            "on:\n  schedule:\n    - cron: '0 4 * * *'\n"
            'permissions:\n  issues: write\njobs:\n'
            '  call:\n    uses: ./.github/workflows/fuzz-run.yml\n'
            '  report:\n    needs: [call]\n    steps:\n'
            '      - run: tools/ci/report-fuzz-crash.sh "$TARGET"\n')
        self.fixture.workflow(
            'fuzz-run.yml',
            GOOD_NIGHTLY.replace(
                "  schedule:\n    - cron: '0 4 * * *'", '  workflow_call:')
            .replace('  issues: write\n', '')
            .replace('      - run: tools/ci/report-fuzz-crash.sh '
                     '"$TARGET" "$CRASH" "$LOG"\n',
                     '      - uses: actions/upload-artifact@v4\n'))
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

    def test_a_reporter_in_a_trailing_yaml_comment_fails(self):
        """A TODO on the end of a line describes filing, not filing."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                '      - run: tools/ci/report-fuzz-crash.sh '
                '"$TARGET" "$CRASH" "$LOG"',
                '      - run: echo crashed  # TODO: gh issue create for this'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_script_commenting_about_filing_inline_fails(self):
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\necho crashed  # TODO: gh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_hash_glued_to_a_word_is_not_a_comment(self):
        """`${#crashes[@]}` is how a bash reporter counts what it found.

        A `#` opens a comment only where it follows whitespace. Cut on
        every `#` instead and the filing call that follows a length
        expansion on the same line disappears, which fails a reporter
        that works.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\n'
            '[ ${#CRASHES[@]} -gt 0 ] && gh issue create --title crash\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_hash_inside_a_quoted_argument_is_not_a_comment(self):
        """Stripping trailing comments must not eat the command itself."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"',
                'echo "see # below" && gh issue create --title crash'))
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

    def test_a_python_reporter_script_counts(self):
        """The reporter belongs in a script; the language is not the point.

        Both spellings a Python reporter reaches for: `gh` through
        subprocess as an argv list, where the sub-commands are
        separated by quotes and commas rather than spaces, and a
        client library's own call.
        """
        for body in (
                'import subprocess\n'
                "subprocess.run(['gh', 'issue', 'create', '--title', 'x'])\n",
                'from github import Github\n'
                "Github().get_repo(name).create_issue(title='crash')\n"):
            with self.subTest(body=body.splitlines()[0]):
                self.setUp()
                self._targets()
                self.fixture.write('tools/ci/report-fuzz-crash.py', body)
                self.fixture.workflow(
                    'fuzz.yml',
                    GOOD_NIGHTLY.replace('report-fuzz-crash.sh',
                                         'report-fuzz-crash.py'))
                self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_second_scheduled_lane_that_cannot_report_fails(self):
        """Every scheduled lane is held to this, not one of them.

        Nothing in a workflow file separates a silent crash campaign
        from a corpus-minimisation lane with nothing to say, and the
        permissive reading loses exactly the crash this criterion
        exists to surface. An `any()` over the lanes would pass the
        rest of this suite.
        """
        self._targets()
        self._reporter()
        self.fixture.workflow('coverage-fuzz.yml', GOOD_NIGHTLY)
        self.fixture.workflow(
            'fuzz-min.yml',
            "on:\n  schedule:\n    - cron: '0 5 * * *'\njobs:\n  min:\n"
            '    steps:\n      - run: cargo fuzz cmin $TARGET\n')
        result = self.assert_fail(self.check(has_workflows_dir=True),
                                  containing='cannot file an issue')
        self.assertIn('fuzz-min.yml', result['details'])
        self.assertNotIn('coverage-fuzz.yml', result['details'])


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


class PreCommitNodeVersionTest(CheckTestCase):
    """Tests PreCommitNodeVersion against config and manifest fixtures."""

    check_class = ci_workflows.PreCommitNodeVersion

    # cloudgood's markdownlint hook before it was pinned: a local Node
    # hook with no language_version, which reached nodeenv's newest
    # release on every runner without a system Node.
    LOCAL_NODE = ('repos:\n'
                  '  - repo: local\n'
                  '    hooks:\n'
                  '      - id: markdownlint-cli2\n'
                  '        name: markdownlint-cli2\n'
                  '        entry: markdownlint-cli2\n'
                  '        language: node\n'
                  '{version}'
                  '        additional_dependencies: [markdownlint-cli2@0.24.0]\n')

    def local_node(self, version_line='', top=''):
        self.fixture.write('.pre-commit-config.yaml', top + self.LOCAL_NODE.format(version=version_line))

    def remote(self, hooks, top='', source='https://github.com/example/hooks', rev='v1.0.0'):
        """Write a config with one remote entry holding `hooks`, raw hook lines."""
        self.fixture.write('.pre-commit-config.yaml',
                           f'{top}repos:\n'
                           f'  - repo: {source}\n'
                           f'    rev: {rev}\n'
                           f'    hooks:\n{hooks}')

    @staticmethod
    def manifest(text, owner='example', name='hooks', rev='v1.0.0'):
        """A FakeGitHub serving `text` as owner/name's manifest at rev."""
        key = f'api repos/{owner}/{name}/contents/.pre-commit-hooks.yaml?ref={rev} --jq .content'
        return FakeGitHub({key: CompletedCommand(stdout=base64.b64encode(text.encode()).decode() + '\n')})

    NODE_MANIFEST = ('- id: prettier\n'
                     '  name: prettier\n'
                     '  entry: prettier --write\n'
                     '  language: node\n')

    def test_not_applicable_without_a_config(self):
        self.assert_skip(self.check(), containing='No .pre-commit-config.yaml')

    def test_not_applicable_without_a_node_hook(self):
        self.fixture.write('.pre-commit-config.yaml',
                           'repos:\n'
                           '  - repo: local\n'
                           '    hooks:\n'
                           '      - id: flake8\n'
                           '        language: python\n'
                           '  - repo: meta\n'
                           '    hooks:\n'
                           '      - id: check-hooks-apply\n')
        # Exactly: a meta hook is pre-commit's own, so it is not named as unmeasured either.
        self.assertEqual(self.assert_skip(self.check())['details'], 'No pre-commit hook is built with Node')

    def test_local_node_hook_without_a_version_fails(self):
        self.local_node()
        self.assert_fail(self.check(), containing='markdownlint-cli2 (default)')

    def test_local_node_hook_on_latest_fails(self):
        self.local_node('        language_version: latest\n')
        self.assert_fail(self.check(), containing='markdownlint-cli2 (latest)')

    def test_local_node_hook_pinned_passes(self):
        for version in ('lts', '22.11.0', "'20.18.1'", 'system'):
            with self.subTest(version=version):
                self.local_node(f'        language_version: {version}\n')
                result = self.assert_pass(self.check())
                self.assertIn(f'markdownlint-cli2 ({version.strip(chr(39))})', result['details'])

    def test_default_language_version_pins_an_unversioned_hook(self):
        self.local_node(top='default_language_version:\n  python: python3\n  node: lts\n\n')
        self.assert_pass(self.check())

    def test_default_language_version_latest_fails(self):
        self.local_node(top='default_language_version:\n  node: latest\n\n')
        self.assert_fail(self.check(), containing='markdownlint-cli2 (latest)')

    def test_default_language_version_default_fails(self):
        self.local_node(top='default_language_version:\n  node: default\n\n')
        self.assert_fail(self.check(), containing='markdownlint-cli2 (default)')

    def test_default_language_version_for_another_language_does_not_pin_node(self):
        self.local_node(top='default_language_version:\n  python: python3.12\n\n')
        self.assert_fail(self.check(), containing='markdownlint-cli2 (default)')

    def test_a_hooks_own_version_beats_default_language_version(self):
        self.local_node('        language_version: lts\n', top='default_language_version:\n  node: latest\n\n')
        self.assert_pass(self.check())

    def test_an_explicit_default_falls_through_to_default_language_version(self):
        self.local_node('        language_version: default\n', top='default_language_version:\n  node: lts\n\n')
        self.assert_pass(self.check())

    def test_a_comment_after_default_language_version_still_pins(self):
        self.local_node(top='default_language_version:  # pinned for nodeenv\n  node: lts\n\n')
        self.assert_pass(self.check())

    def test_a_comment_as_the_hooks_version_leaves_it_unpinned(self):
        self.local_node('        language_version:  # todo\n')
        self.assert_fail(self.check(), containing='markdownlint-cli2 (default)')

    def test_flow_default_language_version_pins(self):
        self.local_node(top='default_language_version: {python: python3, node: lts}  # one line\n\n')
        self.assert_pass(self.check())

    def test_flow_default_language_version_latest_fails(self):
        self.local_node(top='default_language_version: {node: latest}\n\n')
        self.assert_fail(self.check(), containing='markdownlint-cli2 (latest)')

    def test_unreadable_default_language_version_is_a_tool_failure(self):
        for value in ('{node: [lts]}', 'node', '{node}'):
            with self.subTest(value=value):
                self.local_node(top=f'default_language_version: {value}\n\n')
                self.assert_tool_failure(self.check, containing='Could not read default_language_version')

    def test_language_version_text_inside_args_is_not_the_hooks(self):
        self.local_node('        args:\n          - language_version: lts\n')
        self.assert_fail(self.check(), containing='markdownlint-cli2 (default)')

    def test_remote_node_hook_without_a_version_fails(self):
        self.remote('      - id: prettier\n')
        self.assert_fail(self.check(github=self.manifest(self.NODE_MANIFEST)), containing='prettier (default)')

    def test_remote_hook_pinned_by_its_manifest_passes(self):
        """renovatebot/pre-commit-hooks' shape: the manifest itself says lts."""
        self.remote('      - id: prettier\n')
        github = self.manifest(self.NODE_MANIFEST + '  language_version: lts\n')
        self.assert_pass(self.check(github=github))

    def test_manifest_version_beats_default_language_version(self):
        """pre-commit consults default_language_version only when the hook left it at default."""
        self.remote('      - id: prettier\n', top='default_language_version:\n  node: latest\n\n')
        github = self.manifest(self.NODE_MANIFEST + '  language_version: lts\n')
        self.assert_pass(self.check(github=github))

    def test_default_language_version_pins_a_remote_hook(self):
        self.remote('      - id: prettier\n', top='default_language_version:\n  node: lts\n\n')
        self.assert_pass(self.check(github=self.manifest(self.NODE_MANIFEST)))

    def test_config_version_beats_the_manifest(self):
        self.remote('      - id: prettier\n        language_version: latest\n')
        github = self.manifest(self.NODE_MANIFEST + '  language_version: lts\n')
        self.assert_fail(self.check(github=github), containing='prettier (latest)')

    def test_an_explicit_default_beats_the_manifest_version(self):
        """The config's keys replace the manifest's, `default` included."""
        self.remote('      - id: prettier\n        language_version: default\n')
        github = self.manifest(self.NODE_MANIFEST + '  language_version: lts\n')
        self.assert_fail(self.check(github=github), containing='prettier (default)')

    def test_an_empty_manifest_version_leaves_the_hook_unpinned(self):
        self.remote('      - id: prettier\n')
        github = self.manifest(self.NODE_MANIFEST + '  language_version:\n')
        self.assert_fail(self.check(github=github), containing='prettier (default)')

    def test_remote_python_hook_is_not_applicable(self):
        self.remote('      - id: skillsaw\n')
        github = self.manifest('- id: skillsaw\n  name: skillsaw\n  entry: skillsaw lint\n  language: python\n')
        self.assert_skip(self.check(github=github))

    def test_config_language_override_needs_no_manifest(self):
        """A hook the config moves off Node is settled without asking GitHub."""
        self.remote('      - id: prettier\n        language: system\n')
        github = FakeGitHub()
        self.assert_skip(self.check(github=github))
        self.assertEqual(github.calls, [])

    def test_config_language_and_version_need_no_manifest(self):
        self.remote('      - id: prettier\n        language: node\n        language_version: lts\n')
        github = FakeGitHub()
        self.assert_pass(self.check(github=github))
        self.assertEqual(github.calls, [])

    def test_config_language_node_still_reads_the_manifest_version(self):
        self.remote('      - id: prettier\n        language: node\n')
        github = self.manifest(self.NODE_MANIFEST + '  language_version: lts\n')
        self.assert_pass(self.check(github=github))

    def test_config_language_beats_the_manifest(self):
        self.remote('      - id: prettier\n        language: node\n')
        github = self.manifest('- id: prettier\n  name: prettier\n  entry: prettier\n  language: system\n')
        self.assert_fail(self.check(github=github), containing='prettier (default)')

    def test_config_version_with_manifest_language(self):
        """A version in the config still needs the manifest to say the hook is Node."""
        self.remote('      - id: prettier\n        language_version: latest\n')
        self.assert_fail(self.check(github=self.manifest(self.NODE_MANIFEST)), containing='prettier (latest)')

    def test_manifest_is_fetched_once_per_repository_and_rev(self):
        self.remote('      - id: prettier\n      - id: prettier-again\n')
        github = self.manifest(self.NODE_MANIFEST + '- id: prettier-again\n  language: node\n')
        self.assert_fail(self.check(github=github), containing='prettier-again (default)')
        self.assertEqual(len(github.calls), 1)

    def test_rev_is_quoted_into_the_path(self):
        self.remote('      - id: prettier\n', rev='release/1.0')
        github = self.manifest(self.NODE_MANIFEST, rev='release%2F1.0')
        self.assert_fail(self.check(github=github))

    def test_ssh_and_dot_git_sources_are_read(self):
        for source in ('git@github.com:example/hooks.git', 'https://github.com/example/hooks.git/'):
            with self.subTest(source=source):
                self.remote('      - id: prettier\n', source=source)
                self.assert_fail(self.check(github=self.manifest(self.NODE_MANIFEST)))

    def test_github_not_answering_is_a_tool_failure(self):
        self.remote('      - id: prettier\n')
        self.assert_tool_failure(lambda: self.check(github=FakeGitHub()), containing='example/hooks at v1.0.0')

    def test_undecodable_manifest_is_a_tool_failure(self):
        self.remote('      - id: prettier\n')
        key = 'api repos/example/hooks/contents/.pre-commit-hooks.yaml?ref=v1.0.0 --jq .content'
        github = FakeGitHub({key: CompletedCommand(stdout='not base64!')})
        self.assert_tool_failure(lambda: self.check(github=github), containing='Could not decode')

    def test_hook_on_another_host_is_not_measured(self):
        self.remote('      - id: prettier\n', source='https://gitlab.com/example/hooks')
        github = FakeGitHub()
        self.assert_skip(self.check(github=github),
                         containing='not measured: prettier (https://gitlab.com/example/hooks)')
        self.assertEqual(github.calls, [])

    def test_remote_hook_without_a_rev_is_not_measured(self):
        self.fixture.write('.pre-commit-config.yaml',
                           'repos:\n'
                           '  - repo: https://github.com/example/hooks\n'
                           '    hooks:\n'
                           '      - id: prettier\n')
        self.assert_skip(self.check(), containing='not measured: prettier')

    def test_hook_missing_from_its_manifest_is_not_measured(self):
        self.remote('      - id: nonesuch\n')
        self.assert_skip(self.check(github=self.manifest(self.NODE_MANIFEST)), containing='nonesuch (not in')

    def test_unmeasured_hooks_are_named_beside_a_verdict(self):
        self.fixture.write('.pre-commit-config.yaml',
                           self.LOCAL_NODE.format(version='        language_version: lts\n')
                           + '  - repo: https://gitlab.com/example/hooks\n'
                           '    rev: v1\n'
                           '    hooks:\n'
                           '      - id: elsewhere\n')
        result = self.assert_pass(self.check())
        self.assertIn('not measured: elsewhere', result['details'])
        self.fixture.write('.pre-commit-config.yaml',
                           self.LOCAL_NODE.format(version='')
                           + '  - repo: https://gitlab.com/example/hooks\n'
                           '    rev: v1\n'
                           '    hooks:\n'
                           '      - id: elsewhere\n')
        self.assert_fail(self.check(), containing='not measured: elsewhere')

    def test_only_unpinned_hooks_are_named_in_a_failure(self):
        self.fixture.write('.pre-commit-config.yaml',
                           'repos:\n'
                           '  - repo: local\n'
                           '    hooks:\n'
                           '      - id: pinned\n'
                           '        language: node\n'
                           '        language_version: lts\n'
                           '      - id: unpinned\n'
                           '        language: node\n')
        result = self.assert_fail(self.check())
        self.assertEqual(result['findings'], ['unpinned (default)'])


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


#: The fork guard, in the two operand orders a contributor may write it.
#: GitHub evaluates them identically, so a reader that knows only one
#: reports a guarded job as unguarded.
FORK_GUARD = 'github.event.pull_request.head.repo.full_name == github.repository'
FORK_GUARD_REVERSED = 'github.repository == github.event.pull_request.head.repo.full_name'

#: A runner the fleet writes, one GitHub supplies, and the fleet label
#: whose text contains a GitHub image name. The third is the shape the
#: complement test has to get right: `ubuntu-22-04` is one of this
#: fleet's own pools, and a substring reading of it drops the job out
#: of the measured population altogether.
FLEET_RUNNER = '[self-hosted, static]'
HOSTED_RUNNER = 'ubuntu-latest'
OVERLAPPING_RUNNER = '[self-hosted, ubuntu-22-04, s]'
BOUND_RUNNER = '[bound-debian-13, bound-xl, bind-${{ github.run_id }}]'

#: Each fork event in all three spellings a workflow may declare it in.
#: They are listed per event rather than once, because
#: `pull_request_target` is a different key and not a longer spelling of
#: `pull_request`: a fixture exercising one event proves nothing about
#: the other.
PULL_REQUEST_SPELLINGS = (
    'on:\n  pull_request:\n    branches: [develop]\n',
    'on: [pull_request]\n',
    'on: pull_request\n',
)
PULL_REQUEST_TARGET_SPELLINGS = (
    'on:\n  pull_request_target:\n    branches: [develop]\n',
    'on: [pull_request_target]\n',
    'on: pull_request_target\n',
)
ON_PULL_REQUEST = PULL_REQUEST_SPELLINGS[0]
ON_PULL_REQUEST_TARGET = PULL_REQUEST_TARGET_SPELLINGS[0]
ON_PUSH = 'on:\n  push:\n    branches: [develop]\n'
ON_WORKFLOW_CALL = 'on:\n  workflow_call:\n'

#: A step that puts the fork's own commit in the working tree, and one
#: that reads it as data while running base-branch tooling. The second
#: is the fork-safe lane: it is what gives a fork a CI signal at all
#: where every `pull_request` lane skips, so a criterion that reads it
#: as a finding forbids the arrangement the posture depends on.
HEAD_CHECKOUT_STEPS = [
    '      - uses: actions/checkout@v5',
    '        with:',
    '          ref: ${{ github.event.pull_request.head.sha }}',
]
DATA_ONLY_STEPS = [
    '      - uses: actions/checkout@v5',
    '      - run: |',
    '          git fetch origin "+refs/pull/${{ github.event.pull_request.number }}/head"',
    '          git diff --name-only HEAD..FETCH_HEAD',
]

#: A sha the corpus is surveyed at. Nothing reads it but the record.
CORPUS_SHA = 'f' * 40

fork_lane_survey = load_tool()


def fork_job(name='build', runs_on=FLEET_RUNNER, condition=None, steps=None,
             uses=None, allowlisted=False):
    """One job block, written the way the fleet writes them."""
    lines = [f'  {name}:']
    if condition is not None:
        lines.append(f'    if: {condition}')
    if uses is not None:
        lines.append(f'    uses: {uses}')
        return '\n'.join(lines) + '\n'
    marker = '  # audit-ok: fork-guards -- reads its file list from the API' if allowlisted else ''
    lines.append(f'    runs-on: {runs_on}{marker}')
    lines.append('    steps:')
    lines.extend(steps if steps is not None else ['      - run: make test'])
    return '\n'.join(lines) + '\n'


def fork_workflow(triggers=ON_PULL_REQUEST, jobs=None):
    """A workflow file: an `on:` section as written, and a `jobs:` block."""
    return f'name: Fixture\n\n{triggers}\njobs:\n{fork_job() if jobs is None else jobs}'


def raw_job(*lines, name='build'):
    """A job block written line by line, for the shapes `fork_job` cannot spell."""
    return '\n'.join([f'  {name}:'] + list(lines)) + '\n'


def head_job(*step_lines):
    """A self-hosted job whose steps are the lines given."""
    return raw_job('    runs-on: [self-hosted, static]', '    steps:', *step_lines)


PRT_CALL = ('    uses: org/shared/.github/workflows/lane.yml@main\n'
            '    with:\n'
            '      ref: ${{ github.event.pull_request.head.sha }}')

#: The corpus both readings of reachability are held to. A repository is
#: a mapping of workflow name to content, and each entry is a shape that
#: changes a verdict: a trigger spelling, a label that reads as a GitHub
#: image name, a `workflow_call` edge whose caller's guard decides the
#: callee, a `pull_request_target` lane of each kind. Two readings of one
#: question in one repository is the drift the corpus exists to stop, so
#: new shapes belong here rather than in a fixture only one of them sees.
FORK_LANE_CORPUS = {
    'an unguarded pull_request lane on a fleet runner': {
        'ci.yml': fork_workflow(),
    },
    'a guarded pull_request lane': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=FORK_GUARD)),
    },
    'a pull_request lane guarded the other way round': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=FORK_GUARD_REVERSED)),
    },
    'a lane no fork event reaches': {
        'release.yml': fork_workflow(triggers=ON_PUSH),
    },
    'a job pinned to an event a fork cannot raise': {
        'ci.yml': fork_workflow(jobs=fork_job(condition="github.event_name == 'push'")),
    },
    'a fleet label whose text contains a GitHub image name': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on=OVERLAPPING_RUNNER)),
    },
    'a GitHub-hosted lane': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on=HOSTED_RUNNER)),
    },
    'a bound runner': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on=BOUND_RUNNER)),
    },
    'a pull_request written as a flow sequence': {
        'ci.yml': fork_workflow(triggers=PULL_REQUEST_SPELLINGS[1]),
    },
    'a pull_request written as a bare scalar': {
        'ci.yml': fork_workflow(triggers=PULL_REQUEST_SPELLINGS[2]),
    },
    'a pull_request_target written as a flow sequence': {
        'ci.yml': fork_workflow(triggers=PULL_REQUEST_TARGET_SPELLINGS[1]),
    },
    'a pull_request_target written as a bare scalar': {
        'ci.yml': fork_workflow(triggers=PULL_REQUEST_TARGET_SPELLINGS[2]),
    },
    'a data-only pull_request_target lane': {
        'fork-safe.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET,
                                       jobs=fork_job(steps=DATA_ONLY_STEPS)),
    },
    'a pull_request_target lane that checks out the head': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET,
                                      jobs=fork_job(steps=HEAD_CHECKOUT_STEPS)),
    },
    'a workflow_call callee behind an unguarded caller': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', uses='./.github/workflows/tests.yml')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'a pull_request_target lane on a GitHub-hosted runner that checks out the head': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET,
                                      jobs=fork_job(runs_on='ubuntu-latest', steps=HEAD_CHECKOUT_STEPS)),
    },
    'a workflow_call callee two hops behind an unguarded caller': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', uses='./.github/workflows/tests.yml')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL,
                                   jobs=fork_job(name='call', uses='./.github/workflows/leaf.yml')),
        'leaf.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'a workflow_call callee behind a guarded caller': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', condition=FORK_GUARD,
                                              uses='./.github/workflows/tests.yml')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'a workflow_call callee reached both ways': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', condition=FORK_GUARD,
                                              uses='./.github/workflows/tests.yml')),
        'nightly.yml': fork_workflow(
            jobs=fork_job(name='call', uses='./.github/workflows/tests.yml')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'an allowlisted unguarded lane': {
        'ci.yml': fork_workflow(jobs=fork_job(allowlisted=True)),
    },
    # The shapes below are the ones a stricter reader of the same workflows
    # accepts, one per construct: each `runs-on:` form, each way an `if:`
    # can carry the fork guard without deciding anything, and each way a
    # `pull_request_target` job can put the head in its tree.
    'a runs-on written as a block sequence': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on:', '      - self-hosted', '      - static',
            '    steps:', '      - run: make test')),
    },
    'a runs-on written as one comma-separated string': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on='self-hosted, static')),
    },
    'a runs-on resolved through a matrix list': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on: ${{ matrix.runner }}', '    strategy:', '      matrix:',
            '        runner: [self-hosted, ubuntu-latest]', '    steps:', '      - run: make test')),
    },
    'a runs-on resolved through a matrix include': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on: ${{ matrix.runner }}', '    strategy:', '      matrix:', '        include:',
            '          - runner: [self-hosted, static]', '    steps:', '      - run: make test')),
    },
    'a runs-on written as a group and labels mapping': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on:', '      group: fleet', '      labels: [self-hosted, static]',
            '    steps:', '      - run: make test')),
    },
    'a runs-on written as a group with no labels': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on:', '      group: fleet', '    steps:', '      - run: make test')),
    },
    'a runs-on that is an empty list': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on='[]')),
    },
    'a runs-on written as a flow mapping': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on='{group: fleet}')),
    },
    'a runs-on that is an expression nothing resolves': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on='${{ inputs.runner }}')),
    },
    'a pull_request written as a flow mapping': {
        'ci.yml': fork_workflow(triggers='on: {pull_request: {}}\n'),
    },
    'a pull_request among other events in a flow sequence': {
        'ci.yml': fork_workflow(triggers='on: [push, pull_request]\n'),
    },
    'a guard reached only through an event-name arm under pull_request': {
        'ci.yml': fork_workflow(jobs=fork_job(
            condition=f"github.event_name != 'pull_request' || {FORK_GUARD}")),
    },
    'a guard reached only through an event-name arm under pull_request_target': {
        'ci.yml': fork_workflow(
            triggers=ON_PULL_REQUEST_TARGET,
            jobs=fork_job(condition=f"github.event_name != 'pull_request' || {FORK_GUARD}")),
    },
    'a guard that is one arm of an or with an unrelated test': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=f"inputs.force || {FORK_GUARD}")),
    },
    'a guard anded with another test': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=f"{FORK_GUARD} && !cancelled()")),
    },
    'a guard inside brackets after a function call': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=f"always() && ({FORK_GUARD})")),
    },
    'a guard written inside an expression wrapper': {
        'ci.yml': fork_workflow(jobs=fork_job(condition='${{ ' + FORK_GUARD + ' }}')),
    },
    'a guard split across lines by a folded scalar': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    if: >-', '      github.event.pull_request.head.repo.full_name', '      == github.repository',
            '    runs-on: [self-hosted, static]', '    steps:', '      - run: make test')),
    },
    'a job pinned to several events a fork cannot raise': {
        'ci.yml': fork_workflow(jobs=fork_job(
            condition="github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'")),
    },
    'a job whose event test is negated': {
        'ci.yml': fork_workflow(jobs=fork_job(condition="github.event_name != 'push'")),
    },
    'a job pinned to an event beside a test that is not an event': {
        'ci.yml': fork_workflow(jobs=fork_job(condition="github.event_name == 'push' || inputs.dry_run == false")),
    },
    'a workflow_call callee named with a ref': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', uses='./.github/workflows/tests.yml@main')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'a workflow_call callee in another repository': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', uses='org/shared/.github/workflows/tests.yml@main')),
    },
    'a pull_request_target lane that checks out the fork repository by name': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - uses: actions/checkout@v5', '        with:',
            '          repository: ${{ github.event.pull_request.head.repo.full_name }}')),
    },
    'a pull_request_target lane that hands the head to a checkout through env': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - uses: actions/checkout@v5', '        env:', '          TARGET: ${{ github.head_ref }}')),
    },
    'a pull_request_target lane that checks out the merge commit': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - uses: actions/checkout@v5', '        with:',
            '          ref: ${{ github.event.pull_request.merge_commit_sha }}')),
    },
    'a pull_request_target lane that checks out refs/pull': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - uses: actions/checkout@v5', '        with:',
            '          ref: refs/pull/${{ github.event.number }}/merge')),
    },
    'a pull_request_target lane that hands the head to a reusable workflow': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=raw_job(PRT_CALL)),
    },
    'a pull_request_target lane that runs gh pr checkout with the number': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: gh pr checkout ${{ github.event.pull_request.number }}')),
    },
    'a pull_request_target lane that runs gh pr checkout with no head reference': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: gh pr checkout 123')),
    },
    'a pull_request_target lane that checks out the head ref in a script': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: git checkout ${{ github.head_ref }}')),
    },
    'a pull_request_target lane that adds a worktree at FETCH_HEAD': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: git worktree add ../head FETCH_HEAD')),
    },
    'a pull_request_target lane that applies the fetched head': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: git diff HEAD..FETCH_HEAD | git apply')),
    },
    'a pull_request_target lane that restores files from the fetched head': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: git restore --source=FETCH_HEAD .')),
    },
}


class ForkGuardsTest(CheckTestCase):
    """A repository declares how it handles fork pull requests, and keeps it.

    The criterion measures a posture rather than a guard, so the cases
    here come in pairs: the same workflows pass under one declaration
    and fail under another. What fails outright is a repository that
    has not written a posture down, which is why every way
    `.github/fork-posture.json` can fail to say something readable is
    exercised as a verdict with a reason and never as a traceback --
    the file is the audited repository's own, and a check error would
    park a fixable problem in a column nobody sweeps.
    """

    check_class = ci_workflows.ForkGuards

    PROSE = (
        '# CI\n\n'
        '## Fork pull requests\n\n'
        'Fork pull requests do not run any of the checking lanes.\n')
    DOCUMENTED = 'docs/ci.md#fork-pull-requests'

    def declare(self, posture='guards', documented=None):
        return json.dumps({'posture': posture,
                           'documented': self.DOCUMENTED if documented is None else documented})

    def run_check(self, workflows_mapping, declared=None, prose=None, **props):
        """Run the criterion over a repository described in full.

        `declared` is the literal `.github/fork-posture.json` text, or
        None for a repository that carries no declaration at all; the
        malformed cases need the text rather than a mapping, and the
        absent case needs to be spellable.
        """
        self.fixture.workflows(workflows_mapping)
        self.fixture.write_all({
            ci_workflows.FORK_POSTURE_FILE: declared,
            'docs/ci.md': self.PROSE if prose is None else prose,
        })
        props.setdefault('has_workflows_dir', True)
        return self.check(**props)

    def assert_finding(self, result, containing):
        """A `fail` whose per-job findings name this, not its one-line summary.

        The summary counts the lanes that do not match the declaration;
        which lane and why is the findings list, and that is the half a
        maintainer acts on.
        """
        self.assert_fail(result)
        self.assertTrue(any(containing in finding for finding in result['findings']),
                        result['findings'])
        return result

    def lanes(self, runs_on=FLEET_RUNNER, triggers=ON_PULL_REQUEST, **kwargs):
        """One workflow with a single job, the shape most cases need."""
        return {'ci.yml': fork_workflow(triggers=triggers,
                                        jobs=fork_job(runs_on=runs_on, **kwargs))}

    # Each posture, satisfied and not.

    def test_approval_passes_with_unguarded_self_hosted_lanes(self):
        # Not leniency: the gate stands in front of every job rather
        # than inside each of them, so a per-job guard adds nothing a
        # maintainer has not already had to decide.
        result = self.run_check(self.lanes(), self.declare('approval'))
        self.assert_pass(result)
        self.assertIn('1 fork-reachable job(s) this criterion measures match it',
                      result['details'])

    def test_approval_fails_on_a_lane_no_approval_gate_holds(self):
        # The one coverage requirement an approval posture still has:
        # `pull_request_target` is created and runs with no approval
        # prompt, so the gate the posture rests on never sees it.
        result = self.run_check(
            self.lanes(triggers=ON_PULL_REQUEST_TARGET, steps=HEAD_CHECKOUT_STEPS),
            self.declare('approval'))
        self.assert_fail(result, containing='declares posture "approval"')
        self.assertEqual(1, len(result['findings']))

    def test_guards_passes_when_every_fork_reachable_lane_is_guarded(self):
        self.assert_pass(self.run_check(self.lanes(condition=FORK_GUARD),
                                        self.declare('guards')))

    def test_guards_fails_on_an_unguarded_self_hosted_lane(self):
        result = self.run_check(self.lanes(), self.declare('guards'))
        self.assert_fail(result, containing='declares posture "guards"')
        self.assertEqual(['ci.yml: job build runs on [self-hosted, static] for a fork pull '
                          'request with no guard and no "audit-ok: fork-guards" marker'],
                         result['findings'])

    def test_guards_passes_on_an_allowlisted_lane(self):
        # A deliberately unguarded self-hosted job is a real shape, not
        # a loophole: `actions`' check_paths has no checkout step at all.
        self.assert_pass(self.run_check(self.lanes(allowlisted=True),
                                        self.declare('guards')))

    def test_both_is_held_to_the_guard_coverage_as_well(self):
        unguarded = self.run_check(self.lanes(), self.declare('both'))
        self.assert_fail(unguarded, containing='declares posture "both"')
        self.fresh_fixture()
        self.assert_pass(self.run_check(self.lanes(condition=FORK_GUARD), self.declare('both')))

    # Out of scope, and which of the two reasons it is.

    def test_a_repository_with_no_self_hosted_job_is_not_applicable(self):
        result = self.run_check(self.lanes(runs_on=HOSTED_RUNNER), self.declare())
        self.assert_skip(result, containing='No self-hosted job in any workflow')
        self.assertTrue(result['details'].strip())

    def test_a_self_hosted_job_no_fork_event_reaches_is_not_applicable(self):
        # "Nothing to guard here" and "not measured" read the same on a
        # compliance page unless the skip says which, and an omitted
        # check renders as `unknown` rather than as either.
        result = self.run_check(self.lanes(triggers=ON_PUSH), self.declare())
        self.assert_skip(result, containing='No self-hosted job a fork pull request reaches')
        self.assertTrue(result['details'].strip())

    def test_a_repository_with_no_workflows_directory_is_not_applicable(self):
        self.assert_skip(self.check(has_workflows_dir=False),
                         containing='No .github/workflows/ directory')

    # Every way the declaration can fail to say something readable.

    def test_every_declaration_failure_mode_is_a_finding_and_not_a_traceback(self):
        """The specification's table of failure modes, asserted row by row.

        Each is a `fail` whose reason names what was not found, because
        a pull request in the audited repository can fix any of them.
        """
        cases = [
            ('no declaration at all', None, 'there is no .github/fork-posture.json'),
            ('a file that is not JSON', '{"posture": "guards",',
             'does not parse as JSON'),
            ('JSON that is not an object', '["guards"]',
             'holds a list rather than an object'),
            ('no posture key', json.dumps({'documented': self.DOCUMENTED}),
             'declares no "posture" string'),
            ('a posture that is not a string',
             json.dumps({'posture': 3, 'documented': self.DOCUMENTED}),
             'declares no "posture" string'),
            ('a posture outside the vocabulary', self.declare('guard'),
             'declares posture "guard", which is none of guards, approval, both'),
            ('no documented key', json.dumps({'posture': 'guards'}),
             'declares no "documented" string'),
            ('a documented value that is not a string',
             json.dumps({'posture': 'guards', 'documented': ['docs/ci.md']}),
             'declares no "documented" string'),
            ('a documented path naming no file', self.declare(documented='docs/nowhere.md'),
             'docs/nowhere.md is not a file in this repository'),
            ('an anchor naming no heading',
             self.declare(documented='docs/ci.md#how-we-handle-forks'),
             'docs/ci.md has no heading matching the anchor #how-we-handle-forks'),
        ]
        for label, declared, expected in cases:
            with self.subTest(case=label):
                self.fresh_fixture()
                result = self.run_check(self.lanes(), declared)
                self.assert_fail(result, containing=expected)
                self.assertTrue(result['details'].strip())
                self.assertEqual(['ci.yml: job build'], result['findings'])

    # Resolving the anchor against the heading.

    def test_an_anchor_resolves_against_the_heading_it_names(self):
        # Case and hyphen-versus-space are presentation rather than
        # meaning, and this is the fold the rest of the audit already
        # uses for headings rather than a second one.
        prose = '# CI\n\n## Fork pull requests and the runner pool\n\nForks are held.\n'
        self.assert_pass(self.run_check(
            self.lanes(), self.declare('approval', 'docs/ci.md#fork-pull-requests-and-the-runner-pool'),
            prose=prose))

    def test_a_heading_carrying_punctuation_does_not_match_its_browser_anchor(self):
        """The documented limit, asserted in the direction promised.

        The fold is not GitHub's slug, so an author who copies the
        anchor out of a browser's address bar gets a finding telling
        them to fix the anchor. A false failure in that direction is
        the one worth being wrong in; reading it as a pass would report
        a dangling pointer as a resolved one.
        """
        prose = '# CI\n\n## Fork pull requests: the runner pool\n\nForks are held.\n'
        self.assert_fail(
            self.run_check(self.lanes(),
                           self.declare('approval', 'docs/ci.md#fork-pull-requests-the-runner-pool'),
                           prose=prose),
            containing='has no heading matching the anchor')
        self.fresh_fixture()
        self.assert_pass(self.run_check(
            self.lanes(), self.declare('approval', 'docs/ci.md#fork-pull-requests:-the-runner-pool'),
            prose=prose))

    def test_a_documented_path_with_no_anchor_only_has_to_exist(self):
        self.assert_pass(self.run_check(self.lanes(), self.declare('approval', 'docs/ci.md')))

    # The guard itself.

    def test_both_guard_operand_orders_count_as_a_guard(self):
        for condition in (FORK_GUARD, FORK_GUARD_REVERSED):
            with self.subTest(condition=condition):
                self.fresh_fixture()
                self.assert_pass(self.run_check(self.lanes(condition=condition),
                                                self.declare('guards')))

    # The `pull_request_target` rule, in both of its kinds.

    def test_a_data_only_pull_request_target_lane_is_not_a_finding(self):
        # Fetch-then-`git diff` is the shape a fork-safe lane is made
        # of, and the tokens it carries are the same ones a checkout
        # would: what separates them is the verb, not the reference.
        self.assert_pass(self.run_check(
            self.lanes(triggers=ON_PULL_REQUEST_TARGET, steps=DATA_ONLY_STEPS),
            self.declare('guards')))

    def test_a_pull_request_target_lane_running_head_content_is_a_finding(self):
        result = self.run_check(
            self.lanes(triggers=ON_PULL_REQUEST_TARGET, steps=HEAD_CHECKOUT_STEPS),
            self.declare('guards'))
        self.assert_fail(result)
        self.assertEqual(
            ["ci.yml: job build runs on pull_request_target and checks out the pull "
             "request's own head, so a fork's code runs on [self-hosted, static] with "
             "this repository's secrets and nothing holds it"],
            result['findings'])

    def test_a_github_hosted_pull_request_target_head_checkout_is_a_finding(self):
        # The secrets a pull_request_target job carries reach fork code
        # whatever the runner, so the head-content rule is not scoped to
        # the self-hosted jobs the guard-coverage rule is.
        for posture in ('guards', 'approval'):
            with self.subTest(posture=posture):
                self.fresh_fixture()
                result = self.run_check(
                    self.lanes(runs_on='ubuntu-latest', triggers=ON_PULL_REQUEST_TARGET,
                               steps=HEAD_CHECKOUT_STEPS),
                    self.declare(posture))
                self.assert_fail(result)
                self.assertIn('checks out the pull request\'s own head, so a fork\'s code runs on ubuntu-latest',
                              result['findings'][0])
                self.assertIn('1 fork-reachable job(s) this criterion measures', result['details'])

    def test_a_github_hosted_pull_request_lane_is_still_out_of_scope(self):
        self.assert_skip(self.run_check(self.lanes(runs_on='ubuntu-latest'), self.declare('guards')))

    def test_a_guarded_pull_request_target_head_checkout_is_not_a_finding(self):
        self.assert_pass(self.run_check(
            self.lanes(triggers=ON_PULL_REQUEST_TARGET, steps=HEAD_CHECKOUT_STEPS,
                       condition=FORK_GUARD),
            self.declare('guards')))

    def test_an_unresolvable_runner_is_named_as_unresolved(self):
        for runs_on, expected in (
                ('${{ matrix.runner }}', 'a runner this check cannot resolve (${{ matrix.runner }})'),
                ('\n      group: fleet', 'a runner this check cannot resolve (a runs-on mapping')):
            with self.subTest(runs_on=runs_on):
                self.fresh_fixture()
                self.assert_finding(self.run_check(self.lanes(runs_on=runs_on),
                                                   self.declare('guards')),
                                    expected)

    def test_an_unreadable_declaration_is_not_reported_as_absent(self):
        self.fixture.workflows(self.lanes())
        self.fixture.write_all({'docs/ci.md': self.PROSE})
        os.makedirs(os.path.join(self.fixture.path, ci_workflows.FORK_POSTURE_FILE))
        result = self.check(has_workflows_dir=True)
        self.assert_fail(result)
        self.assertIn('cannot be read', result['details'])

    def test_a_documented_path_with_surrounding_whitespace_resolves(self):
        self.assert_pass(self.run_check(self.lanes(), self.declare('approval', ' docs/ci.md '),
                                        ))

    def test_every_verb_that_moves_the_tree_is_a_finding(self):
        # The verb is what separates a fork-safe lane from a job that
        # runs fork code, so the list has to hold every way a script
        # puts a ref in the tree -- including the five that do it
        # without the word "checkout" in them.
        verbs = {
            'worktree add': 'git worktree add /tmp/w FETCH_HEAD',
            'read-tree': 'git read-tree -u FETCH_HEAD',
            'restore': 'git restore --source=FETCH_HEAD .',
            'apply': 'git diff HEAD..FETCH_HEAD | git apply',
            'am': 'git am < patches/FETCH_HEAD.patch',
        }
        for label, line in verbs.items():
            with self.subTest(verb=label):
                self.fresh_fixture()
                self.assert_finding(self.run_check(
                    self.lanes(triggers=ON_PULL_REQUEST_TARGET,
                               steps=['      - run: |',
                                      '          git fetch origin "+refs/pull/1/head"',
                                      '          ' + line]),
                    self.declare('guards')), "checks out the pull request's own head")

    def test_a_pull_request_checked_out_by_number_is_a_finding(self):
        # `gh pr checkout 123` carries none of the head spellings: the
        # command names the pull request, so the reference a script
        # would otherwise have to quote is its own argument. Requiring
        # a head token beside the verb reads this lane as data-only.
        self.assert_finding(self.run_check(
            self.lanes(triggers=ON_PULL_REQUEST_TARGET,
                       steps=['      - run: gh pr checkout 123']),
            self.declare('guards')), "checks out the pull request's own head")

    def test_reading_a_fetched_ref_is_still_not_a_finding(self):
        # The counterpart to the two above: widening the verb list
        # must not swallow the lane it exists to permit.
        for label, line in {'log': 'git log --oneline HEAD..FETCH_HEAD',
                            'diff': 'git diff --name-only HEAD..FETCH_HEAD',
                            'show': 'git show FETCH_HEAD:setup.py'}.items():
            with self.subTest(reader=label):
                self.fresh_fixture()
                self.assert_pass(self.run_check(
                    self.lanes(triggers=ON_PULL_REQUEST_TARGET,
                               steps=['      - run: |',
                                      '          git fetch origin "+refs/pull/1/head"',
                                      '          ' + line]),
                    self.declare('guards')))

    def test_a_pull_request_target_lane_is_never_asked_for_a_guard(self):
        # Under any posture, the guards one included. A guard is not
        # what makes such a job safe, and requiring one would refuse
        # the fork-safe lane on sight.
        for posture in ci_workflows.FORK_POSTURES:
            with self.subTest(posture=posture):
                self.fresh_fixture()
                self.assert_pass(self.run_check(
                    self.lanes(triggers=ON_PULL_REQUEST_TARGET, steps=DATA_ONLY_STEPS),
                    self.declare(posture)))

    def test_the_allowlist_marker_does_not_excuse_a_head_content_lane(self):
        # The marker exempts a job from the guard requirement, which is
        # a requirement this lane never had. What it runs is the
        # finding, and a comment does not change what it runs.
        self.assert_finding(self.run_check(
            self.lanes(triggers=ON_PULL_REQUEST_TARGET, steps=HEAD_CHECKOUT_STEPS,
                       allowlisted=True),
            self.declare('guards')),
            'checks out the pull request\'s own head')

    # The three spellings of each trigger, read per event.

    def test_every_pull_request_spelling_reaches_a_lane(self):
        for triggers in PULL_REQUEST_SPELLINGS:
            with self.subTest(triggers=triggers):
                self.fresh_fixture()
                self.assert_finding(self.run_check(self.lanes(triggers=triggers),
                                                   self.declare('guards')),
                                    'with no guard')

    def test_every_pull_request_target_spelling_reaches_a_lane(self):
        for triggers in PULL_REQUEST_TARGET_SPELLINGS:
            with self.subTest(triggers=triggers):
                self.fresh_fixture()
                self.assert_finding(self.run_check(
                    self.lanes(triggers=triggers, steps=HEAD_CHECKOUT_STEPS),
                    self.declare('guards')),
                    'checks out the pull request\'s own head')

    def test_a_head_handed_to_a_reusable_workflow_is_a_finding(self):
        # A `uses:` job has no `runs-on:`, so a population filtered on
        # the runner dropped it before any verdict was produced.
        for posture in ('guards', 'approval', 'both'):
            with self.subTest(posture=posture):
                self.fresh_fixture()
                self.assert_finding(self.run_check(
                    {'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET,
                                                   jobs=raw_job(PRT_CALL))},
                    self.declare(posture)),
                    'checks out the pull request\'s own head, so a fork\'s code runs on '
                    'the runner of org/shared/.github/workflows/lane.yml@main')

    def test_a_head_checkout_on_a_runs_on_mapping_names_no_blank_runner(self):
        result = self.run_check(
            {'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=raw_job(
                '    runs-on:', '      group: fleet', '    steps:', *HEAD_CHECKOUT_STEPS))},
            self.declare('approval'))
        self.assert_finding(result, 'a runner this check cannot resolve')
        self.assertFalse(any('runner of  ' in finding for finding in result['findings']), result['findings'])

    def test_a_job_reached_by_both_fork_triggers_is_one_job_in_the_summary(self):
        result = self.run_check(
            {'both.yml': fork_workflow(
                triggers='on:\n  pull_request:\n  pull_request_target:\n',
                jobs=head_job(*HEAD_CHECKOUT_STEPS))},
            self.declare('guards'))
        self.assert_fail(result)
        self.assertEqual(2, len(result['findings']), result['findings'])
        self.assertIn('2 finding(s) across its 1 fork-reachable job(s)', result['details'])

    def test_a_negated_ref_test_does_not_pin_a_job_to_an_event(self):
        for condition in ("github.ref_type != 'tag'", "!startsWith(github.ref, 'refs/tags/')"):
            with self.subTest(condition=condition):
                self.fresh_fixture()
                self.assert_finding(
                    self.run_check(self.lanes(condition=condition), self.declare('guards')),
                    'with no guard')

    def test_a_reusable_workflow_call_without_the_head_is_not_a_lane(self):
        self.assert_skip(self.run_check(
            {'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET,
                                           jobs=raw_job('    uses: org/shared/.github/workflows/lane.yml@main'))},
            self.declare('guards')))

    def test_a_flow_mapping_with_on_a_head_checkout_is_head_content(self):
        step = '\n'.join([f'    runs-on: {FLEET_RUNNER}', '    steps:', '      - uses: actions/checkout@v5',
                          '        with: {ref: ${{ github.event.pull_request.head.sha }}}'])
        self.assertTrue(ci_workflows.job_runs_head_content(step))
        call = '\n'.join(['    uses: org/shared/.github/workflows/lane.yml@main',
                          '    with: {ref: ${{ github.event.pull_request.head.sha }}}'])
        self.assertTrue(ci_workflows.job_runs_head_content(call))
        guarded = '\n'.join(['    uses: org/shared/.github/workflows/lane.yml@main', f'    if: {FORK_GUARD}'])
        self.assertFalse(ci_workflows.job_runs_head_content(guarded))

    def test_a_guard_in_a_disjunction_is_credited_though_it_should_not_be(self):
        # Known over-credit, tracked in development#594: either arm of the
        # `||` can run the job for a fork, yet the guard is counted. Flip
        # this to assert a finding when that issue is fixed.
        for condition in (f'inputs.force || {FORK_GUARD}',
                          f"github.event_name != 'pull_request' || {FORK_GUARD}"):
            with self.subTest(condition=condition):
                self.fresh_fixture()
                self.assert_pass(self.run_check(self.lanes(condition=condition), self.declare('guards')))

    def test_a_step_input_is_not_a_reusable_workflow_input(self):
        # Only a job calling a reusable workflow hands it `with:`; an
        # ordinary job's first step must not be read as one.
        body = raw_job(f'    runs-on: {FLEET_RUNNER}', '    steps:', '      - uses: some/action@v1',
                       '        with:', '          ref: ${{ github.event.pull_request.head.sha }}')
        self.assertFalse(ci_workflows.job_runs_head_content(body))

    def test_a_marker_on_the_job_key_line_excuses_a_first_key_runs_on(self):
        job = raw_job(f'    runs-on: {FLEET_RUNNER}', '    steps:', '      - run: make test')
        self.assert_pass(self.run_check(
            {'ci.yml': fork_workflow(jobs=job.replace(
                '  build:', '  build:  # audit-ok: fork-guards -- reads its file list from the API', 1))},
            self.declare('guards')))
        self.fresh_fixture()
        self.assert_finding(self.run_check({'ci.yml': fork_workflow(jobs=job)}, self.declare('guards')),
                            'with no guard')

    def test_a_marker_excuses_a_block_sequence_runs_on(self):
        job = raw_job('    # audit-ok: fork-guards -- reads its file list from the API',
                      '    runs-on:', '      - self-hosted', '      - static',
                      '    steps:', '      - run: make test')
        self.assert_pass(self.run_check({'ci.yml': fork_workflow(jobs=job)}, self.declare('guards')))

    def test_the_two_fork_events_are_read_separately(self):
        # `trigger_re('pull_request')` cannot match `pull_request_target:`
        # and the reverse is not true of a substring reading, so each
        # event is asserted on a workflow declaring only the other.
        self.assertEqual(['pull_request_target'], ci_workflows.fork_trigger_events(
            fork_workflow(triggers=ON_PULL_REQUEST_TARGET)))
        self.assertEqual(['pull_request'], ci_workflows.fork_trigger_events(
            fork_workflow(triggers=ON_PULL_REQUEST)))

    # `workflow_call` reachability.

    def test_a_callee_reached_from_an_unguarded_caller_is_reachable(self):
        result = self.run_check(FORK_LANE_CORPUS['a workflow_call callee behind an unguarded caller'],
                                self.declare('guards'))
        self.assert_fail(result)
        self.assertEqual(['tests.yml: job build runs on [self-hosted, static] for a fork pull '
                          'request with no guard and no "audit-ok: fork-guards" marker'],
                         result['findings'])

    def test_a_callee_reached_only_through_guarded_callers_is_not_reachable(self):
        # The callee inherits nothing from a caller whose guard makes
        # the call itself skip, so the repository has a self-hosted job
        # and no fork lane rather than an unguarded one.
        self.assert_skip(
            self.run_check(FORK_LANE_CORPUS['a workflow_call callee behind a guarded caller'],
                           self.declare('guards')),
            containing='No self-hosted job a fork pull request reaches')

    def test_a_callee_reached_both_ways_is_reachable(self):
        result = self.run_check(FORK_LANE_CORPUS['a workflow_call callee reached both ways'],
                                self.declare('guards'))
        self.assert_fail(result)
        self.assertIn('tests.yml: job build runs on [self-hosted, static] for a fork pull '
                      'request with no guard and no "audit-ok: fork-guards" marker',
                      result['findings'])

    # The complement test that keeps the population whole.

    def test_a_fleet_label_containing_a_github_image_name_stays_in_scope(self):
        """`[self-hosted, ubuntu-22-04, s]` is one of this fleet's pools.

        Read with `search` rather than `fullmatch` the GitHub-hosted
        pattern finds `ubuntu-22` inside `ubuntu-22-04`, and the job
        leaves the measured population entirely -- which reads exactly
        like a job that was never exposed. The pattern's own behaviour
        is asserted beside the verdict it decides, because the verdict
        alone would not say why it changed.
        """
        self.assertTrue(workflows.GITHUB_HOSTED_LABEL_RE.search('ubuntu-22-04'))
        self.assertIsNone(workflows.GITHUB_HOSTED_LABEL_RE.fullmatch('ubuntu-22-04'))
        result = self.run_check(self.lanes(runs_on=OVERLAPPING_RUNNER), self.declare('guards'))
        self.assert_finding(result, 'runs on [self-hosted, ubuntu-22-04, s] for a fork pull request')


class ForkInventoryTest(CheckTestCase):
    """Each self-hosted job a fork can reach has an entry, and the entries are well formed.

    The criterion reads entries and never judges them, so no case here
    asks whether an entry is true of its job; the cases that look like
    that are asserting the opposite, that a false entry passes. What
    can fail is a repository that has not written the inventory, wrote
    it in a shape that cannot be read, or said something its own
    trigger makes impossible. Every one of those is a verdict with a
    reason and none is a traceback: the file is the audited
    repository's own and a pull request fixes it.
    """

    check_class = ci_workflows.ForkInventory

    ENTRY = {'exposure': 'RUNS_PR_CODE', 'reason': 'Runs the test suite from the merge ref.'}

    def entries(self, **overrides):
        """An inventory describing the one job `lanes()` writes, with keys replaced."""
        return {'ci.yml:build': dict(self.ENTRY), **overrides}

    def run_check(self, workflows_mapping, posture='approval', inventory=None, **props):
        """Run the criterion over a repository described in full.

        `posture` is a level or the literal text of `.github/fork-posture.json`,
        and `inventory` a mapping or the literal text of
        `.github/fork-exposure.json`; None for either writes no file,
        because the absent case has to be spellable.
        """
        if posture in ci_workflows.FORK_POSTURES:
            posture = json.dumps({'posture': posture, 'documented': 'docs/ci.md'})
        if inventory is not None and not isinstance(inventory, str):
            inventory = json.dumps(inventory)
        self.fixture.workflows(workflows_mapping)
        self.fixture.write_all({
            ci_workflows.FORK_POSTURE_FILE: posture,
            ci_workflows.FORK_EXPOSURE_FILE: inventory,
        })
        props.setdefault('has_workflows_dir', True)
        return self.check(**props)

    def lanes(self, runs_on=FLEET_RUNNER, triggers=ON_PULL_REQUEST, **kwargs):
        return {'ci.yml': fork_workflow(triggers=triggers, jobs=fork_job(runs_on=runs_on, **kwargs))}

    def assert_finding(self, result, containing):
        self.assert_fail(result)
        self.assertTrue(any(containing in finding for finding in result['findings']),
                        result['findings'])
        return result

    # Who is asked, row by row.

    def test_no_posture_declaration_is_not_applicable_and_names_fork_guards(self):
        result = self.assert_skip(self.run_check(self.lanes(), posture=None, inventory=self.entries()),
                                  containing='No posture declared, so fork-guards has the open finding')
        self.assertIn(ci_workflows.FORK_POSTURE_FILE, result['details'])

    def test_an_unreadable_posture_declaration_is_not_applicable_and_names_fork_guards(self):
        cases = [
            ('not JSON', '{"posture": "approval",'),
            ('not an object', '["approval"]'),
            ('no posture', '{"documented": "docs/ci.md"}'),
            ('a posture outside the vocabulary', '{"posture": "approve", "documented": "docs/ci.md"}'),
        ]
        for label, declared in cases:
            with self.subTest(case=label):
                self.fresh_fixture()
                result = self.run_check(self.lanes(), posture=declared)
                self.assert_skip(result, containing='unreadable, which fork-guards reports')

    def test_a_posture_naming_no_documentation_is_still_read_for_its_posture(self):
        # fork-guards owns the pointer; the gate here is the posture alone.
        self.assert_fail(self.run_check(self.lanes(), posture='{"posture": "approval"}'),
                         containing='there is no .github/fork-exposure.json')

    def test_a_guards_posture_is_not_applicable(self):
        result = self.run_check(self.lanes(), posture='guards')
        self.assert_skip(result, containing='a guard on every job is the same assurance')
        self.assertIn('fork-guards', result['details'])

    def test_a_guards_posture_is_not_applicable_whatever_the_inventory_says(self):
        self.assert_skip(self.run_check(self.lanes(), posture='guards', inventory='not json'))

    def test_approval_with_no_self_hosted_job_is_not_applicable(self):
        for label, mapping in (
                ('a hosted runner', self.lanes(runs_on=HOSTED_RUNNER)),
                ('a trigger no fork raises', self.lanes(triggers=ON_PUSH))):
            for posture in ('approval', 'both'):
                with self.subTest(case=label, posture=posture):
                    self.fresh_fixture()
                    result = self.run_check(mapping, posture=posture)
                    self.assert_skip(result, containing='nothing to describe')

    def test_a_repository_with_no_workflows_is_not_applicable_under_either_reason(self):
        result = self.assert_skip(self.check(has_workflows_dir=False),
                                  containing='No posture declared')
        self.assertTrue(result['details'].strip())
        self.fresh_fixture()
        self.fixture.write_all({ci_workflows.FORK_POSTURE_FILE: '{"posture": "approval"}'})
        self.assert_skip(self.check(has_workflows_dir=False), containing='nothing to describe')

    def test_approval_and_both_are_measured(self):
        for posture in ('approval', 'both'):
            with self.subTest(posture=posture):
                self.fresh_fixture()
                result = self.run_check(self.lanes(), posture=posture, inventory=self.entries())
                self.assert_pass(result)
                self.assertIn('1 self-hosted job(s) a fork pull request reaches', result['details'])

    # The population, which is fork-guards' own.

    def test_every_job_a_fork_reaches_on_a_fleet_runner_needs_an_entry(self):
        for label, runs_on in (
                ('a plain self-hosted label', FLEET_RUNNER),
                ('a fleet label containing a GitHub image name', OVERLAPPING_RUNNER),
                ('a bound runner', BOUND_RUNNER),
                ('a runs-on that does not resolve', '${{ matrix.os }}')):
            with self.subTest(case=label):
                self.fresh_fixture()
                result = self.run_check(self.lanes(runs_on=runs_on), inventory={})
                self.assert_finding(result, 'ci.yml:build: no entry for this job')

    def test_a_runs_on_written_as_a_flow_mapping_stays_in_scope(self):
        # A mapping names a runner group or labels this check does not read; folding it to "unresolved"
        # keeps the job in the population, whereas reading it as a known runner could drop it.
        result = self.run_check(self.lanes(runs_on='{group: fleet}'), inventory={})
        self.assert_finding(result, 'ci.yml:build: no entry for this job')
        self.fresh_fixture()
        self.assert_pass(self.run_check(self.lanes(runs_on='{group: fleet}'), inventory=self.entries()))

    def test_a_runs_on_naming_a_matrix_include_with_a_fleet_label_is_asked_for(self):
        # Pins only that a matrix-shaped runs-on is asked for an entry, which holds whether or not the
        # matrix is read: unresolved keeps the job in scope, and resolving it would find a fleet label.
        # The reader does not in fact read the matrix, and no test here can tell -- the sibling scarce-runner
        # reader does, so the two answer adjacent questions differently on purpose.
        job = raw_job('    runs-on: ${{ matrix.runner }}', '    strategy:', '      matrix:', '        include:',
                      '          - runner: [self-hosted, static]', '    steps:', '      - run: make test')
        result = self.run_check({'ci.yml': fork_workflow(jobs=job)}, inventory={})
        self.assert_finding(result, 'ci.yml:build: no entry for this job')
        self.fresh_fixture()
        self.assert_pass(self.run_check({'ci.yml': fork_workflow(jobs=job)}, inventory=self.entries()))

    def test_a_github_hosted_job_is_not_asked_for_and_may_still_have_an_entry(self):
        mapping = {'ci.yml': fork_workflow(jobs=fork_job(name='lane') + fork_job(name='hosted', runs_on=HOSTED_RUNNER))}
        self.assert_pass(self.run_check(mapping, inventory={'ci.yml:lane': self.ENTRY}))
        self.fresh_fixture()
        self.assert_pass(self.run_check(mapping, inventory={'ci.yml:lane': self.ENTRY,
                                                            'ci.yml:hosted': self.ENTRY}))

    def test_the_hosted_label_pattern_is_matched_whole(self):
        """The reader, not the pattern: `search` would drop the job from the population.

        Asserting the pattern's own behaviour here proves nothing about
        the criterion, because a reader that calls `search` leaves those
        assertions true. So this goes through the reader, which is where
        the mutation lives.
        """
        self.assertTrue(workflows.GITHUB_HOSTED_LABEL_RE.search('ubuntu-22-04'))
        self.assertIsNone(workflows.GITHUB_HOSTED_LABEL_RE.fullmatch('ubuntu-22-04'))
        body = '    runs-on: [self-hosted, ubuntu-22-04]\n    steps:\n      - run: make test\n'
        self.assertIs(True, ci_workflows.fork_lane_self_hosted(body)[1])

    def test_a_guarded_job_still_needs_an_entry(self):
        # A guard is matched and not evaluated, so it is not a reason to leave a job undescribed.
        self.assert_finding(self.run_check(self.lanes(condition=FORK_GUARD), inventory={}),
                            'ci.yml:build: no entry for this job')
        self.fresh_fixture()
        self.assert_pass(self.run_check(self.lanes(condition=FORK_GUARD), inventory=self.entries()))

    def test_a_job_pinned_to_an_event_a_fork_cannot_raise_is_not_asked_for(self):
        mapping = {'ci.yml': fork_workflow(jobs=fork_job(name='lane') + fork_job(
            name='nightly', condition="github.event_name == 'schedule'"))}
        self.assert_pass(self.run_check(mapping, inventory={'ci.yml:lane': self.ENTRY}))

    def test_a_job_calling_a_workflow_in_another_repository_is_not_asked_for(self):
        mapping = {'ci.yml': fork_workflow(jobs=fork_job(name='lane') + fork_job(
            name='shared', uses='org/shared/.github/workflows/tests.yml@main'))}
        self.assert_pass(self.run_check(mapping, inventory={'ci.yml:lane': self.ENTRY}))

    def test_a_local_callee_is_asked_for_where_it_is_written(self):
        mapping = {
            'ci.yml': fork_workflow(jobs=fork_job(name='call', uses='./.github/workflows/tests.yml')),
            'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
        }
        result = self.run_check(mapping, inventory={})
        self.assert_fail(result)
        self.assertEqual(['tests.yml:build: no entry for this job'], result['findings'])

    def test_every_trigger_spelling_of_both_fork_events_reaches_a_job(self):
        for triggers in PULL_REQUEST_SPELLINGS + PULL_REQUEST_TARGET_SPELLINGS:
            with self.subTest(triggers=triggers):
                self.fresh_fixture()
                self.assert_finding(self.run_check(self.lanes(triggers=triggers), inventory={}),
                                    'ci.yml:build: no entry for this job')

    # Every row of the failure-modes table.

    def test_every_declaration_failure_mode_is_a_finding_and_not_a_traceback(self):
        """The specification's table of failure modes, asserted row by row."""
        levels = 'RUNS_PR_CODE, READS_PR_CODE, NO_CHECKOUT, ELSEWHERE, UNREACHABLE'
        cases = [
            ('no declaration at all', None, 'there is no .github/fork-exposure.json', ['ci.yml:build']),
            ('a file that is not JSON', '{"ci.yml:build": ', 'does not parse as JSON', ['ci.yml:build']),
            ('JSON that is not an object', '[1]', 'holds a list rather than an object', ['ci.yml:build']),
            ('a key with no colon', self.entries(**{'ci.yml': self.ENTRY}),
             'ci.yml: not a job key; write it as <workflow file>:<job id>', None),
            ('a key with no job id', self.entries(**{'ci.yml:': self.ENTRY}),
             'ci.yml:: not a job key', None),
            ('a key with no workflow', self.entries(**{':build': self.ENTRY}), ':build: not a job key', None),
            ('a key with a directory', self.entries(**{'.github/workflows/ci.yml:build': self.ENTRY}),
             'not a job key', None),
            ('an entry that is not an object', self.entries(**{'ci.yml:build': 'RUNS_PR_CODE'}),
             'ci.yml:build: the entry is a str, not an object', None),
            ('no exposure', {'ci.yml:build': {'reason': 'x'}},
             f'ci.yml:build: "exposure" is missing or not a string; it is one of {levels}', None),
            ('an exposure that is not a string', {'ci.yml:build': {'exposure': 3, 'reason': 'x'}},
             '"exposure" is missing or not a string', None),
            ('an exposure outside the five', {'ci.yml:build': {'exposure': 'RUN_PR_CODE', 'reason': 'x'}},
             f'ci.yml:build: exposure "RUN_PR_CODE" is none of {levels}', None),
            ('an exposure with trailing whitespace', {'ci.yml:build': {'exposure': 'RUNS_PR_CODE ', 'reason': 'x'}},
             'exposure "RUNS_PR_CODE " is none of', None),
            ('an exposure in the wrong case', {'ci.yml:build': {'exposure': 'runs_pr_code', 'reason': 'x'}},
             'exposure "runs_pr_code" is none of', None),
            ('no reason', {'ci.yml:build': {'exposure': 'NO_CHECKOUT'}},
             'ci.yml:build: "reason" is required', None),
            ('a reason that is not a string', {'ci.yml:build': {'exposure': 'NO_CHECKOUT', 'reason': ['x']}},
             '"reason" is required', None),
            ('an empty reason', {'ci.yml:build': {'exposure': 'NO_CHECKOUT', 'reason': ''}},
             '"reason" is required', None),
            ('a reason of whitespace', {'ci.yml:build': {'exposure': 'NO_CHECKOUT', 'reason': ' \t\n'}},
             '"reason" is required', None),
            ('a job with no entry', {'other.yml:other': self.ENTRY}, 'ci.yml:build: no entry for this job', None),
        ]
        for label, inventory, expected, findings in cases:
            with self.subTest(case=label):
                self.fresh_fixture()
                result = self.run_check(self.lanes(), inventory=inventory)
                if findings is None:
                    self.assert_finding(result, expected)
                else:
                    self.assert_fail(result, containing=expected)
                    self.assertEqual(findings, result['findings'])
                self.assertTrue(result['details'].strip())

    def test_a_missing_inventory_lists_every_job_that_needs_an_entry(self):
        mapping = {'ci.yml': fork_workflow(jobs=fork_job(name='b') + fork_job(name='a')),
                   'lint.yml': fork_workflow(jobs=fork_job(name='lint'))}
        result = self.run_check(mapping)
        self.assert_fail(result, containing='3 self-hosted job(s)')
        self.assertEqual(['ci.yml:a', 'ci.yml:b', 'lint.yml:lint'], result['findings'])

    def test_an_unreadable_inventory_is_a_finding(self):
        self.fixture.workflows(self.lanes())
        self.fixture.write_all({ci_workflows.FORK_POSTURE_FILE: '{"posture": "approval"}'})
        os.makedirs(os.path.join(self.fixture.path, ci_workflows.FORK_EXPOSURE_FILE))
        result = self.check(has_workflows_dir=True)
        self.assert_fail(result, containing='exists but cannot be read')
        self.assertEqual(['ci.yml:build'], result['findings'])

    def test_a_malformed_entry_for_a_job_is_not_also_reported_as_missing(self):
        result = self.run_check(self.lanes(), inventory={'ci.yml:build': {'exposure': 'NOPE', 'reason': 'x'}})
        self.assertEqual(1, len(result['findings']), result['findings'])

    def test_every_problem_in_one_file_is_reported_together(self):
        result = self.run_check(self.lanes(), inventory={
            'ci.yml:build': {'exposure': 'NOPE', 'reason': ''}, 'oops': {}})
        self.assert_fail(result)
        self.assertEqual(5, len(result['findings']), result['findings'])

    # What is deliberately not a finding.

    def test_an_entry_naming_no_job_is_ignored(self):
        self.assert_pass(self.run_check(
            self.lanes(), inventory=self.entries(**{'ci.yml:renamed-away': self.ENTRY, 'gone.yml:job': self.ENTRY})))

    def test_extra_keys_in_an_entry_are_ignored(self):
        entry = {**self.ENTRY, 'owner': 'platform', 'reviewed': '2026-12-01'}
        self.assert_pass(self.run_check(self.lanes(), inventory={'ci.yml:build': entry}))

    def test_a_renamed_job_is_reported_under_its_new_name(self):
        mapping = {'ci.yml': fork_workflow(jobs=fork_job(name='unit-tests'))}
        result = self.run_check(mapping, inventory={'ci.yml:build': self.ENTRY})
        self.assertEqual(['ci.yml:unit-tests: no entry for this job'], result['findings'])

    def test_the_job_id_is_split_from_the_file_at_the_first_colon(self):
        mapping = {'ci.yml': fork_workflow(jobs=fork_job(name='lane'))}
        result = self.run_check(mapping, inventory={'ci.yml:lane:extra': self.ENTRY})
        self.assertEqual(['ci.yml:lane: no entry for this job'], result['findings'])

    def test_every_level_is_accepted_on_a_job_a_pull_request_reaches(self):
        for level in ci_workflows.FORK_EXPOSURES:
            with self.subTest(level=level):
                self.fresh_fixture()
                self.assert_pass(self.run_check(
                    self.lanes(), inventory={'ci.yml:build': {'exposure': level, 'reason': 'Because.'}}))

    def test_a_false_entry_passes(self):
        """The check reads a sentence and does not open the job, and says so."""
        steps = HEAD_CHECKOUT_STEPS + ['      - run: make test']
        result = self.run_check(
            self.lanes(steps=steps),
            inventory={'ci.yml:build': {'exposure': 'NO_CHECKOUT', 'reason': 'Reads the changed-file list.'}})
        self.assert_pass(result)
        self.assertIn('says nothing of whether any entry is true', result['details'])

    # The second finding.

    def test_runs_pr_code_on_a_pull_request_target_job_is_a_finding(self):
        result = self.run_check(self.lanes(triggers=ON_PULL_REQUEST_TARGET), inventory=self.entries())
        self.assert_finding(result, 'ci.yml:build: entered as RUNS_PR_CODE but reached by pull_request_target')
        self.assertEqual(1, len(result['findings']))
        self.assertIn('both are worth reading', result['findings'][0])

    def test_every_spelling_of_the_trigger_makes_it_a_finding(self):
        for triggers in PULL_REQUEST_TARGET_SPELLINGS:
            with self.subTest(triggers=triggers):
                self.fresh_fixture()
                self.assert_finding(self.run_check(self.lanes(triggers=triggers), inventory=self.entries()),
                                    'entered as RUNS_PR_CODE')

    def test_a_pull_request_target_job_with_no_entry_is_a_missing_entry_and_not_a_trigger_finding(self):
        # With no entry there is nothing to contradict the trigger, so the one finding is the missing entry.
        result = self.run_check(self.lanes(triggers=ON_PULL_REQUEST_TARGET), inventory={})
        self.assert_fail(result)
        self.assertEqual(['ci.yml:build: no entry for this job'], result['findings'])

    def test_the_other_levels_pass_on_a_pull_request_target_job(self):
        for level in ('READS_PR_CODE', 'NO_CHECKOUT', 'ELSEWHERE', 'UNREACHABLE'):
            with self.subTest(level=level):
                self.fresh_fixture()
                self.assert_pass(self.run_check(
                    self.lanes(triggers=ON_PULL_REQUEST_TARGET),
                    inventory={'ci.yml:build': {'exposure': level, 'reason': 'Because.'}}))

    def test_runs_pr_code_passes_on_a_pull_request_job(self):
        self.assert_pass(self.run_check(self.lanes(triggers=ON_PULL_REQUEST), inventory=self.entries()))

    def test_the_finding_holds_whatever_the_runner_and_whatever_the_guard(self):
        for label, kwargs in (
                ('a guarded job', {'condition': FORK_GUARD}),
                ('a job whose steps check out nothing', {'steps': ['      - run: echo hi']})):
            with self.subTest(case=label):
                self.fresh_fixture()
                mapping = {'ci.yml': fork_workflow(
                    triggers=ON_PULL_REQUEST_TARGET,
                    jobs=fork_job(name='lane') + fork_job(name='hosted', runs_on=HOSTED_RUNNER, **kwargs))}
                result = self.run_check(mapping, inventory={'ci.yml:lane': {**self.ENTRY, 'exposure': 'NO_CHECKOUT'},
                                                            'ci.yml:hosted': self.ENTRY})
                self.assert_finding(result, 'ci.yml:hosted: entered as RUNS_PR_CODE')

    def test_a_pinned_job_is_not_reached_so_runs_pr_code_on_it_is_not_a_finding(self):
        mapping = {'ci.yml': fork_workflow(
            triggers=ON_PULL_REQUEST_TARGET,
            jobs=fork_job(name='lane') + fork_job(name='push-only', condition="github.event_name == 'push'"))}
        self.assert_pass(self.run_check(mapping, inventory={'ci.yml:lane': {**self.ENTRY, 'exposure': 'NO_CHECKOUT'},
                                                            'ci.yml:push-only': self.ENTRY}))

    def test_an_entry_naming_no_job_is_not_a_trigger_finding(self):
        self.assert_pass(self.run_check(
            self.lanes(triggers=ON_PULL_REQUEST_TARGET),
            inventory={'ci.yml:build': {**self.ENTRY, 'exposure': 'NO_CHECKOUT'}, 'x.yml:build': self.ENTRY}))

    # The vocabulary is shared with the survey.

    def test_the_levels_are_the_surveys_levels(self):
        self.assertEqual(set(fork_lane_survey.EXPOSURES), set(ci_workflows.FORK_EXPOSURES))
        self.assertEqual(len(ci_workflows.FORK_EXPOSURES), len(set(ci_workflows.FORK_EXPOSURES)))


class ForkLaneVerdictParityTest(unittest.TestCase):
    """The survey and the criterion answer reachability the same way.

    Two readings of one question in one repository is the drift this
    work exists to stop, and a comment saying the two agree is not a
    check. `tools/fork-lane-survey.py` reads the fleet from outside,
    one clone at a time; the criterion re-derives the same question per
    repository because the audit runs with only that repository
    checked out. Both are run over FORK_LANE_CORPUS here and their
    verdicts compared, so a shape that one reads and the other does not
    fails as a disagreement rather than as a quiet difference of
    inventory.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def repo_for(self, workflows_mapping):
        root = tempfile.mkdtemp(dir=self._tmp.name)
        FixtureRepo(root).workflows(workflows_mapping)
        return Repo(root, 'development', github=FakeGitHub())

    def verdicts(self, workflows_mapping):
        """Each reading's per-job answer to "can a fork reach this job?".

        The survey records every job and carries the answer as a field.
        The criterion records only the jobs of a reachable workflow,
        pinned ones excluded, and carries the guard separately -- so
        absence from its records is itself a "no", and the two are
        compared over the survey's key set.
        """
        repo = self.repo_for(workflows_mapping)
        surveyed = {(record['workflow'], record['job']): record
                    for record in fork_lane_survey.survey_repository(repo, 'develop', CORPUS_SHA)
                    if not record['error']}
        criterion = {(record['workflow'], record['job']): record
                     for record in ci_workflows.fork_lane_jobs(repo)}
        return (
            {key: bool(record['fork_reachable']) for key, record in surveyed.items()},
            {key: key in criterion and not criterion[key]['guarded'] for key in surveyed},
            {key: surveyed[key]['self_hosted'] if key in surveyed else 'not surveyed' for key in criterion},
            {key: record['self_hosted'] for key, record in criterion.items()},
        )

    def test_both_readings_agree_on_every_corpus_repository(self):
        for label, workflows_mapping in sorted(FORK_LANE_CORPUS.items()):
            with self.subTest(repository=label):
                survey_reach, check_reach, survey_runner, check_runner = \
                    self.verdicts(workflows_mapping)
                self.assertTrue(survey_reach, 'the corpus entry yielded no jobs at all')
                self.assertEqual(survey_reach, check_reach)
                self.assertEqual(survey_runner, check_runner)

    def test_the_corpus_carries_a_pull_request_target_lane_of_each_kind(self):
        """Data-only and head-checkout, which is the pair the rule turns on.

        The rule is exercised by fixtures alone -- no repository in the
        fleet declares the trigger -- so a corpus missing either kind
        leaves the half that matters untested while still passing.
        """
        kinds = {}
        for label, workflows_mapping in sorted(FORK_LANE_CORPUS.items()):
            repo = self.repo_for(workflows_mapping)
            for record in ci_workflows.fork_lane_jobs(repo):
                if 'pull_request_target' in record['events']:
                    kinds.setdefault(record['head_content'], []).append(label)
        self.assertTrue(kinds.get(True), 'no head-checkout pull_request_target lane')
        self.assertTrue(kinds.get(False), 'no data-only pull_request_target lane')


if __name__ == '__main__':
    unittest.main()
