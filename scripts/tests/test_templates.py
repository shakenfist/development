#!/usr/bin/env python3

"""Tests for the template caller convention, documented in docs/templates.md.

A template that is meant to be identical in every repository is a
caller stub: it holds triggers, permissions and inputs, and delegates
the work to `shakenfist/actions`. The alternative is that it stays a
copied template and its README says how drift in the copies is caught.
These tests hold the first half of that convention to the tree.

The list below is the measurement. A conversion that does not append to
it is unmeasured, which is the failure these tests exist to make loud:
`test_the_list_names_every_caller_stub` fails on a template that became
a stub without being listed, and `test_every_listed_template_exists`
fails on a list entry that names a file that is not there.

Run with: python3 scripts/tests/test_templates.py
"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.text.workflows import (  # noqa: E402
    indented_block, steps_region, workflow_header, workflow_job_blocks)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

TEMPLATES = os.path.join(REPO_ROOT, 'templates')

#: Templates converted to caller stubs, each with the one
#: `shakenfist/actions` reference it exists to call. The reference is
#: part of the entry rather than inferred, because "calls something in
#: shakenfist/actions" does not identify a stub on its own: a template
#: can call the pr-bot-trigger composite action while delegating its
#: actual work to a local workflow, and would satisfy a looser predicate
#: while being a full copy. Naming the callee also means a conversion
#: that silently re-points at a different action fails here.
CONVERTED_TEMPLATES = {
    'mermaid-lint/mermaid-lint.yml':
        'shakenfist/actions/mermaid-lint@main',
    'export-repo-config/export-repo-config.yml':
        'shakenfist/actions/.github/workflows/export-repo-config.yml@main',
    'issue-link-check/issue-link-check.yml':
        'shakenfist/actions/.github/workflows/issue-link-check.yml@main',
    'ci-review-automation/pr-review-publish.yml':
        'shakenfist/actions/.github/workflows/pr-review-publish.yml@main',
}

#: Converted templates whose entry above is still a composite action,
#: with the work that removes each one. An adopter calls a reusable
#: workflow: a composite action cannot set `runs-on:`,
#: `timeout-minutes:`, `concurrency:`, `permissions:` or a job-level
#: `environment:`, so calling one at step level leaves all of those in
#: every copy. An entry is exempt from the three shape tests
#: (reusable callee, job-level call, no step-level composite) and held
#: to the rest.
PENDING_WRAP = {
    'mermaid-lint/mermaid-lint.yml':
        'converted before the rule existed; shakenfist/actions#350 adds '
        'the reusable workflow that wraps it',
}

#: A reference to a reusable workflow in shakenfist/actions, which is
#: what an adopter calls. The `.github/workflows/` segment is what
#: distinguishes it from a composite action's reference, so the
#: comparison is of the reference's shape rather than of a list of
#: known callees.
REUSABLE_CALLEE_RE = re.compile(
    r'^shakenfist/actions/\.github/workflows/[^/]+\.ya?ml@\w[\w./-]*$')

#: A step's `run:` key, at the start of a line and optionally the first
#: key of a list item. Matching the bare string anywhere in the file
#: would read the word out of a comment, and these templates comment
#: heavily on what the callee runs.
RUN_STEP_RE = re.compile(r'^\s*(?:-\s+)?run:(?:\s|$)')

#: A job delegating to a workflow in this same repository. A template
#: that does this is not a caller stub however many shared actions its
#: other steps use, because the work it delegates to is a file every
#: adopter still carries.
LOCAL_DELEGATION_RE = re.compile(r'^\s*(?:-\s+)?uses:\s*\./')

#: A composite action reference. The lookahead is what separates one from
#: a reusable-workflow reference, which lives under `.github/workflows/`.
STEP_LEVEL_COMPOSITE_RE = re.compile(
    r'^\s*(?:-\s+)?uses:\s*shakenfist/actions/(?!\.github/workflows/)')


def _workflow_templates():
    """Every workflow-shaped file under templates/, relative to it.

    Shaped rather than named: templates/source-size-ratchet/ ships
    `ci-job.yaml`, a job fragment to paste into an existing workflow,
    which has no `on:` and is not a workflow. The walk is the one in
    ConvergedTemplatesTest; the `on:` test is what keeps a fragment out.
    """
    found = {}
    for directory, _, files in os.walk(TEMPLATES):
        for name in sorted(files):
            if not name.endswith(('.yml', '.yaml')):
                continue
            path = os.path.join(directory, name)
            with open(path) as f:
                body = f.read()
            if not re.search(r'^on:', body, re.MULTILINE):
                continue
            found[os.path.relpath(path, TEMPLATES)] = body
    return found


def _content_lines(body):
    """The file's lines with comment-only lines dropped."""
    return [line for line in body.splitlines()
            if not line.lstrip().startswith('#')]


def _listed_templates():
    """The listed templates that are present, as (relative, body) pairs.

    A missing one is left out rather than raising here, because
    test_every_listed_template_exists owns that failure: without this,
    one stale list entry errors every test in the class and the
    message a reader gets is a traceback rather than the name of the
    entry to fix.
    """
    present = []
    for relative in sorted(CONVERTED_TEMPLATES):
        path = os.path.join(TEMPLATES, relative)
        if not os.path.exists(path):
            continue
        with open(path) as f:
            present.append((relative, f.read()))
    return present


class ConvertedTemplatesTest(unittest.TestCase):
    """The converted templates are caller stubs, and the list is complete.

    An adopter calls a reusable workflow, at job level: the job is a
    bare `uses:` with `with:` and `secrets:`, and what stays behind is
    the `on:` block, which GitHub resolves only in the repository
    holding the file. A composite action is a callee rather than
    something an adopter calls, and the reusable workflow it is
    wrapped in is what carries the job keys it cannot set.

    What no stub has is a `run:` step of its own: that is the work,
    and the work is what moved.
    """

    def test_every_listed_template_exists(self):
        """A list entry naming nothing is the list rotting silently.

        Renaming or deleting a template without touching this list
        would otherwise leave the other tests iterating over fewer
        files and still passing.
        """
        for relative in sorted(CONVERTED_TEMPLATES):
            with self.subTest(template=relative):
                self.assertTrue(
                    os.path.exists(os.path.join(TEMPLATES, relative)),
                    'CONVERTED_TEMPLATES names templates/%s, which does '
                    'not exist' % relative)

    def test_every_listed_template_calls_its_callee(self):
        for relative, body in _listed_templates():
            callee = CONVERTED_TEMPLATES[relative]
            with self.subTest(template=relative):
                self.assertIn(
                    'uses: %s' % callee, '\n'.join(_content_lines(body)),
                    'templates/%s must call %s -- a stub that stops '
                    'naming its callee is the conversion coming undone'
                    % (relative, callee))

    def test_no_listed_template_runs_a_step_of_its_own(self):
        """A `run:` reappearing is a copy growing back, one repository
        at a time, starting with the template every copy is taken from.
        """
        for relative, body in _listed_templates():
            with self.subTest(template=relative):
                lines = _content_lines(body)
                offenders = [line.strip() for line in lines
                             if RUN_STEP_RE.match(line)]
                self.assertEqual(
                    [], offenders,
                    'templates/%s is a caller stub and must have no run: '
                    'steps of its own' % relative)

    def test_no_listed_template_delegates_locally(self):
        """The callee is in shakenfist/actions, not in the adopter.

        A stub that calls `./.github/workflows/...` has moved the work
        one file sideways rather than out of the repository, so every
        copy still carries it and the drift the conversion exists to
        end continues.
        """
        for relative, body in _listed_templates():
            with self.subTest(template=relative):
                lines = _content_lines(body)
                offenders = [line.strip() for line in lines
                             if LOCAL_DELEGATION_RE.match(line)]
                self.assertEqual([], offenders,
                                 'templates/%s delegates to a workflow in '
                                 'the adopter rather than to '
                                 'shakenfist/actions' % relative)

    def test_every_listed_template_calls_a_reusable_workflow(self):
        """A composite action called at step level is not a reduced copy.

        It shares the implementation and leaves the job keys in every
        adopter, which is the churn a conversion is for. The callee may
        still be a composite action; what this asserts is that the
        adopter does not reach it directly.
        """
        for relative in sorted(CONVERTED_TEMPLATES):
            if relative in PENDING_WRAP:
                continue
            callee = CONVERTED_TEMPLATES[relative]
            with self.subTest(template=relative):
                self.assertRegex(
                    callee, REUSABLE_CALLEE_RE,
                    'templates/%s calls %s, which is not a reusable '
                    'workflow -- see "What a caller stub is" in '
                    'docs/templates.md, and PENDING_WRAP for the only '
                    'way to hold one' % (relative, callee))

    def test_the_callee_is_called_at_job_level(self):
        """A stub has no `steps:` in any job.

        A reusable workflow in a `steps:` list is invalid, and the easy
        mistake when converting is editing an old step-level stub and
        swapping the reference in place. This asserts more than that: a
        stub is the job-level `uses:` and nothing else, so an unrelated
        job carrying a third-party `uses:` step fails it too.
        """
        for relative, body in _listed_templates():
            if relative in PENDING_WRAP:
                continue
            with self.subTest(template=relative):
                offenders = [
                    name for name, job in workflow_job_blocks(body)
                    if steps_region(job) is not None]
                self.assertEqual([], offenders,
                                 'templates/%s has a `steps:` list in '
                                 'job(s) %s; the callee must be a '
                                 'job-level `uses:`'
                                 % (relative, offenders))

    def test_no_stub_reaches_a_composite_action_at_step_level(self):
        """The recorded callee is not enough: the body must agree.

        A stub that calls the reusable workflow and keeps a step-level
        composite reference beside it would pass the test above.
        """
        for relative, body in _listed_templates():
            if relative in PENDING_WRAP:
                continue
            with self.subTest(template=relative):
                offenders = [
                    line.strip() for line in _content_lines(body)
                    if STEP_LEVEL_COMPOSITE_RE.search(line)]
                self.assertEqual([], offenders,
                                 'templates/%s calls a composite action '
                                 'directly' % relative)

    def test_the_step_level_guards_recognise_the_retired_shape(self):
        """Positive control: the exempt template is the shape being rejected.

        Without it the two guards above only ever see inputs that cannot
        fail them. This test goes when `PENDING_WRAP` empties.
        """
        body = dict(_listed_templates())['mermaid-lint/mermaid-lint.yml']
        self.assertTrue(
            [line for line in _content_lines(body)
             if STEP_LEVEL_COMPOSITE_RE.search(line)],
            'STEP_LEVEL_COMPOSITE_RE no longer matches the retired shape')
        self.assertTrue(
            [name for name, job in workflow_job_blocks(body)
             if steps_region(job) is not None],
            'steps_region no longer finds the retired shape')

    def test_pending_wrap_is_frozen(self):
        """A second entry is a decision for a human, not a list edit."""
        self.assertEqual(
            {'mermaid-lint/mermaid-lint.yml'}, set(PENDING_WRAP),
            'PENDING_WRAP is frozen: adding an entry is a human decision, '
            'not a list edit, and emptying it means deleting this test '
            'and test_every_pending_wrap_entry_is_still_waiting with it '
            '-- see "What a caller stub is" in docs/templates.md')
        for relative, reason in PENDING_WRAP.items():
            self.assertRegex(
                reason, r'#\d+|step \d',
                'the PENDING_WRAP reason for templates/%s must name the '
                'work that removes it, got %r' % (relative, reason))

    def test_every_pending_wrap_entry_is_still_waiting(self):
        """An exemption outliving its reason is the rule quietly weakening.

        Two ways that happens: the entry names a template nothing
        converted, or the template was wrapped and the entry was left
        behind, so the next composite reference inherits a pass.
        """
        for relative, reason in sorted(PENDING_WRAP.items()):
            with self.subTest(template=relative):
                self.assertIn(
                    relative, CONVERTED_TEMPLATES,
                    'PENDING_WRAP names templates/%s, which is not a '
                    'converted template' % relative)
                self.assertNotRegex(
                    CONVERTED_TEMPLATES[relative], REUSABLE_CALLEE_RE,
                    'templates/%s now calls a reusable workflow, so its '
                    'PENDING_WRAP entry is spent and should go: %s'
                    % (relative, reason))

    def test_the_list_names_every_caller_stub(self):
        """A conversion that does not extend the list is unmeasured.

        The rollout converts one template at a time, and each landing
        appends its template here in the same pull request. Without
        this test the list could sit at three entries while the fleet
        converted around it, and the convention would be documented
        rather than held.

        The generic shape measured here is narrower than the list's own
        entries on purpose, because it has to separate a stub from a
        full copy without being told which is which: no `run:` step, no
        local delegation, and at least one `shakenfist/actions`
        reference. templates/codeql/codeql-analysis.yml has no `run:`
        step either, but calls only third-party actions, so it is a
        copy by this reading as well as in fact.
        """
        stubs = set()
        for relative, body in sorted(_workflow_templates().items()):
            lines = _content_lines(body)
            if any(RUN_STEP_RE.match(line) for line in lines):
                continue
            if any(LOCAL_DELEGATION_RE.match(line) for line in lines):
                continue
            if 'uses: shakenfist/actions/' not in body:
                continue
            stubs.add(relative)
        self.assertEqual(
            set(CONVERTED_TEMPLATES), stubs,
            'CONVERTED_TEMPLATES must name exactly the templates that '
            'are caller stubs; append a template here in the pull '
            'request that converts it')


class ReviewPublisherTemplateTest(unittest.TestCase):
    """pr-review-publish.yml must keep what its README says not to edit.

    Nothing byte-compares the file, so an edit adding a `branches:`
    filter would drop fork pull requests, the whole population the lane
    serves, in every repository that copied it afterwards.
    """

    TEMPLATE = os.path.join(
        'templates', 'ci-review-automation', 'pr-review-publish.yml')

    def _content(self):
        with open(os.path.join(REPO_ROOT, self.TEMPLATE)) as f:
            return f.read()

    def _header(self):
        return workflow_header(self._content())

    def _jobs(self):
        content = self._content()
        self.assertIn('\njobs:', content, 'the template has no jobs: key')
        return content.split('\njobs:', 1)[1]

    def _block(self, key, body=None):
        block = indented_block(
            self._header() if body is None else body, key)
        self.assertIsNotNone(block, 'the template has no %s: block' % key)
        return block

    def test_no_branch_filter(self):
        run = self._block('workflow_run')
        self.assertNotRegex(run, r'(?m)^\s*branches(-ignore)?:',
                            'a branches filter drops fork pull requests')

    def test_workflows_is_a_literal_list(self):
        run = self._block('workflow_run')
        match = re.search(r'(?m)^\s*workflows:\s*\[(.+)\]\s*$', run)
        self.assertTrue(match, 'workflows: must be a literal flow list')
        self.assertNotIn('${{', match.group(1))
        self.assertTrue(re.search(r'(?m)^\s*types:\s*\[completed\]\s*$', run))

    def test_permissions_are_exactly_the_four_scopes(self):
        scopes = dict(
            line.strip().split(': ', 1)
            for line in self._block('permissions', self._jobs()).splitlines()
            if line.strip())
        self.assertEqual(
            {'actions': 'read', 'contents': 'read',
             'pull-requests': 'write', 'issues': 'write'}, scopes)

    def test_the_scopes_sit_on_the_job_not_the_workflow(self):
        self.assertIsNone(
            indented_block(self._header(), 'permissions'),
            'scopes on the workflow are inherited by a job added later; '
            'they belong on the publishing job alone')

    def test_the_workflow_keeps_an_empty_top_level_permissions_block(self):
        # The workflow-permissions criterion accepts any top-level
        # permissions block; `{}` is this template's choice, so that a job
        # added later starts with no scope.
        self.assertRegex(self._content(), r'(?m)^permissions: \{\}\s*$')

    def test_the_job_serialises_per_run_without_cancelling(self):
        group = self._block('concurrency', self._jobs())
        self.assertIn('workflow_run.id', group)
        self.assertIn('inputs.run_id', group)
        self.assertRegex(
            group, r'group: publish-caller-\$\{\{',
            'the README names this group; it must stay distinct from '
            "shakenfist/actions' callee group pr-review-publish-<run id>, "
            'because a caller job holds its group for the whole call, so '
            'sharing it deadlocks')
        self.assertRegex(
            group, r'cancel-in-progress:\s*false',
            'cancelling a publish mid-post can leave a review unposted '
            'with nothing to retry it')

    def test_dispatch_takes_a_required_run_id(self):
        inputs = self._block('workflow_dispatch')
        self.assertRegex(inputs, r'(?m)^\s*run_id:')
        self.assertRegex(inputs, r'(?m)^\s*required: true')

    def test_job_is_gated_on_pull_request_runs(self):
        body = self._content()
        self.assertIn(
            "github.event.workflow_run.event == 'pull_request'", body)

    def test_job_is_not_gated_on_the_head_repository(self):
        # The template README tells deployers a repository's own pull
        # request is enough to test the workflows: line; a fork gate in the
        # job's if: would make that false.
        body = self._content()
        self.assertNotRegex(body, r'head_repository|head\.repo')

    def test_inputs_are_wired_to_the_triggering_run(self):
        self.assertRegex(
            self._jobs(),
            r"run_id:\s*\$\{\{\s*format\('\{0\}',\s*"
            r'github\.event\.workflow_run\.id\s*\|\|\s*inputs\.run_id\)'
            r'\s*\}\}',
            'the callee declares run_id a string and workflow_run.id is a '
            'number, so it is passed through format()')
        self.assertIn(
            'event_head_sha: ${{ github.event.workflow_run.head_sha }}',
            self._jobs())


if __name__ == '__main__':
    unittest.main()
