#!/usr/bin/env python3

"""Tests for the ForkGuards check in audit/checks/ci_workflows.py.

ForkInventory is tested in test_fork_inventory.py.

Run with: python3 scripts/tests/test_fork_guards.py
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import ci_workflows  # noqa: E402
from audit.text import workflows  # noqa: E402
from tests.base import CheckTestCase  # noqa: E402
from tests.fork_lane_fixtures import (  # noqa: E402
    DATA_ONLY_STEPS, FLEET_RUNNER, FORK_GUARD, FORK_GUARD_REVERSED, fork_job, FORK_LANE_CORPUS, fork_workflow,
    HEAD_CHECKOUT_STEPS, head_job, HOSTED_RUNNER, ON_PULL_REQUEST, ON_PULL_REQUEST_TARGET, ON_PUSH,
    OVERLAPPING_RUNNER, PRT_CALL, PULL_REQUEST_SPELLINGS, PULL_REQUEST_TARGET_SPELLINGS, raw_job,
)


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


if __name__ == '__main__':
    unittest.main()
