#!/usr/bin/env python3

"""Tests for the merge queue checks in audit/checks/ci_workflows.py.

The larger checks in that module have suites of their own, each named for what it tests.

Run with: python3 scripts/tests/test_merge_queue.py
"""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.check import ToolFailure  # noqa: E402
from audit.checks import ci_workflows  # noqa: E402
from audit.github import CompletedCommand, FakeGitHub  # noqa: E402
from tests.base import CheckTestCase  # noqa: E402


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


if __name__ == '__main__':
    unittest.main()
