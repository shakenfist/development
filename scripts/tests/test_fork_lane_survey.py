#!/usr/bin/env python3

"""Tests for tools/fork-lane-survey.py.

The survey answers two questions nobody can check by eye across
twenty-three repositories -- can a fork reach this job, and is it on
one of our own machines -- so the characteristic failure is a quiet
one: a lane that drops out of the inventory reads exactly like a lane
that was never exposed. Each fixture here is a shape that drops a lane
on a wrong answer: a trigger written in a spelling the reader does not
match, a self-hosted label that looks like a GitHub image name, a
`workflow_call` callee whose caller's guard was not consulted.

The checkout fixtures are throwaway directories, surveyed at a ref the
test states. The handful that exercise the default-branch refusal build
real git repositories, because that refusal is about git state and
nothing else.

Run with: python3 scripts/tests/test_fork_lane_survey.py
"""

import argparse
import ast
import contextlib
import io
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.github import CompletedCommand, FakeGitHub  # noqa: E402
from audit.repo import REPO_OVERRIDES, Repo  # noqa: E402
from audit.text.workflows import GITHUB_HOSTED_LABEL_RE  # noqa: E402
from tests.base import REPO_ROOT  # noqa: E402

TOOL_PATH = os.path.join(REPO_ROOT, 'tools', 'fork-lane-survey.py')

#: A sha the fixtures are surveyed at. Nothing reads it but the record,
#: which is the point: every record names the commit it was read at.
SHA = 'f' * 40

#: Labels a fleet runner answers to. Here only to assert that the tool
#: holds none of them -- three copies of this list already exist and
#: disagree, and a fourth in the one tool meant to measure the others
#: would be the worst place for it.
RUNNER_LABELS = frozenset({
    'self-hosted', 'static', 'persistent', 'claude-code', 'debian-13',
    'debian-13-docker', 'ubuntu-22-04', 'ubuntu-24-04', 'vm', 'xs', 'xl',
})

GUARD = 'github.event.pull_request.head.repo.full_name == github.repository'
GUARD_REVERSED = 'github.repository == github.event.pull_request.head.repo.full_name'


def load_tool():
    """Import the tool by path, since its file name is not a module name."""
    spec = importlib.util.spec_from_file_location('fork_lane_survey', TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


survey = load_tool()


def workflow(triggers, jobs):
    """A workflow file: an `on:` section as written, and a `jobs:` block."""
    return f'name: Fixture\n\n{triggers}\n\njobs:\n{jobs}'


def job(name, runs_on='[self-hosted, static]', condition=None, steps=None, uses=None):
    """One job block, written the way the fleet writes them."""
    lines = [f'  {name}:']
    if condition is not None:
        lines.append(f'    if: {condition}')
    if uses is not None:
        lines.append(f'    uses: {uses}')
    else:
        lines.append(f'    runs-on: {runs_on}')
        lines.append('    steps:')
        lines.extend(steps if steps is not None else ['      - run: make test'])
    return '\n'.join(lines) + '\n'


CHECKOUT_STEP = ['      - uses: actions/checkout@v5']


def head_checkout_step(ref='${{ github.event.pull_request.head.sha }}'):
    return ['      - uses: actions/checkout@v5', '        with:', f'          ref: {ref}']


class SurveyTestCase(unittest.TestCase):
    """A throwaway checkout, surveyed at a stated ref."""

    repository = 'development'

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        os.makedirs(os.path.join(self.root, '.github', 'workflows'))

    def write(self, name, content):
        path = os.path.join(self.root, '.github', 'workflows', name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
        return path

    def records(self):
        repo = Repo(self.root, self.repository, github=FakeGitHub())
        return survey.survey_repository(repo, 'develop', SHA)

    def by_job(self):
        return {(record['workflow'], record['job']): record for record in self.records()}

    def one(self, name='ci.yml', job_name='build'):
        return self.by_job()[(name, job_name)]


class RecordShapeTest(SurveyTestCase):

    def test_every_record_carries_every_key(self):
        # A consumer that has to branch on shape ends up asking a
        # record a question it does not answer; the frozen survey this
        # replaces had two shapes and the second had no lane at all.
        self.write('ci.yml', workflow('on:\n  pull_request:', job('build')))
        self.write('broken.yml', 'on: pull_request\njobs: {build: {runs-on: static}}\n')
        records = self.records()
        self.assertEqual(len(records), 2)
        for record in records:
            self.assertEqual(set(record), set(survey.RECORD_DEFAULTS))

    def test_each_record_names_the_ref_and_commit_it_was_read_at(self):
        self.write('ci.yml', workflow('on:\n  pull_request:', job('build')))
        record = self.one()
        self.assertEqual(record['ref'], 'develop')
        self.assertEqual(record['sha'], SHA)
        self.assertEqual(record['repository'], 'development')

    def test_an_unexpected_key_is_refused(self):
        with self.assertRaises(survey.SurveyError):
            survey.record(repository='x', lane='pull_request')


class TriggerSpellingTest(SurveyTestCase):
    """Every trigger, in all three spellings YAML allows."""

    def assert_reached(self, triggers, events):
        self.write('ci.yml', workflow(triggers, job('build')))
        record = self.one()
        self.assertEqual(record['fork_events'], events)
        self.assertEqual(record['reached_by'], 'direct' if events else 'none')
        self.assertEqual(record['fork_reachable'], bool(events))

    def test_pull_request_in_block_form(self):
        self.assert_reached('on:\n  pull_request:\n    branches: [develop]', ['pull_request'])

    def test_pull_request_in_flow_form(self):
        self.assert_reached('on: [pull_request, merge_group]', ['pull_request'])

    def test_pull_request_as_a_bare_scalar(self):
        self.assert_reached('on: pull_request', ['pull_request'])

    def test_pull_request_target_in_block_form(self):
        self.assert_reached('on:\n  pull_request_target:\n    types: [opened]',
                            ['pull_request_target'])

    def test_pull_request_target_in_flow_form(self):
        self.assert_reached('on: [pull_request_target]', ['pull_request_target'])

    def test_pull_request_target_as_a_bare_scalar(self):
        self.assert_reached('on: pull_request_target', ['pull_request_target'])

    def test_both_events_on_one_workflow(self):
        self.assert_reached('on:\n  pull_request:\n  pull_request_target:',
                            ['pull_request', 'pull_request_target'])

    def test_pull_request_target_is_not_read_as_pull_request(self):
        # The block reader compiles to 'pull_request:' and the other two
        # are word-bounded, so the longer key is a different trigger in
        # all three spellings rather than a match for the shorter one.
        self.assert_reached('on:\n  pull_request_target:', ['pull_request_target'])

    def test_a_quoted_on_key_is_still_read_in_block_form(self):
        # The block reader anchors on the event line, never on `on:`.
        self.assert_reached('"on":\n  pull_request:', ['pull_request'])

    def test_a_quoted_on_key_hides_the_flow_form(self):
        # Documented blind spot in fork_triggers, pinned so the docstring
        # stays true; not desired behaviour.
        self.assert_reached('"on": [pull_request]', [])

    def test_a_flow_mapping_hides_the_trigger(self):
        # Documented blind spot in fork_triggers, not desired behaviour.
        self.assert_reached('on: {pull_request: null}', [])

    def test_a_workflow_no_fork_event_reaches_is_not_reachable(self):
        self.assert_reached('on:\n  push:\n    branches: [develop]', [])


class RunnerTest(SurveyTestCase):

    def runner_of(self, runs_on):
        self.write('ci.yml', workflow('on:\n  pull_request:', job('build', runs_on=runs_on)))
        return self.one()

    def test_a_fleet_label_that_looks_like_a_github_image_is_self_hosted(self):
        record = self.runner_of('[self-hosted, ubuntu-22-04, s]')
        self.assertTrue(record['self_hosted'])
        self.assertEqual(record['labels'], ['self-hosted', 'ubuntu-22-04', 's'])
        self.assertTrue(record['fork_reachable'])

    def test_the_hosted_test_is_fullmatch_because_search_loses_that_job(self):
        # 'ubuntu-22-04' and 'ubuntu-24-04' are fleet self-hosted
        # labels. The pattern finds 'ubuntu-22' inside the first, so a
        # search-based complement test reads the job as GitHub-hosted
        # and it leaves the inventory entirely -- the one direction a
        # survey of fork exposure must never fail in.
        self.assertTrue(GITHUB_HOSTED_LABEL_RE.search('ubuntu-22-04'))
        self.assertIsNone(GITHUB_HOSTED_LABEL_RE.fullmatch('ubuntu-22-04'))

    def test_github_hosted_images_still_match_whole(self):
        for label in ('ubuntu-latest', 'ubuntu-22.04', 'ubuntu-24.04-arm',
                      'windows-2022', 'macos-15', 'ubuntu-latest-large'):
            self.assertIsNotNone(GITHUB_HOSTED_LABEL_RE.fullmatch(label), label)
        self.assertFalse(self.runner_of('ubuntu-latest')['self_hosted'])

    def test_a_bound_runner_value_is_self_hosted(self):
        record = self.runner_of(
            '[self-hosted, bound-debian-13, bound-l, "bind-${{ github.run_id }}"]')
        self.assertTrue(record['self_hosted'])
        self.assertEqual(record['runner_form'], 'bound')

    def test_a_bound_runner_written_as_a_block_sequence_is_self_hosted(self):
        # The fleet writes bound runners this way, and job_level_keys
        # reports a key introducing a block as the empty string, so the
        # labels have to be gathered from the lines below it.
        body = ('  build:\n'
                '    runs-on:\n'
                '      - self-hosted\n'
                '      - bound-debian-13\n'
                '      - "bind-${{ github.run_id }}"\n'
                '    steps:\n'
                '      - run: make\n')
        self.write('ci.yml', workflow('on:\n  pull_request:', body))
        record = self.one()
        self.assertTrue(record['self_hosted'])
        self.assertEqual(record['runner_form'], 'bound')

    def test_an_unresolvable_runs_on_is_unresolved_rather_than_guessed(self):
        record = self.runner_of('${{ matrix.runner }}')
        self.assertIsNone(record['self_hosted'])
        self.assertEqual(record['runner_form'], 'expression')
        self.assertEqual(record['runs_on'], '${{ matrix.runner }}')

    def test_a_partly_unresolvable_runs_on_is_unresolved(self):
        record = self.runner_of("[self-hosted, vm, '${{ matrix.test.runs_on }}', 'xl']")
        self.assertIsNone(record['self_hosted'])
        self.assertEqual(record['runner_form'], 'expression')

    def test_a_job_calling_a_workflow_has_no_runner_rather_than_an_unresolved_one(self):
        self.write('ci.yml', workflow(
            'on:\n  pull_request:', job('call', uses='other/repo/.github/workflows/x.yml@main')))
        record = self.one(job_name='call')
        self.assertEqual(record['runner_form'], 'no-runner')
        self.assertIsNone(record['self_hosted'])
        self.assertEqual(record['uses'], 'other/repo/.github/workflows/x.yml@main')
        self.assertIsNone(record['calls'])


class GuardTest(SurveyTestCase):

    def test_the_guard_is_read_in_either_operand_order(self):
        self.write('ci.yml', workflow('on:\n  pull_request:', (
            job('forward', condition=GUARD) + job('reversed', condition=GUARD_REVERSED))))
        for name in ('forward', 'reversed'):
            record = self.one(job_name=name)
            self.assertTrue(record['guarded'], name)
            self.assertFalse(record['fork_reachable'], name)
            self.assertIn('head.repo.full_name', record['guard_if'])

    def test_a_guard_folded_over_several_lines_still_matches(self):
        body = ('  build:\n'
                '    if: >-\n'
                '      !cancelled()\n'
                "      && (github.event_name != 'pull_request'\n"
                f'          || {GUARD})\n'
                '    runs-on: [self-hosted, static]\n'
                '    steps:\n'
                '      - run: make\n')
        self.write('ci.yml', workflow('on:\n  pull_request:', body))
        self.assertTrue(self.one()['guarded'])

    def test_an_unguarded_job_records_no_guard_condition(self):
        self.write('ci.yml', workflow('on:\n  pull_request:', job('build')))
        record = self.one()
        self.assertFalse(record['guarded'])
        self.assertEqual(record['guard_if'], '')


class EventPinTest(SurveyTestCase):

    def pin(self, condition, triggers='on:\n  pull_request:\n  push:'):
        self.write('ci.yml', workflow(triggers, job('build', condition=condition)))
        return self.one()

    def test_each_of_the_four_events_pins_a_job_out_of_the_fork_lane(self):
        for event in ('schedule', 'merge_group', 'push', 'workflow_dispatch'):
            with self.subTest(event=event):
                record = self.pin(f"github.event_name == '{event}'")
                self.assertEqual(record['event_pinned'], event)
                self.assertFalse(record['fork_reachable'])

    def test_a_pinned_job_carries_the_condition_that_pinned_it(self):
        condition = "github.event_name == 'merge_group' && needs.paths.outputs.code != 'false'"
        record = self.pin(condition)
        self.assertEqual(record['pinned_if'], condition)

    def test_a_condition_naming_a_fork_event_too_is_not_a_pin(self):
        record = self.pin(
            "github.event_name == 'push' || github.event_name == 'pull_request'")
        self.assertIsNone(record['event_pinned'])
        self.assertTrue(record['fork_reachable'])

    def test_a_negated_event_test_is_not_a_pin(self):
        # It confines the job to everything else, and everything else
        # includes the fork lane.
        record = self.pin("github.event_name != 'push'")
        self.assertIsNone(record['event_pinned'])
        self.assertTrue(record['fork_reachable'])

    def test_a_parenthesised_negated_event_test_is_not_a_pin(self):
        for condition in ("!(github.event_name == 'push')", "! github.event_name == 'push'"):
            record = self.pin(condition)
            self.assertIsNone(record['event_pinned'], condition)
            self.assertTrue(record['fork_reachable'], condition)

    def test_a_pinning_event_ored_with_a_non_event_test_is_not_a_pin(self):
        # An absent input compares equal to false, so the second
        # alternative holds on a pull request and the job is not
        # confined to the push.
        record = self.pin("github.event_name == 'push' || inputs.dry_run == false")
        self.assertIsNone(record['event_pinned'])
        self.assertTrue(record['fork_reachable'])

    def test_a_pinning_event_ored_with_a_ref_test_is_not_a_pin(self):
        record = self.pin(
            "github.event_name == 'schedule'"
            " || github.ref == format('refs/heads/{0}', github.event.repository.default_branch)")
        self.assertIsNone(record['event_pinned'])
        self.assertTrue(record['fork_reachable'])

    def test_several_pinning_events_ored_together_still_pin(self):
        record = self.pin(
            "github.event_name == 'merge_group' || github.event_name == 'workflow_dispatch'")
        self.assertEqual(record['event_pinned'], 'merge_group,workflow_dispatch')
        self.assertFalse(record['fork_reachable'])

    def test_a_negated_tag_test_is_not_a_tag_pin(self):
        # TAG_GUARD_RE matches the test alone, so the negation has to be
        # read here: it is true on every pull request.
        record = self.pin("!startsWith(github.ref, 'refs/tags/')")
        self.assertIsNone(record['event_pinned'])
        self.assertTrue(record['fork_reachable'])

    def test_a_record_does_not_share_its_list_values_with_the_next(self):
        first = survey.record(repository='one')
        second = survey.record(repository='two')
        first['fork_events'].append('pull_request')
        self.assertEqual(second['fork_events'], [])

    def test_a_record_does_not_share_a_list_it_was_given(self):
        events = ['pull_request']
        row = survey.record(fork_events=events)
        row['fork_events'].append('x')
        self.assertEqual(events, ['pull_request'])

    def test_a_tag_and_push_condition_is_a_pin(self):
        record = self.pin(
            "startsWith(github.ref, 'refs/tags/') && github.event_name == 'push'")
        self.assertEqual(record['event_pinned'], 'tag-push')
        self.assertFalse(record['fork_reachable'])

    def test_a_tag_guard_beside_a_fork_event_is_not_a_pin(self):
        # The other arm of the `||` is the fork lane.
        record = self.pin(
            "github.event_name == 'pull_request' || "
            "(startsWith(github.ref, 'refs/tags/') && github.event_name == 'push')")
        self.assertIsNone(record['event_pinned'])
        self.assertTrue(record['fork_reachable'])

    def test_a_tag_condition_alone_is_a_pin(self):
        record = self.pin("startsWith(github.ref, 'refs/tags/')")
        self.assertEqual(record['event_pinned'], 'tag')

    def test_a_workflow_that_can_be_started_by_hand_says_so(self):
        record = self.pin("github.event_name == 'workflow_dispatch'",
                          triggers='on:\n  pull_request:\n  workflow_dispatch:')
        self.assertTrue(record['workflow_dispatch'])
        self.assertFalse(self.pin("github.event_name == 'push'")['workflow_dispatch'])


class CheckoutTest(SurveyTestCase):

    def test_a_job_with_no_checkout_says_so(self):
        self.write('ci.yml', workflow('on:\n  pull_request:', job('build')))
        record = self.one()
        self.assertFalse(record['checkout'])
        self.assertIsNone(record['checkout_ref'])

    def test_a_pull_request_target_job_reading_the_head_as_data_does_not_check_out(self):
        steps = ['      - uses: dorny/paths-filter@v4', '        id: filter']
        self.write('ci.yml', workflow('on:\n  pull_request_target:',
                                      job('build', steps=steps)))
        record = self.one()
        self.assertFalse(record['checkout'])
        self.assertTrue(record['fork_reachable'])

    def test_a_pull_request_target_job_checking_out_the_head_records_the_ref(self):
        self.write('ci.yml', workflow('on:\n  pull_request_target:',
                                      job('build', steps=head_checkout_step())))
        record = self.one()
        self.assertTrue(record['checkout'])
        self.assertEqual(record['checkout_ref'], '${{ github.event.pull_request.head.sha }}')
        self.assertEqual(record['fork_events'], ['pull_request_target'])

    def test_a_checkout_behind_a_step_condition_records_that_condition(self):
        steps = ['      - uses: actions/checkout@v5',
                 "        if: github.event_name == 'pull_request'"]
        self.write('ci.yml', workflow('on:\n  pull_request:', job('build', steps=steps)))
        record = self.one()
        self.assertTrue(record['checkout'])
        self.assertEqual(record['checkout_if'], "github.event_name == 'pull_request'")

    def test_an_unconditional_checkout_is_not_hidden_by_a_conditional_one_before_it(self):
        steps = ['      - uses: actions/checkout@v5',
                 "        if: github.event_name == 'merge_group'",
                 '      - run: gh pr checkout "$NUMBER"']
        self.write('ci.yml', workflow('on:\n  pull_request:', job('build', steps=steps)))
        record = self.one()
        self.assertTrue(record['checkout'])
        self.assertEqual(record['checkout_if'], '')

    def test_a_checkout_written_as_a_script_counts(self):
        for script in ('gh pr checkout "$NUMBER"', 'git fetch origin pull/1/head'):
            with self.subTest(script=script):
                self.write('ci.yml', workflow('on:\n  pull_request:',
                                              job('build', steps=[f'      - run: {script}'])))
                self.assertTrue(self.one()['checkout'])


class WorkflowCallTest(SurveyTestCase):
    """A callee is only as reachable as the callers that can reach it."""

    CALLEE = workflow('on:\n  workflow_call:', job('lane'))

    def caller(self, jobs):
        self.write('callee.yml', self.CALLEE)
        self.write('caller.yml', workflow('on:\n  pull_request:', jobs))
        return self.by_job()[('callee.yml', 'lane')]

    def test_a_callee_reached_from_an_unguarded_caller_is_fork_reachable(self):
        record = self.caller(job('open', uses='./.github/workflows/callee.yml'))
        self.assertTrue(record['fork_reachable'])
        self.assertEqual(record['fork_events'], ['pull_request'])
        self.assertEqual(record['reached_by'], 'workflow_call')
        self.assertEqual([(v['job'], v['guarded']) for v in record['reached_via']],
                         [('open', False)])

    def test_a_callee_reached_only_from_a_guarded_caller_is_not_fork_reachable(self):
        record = self.caller(
            job('shut', condition=GUARD, uses='./.github/workflows/callee.yml'))
        self.assertFalse(record['fork_reachable'])
        self.assertEqual(record['fork_events'], [])
        # The edge is still recorded: "reached only through a guarded
        # caller" is why the lane is safe, and a reader cannot see it
        # from an absent record.
        self.assertEqual([(v['job'], v['guarded']) for v in record['reached_via']],
                         [('shut', True)])
        self.assertIn('head.repo.full_name', record['reached_via'][0]['if'])

    def test_a_callee_reached_from_both_kinds_of_caller_is_fork_reachable(self):
        record = self.caller(
            job('shut', condition=GUARD, uses='./.github/workflows/callee.yml')
            + job('open', uses='./.github/workflows/callee.yml'))
        self.assertTrue(record['fork_reachable'])
        self.assertEqual(sorted(v['job'] for v in record['reached_via']), ['open', 'shut'])

    def test_a_callee_reached_only_from_a_pinned_caller_is_not_fork_reachable(self):
        record = self.caller(job('merge_only',
                                 condition="github.event_name == 'merge_group'",
                                 uses='./.github/workflows/callee.yml'))
        self.assertFalse(record['fork_reachable'])
        self.assertEqual(record['reached_via'][0]['event_pinned'], 'merge_group')

    def test_the_calling_job_records_what_it_calls(self):
        self.caller(job('open', uses='./.github/workflows/callee.yml'))
        caller = self.by_job()[('caller.yml', 'open')]
        self.assertEqual(caller['calls'], 'callee.yml')
        self.assertEqual(caller['uses'], './.github/workflows/callee.yml')

    def test_a_callee_nobody_reaches_from_a_fork_lane_is_not_reachable(self):
        self.write('callee.yml', self.CALLEE)
        self.write('caller.yml', workflow(
            'on:\n  schedule:\n    - cron: 0 0 * * 0',
            job('nightly', uses='./.github/workflows/callee.yml')))
        record = self.by_job()[('callee.yml', 'lane')]
        self.assertFalse(record['fork_reachable'])
        self.assertEqual(record['reached_via'], [])

    def test_a_chain_of_local_calls_is_followed(self):
        self.write('inner.yml', workflow('on:\n  workflow_call:', job('deep')))
        self.write('middle.yml', workflow(
            'on:\n  workflow_call:', job('hop', uses='./.github/workflows/inner.yml')))
        self.write('caller.yml', workflow(
            'on:\n  pull_request:', job('open', uses='./.github/workflows/middle.yml')))
        self.assertTrue(self.by_job()[('inner.yml', 'deep')]['fork_reachable'])


class UnreadableWorkflowTest(SurveyTestCase):

    def test_a_workflow_the_parse_finds_no_jobs_in_is_an_error_record(self):
        self.write('broken.yml', 'on: pull_request\njobs: {build: {runs-on: static}}\n')
        records = self.records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['workflow'], 'broken.yml')
        self.assertIn('no jobs', records[0]['error'])
        self.assertIsNone(records[0]['job'])

    def test_a_workflow_symlinked_out_of_the_checkout_is_refused_not_followed(self):
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        target = os.path.join(outside, 'planted.yml')
        with open(target, 'w', encoding='utf-8') as f:
            f.write(workflow('on:\n  pull_request:', job('build')))
        os.symlink(target, os.path.join(self.root, '.github', 'workflows', 'link.yml'))
        records = self.records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['workflow'], 'link.yml')
        self.assertIn('not a readable file', records[0]['error'])

    def test_a_checkout_with_no_workflows_directory_yields_nothing(self):
        shutil.rmtree(os.path.join(self.root, '.github', 'workflows'))
        self.assertEqual(self.records(), [])


class CheckoutRefusalTest(unittest.TestCase):
    """The checkout must be its repository's default branch, or there is no survey."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.env = dict(os.environ)
        self.env['GIT_CONFIG_GLOBAL'] = os.devnull
        self.env['GIT_CONFIG_SYSTEM'] = os.devnull
        self.git('init', '-q', '-b', 'develop')
        self.git('config', 'user.email', 'test@example.com')
        self.git('config', 'user.name', 'Test')
        self.git('commit', '-q', '--allow-empty', '-m', 'first')
        self.sha = self.capture('rev-parse', 'HEAD')
        self.git('update-ref', 'refs/remotes/origin/develop', self.sha)
        self.git('symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/develop')

    def git(self, *args):
        subprocess.run(['git', *args], cwd=self.root, env=self.env, check=True,
                       stdout=subprocess.DEVNULL)

    def capture(self, *args):
        return subprocess.run(['git', *args], cwd=self.root, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def repo(self, responses=None):
        return Repo(self.root, 'teneral', github=FakeGitHub(responses))

    def test_a_checkout_at_the_default_branch_tip_resolves(self):
        self.assertEqual(survey.resolve_checkout(self.repo()), ('develop', self.sha))

    def test_a_checkout_on_another_branch_is_refused(self):
        self.git('checkout', '-q', '-b', 'feature')
        self.git('commit', '-q', '--allow-empty', '-m', 'second')
        with self.assertRaises(survey.SurveyError) as caught:
            survey.resolve_checkout(self.repo())
        self.assertIn('not the tip of its default branch develop', str(caught.exception))

    def test_a_checkout_with_uncommitted_changes_is_refused(self):
        with open(os.path.join(self.root, 'extra.txt'), 'w', encoding='utf-8') as f:
            f.write('what the survey would have read\n')
        with self.assertRaises(survey.SurveyError) as caught:
            survey.resolve_checkout(self.repo())
        self.assertIn('uncommitted or untracked', str(caught.exception))

    def test_a_clone_without_origin_head_asks_github_which_branch_is_default(self):
        self.git('symbolic-ref', '-d', 'refs/remotes/origin/HEAD')
        responses = {'api repos/shakenfist/teneral --jq .default_branch':
                     CompletedCommand(stdout='develop\n')}
        repo = self.repo(responses)
        self.assertEqual(survey.resolve_checkout(repo), ('develop', self.sha))
        self.assertEqual(repo.github.calls,
                         ['api repos/shakenfist/teneral --jq .default_branch'])

    def test_a_clone_github_cannot_be_asked_about_is_refused(self):
        self.git('symbolic-ref', '-d', 'refs/remotes/origin/HEAD')
        with self.assertRaises(survey.SurveyError) as caught:
            survey.resolve_checkout(self.repo())
        self.assertIn('no resolved origin/HEAD', str(caught.exception))

    def test_a_clone_with_no_remote_ref_for_its_default_branch_is_refused(self):
        self.git('update-ref', '-d', 'refs/remotes/origin/develop')
        self.git('symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/develop')
        with self.assertRaises(survey.SurveyError) as caught:
            survey.resolve_checkout(self.repo())
        self.assertIn('has no refs/remotes/origin/develop', str(caught.exception))

    def test_a_directory_that_is_not_a_checkout_is_refused(self):
        plain = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, plain, ignore_errors=True)
        with self.assertRaises(survey.SurveyError) as caught:
            survey.resolve_checkout(Repo(plain, 'teneral', github=FakeGitHub()))
        self.assertIn('is not a git checkout', str(caught.exception))


class ScopeTest(unittest.TestCase):

    def test_the_scope_is_the_audit_matrix_less_the_partially_scoped(self):
        scope = survey.full_scope_repositories(REPO_ROOT)
        from audit.scope import matrix_repos
        matrix = matrix_repos(REPO_ROOT)
        partial = [name for name in matrix
                   if REPO_OVERRIDES.get(name, {}).get('only_checks')]
        self.assertEqual(scope, [name for name in matrix if name not in partial])
        self.assertTrue(partial, 'the audit scopes some repositories to a subset of checks')
        for name in partial:
            self.assertNotIn(name, scope)

    def test_the_survey_says_where_it_read_its_scope(self):
        from audit.scope import MATRIX_WORKFLOW
        self.assertEqual(MATRIX_WORKFLOW, '.github/workflows/consistency-audit.yml')
        self.assertTrue(os.path.isfile(os.path.join(REPO_ROOT, MATRIX_WORKFLOW)))


class ArgumentTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name

    def arguments(self, clones=None, repo_path=()):
        return argparse.Namespace(clones=clones, repo_path=list(repo_path))

    def test_a_missing_clone_is_refused_rather_than_skipped(self):
        scope = survey.full_scope_repositories(REPO_ROOT)
        with self.assertRaises(survey.SurveyError) as caught:
            survey.checkouts_from_arguments(self.arguments(clones=self.root), scope)
        self.assertIn('no checkout at', str(caught.exception))

    def test_a_directory_of_clones_covers_every_repository_in_scope(self):
        scope = survey.full_scope_repositories(REPO_ROOT)
        for name in scope:
            os.makedirs(os.path.join(self.root, name))
        pairs = survey.checkouts_from_arguments(self.arguments(clones=self.root), scope)
        self.assertEqual([name for name, _ in pairs], scope)

    def test_a_repo_path_named_for_something_out_of_scope_is_refused(self):
        path = os.path.join(self.root, 'homebrew-tap')
        os.makedirs(path)
        with self.assertRaises(survey.SurveyError) as caught:
            survey.checkouts_from_arguments(
                self.arguments(repo_path=[path]), survey.full_scope_repositories(REPO_ROOT))
        self.assertIn('does not measure in full', str(caught.exception))

    def test_no_arguments_is_refused(self):
        with self.assertRaises(survey.SurveyError):
            survey.checkouts_from_arguments(self.arguments(), ['development'])


class NoLabelSetTest(unittest.TestCase):
    """The tool must not become a fourth copy of the runner label set."""

    def setUp(self):
        with open(TOOL_PATH, encoding='utf-8') as f:
            self.source = f.read()
        self.tree = ast.parse(self.source)

    def test_the_tool_defines_no_runner_label_set_of_its_own(self):
        for node in ast.walk(self.tree):
            if not isinstance(node, (ast.Set, ast.List, ast.Tuple)):
                continue
            strings = {element.value for element in node.elts
                       if isinstance(element, ast.Constant) and isinstance(element.value, str)}
            named = strings & RUNNER_LABELS
            self.assertFalse(
                named, f'tools/fork-lane-survey.py collects runner labels {sorted(named)}; '
                       f'the self-hosted test is the complement of GITHUB_HOSTED_LABEL_RE '
                       f'and needs no list')

    def test_the_tool_does_not_import_yaml(self):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or '']
            else:
                continue
            for name in names:
                self.assertNotEqual(name.split('.')[0], 'yaml')

    def test_yaml_is_not_in_the_import_graph(self):
        # The audit package is stdlib only and the survey shares its
        # parse, so a PyYAML anywhere under it would be a dependency the
        # audit runner does not install.
        program = (
            'import importlib.util, sys\n'
            f'spec = importlib.util.spec_from_file_location("t", {TOOL_PATH!r})\n'
            'module = importlib.util.module_from_spec(spec)\n'
            'spec.loader.exec_module(module)\n'
            'print([name for name in sys.modules if name.split(".")[0] == "yaml"])\n'
        )
        result = subprocess.run([sys.executable, '-I', '-c', program],
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), '[]')


class OneCheckoutTestCase(unittest.TestCase):
    """A real one-repository checkout, driven through main()."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.join(self._tmp.name, 'development')
        os.makedirs(os.path.join(self.root, '.github', 'workflows'))
        with open(os.path.join(self.root, '.github', 'workflows', 'ci.yml'),
                  'w', encoding='utf-8') as f:
            f.write(workflow('on:\n  pull_request:', job('build', steps=CHECKOUT_STEP)))
        self.env = dict(os.environ)
        self.env['GIT_CONFIG_GLOBAL'] = os.devnull
        self.env['GIT_CONFIG_SYSTEM'] = os.devnull
        for args in (('init', '-q', '-b', 'main'),
                     ('config', 'user.email', 'test@example.com'),
                     ('config', 'user.name', 'Test'),
                     ('add', '-A'),
                     ('commit', '-q', '-m', 'first')):
            subprocess.run(['git', *args], cwd=self.root, env=self.env, check=True,
                           stdout=subprocess.DEVNULL)
        self.sha = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=self.root, env=self.env,
                                  check=True, capture_output=True, text=True).stdout.strip()
        for args in (('update-ref', 'refs/remotes/origin/main', self.sha),
                     ('symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')):
            subprocess.run(['git', *args], cwd=self.root, env=self.env, check=True,
                           stdout=subprocess.DEVNULL)

    def run_tool(self, *argv):
        """main() with its summary and any JSON kept out of the test output."""
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return survey.main(list(argv))


class EndToEndTest(OneCheckoutTestCase):
    """One checkout through main(), as a run of the tool actually goes."""

    def test_a_run_writes_a_survey_naming_its_scope_and_its_refs(self):
        output = os.path.join(self._tmp.name, 'survey.json')
        self.assertEqual(self.run_tool('--repo-path', self.root, '--output', output), 0)
        with open(output, encoding='utf-8') as f:
            written = json.load(f)
        self.assertEqual(written['matrix_source']['workflow'],
                         '.github/workflows/consistency-audit.yml')
        self.assertIn('only_checks', written['matrix_source']['scoped_out'])
        self.assertEqual(written['surveyed'],
                         [{'repository': 'development', 'ref': 'main', 'sha': self.sha,
                           'path': self.root}])
        self.assertEqual(len(written['records']), 1)
        record = written['records'][0]
        self.assertTrue(record['fork_reachable'])
        self.assertTrue(record['self_hosted'])
        self.assertTrue(record['checkout'])
        self.assertEqual(record['sha'], self.sha)

    def test_a_run_against_a_missing_checkout_exits_non_zero(self):
        absent = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, absent, ignore_errors=True)
        self.assertEqual(self.run_tool('--repo-path', os.path.join(absent, 'development')), 1)


def verdict(repository='development', workflow_name='ci.yml', job_name='build', **overrides):
    """One verdict, with every key the rubric's schema fixes."""
    record = {
        'repository': repository,
        'workflow': workflow_name,
        'job': job_name,
        'runs_on': '[self-hosted, static]',
        'exposure': 'RUNS_PR_CODE',
        'fails': ['a'],
        'remedy': 'guard',
        'remedy_in_place': False,
        'reason': 'Runs tools/build.sh from the checkout.',
    }
    record.update(overrides)
    return record


class InScopeTest(SurveyTestCase):
    """Which jobs the reconciliation says a verdict is owed for."""

    def keys(self):
        return survey.in_scope_jobs(self.records())

    def test_a_self_hosted_fork_reachable_job_is_in_scope(self):
        self.write('ci.yml', workflow('on:\n  pull_request:', job('build')))
        self.assertEqual(self.keys(), [('development', 'ci.yml', 'build')])

    def test_an_unresolved_runner_is_in_scope_rather_than_exempt(self):
        # The direction the whole plan takes: a runs-on the parse cannot
        # resolve may well be one of ours, so it is classified rather
        # than dropped for being harder to read.
        self.write('ci.yml', workflow('on:\n  pull_request:',
                                      job('build', runs_on='${{ inputs.runs_on }}')))
        self.assertIsNone(self.one()['self_hosted'])
        self.assertEqual(self.keys(), [('development', 'ci.yml', 'build')])

    def test_a_job_calling_another_repository_is_in_scope(self):
        self.write('ci.yml', workflow(
            'on:\n  pull_request:',
            job('review', uses='shakenfist/actions/.github/workflows/pr-auto-review.yml@main')))
        self.assertEqual(self.keys(), [('development', 'ci.yml', 'review')])

    def test_a_github_hosted_job_is_not_in_scope(self):
        self.write('ci.yml', workflow('on:\n  pull_request:',
                                      job('build', runs_on='ubuntu-latest')))
        self.assertEqual(self.keys(), [])

    def test_a_guarded_job_is_not_in_scope(self):
        self.write('ci.yml', workflow('on:\n  pull_request:', job('build', condition=GUARD)))
        self.assertEqual(self.keys(), [])

    def test_an_event_pinned_job_is_not_in_scope(self):
        self.write('ci.yml', workflow(
            'on:\n  pull_request:\n  merge_group:',
            job('build', condition="github.event_name == 'merge_group'")))
        self.assertEqual(self.keys(), [])


class VerdictValueTest(unittest.TestCase):
    """The values every later phase reads without re-checking them."""

    def problems(self, *verdicts):
        return survey.verdict_problems(list(verdicts))

    def test_a_complete_verdict_is_no_problem(self):
        self.assertEqual(self.problems(verdict()), [])

    def test_an_exposure_outside_the_five_is_reported(self):
        found = self.problems(verdict(exposure='RUNS_FORK_CODE'))
        self.assertEqual(len(found), 1)
        self.assertIn('is not one of', found[0])

    def test_each_of_the_five_exposures_is_accepted(self):
        for exposure in survey.EXPOSURES:
            fails = ['a'] if exposure == 'RUNS_PR_CODE' else []
            self.assertEqual(self.problems(verdict(exposure=exposure, fails=fails,
                                                   remedy='allowlist')), [])

    def test_a_remedy_outside_the_four_is_reported(self):
        found = self.problems(verdict(remedy='ignore'))
        self.assertEqual(len(found), 1)
        self.assertIn('remedy "ignore"', found[0])

    def test_each_of_the_four_remedies_is_accepted(self):
        for remedy in survey.REMEDIES:
            self.assertEqual(self.problems(verdict(remedy=remedy)), [])

    def test_an_empty_reason_is_reported(self):
        self.assertIn('the reason is empty', self.problems(verdict(reason=''))[0])

    def test_a_reason_of_whitespace_is_reported(self):
        self.assertIn('the reason is empty', self.problems(verdict(reason='   \n'))[0])

    def test_a_part_outside_the_four_is_reported(self):
        self.assertIn('not one of the four parts', self.problems(verdict(fails=['e']))[0])

    def test_runs_pr_code_failing_none_of_the_four_is_a_contradiction(self):
        # A lane cannot execute branch content and fail none of the
        # four; that is a wrong entry rather than a safe lane.
        found = self.problems(verdict(exposure='RUNS_PR_CODE', fails=[]))
        self.assertEqual(len(found), 1)
        self.assertIn('empty fails', found[0])

    def test_reads_pr_code_failing_none_of_the_four_is_not(self):
        # The safest lane shape in the fleet: a reader whose tooling and
        # configuration are all the base branch's.
        self.assertEqual(
            self.problems(verdict(exposure='READS_PR_CODE', fails=[], remedy='allowlist')), [])

    def test_a_verdict_missing_a_key_is_a_problem_not_a_traceback(self):
        short = verdict()
        del short['fails']
        found = self.problems(short)
        self.assertEqual(len(found), 1)
        self.assertIn('missing key(s) fails', found[0])

    def test_an_unexpected_key_is_reported(self):
        self.assertIn('unexpected key(s) extra', self.problems(verdict(extra=1))[0])

    def test_fails_written_as_a_string_is_reported(self):
        self.assertIn('fails is not a list', self.problems(verdict(fails='ab'))[0])

    def test_remedy_in_place_must_be_a_boolean(self):
        self.assertIn('not a boolean', self.problems(verdict(remedy_in_place='yes'))[0])

    def test_a_verdict_that_is_not_an_object_is_reported(self):
        self.assertIn('not an object', self.problems('ci.yml')[0])

    def test_every_problem_names_the_job_it_is_about(self):
        found = self.problems(verdict(repository='ryll', job_name='gitleaks', remedy='ignore'))
        self.assertTrue(found[0].startswith('ryll:ci.yml:gitleaks:'), found[0])


class ReconcileTest(unittest.TestCase):
    """The job set and the verdicts held against each other."""

    def test_a_matching_pair_is_no_problem(self):
        key = ('development', 'ci.yml', 'build')
        self.assertEqual(survey.reconcile([key], [verdict()]), [])

    def test_a_job_with_no_verdict_is_reported(self):
        found = survey.reconcile([('development', 'ci.yml', 'build')], [])
        self.assertEqual(len(found), 1)
        self.assertIn('no verdict names it', found[0])

    def test_a_verdict_with_no_job_is_reported(self):
        found = survey.reconcile([], [verdict()])
        self.assertEqual(len(found), 1)
        self.assertIn('finds no such in-scope job', found[0])

    def test_two_verdicts_for_one_job_are_reported(self):
        key = ('development', 'ci.yml', 'build')
        found = survey.reconcile([key], [verdict(), verdict(reason='Again.')])
        self.assertEqual(len(found), 1)
        self.assertIn('2 verdicts for one job', found[0])

    def test_the_committed_verdicts_reconcile_against_the_committed_snapshot(self):
        # What the pre-commit hook runs, as a test as well, because the
        # suite is what a contributor runs before the hook does.
        with open(survey.VERDICTS_FILE, encoding='utf-8') as f:
            verdicts = json.load(f)['verdicts']
        with open(survey.SNAPSHOT_FILE, encoding='utf-8') as f:
            keys = [tuple(entry) for entry in json.load(f)['in_scope']]
        self.assertEqual(survey.reconcile(keys, verdicts), [])
        self.assertEqual(survey.verdict_problems(verdicts), [])


class CheckModeTest(OneCheckoutTestCase):
    """Both check modes through main(), with the files they read faked.

    The checkout the base class builds gives `--check` something real
    to survey, and a path beside it something real to miss.
    """

    def setUp(self):
        super().setUp()
        self.verdicts_file = os.path.join(self._tmp.name, 'verdicts.json')
        self.snapshot_file = os.path.join(self._tmp.name, 'snapshot.json')
        for name, path in (('VERDICTS_FILE', self.verdicts_file),
                           ('SNAPSHOT_FILE', self.snapshot_file)):
            self.addCleanup(setattr, survey, name, getattr(survey, name))
            setattr(survey, name, path)
        patcher = mock.patch.object(survey, 'full_scope_repositories', return_value=['development'])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.key = ['development', 'ci.yml', 'build']
        self.write_verdicts(verdict())
        self.write_snapshot([self.key])

    def write_verdicts(self, *verdicts):
        with open(self.verdicts_file, 'w', encoding='utf-8') as f:
            json.dump({'verdicts': list(verdicts)}, f)

    def write_snapshot(self, keys, surveyed=None):
        with open(self.snapshot_file, 'w', encoding='utf-8') as f:
            json.dump({'surveyed': surveyed if surveyed is not None else [{'repository': 'development'}],
                       'in_scope': keys}, f)

    def test_check_snapshot_passes_with_no_clones_present(self):
        # The whole reason the snapshot form exists: ci.yml runs
        # `pre-commit run --all-files` with this repository alone checked
        # out, so the hook must not ask for a sibling checkout.
        self.assertEqual(self.run_tool('--check-snapshot'), 0)

    def test_check_snapshot_fails_when_a_repository_in_scope_is_not_surveyed(self):
        self.write_snapshot([self.key], surveyed=[])
        self.assertEqual(self.run_tool('--check-snapshot'), 1)

    def test_check_snapshot_fails_when_it_surveys_a_repository_out_of_scope(self):
        self.write_snapshot([self.key], surveyed=[{'repository': 'development'}, {'repository': 'gone'}])
        self.assertEqual(self.run_tool('--check-snapshot'), 1)

    def test_check_snapshot_fails_when_emptied_along_with_the_verdicts(self):
        self.write_snapshot([])
        self.write_verdicts()
        self.assertEqual(self.run_tool('--check-snapshot'), 1)

    def test_a_verdict_name_with_a_workflow_command_is_not_printed_raw(self):
        self.write_verdicts(verdict(), verdict(job='::error::x', remedy='ignore'))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(survey.main(['--check-snapshot']), 1)
        self.assertNotIn(':::error::x', err.getvalue())
        self.assertIn("'::error::x'", err.getvalue())

    def test_check_snapshot_fails_on_a_job_with_no_verdict(self):
        self.write_snapshot([self.key, ['development', 'ci.yml', 'other']])
        self.assertEqual(self.run_tool('--check-snapshot'), 1)

    def test_check_snapshot_fails_on_a_verdict_with_no_job(self):
        self.write_snapshot([])
        self.assertEqual(self.run_tool('--check-snapshot'), 1)

    def test_check_snapshot_fails_on_a_verdict_value_outside_the_rubric(self):
        self.write_verdicts(verdict(remedy='ignore'))
        self.assertEqual(self.run_tool('--check-snapshot'), 1)

    def test_check_snapshot_fails_when_the_snapshot_is_not_there(self):
        os.remove(self.snapshot_file)
        self.assertEqual(self.run_tool('--check-snapshot'), 1)

    def test_check_passes_against_a_checkout_the_verdicts_match(self):
        self.assertEqual(self.run_tool('--check', '--repo-path', self.root), 0)

    def test_check_fails_when_a_clone_it_was_asked_to_read_is_missing(self):
        # A gate that passes because there was nothing to read has
        # measured nothing, so the absent checkout is the failure.
        absent = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, absent, ignore_errors=True)
        self.assertEqual(
            self.run_tool('--check', '--repo-path', os.path.join(absent, 'development')), 1)

    def test_check_of_one_repository_ignores_the_verdicts_of_the_others(self):
        self.write_verdicts(verdict(), verdict(repository='kerbside'))
        self.assertEqual(self.run_tool('--check', '--repo-path', self.root), 0)

    def test_check_snapshot_notes_a_snapshot_read_at_another_commit_than_its_verdicts(self):
        with open(self.snapshot_file, 'w', encoding='utf-8') as f:
            json.dump({'surveyed': [{'repository': 'development', 'ref': 'main', 'sha': 'a' * 40}],
                       'in_scope': [self.key]}, f)
        with open(self.verdicts_file, 'w', encoding='utf-8') as f:
            json.dump({'verdicts': [verdict()],
                       'sources': {'development': {'ref': 'main', 'sha': 'b' * 10}}}, f)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(survey.main(['--check-snapshot']), 0)
        self.assertIn('development: the snapshot was surveyed at', err.getvalue())

    def test_a_snapshot_repository_name_with_a_workflow_command_is_not_printed_raw(self):
        with open(self.snapshot_file, 'w', encoding='utf-8') as f:
            json.dump({'surveyed': [{'repository': '::error::x', 'sha': 'a' * 40}],
                       'in_scope': [self.key]}, f)
        with open(self.verdicts_file, 'w', encoding='utf-8') as f:
            json.dump({'verdicts': [verdict()],
                       'sources': {'::error::x': {'ref': 'main', 'sha': 'b' * 10}}}, f)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            survey.main(['--check-snapshot'])
        self.assertIn('the snapshot was surveyed at', err.getvalue())
        self.assertNotIn(':::error::x', err.getvalue())
        self.assertNotIn('\n::error::x', '\n' + err.getvalue())

    def test_a_verdict_file_without_a_verdicts_list_is_an_error_not_a_traceback(self):
        with open(self.verdicts_file, 'w', encoding='utf-8') as f:
            json.dump({}, f)
        self.assertEqual(self.run_tool('--check-snapshot'), 1)

    def test_check_fails_on_a_job_the_verdicts_do_not_name(self):
        self.write_verdicts()
        self.assertEqual(self.run_tool('--check', '--repo-path', self.root), 1)

    def test_check_fails_on_an_unreadable_workflow(self):
        with open(os.path.join(self.root, '.github', 'workflows', 'broken.yml'), 'w', encoding='utf-8') as f:
            f.write('# no jobs here\n')
        self.assertEqual(self.run_tool('--check', '--repo-path', self.root), 1)

    def test_check_does_not_read_the_snapshot(self):
        # The live-clone form must not be able to pass on a stale
        # snapshot, which is why it re-surveys rather than reading one.
        os.remove(self.snapshot_file)
        self.assertEqual(self.run_tool('--check', '--repo-path', self.root), 0)

    def test_asking_to_check_and_write_the_snapshot_together_is_refused(self):
        before = open(self.snapshot_file, encoding='utf-8').read()
        self.assertEqual(self.run_tool('--check', '--write-snapshot', '--repo-path', self.root), 1)
        self.assertEqual(before, open(self.snapshot_file, encoding='utf-8').read())

    def test_asking_for_both_check_modes_is_refused(self):
        self.assertEqual(self.run_tool('--check', '--check-snapshot', '--repo-path', self.root), 1)

    def test_write_snapshot_writes_the_set_check_snapshot_then_passes_against(self):
        os.remove(self.snapshot_file)
        self.write_whole_scope_snapshot()
        with open(self.snapshot_file, encoding='utf-8') as f:
            written = json.load(f)
        self.assertEqual(written['in_scope'], [self.key])
        self.assertEqual(written['surveyed'],
                         [{'repository': 'development', 'ref': 'main', 'sha': self.sha}])
        self.assertEqual(self.run_tool('--check-snapshot'), 0)

    def write_whole_scope_snapshot(self):
        # The scope is this one repository, so its parent is the whole clone set.
        with mock.patch.object(survey, 'full_scope_repositories', return_value=['development']):
            self.assertEqual(self.run_tool('--write-snapshot', '--clones', os.path.dirname(self.root)), 0)

    def test_write_snapshot_refuses_a_single_repository(self):
        with open(self.snapshot_file, encoding='utf-8') as f:
            before = f.read()
        self.assertEqual(self.run_tool('--write-snapshot', '--repo-path', self.root), 1)
        with open(self.snapshot_file, encoding='utf-8') as f:
            self.assertEqual(f.read(), before)

    def test_check_snapshot_fails_on_a_recorded_workflow_error(self):
        with open(self.snapshot_file, encoding='utf-8') as f:
            data = json.load(f)
        data['errors'] = ['development:ci.yml: no jobs could be read from this workflow']
        with open(self.snapshot_file, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        self.assertEqual(self.run_tool('--check-snapshot'), 1)

    def test_the_snapshot_records_no_checkout_path(self):
        # The checkout is a throwaway directory on one machine, and a
        # committed file dated to a directory is dated to nothing.
        os.remove(self.snapshot_file)
        self.write_whole_scope_snapshot()
        with open(self.snapshot_file, encoding='utf-8') as f:
            self.assertNotIn(self.root, f.read())


if __name__ == '__main__':
    unittest.main()
