#!/usr/bin/env python3

"""Tests for audit/checks/action_pinning.py.

Run with: python3 -m unittest discover -s scripts/tests -t scripts
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import action_pinning  # noqa: E402
from tests.base import CheckTestCase  # noqa: E402


SHA = '0123456789abcdef0123456789abcdef01234567'


def workflow(*steps):
    """A one-job workflow whose steps are the given `uses:` values."""
    lines = ''.join(f'      - uses: {step}\n' for step in steps)
    return f'on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n{lines}'


def job_call(ref):
    """A workflow whose one job calls a reusable workflow."""
    return f'on: push\njobs:\n  call:\n    uses: {ref}\n    with:\n      name: x\n'


def manifest(ref, runs_key='runs:'):
    return f'name: thing\n{runs_key}\n  using: composite\n  steps:\n    - uses: {ref}\n'


class ThirdPartyActionPinningTest(CheckTestCase):
    check_class = action_pinning.ThirdPartyActionPinning

    def setUp(self):
        super().setUp()
        self.fixture.init_git()

    def check_files(self, files):
        """Run the check over a fresh checkout holding exactly these files."""
        self.fresh_fixture().init_git()
        self.fixture.write_all(files)
        self.fixture.git('add', '-A')
        return self.check()

    def check_workflow(self, content):
        return self.check_files({'.github/workflows/ci.yml': content})

    def assert_findings(self, result, findings):
        self.assert_fail(result)
        self.assertEqual(result['findings'], findings)

    def assert_unpinned(self, ref):
        expected = ref.strip('"')
        self.assert_findings(
            self.check_workflow(workflow(ref)), [f'.github/workflows/ci.yml: build: {expected}'])

    def test_tag_ref(self):
        self.assert_unpinned('actions/checkout@v7')

    def test_sha_with_a_comment(self):
        self.assert_pass(self.check_workflow(workflow(f'actions/checkout@{SHA} # v7')))

    def test_sha_without_a_comment(self):
        self.assert_pass(self.check_workflow(workflow(f'actions/checkout@{SHA}')))

    def test_branch_ref(self):
        self.assert_unpinned('pypa/gh-action-pypi-publish@release/v1')

    def test_ref_with_no_at_sign(self):
        self.assert_unpinned('actions/checkout')

    def test_short_sha(self):
        self.assert_unpinned(f'actions/checkout@{SHA[:7]}')

    def test_upper_case_sha(self):
        self.assert_unpinned(f'actions/checkout@{SHA.upper()}')

    def test_over_long_sha(self):
        self.assert_unpinned(f'actions/checkout@{SHA}0')

    def test_commented_out_line(self):
        content = workflow(f'actions/checkout@{SHA}') + '      # - uses: actions/checkout@v7\n'
        self.assert_pass(self.check_workflow(content))

    def test_quoted_ref(self):
        self.assert_unpinned('"actions/checkout@v7"')
        self.assert_pass(self.check_workflow(workflow(f"'actions/checkout@{SHA}'")))

    def test_docker_ref(self):
        self.assert_pass(self.check_workflow(workflow('docker://alpine:3.20')))

    def test_local_ref(self):
        self.assert_pass(self.check_workflow(workflow('./.github/actions/thing')))

    def test_first_party_ref(self):
        self.assert_pass(self.check_workflow(workflow('shakenfist/actions/setup@main')))

    def test_first_party_owner_is_case_insensitive(self):
        self.assert_pass(self.check_workflow(workflow('Shakenfist/actions/setup@main')))

    def test_owner_merely_starting_with_the_first_party_name(self):
        self.assert_unpinned('shakenfist-evil/actions@main')

    def test_step_with_a_name_before_its_uses(self):
        content = workflow() + '      - name: Checkout\n        uses: actions/checkout@v7\n'
        self.assert_findings(
            self.check_workflow(content), ['.github/workflows/ci.yml: build: actions/checkout@v7'])

    def test_third_party_reusable_workflow(self):
        ref = 'other/repo/.github/workflows/x.yml@v1'
        self.assert_findings(
            self.check_workflow(job_call(ref)), [f'.github/workflows/ci.yml: call: {ref}'])

    def test_first_party_reusable_workflow(self):
        self.assert_pass(self.check_workflow(
            job_call('shakenfist/actions/.github/workflows/x.yml@main')))

    def test_a_flow_style_step_is_not_read(self):
        """The blind spot recorded in the spec's flow-style paragraph: such a step passes."""
        content = 'on: push\njobs:\n  build:\n    steps:\n      - {uses: actions/checkout@v7}\n'
        self.assert_pass(self.check_workflow(content))

    def test_a_wrapped_scalar_step_is_not_read(self):
        """The second blind spot in the spec: a `uses:` whose value is on the next line passes."""
        content = 'on: push\njobs:\n  build:\n    steps:\n      - uses:\n          actions/checkout@v7\n'
        self.assert_pass(self.check_workflow(content))

    def test_a_repeated_unpinned_reference_is_one_finding(self):
        self.assert_findings(
            self.check_workflow(workflow('actions/checkout@v7', 'actions/checkout@v7')),
            ['.github/workflows/ci.yml: build: actions/checkout@v7'])

    def test_a_tracked_manifest_that_cannot_be_read_is_reported(self):
        oversize = manifest(f'a/b@{SHA}') + '# ' + 'x' * (3 * 1024 * 1024) + '\n'
        self.assert_unreadable(self.check_files({'action.yml': oversize}), 'action.yml')

    def test_the_first_uses_in_a_step_is_its_action(self):
        """A `with:` input named `uses` after the step's own `uses:` is not read."""
        content = workflow(f'other/action@{SHA}') + '        with:\n          uses: a/b@v1\n'
        self.assert_pass(self.check_workflow(content))

    def test_a_with_input_named_uses_alone_is_not_a_call(self):
        content = ('on: push\njobs:\n  build:\n    steps:\n      - name: x\n        run: y\n'
                   '        with:\n          uses: a/b@v1\n')
        self.assert_pass(self.check_workflow(content))

    def test_a_uses_line_inside_a_run_script_is_not_a_call(self):
        content = ('on: push\njobs:\n  build:\n    steps:\n      - name: x\n        run: |\n'
                   '          cat > w.yml <<EOF\n          - uses: actions/checkout@v7\n          EOF\n')
        self.assert_pass(self.check_workflow(content))

    def test_an_expression_ref_with_a_trailing_comment_drops_the_comment(self):
        ref = 'owner/repo@${{ env.REF }}'
        self.assert_findings(
            self.check_workflow(workflow(f'{ref}  # resolved at dispatch')),
            [f'.github/workflows/ci.yml: build: {ref}'])

    def test_an_expression_ref_is_a_finding_however_it_is_spaced(self):
        for ref in ('owner/repo@${{ env.REF }}', 'owner/repo@${{env.REF}}'):
            with self.subTest(ref=ref):
                self.assert_findings(
                    self.check_workflow(workflow(ref)), [f'.github/workflows/ci.yml: build: {ref}'])
                self.assert_findings(
                    self.check_workflow(job_call(ref)), [f'.github/workflows/ci.yml: call: {ref}'])

    def test_the_same_reference_in_two_jobs_is_two_findings(self):
        content = workflow('actions/checkout@v7') + '  other:\n    steps:\n      - uses: actions/checkout@v7\n'
        self.assertEqual(2, len(self.check_workflow(content)['findings']))

    def test_a_manifest_with_no_steps_passes(self):
        self.assert_pass(self.check_files({'action.yml': 'name: thing\nruns:\n  using: node20\n'}))

    def test_composite_action_unpinned(self):
        self.assert_findings(
            self.check_files({'thing/action.yml': manifest('actions/cache@v4')}),
            ['thing/action.yml: thing: actions/cache@v4'])

    def test_composite_action_pinned(self):
        self.assert_pass(self.check_files({'thing/action.yml': manifest(f'actions/cache@{SHA}')}))

    def test_action_yaml_spelling(self):
        self.assert_findings(
            self.check_files({'action.yaml': manifest('actions/cache@v4')}),
            ['action.yaml: testrepo: actions/cache@v4'])

    def test_composite_action_with_a_commented_runs_key(self):
        self.assert_fail(self.check_files(
            {'thing/action.yml': manifest('actions/cache@v4', runs_key='runs:  # composite')}))

    def test_workflows_and_actions_are_both_reported(self):
        self.assert_findings(
            self.check_files({
                '.github/workflows/ci.yml': workflow('a/b@v1'),
                'thing/action.yml': manifest('c/d@v2'),
            }),
            ['.github/workflows/ci.yml: build: a/b@v1', 'thing/action.yml: thing: c/d@v2'])

    def test_untracked_action_manifest_is_not_read(self):
        self.fixture.workflow('ci.yml', workflow(f'a/b@{SHA}'))
        self.fixture.git('add', '-A')
        self.fixture.write('thing/action.yml', manifest('actions/cache@v4'))
        self.assert_pass(self.check())

    def test_workflow_copy_under_templates_is_not_read(self):
        self.assert_pass(self.check_files({
            '.github/workflows/ci.yml': workflow(f'a/b@{SHA}'),
            'templates/thing/ci.yml': workflow('actions/checkout@v7'),
        }))

    def test_unlistable_index_without_a_manifest_is_not_asked_for(self):
        self.fresh_fixture().workflow('ci.yml', workflow(f'a/b@{SHA}'))
        self.assert_pass(self.check())

    def test_neither_workflows_nor_an_action(self):
        self.assert_skip(self.check_files({'README.md': 'x\n'}), containing='No workflow files')

    def test_empty_workflows_directory_and_no_action(self):
        self.fixture.workflows({})
        self.assert_skip(self.check(), containing='No workflow files')

    def test_action_in_a_vendored_directory(self):
        self.assert_fail(self.check_files({'vendor/thing/action.yml': manifest('actions/cache@v4')}))

    def test_action_in_a_directory_named_like_build_output(self):
        self.assert_fail(self.check_files({'build/action.yml': manifest('actions/cache@v4')}))

    def test_unlistable_index_with_a_manifest_is_a_tool_failure(self):
        self.fresh_fixture().write('action.yml', manifest('actions/cache@v4'))
        self.assert_tool_failure(self.check, containing='git ls-files')


if __name__ == '__main__':
    unittest.main()
