#!/usr/bin/env python3

"""Tests for CiReviewAutomation's fork gate, in audit/checks/ci_review_automation.py.

The rest of that check is tested in test_ci_review_automation.py.

Run with: python3 scripts/tests/test_ci_review_fork_gate.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import ci_review_automation  # noqa: E402
from tests.base import CheckTestCase  # noqa: E402
from tests.ci_review_fixtures import REVIEWER_WORKFLOW, template_workflow  # noqa: E402


class ForkGateAndConfirmStepTest(CheckTestCase):
    """Deployed copies must carry the fork gate and the confirm step.

    Both were fixed in the templates (shakenfist/development#172, #174),
    and every adopter had copied the earlier versions verbatim, so the
    fix reaches the fleet only if the criterion measures it. Each case
    below is a mutation of the real template, so a template edit that
    the criterion no longer accepts fails here rather than in twenty
    repositories on the next scheduled run.
    """

    check_class = ci_review_automation.CiReviewAutomation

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
        findings = ci_review_automation.fork_gate_findings('pr-re-review.yml', re_review)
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


if __name__ == '__main__':
    unittest.main()
