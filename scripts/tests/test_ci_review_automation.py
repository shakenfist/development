#!/usr/bin/env python3

"""Tests for the CiReviewAutomation check in audit/checks/ci_workflows.py.

Its fork gate is tested in test_ci_review_fork_gate.py.

Run with: python3 scripts/tests/test_ci_review_automation.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import ci_workflows  # noqa: E402
from tests.base import CheckTestCase, REPO_ROOT  # noqa: E402
from tests.ci_review_fixtures import REVIEWER_WORKFLOW, template_workflow  # noqa: E402

CI_REVIEW_DEVELOPER_WORKFLOWS = ci_workflows.CI_REVIEW_DEVELOPER_WORKFLOWS
CI_REVIEW_FORK_GATED_WORKFLOWS = ci_workflows.CI_REVIEW_FORK_GATED_WORKFLOWS
CI_REVIEW_SHARED_ACTION = ci_workflows.CI_REVIEW_SHARED_ACTION
CI_REVIEW_REUSABLE_WORKFLOW = ci_workflows.CI_REVIEW_REUSABLE_WORKFLOW
CI_REVIEW_TRIGGER_ACTION = ci_workflows.CI_REVIEW_TRIGGER_ACTION
CI_REVIEW_REF_ACTION = ci_workflows.CI_REVIEW_REF_ACTION
RETIRED_ADDRESSER_SCRIPTS = ci_workflows.RETIRED_ADDRESSER_SCRIPTS
RETIRED_ADDRESSER_WORKFLOW = ci_workflows.RETIRED_ADDRESSER_WORKFLOW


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


if __name__ == '__main__':
    unittest.main()
