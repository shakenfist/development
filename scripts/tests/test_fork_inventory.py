#!/usr/bin/env python3

"""Tests for the ForkInventory check in audit/checks/ci_workflows.py.

ForkGuards is tested in test_fork_guards.py.

Run with: python3 scripts/tests/test_fork_inventory.py
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import ci_workflows  # noqa: E402
from audit.github import FakeGitHub  # noqa: E402
from audit.repo import Repo  # noqa: E402
from audit.text import workflows  # noqa: E402
from tests.base import CheckTestCase, FixtureRepo  # noqa: E402
from tests.fork_lane_fixtures import (  # noqa: E402
    BOUND_RUNNER, FLEET_RUNNER, FORK_GUARD, fork_job, FORK_LANE_CORPUS, fork_workflow, HEAD_CHECKOUT_STEPS,
    HOSTED_RUNNER, ON_PULL_REQUEST, ON_PULL_REQUEST_TARGET, ON_PUSH, ON_WORKFLOW_CALL, OVERLAPPING_RUNNER,
    PULL_REQUEST_SPELLINGS, PULL_REQUEST_TARGET_SPELLINGS, raw_job,
)
from tests.test_fork_lane_survey import load_tool  # noqa: E402

#: A sha the corpus is surveyed at. Nothing reads it but the record.
CORPUS_SHA = 'f' * 40

fork_lane_survey = load_tool()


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
