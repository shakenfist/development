#!/usr/bin/env python3

"""Tests for audit/checks/mermaid_lint.py, and for the template it measures.

Run with: python3 scripts/tests/test_mermaid_lint.py
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import mermaid_lint  # noqa: E402
from tests.base import CheckTestCase, repo_file  # noqa: E402


class MermaidLintCiTest(CheckTestCase):
    """Applicability is read from the index, as the linter reads it.

    So the fixture is a checkout, and a case commits what it wrote
    before running the check: a file that is on disk but not tracked
    is not one tools/mermaid-lint.sh would render.
    """

    check_class = mermaid_lint.MermaidLintCi

    def setUp(self):
        super().setUp()
        self.fixture.init_git()

    def _check(self, files, **kwargs):
        """Write the files, commit them, and run the check.

        Keyword arguments go through to CheckTestCase.check(), which
        is how a case says which repository is being audited: this
        criterion answers differently for the repository the action
        lives in, so `name=` and `org=` are part of the input here
        and not only part of the fixture's furniture.
        """
        self.fixture.write_all(files)
        self.fixture.commit()
        return self.check(**kwargs)

    DIAGRAM = (
        '# Shape\n\n```mermaid\nflowchart TB\n  a --> b\n```\n'
    )
    # The caller stub, reduced to what the criterion reads. The real
    # one is templates/mermaid-lint/mermaid-lint.yml, which
    # MermaidLintDeploymentTest compares against this repository's
    # deployed copy; this is a fixture, so it carries no comments and
    # none of the trigger detail the criterion does not look at.
    WORKFLOW = (
        'name: Mermaid lint\non:\n  pull_request:\n'
        'permissions:\n  contents: read\njobs:\n'
        '  mermaid-lint:\n'
        '    runs-on: [self-hosted, vm, debian-13-docker, s]\n'
        '    steps:\n'
        '      - uses: actions/checkout@v7\n'
        '      - uses: shakenfist/actions/mermaid-lint@main\n'
    )
    # What every adopter looked like before the checker moved into
    # shakenfist/actions: the repository's own copy of the script, run
    # out of its own checkout.
    STALE_WORKFLOW = (
        'name: Mermaid lint\non:\n  pull_request:\n'
        'permissions:\n  contents: read\njobs:\n'
        '  mermaid-lint:\n'
        '    runs-on: [self-hosted, vm, debian-13-docker, s]\n'
        '    steps:\n'
        '      - uses: actions/checkout@v7\n'
        '      - run: ./tools/mermaid-lint.sh\n'
    )
    # The wrapper every adopter keeps at tools/mermaid-lint.sh. Its
    # presence says nothing about whether CI lints anything, which is
    # what several cases below exist to pin. The template's own bytes,
    # because a conforming adopter's copy is exactly those and the
    # criterion now says so.
    WRAPPER = repo_file('templates', 'mermaid-lint',
                        'mermaid-lint.sh').decode('utf-8')
    # A copy that drifted: this was every fixture's wrapper until the
    # comparison landed, and it stands in for the real fleet's drift,
    # which is comment text rather than a rewritten script.
    DRIFTED_WRAPPER = (
        '#!/bin/bash\nexec "${SHAKENFIST_ACTIONS}/tools/mermaid-lint.sh"\n')

    # What the action's own repository has, and must have: a relative
    # call, so the lane runs the pull request's version of the action
    # and of the script it wraps rather than main's.
    HOST_WORKFLOW = (
        'name: Mermaid lint\non:\n  pull_request:\n'
        'permissions:\n  contents: read\njobs:\n'
        '  mermaid-lint:\n'
        '    runs-on: [self-hosted, vm, debian-13-docker, s]\n'
        '    steps:\n'
        '      - uses: actions/checkout@v7\n'
        '      - uses: ./mermaid-lint\n'
    )

    def test_not_applicable_without_mermaid(self):
        result = self._check({'README.md': '# Project\n\nNo pictures.\n'})
        self.assert_skip(result)

    def test_a_dangling_markdown_symlink_is_skipped(self):
        """shakenfist/development#152: this used to raise from the walk."""
        self.fixture.write('README.md', '# Project\n\nNo pictures.\n')
        os.symlink('does-not-exist.md',
                   os.path.join(self.fixture.path, 'CLAUDE.md'))
        self.fixture.commit()
        self.assert_skip(self.check())

    def test_a_symlink_out_of_the_checkout_is_not_read(self):
        outside = self.tempdir()
        with open(os.path.join(outside, 'elsewhere.md'), 'w') as f:
            f.write(self.DIAGRAM)
        self.fixture.write('README.md', '# Project\n')
        os.symlink(os.path.join(outside, 'elsewhere.md'),
                   os.path.join(self.fixture.path, 'ARCHITECTURE.md'))
        self.fixture.commit()
        self.assert_skip(self.check())

    def test_a_symlink_inside_the_checkout_is_read_through(self):
        self.fixture.write('docs/shape.md', self.DIAGRAM)
        os.symlink('docs/shape.md',
                   os.path.join(self.fixture.path, 'ARCHITECTURE.md'))
        self.fixture.commit()
        self.assert_fail(self.check(),
                         containing='shakenfist/actions/mermaid-lint@main')

    def test_passes_with_the_caller(self):
        """One requirement: a workflow calling the shared action.

        The wrapper at tools/mermaid-lint.sh is present here because
        every adopter keeps one, not because the criterion asks for
        it -- test_passes_without_the_wrapper is the other half of
        that.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': self.WRAPPER,
            '.github/workflows/mermaid-lint.yml': self.WORKFLOW,
        })
        self.assert_pass(result)

    def test_passes_without_the_wrapper(self):
        """The by-hand wrapper is not what CI runs.

        Requiring it would report a repository whose diagrams are
        linted on every pull request as one whose diagrams are not
        linted, and the remedy it named would change nothing in CI.
        A wrapper that is there is compared with the template, which
        is a different question from whether CI lints anything --
        test_a_drifted_wrapper_is_a_second_by_hand_command is that
        half.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            '.github/workflows/mermaid-lint.yml': self.WORKFLOW,
        })
        self.assert_pass(result)

    def test_a_drifted_wrapper_is_a_second_by_hand_command(self):
        """A lane that lints, and a by-hand command that is not it.

        The state the fleet is in whenever the template moves: CI runs
        the shared checker on every pull request, and the command
        AGENTS.md gives a developer runs whatever the copy taken at
        adoption time did.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': self.DRIFTED_WRAPPER,
            '.github/workflows/mermaid-lint.yml': self.WORKFLOW,
        })
        self.assert_fail(result, containing='copy that file byte for byte')

    def test_an_unreadable_template_is_a_tool_failure(self):
        """Reading it as "no template" would pass every adopter."""
        files = {
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': self.DRIFTED_WRAPPER,
            '.github/workflows/mermaid-lint.yml': self.WORKFLOW,
        }
        with unittest.mock.patch.object(
                mermaid_lint, 'DEVELOPMENT_ROOT', self.tempdir()):
            self.assert_tool_failure(lambda: self._check(files),
                                     containing='audit')

    def test_a_drifted_wrapper_is_not_reported_as_no_lint(self):
        """The remedy must not be the one for an unlinted repository.

        Told to "copy templates/mermaid-lint/ from the development
        repository" a reader replaces the workflow too, and the
        workflow here is right.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': self.DRIFTED_WRAPPER,
            '.github/workflows/mermaid-lint.yml': self.WORKFLOW,
        })
        self.assertNotIn('are not linted', result['details'])

    def test_a_drifted_wrapper_without_a_caller_says_the_lint_is_missing(self):
        """One fault at a time, and the lint is the one worth naming.

        Copying the template fixes both, so a repository with no lane
        is not also told about its wrapper.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': self.DRIFTED_WRAPPER,
        })
        self.assert_fail(result,
                         containing='shakenfist/actions/mermaid-lint@main')
        self.assertNotIn('byte for byte', result['details'])

    def test_fails_without_a_caller(self):
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': self.WRAPPER,
        })
        self.assert_fail(result,
                         containing='shakenfist/actions/mermaid-lint@main')

    def test_a_local_copy_of_the_checker_is_a_stale_copy(self):
        """The shape every adopter had before the checker moved.

        A repository running its own tools/mermaid-lint.sh from a
        workflow does lint its diagrams today, with whatever version
        of the checker it copied -- nine repositories carried four
        versions, and the criterion that only asked whether the file
        was there could not see it. So this fails, like any other
        repository that does not call the shared action, but says
        which workflow holds the step and what to replace it with
        rather than reporting that nothing lints anything.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': '#!/bin/bash\n# the real checker\n',
            '.github/workflows/mermaid-lint.yml': self.STALE_WORKFLOW,
        })
        self.assert_fail(result, containing='a local copy of')
        self.assert_fail(result, containing='mermaid-lint.yml')
        self.assert_fail(result,
                         containing='shakenfist/actions/mermaid-lint@main')

    def test_a_caller_and_a_leftover_local_step_is_not_a_pass(self):
        """The residue a half-finished conversion leaves.

        Adding the shared action and forgetting to delete the old step
        is the likeliest mistake in a conversion, and the letter of
        this criterion -- a workflow calls the action at @main -- is
        satisfied by it. It fails anyway: the local copy takes no
        fixes to the checker, it spends a virtual machine, and two
        checkers on one pull request can disagree about the same
        diagram, which is the state this criterion exists to end
        rather than one it should certify.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': self.WRAPPER,
            '.github/workflows/mermaid-lint.yml': (
                self.WORKFLOW + '      - run: ./tools/mermaid-lint.sh\n'),
        })
        self.assert_fail(result, containing='linted twice')
        self.assert_fail(result, containing='mermaid-lint.yml')
        self.assert_fail(result, containing='delete that step')

    def test_a_path_filter_naming_the_old_script_is_not_a_step(self):
        """A trigger that watches a file does not run it.

        The caller stub's own path filter named tools/mermaid-lint.sh
        for as long as the lane ran it, so a half-converted workflow
        that drops the step and keeps the filter entry is a real
        shape. Reading the workflow as text would report it as linted
        by a local copy and tell the author to replace a step that is
        no longer there; read as steps, it is a repository with no
        caller, which is both true and actionable.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            '.github/workflows/mermaid-lint.yml': (
                'name: Mermaid lint\non:\n  pull_request:\n    paths:\n'
                "      - '**.md'\n      - 'tools/mermaid-lint.sh'\n"
                'permissions:\n  contents: read\njobs:\n'
                '  mermaid-lint:\n'
                '    runs-on: [self-hosted, vm, debian-13-docker, s]\n'
                '    steps:\n'
                '      - uses: actions/checkout@v7\n'),
        })
        self.assert_fail(result, containing='no CI workflow calls')
        self.assertNotIn('a local copy of', result['details'])

    def test_a_caller_pinned_off_main_is_told_what_is_wrong(self):
        """A pin is not a half-pass, and not the same fault either.

        Everything in shakenfist/actions is consumed at @main, which
        is what makes a fix to the checker reach the fleet. A
        repository pinned to a tag or a sha keeps a lane that looks
        green forever while taking no fixes, so it is told about the
        ref rather than told to add a lane it already has.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            '.github/workflows/mermaid-lint.yml': self.WORKFLOW.replace(
                'mermaid-lint@main', 'mermaid-lint@v1'),
        })
        self.assert_fail(result, containing='other than @main')
        self.assert_fail(result, containing='mermaid-lint.yml')

    def test_the_actions_repository_passes_on_a_relative_call(self):
        """The action's home is the one place @main would be wrong.

        shakenfist/actions calls `./mermaid-lint`, and has to. A
        @main step there would run the shipped checker against the
        pull request that changes the checker, so the one lane in the
        fleet that exercises the container half of it before the fleet
        gets it would be testing the version it had already shipped.
        Before this case the criterion could not be satisfied by that
        repository at all: the fix it named would have broken the
        lane.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            '.github/workflows/mermaid-lint.yml': self.HOST_WORKFLOW,
        }, name='actions')
        self.assert_pass(result)

    def test_an_adopters_relative_call_is_not_a_caller(self):
        """The same step, the opposite meaning, one repository over.

        A relative `uses:` in an adopter is a vendored copy of the
        action -- one checker per repository, which is the state this
        criterion exists to end, and which is exactly what it looked
        like when nine of them carried four versions of the script. So
        the exemption is not a new shape of the `uses:` that anybody
        may use; it is a fact about which repository is being audited,
        and this case is what holds the two apart.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            '.github/workflows/mermaid-lint.yml': self.HOST_WORKFLOW,
        })
        self.assert_fail(result, containing='no CI workflow calls')

    def test_the_actions_repository_may_also_run_the_checker_by_name(self):
        """Two steps there are not two checkers.

        The lane in shakenfist/actions runs the checker twice on
        purpose: once through the action, and once by name on a
        fixture that is broken deliberately, because a green render
        proves the renderer rendered and not that it would have
        reported a failure had there been one. Both halves of the
        "linted twice" finding -- a copy that takes no fixes, and two
        checkers that can disagree -- are false where there is one
        checker and this is the repository holding it.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': '#!/bin/bash\n# the real checker\n',
            '.github/workflows/mermaid-lint.yml': (
                self.HOST_WORKFLOW
                + '      - run: tools/mermaid-lint.sh\n'),
        }, name='actions')
        self.assert_pass(result)

    def test_the_action_homes_own_checker_is_never_compared(self):
        """Pinned on the function, because the criterion cannot reach it.

        In shakenfist/actions the lane calls ./mermaid-lint, so the
        verdict is reached through the relative-call branch and the
        wrapper is never asked about. That leaves the exemption
        observable only here, and an exemption nothing observes is
        exactly the mutant this module has already recorded surviving
        once. The second half is what makes this a test of the
        exemption rather than of the file: the same bytes in a
        repository that is not the action's home are drift.
        """
        self.fixture.write('ARCHITECTURE.md', self.DIAGRAM)
        self.fixture.write('tools/mermaid-lint.sh',
                           '#!/bin/bash\n# the real checker\n')
        self.fixture.commit()
        self.assertFalse(
            mermaid_lint.wrapper_drifted(self.repo(name='actions')))
        self.assertTrue(
            mermaid_lint.wrapper_drifted(self.repo(name='clingwrap')))

    def test_a_repository_named_actions_in_another_org_is_an_adopter(self):
        """Identity is the org and the name, not the name alone.

        A fork, or somebody else's repository that happens to be
        called actions, ships nobody's checker, so the relative call
        there is a vendored copy like any other. Failing it is also
        the safe direction: it is told to call the action at @main,
        which is correct for everyone who is not shipping the checker.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            '.github/workflows/mermaid-lint.yml': self.HOST_WORKFLOW,
        }, name='actions', org='somebodyelse')
        self.assert_fail(result, containing='no CI workflow calls')

    def test_a_workflow_that_only_mentions_it_in_a_comment_fails(self):
        """Describing what something else does is not doing it.

        Read as steps rather than as text, so the action named in a
        comment, in another workflow's usage example or under `paths:`
        is not mistaken for a step that runs it.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': self.WRAPPER,
            '.github/workflows/ci.yml': (
                '# Diagrams are linted by\n'
                '# shakenfist/actions/mermaid-lint@main in its own\n'
                '# workflow.\nname: CI\n'
            ),
        })
        # The verdict alone does not pin this: a reading that took the
        # comment for a step would also fail, reporting a caller at
        # some other ref. What is being asserted is that the comment
        # was not read as a step at all, which is the no-caller
        # message and not that one.
        self.assert_fail(result, containing='no CI workflow calls')
        self.assertNotIn('other than @main', result['details'])

    def test_a_diagram_in_a_plan_still_needs_the_linter(self):
        """The linter renders every tracked markdown file.

        diagram-format ignores plans, but a broken diagram in one
        still breaks a page, so applicability is the whole tree.
        """
        # The plan path below is a fixture rather than a pointer: the
        # criterion is exercised by naming a plan that does not resolve.
        result = self._check({'docs/plans/PLAN-x.md': self.DIAGRAM})  # audit-ok: plan-reference
        self.assert_fail(result)

    def test_a_tilde_fence_does_not_make_it_applicable(self):
        """mmdc recognises backtick fences only.

        It finds no chart in a ~~~mermaid block and exits zero, so
        calling such a repository applicable would mark it covered for
        a diagram its linter never renders. The audit matches the same
        narrow form the checker selects on.

        The two then part company about what to do with such a block:
        the audit declines to count it, the checker refuses it. The
        other half of that deliberate disagreement is pinned by
        test_a_tilde_fence_is_refused in shakenfist/actions'
        tests/test_mermaid_lint.py, which runs the checker.
        """
        result = self._check({
            'docs/x.md': (
                '# Page\n\n~~~mermaid\nflowchart TB\n  a --> b\n~~~\n'
            ),
        })
        self.assert_skip(result)

    def test_vendored_trees_do_not_make_it_applicable(self):
        """A Rust registry cache holds other people's diagrams.

        It is ignored rather than committed, which is what keeps it
        out: the same answer the linter's own `git ls-files` gives.
        """
        result = self._check({
            '.gitignore': '.cargo-cache/\n',
            'README.md': '# Project\n',
            '.cargo-cache/registry/src/x/README.md': self.DIAGRAM,
        })
        self.assert_skip(result)

    def test_an_untracked_diagram_does_not_make_it_applicable(self):
        """CI only ever has tracked content, so the linter never sees it."""
        self._check({'README.md': '# Project\n'})
        self.fixture.write('docs/draft.md', self.DIAGRAM)
        self.assert_skip(self.check())

    def test_a_tracked_diagram_under_a_vendor_directory_counts(self):
        """The linter renders it, so a broken one fails that lane.

        A directory name is no reason to skip a file the index holds:
        the checker lists by `git ls-files`, not by a list of names,
        and the audit has to agree with it about what it renders.
        """
        result = self._check({'vendor/notes.md': self.DIAGRAM})
        self.assert_fail(result,
                         containing='shakenfist/actions/mermaid-lint@main')

    def test_a_directory_that_is_not_a_checkout_is_a_tool_failure(self):
        """No listing is no verdict: not "no diagrams here"."""
        self.fresh_fixture()
        self.fixture.write('docs/shape.md', self.DIAGRAM)
        self.assert_tool_failure(self.check, containing='git ls-files')


class MermaidLintDeploymentTest(unittest.TestCase):
    """This repository's copies must match the template exactly.

    templates/mermaid-lint/README.md promises byte-identity.
    shellcheck lints the template scripts in place, so this is not
    about lint coverage: an identical copy can inherit this
    repository's review of the template through import, and if the
    two drift, the copy shipped to the fleet is not the one this
    repository runs.

    Both files the template ships are now small -- a wrapper that
    finds a shakenfist/actions clone, and a caller stub -- because the
    checker and the workflow's steps live in that repository. That
    makes the comparison cheaper rather than less useful: a stub is
    the one shape a byte comparison measures completely, which is the
    whole argument for the conversion.
    """

    def test_the_wrapper_matches_the_template(self):
        self.assertEqual(
            repo_file('tools', 'mermaid-lint.sh'),
            repo_file('templates', 'mermaid-lint', 'mermaid-lint.sh'),
        )

    def test_workflow_matches_the_template(self):
        self.assertEqual(
            repo_file('.github', 'workflows', 'mermaid-lint.yml'),
            repo_file('templates', 'mermaid-lint', 'mermaid-lint.yml'),
        )

    def test_the_template_is_a_caller_stub(self):
        """No steps of its own, and the shared action at @main.

        This is what the criterion now measures in every adopter, so
        the template it tells them to copy has to be that shape. A
        `run:` step reappearing here is the conversion coming undone
        one repository at a time, starting with this one.
        """
        workflow = self._workflow()
        self.assertNotIn('run:', workflow)
        self.assertIn('uses: shakenfist/actions/mermaid-lint@main',
                      workflow)

    def test_the_wrapper_finds_the_checker_rather_than_being_it(self):
        """The wrapper discovers a clone; it does not lint anything.

        Two properties. It names the environment variable and the
        candidate paths the template README documents, so the message
        a developer without a clone reads matches the instructions
        they are given. And it holds no image reference: a second copy
        of the pin is the outcome the digest arrangement exists to
        avoid, and a wrapper that grew one would be a second checker.
        """
        wrapper = repo_file('tools', 'mermaid-lint.sh').decode('utf-8')
        # On a line of code rather than anywhere in the file: the
        # usage comment at the top names this path too, so a match
        # against the whole text would survive the discovery line
        # being edited to look for a differently named script.
        code = '\n'.join(line for line in wrapper.splitlines()
                         if not line.lstrip().startswith('#'))
        self.assertIn('SHAKENFIST_ACTIONS', code)
        self.assertIn('/tools/mermaid-lint.sh"', code)
        self.assertNotIn('sha256:', wrapper)
        self.assertNotIn('mermaid-cli', wrapper)

    def test_the_skill_quotes_no_image_digest(self):
        """The pin lives in one repository, so nothing can half-move it.

        The image is pinned by tag and digest in shakenfist/actions'
        tools/mermaid-lint.sh, and that is the only copy in the fleet.
        The skill used to carry a second one in a copy-pasteable
        docker run, with this test comparing the two; the script is in
        another repository now, so that comparison cannot run here and
        a digest quoted in both with nothing comparing them is worse
        than either arrangement.

        So the skill names the checker instead of quoting its pin, and
        this is the guard that it stays that way. A digest reappearing
        here fails rather than going unnoticed for however long it
        takes the two to drift.
        """
        skill = repo_file('.claude', 'skills', 'diagram-conversion',
                          'SKILL.md').decode('utf-8')
        self.assertEqual([], re.findall(r'sha256:[0-9a-f]{64}', skill))
        self.assertEqual([], re.findall(r'mermaid-cli:[0-9]', skill))
        self.assertIn('tools/mermaid-lint.sh', skill)

    def _workflow(self):
        return repo_file('templates', 'mermaid-lint',
                         'mermaid-lint.yml').decode('utf-8')

    def _path_filters(self):
        """Every `paths:` list in the workflow, in order."""
        return [
            re.findall(r"^\s*-\s*'([^']+)'", block, re.MULTILINE)
            for block in re.split(r'^\s*paths:\s*$', self._workflow(),
                                  flags=re.MULTILINE)[1:]
        ]

    def test_the_triggers_filter_on_the_same_paths(self):
        """push and pull_request must not drift apart.

        Two hand-maintained copies of the same list is exactly how a
        lane ends up running on a change under one event and not the
        other, which is invisible until somebody notices a diagram
        nothing ever rendered.
        """
        filters = self._path_filters()
        self.assertEqual(len(filters), 2, filters)
        self.assertTrue(filters[0], filters)
        self.assertEqual(filters[0], filters[1])

    def test_the_filters_name_the_exclude_file(self):
        """A change to an exclusion must run the lane that acts on it.

        test_the_triggers_filter_on_the_same_paths asserts only that
        the two lists match each other, so both could lose this entry
        together and stay green -- leaving an exclusion that lands
        without the tree it changes ever being re-read.
        """
        filters = self._path_filters()
        self.assertEqual(len(filters), 2, filters)
        for paths in filters:
            self.assertIn('tools/mermaid-lint-exclude', paths, paths)

    def test_the_job_refuses_fork_pull_requests(self):
        """A fork must not get its own script run on the runner host.

        The script is bash on the host, outside the container's
        sandbox, and editing it starts the lane. The guard has to keep
        push and dispatch runs, so it is the whole expression that is
        pinned rather than the mere presence of head.repo.
        """
        guard = re.search(r'^    if: \|\n((?:      .*\n)+)', self._workflow(),
                          re.MULTILINE)
        self.assertIsNotNone(guard, 'the job has no if: block')
        self.assertEqual(
            ' '.join(guard.group(1).split()),
            "github.event_name != 'pull_request' || "
            'github.event.pull_request.head.repo.full_name == '
            'github.repository')

    def test_the_checkout_keeps_no_token(self):
        """The checkout is mounted into a third-party container.

        The step is read as lines, by indentation, so another input
        beside persist-credentials does not change the answer.
        """
        lines = self._workflow().splitlines()
        start = next((i for i, line in enumerate(lines)
                      if line.lstrip().startswith('- uses: actions/checkout@')),
                     None)
        self.assertIsNotNone(start, 'no checkout step')
        indent = len(lines[start]) - len(lines[start].lstrip())
        step = []
        for line in lines[start + 1:]:
            if line.strip() and len(line) - len(line.lstrip()) <= indent:
                break
            step.append(line.strip())
        self.assertIn('with:', step)
        self.assertIn('persist-credentials: false',
                      step[step.index('with:') + 1:])

    def test_reviews_md_is_the_only_built_in_exclusion(self):
        """The two halves of an exclusion have to travel together.

        The workflow decides when the lane runs; the checker decides
        what it reads, and it reads the whole tree. A file excluded
        from one and not the other is a diagram that merges green on
        its own pull request and then fails somebody else's.

        There is exactly one pair that cannot be checked from one
        side: REVIEWS.md, which both halves hard-code. The checker is
        in shakenfist/actions now, so this side can only assert that
        the filter adds no *second* hard-coded negation -- the other
        half of the REVIEWS.md pair is pinned there, by
        test_reviews_md_is_skipped_by_the_tree_walk. Every other
        exclusion a repository wants goes through
        tools/mermaid-lint-exclude, which the checker reads out of the
        caller's own checkout, so those two halves cannot drift: the
        file the filter names is the file the checker obeys.

        A negation appearing here that is not REVIEWS.md is therefore
        either an exclusion that should have gone in that file, or a
        change that needs the matching one in the other repository,
        and both want a human to look.
        """
        negated = [p[1:] for p in self._path_filters()[0]
                   if p.startswith('!')]
        self.assertEqual(negated, ['REVIEWS.md'], negated)
        for paths in self._path_filters():
            self.assertEqual(
                negated, [p[1:] for p in paths if p.startswith('!')])


class MermaidLintWrapperTest(unittest.TestCase):
    """The wrapper is run here rather than read.

    This repository argues everywhere else that a shell script has to
    be executed to be tested: test_ci_prune_reviews.py and
    test_source_size_ratchet.py both say so in as many words, and the
    module that ran the checker said it loudest before it moved to
    shakenfist/actions with the checker. This wrapper ships
    byte-identical to nine repositories and is the one piece of the
    lane with no executed coverage in either repository now, so the
    discovery order, the argument forwarding, the deliberate absence
    of a cd and both failure messages are exercised against a stub
    checker.

    Nothing here reaches the network or starts a container. The stub
    records how it was called and exits, and HOME is redirected into
    the fixture so that the real clone on a developer's machine
    cannot satisfy the discovery and make a case vacuous.
    """

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.repo = os.path.join(self.home, 'adopter')
        os.makedirs(os.path.join(self.repo, 'tools'))
        os.makedirs(os.path.join(self.repo, 'docs'))
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        self.wrapper = os.path.join(self.repo, 'tools', 'mermaid-lint.sh')
        with open(self.wrapper, 'wb') as handle:
            handle.write(repo_file('tools', 'mermaid-lint.sh'))
        os.chmod(self.wrapper, 0o755)

    def _clone(self, where, marker, executable=True):
        """A stub shakenfist/actions clone whose checker reports itself."""
        tools = os.path.join(where, 'tools')
        os.makedirs(tools, exist_ok=True)
        path = os.path.join(tools, 'mermaid-lint.sh')
        with open(path, 'w') as handle:
            handle.write('#!/bin/bash\n'
                         'echo "checker: %s"\n'
                         'echo "argv: $*"\n'
                         'echo "cwd: $(pwd)"\n' % marker)
        os.chmod(path, 0o755 if executable else 0o644)
        return path

    def _run(self, args=(), cwd=None, actions=None, home=True):
        """Run the wrapper; home=False unsets HOME, home=None empties it."""
        environ = dict(os.environ)
        if home:
            environ['HOME'] = self.home
        elif home is None:
            environ['HOME'] = ''
        else:
            environ.pop('HOME', None)
        environ.pop('SHAKENFIST_ACTIONS', None)
        if actions is not None:
            environ['SHAKENFIST_ACTIONS'] = actions
        return subprocess.run(
            [self.wrapper] + list(args), cwd=cwd or self.repo, env=environ,
            timeout=60, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True)

    def test_the_environment_variable_wins_over_a_sibling_clone(self):
        """Discovery order is the order the README documents.

        A developer with a clone beside the repository and another
        somewhere else sets the variable to choose, so the variable
        has to beat the sibling rather than merely be consulted when
        there is no sibling.
        """
        self._clone(os.path.join(self.home, 'actions'), 'sibling')
        chosen = os.path.join(self.home, 'elsewhere')
        self._clone(chosen, 'variable')
        result = self._run(actions=chosen)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('checker: variable', result.stdout)
        self.assertNotIn('sibling', result.stdout)

    def test_the_sibling_clone_is_found_without_the_variable(self):
        self._clone(os.path.join(self.home, 'actions'), 'sibling')
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('checker: sibling', result.stdout)

    def test_an_argument_is_forwarded_and_the_directory_kept(self):
        """The absence of a cd, which is a deliberate divergence.

        tools/review-tracking.sh beside this one cds to the
        repository root before exec, and this file says why it does
        not: the checker resolves a named file against the directory
        it was invoked from, so the documented per-file form has to
        work from anywhere in the tree. A cd here would resolve that
        name against the root instead -- a different file, or a "no
        such file" for one that is right there.
        """
        self._clone(os.path.join(self.home, 'actions'), 'sibling')
        docs = os.path.join(self.repo, 'docs')
        result = self._run(args=('shape.md', 'other.md'), cwd=docs)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('argv: shape.md other.md', result.stdout)
        reported = [line[len('cwd: '):] for line in result.stdout.splitlines()
                    if line.startswith('cwd: ')]
        self.assertEqual(len(reported), 1, result.stdout)
        self.assertEqual(os.path.realpath(reported[0]),
                         os.path.realpath(docs))

    def test_a_checker_that_is_not_executable_says_which_bit_to_set(self):
        """The discovery tests for the file, not for the bit.

        A clone sitting exactly where expected with the bit dropped
        -- a zip export, a copy across filesystems, a restrictive
        umask -- would otherwise fall through to "cannot find a
        clone", sending somebody who has already done both of the
        things that message asks for looking in the wrong place.
        """
        path = self._clone(os.path.join(self.home, 'actions'), 'sibling',
                           executable=False)
        result = self._run()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('not executable', result.stderr)
        # The path is named as the candidate was composed, which is
        # what it searched rather than what it resolves to, so the
        # assertion is that the path it offers to chmod is the file.
        named = [line.split('chmod +x ', 1)[1]
                 for line in result.stderr.splitlines()
                 if 'chmod +x ' in line]
        self.assertEqual(len(named), 1, result.stderr)
        self.assertEqual(os.path.realpath(named[0]), os.path.realpath(path))

    def test_with_no_clone_it_lists_what_it_searched(self):
        """A failure a developer can act on without reading the script."""
        result = self._run()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('Cannot find a shakenfist/actions clone',
                      result.stderr)
        self.assertIn('SHAKENFIST_ACTIONS', result.stderr)
        # All three discovery locations are offered, not two: a
        # developer whose clone is under the home directory was being
        # told to make a second one beside the repository.
        self.assertIn('src/shakenfist/actions under your home',
                      result.stderr)
        self.assertIn(os.path.join(self.home, 'src', 'shakenfist', 'actions',
                                   'tools', 'mermaid-lint.sh'),
                      result.stderr)
        self.assertIn('actions/tools/mermaid-lint.sh', result.stderr)

    def test_the_checkers_exit_status_is_the_wrappers(self):
        """A red lint must not be reported green by the indirection."""
        clone = os.path.join(self.home, 'actions')
        self._clone(clone, 'sibling')
        with open(os.path.join(clone, 'tools', 'mermaid-lint.sh'), 'a') as f:
            f.write('exit 3\n')
        result = self._run()
        self.assertEqual(result.returncode, 3, result.stdout)

    def test_an_unset_home_is_not_searched_or_reported(self):
        for home in (False, None):
            with self.subTest(home=home):
                self._unset_home_case(home)

    def _unset_home_case(self, home):
        """An unset or empty HOME must contribute no candidate at all.

        Expanded bare it yields /src/shakenfist/actions, which is then
        both searched and printed as a place the checker was looked
        for, while the clone the developer really has under a home
        directory the process could not read was never tried. A cron
        entry, a container and a sudo without -H all arrive here.
        """
        self._clone(os.path.join(self.home, 'src', 'shakenfist', 'actions'),
                    'home directory')
        result = self._run(home=home)
        self.assertEqual(result.returncode, 1, result.stdout)
        # The wrapper's own failure, not the shell's: under set -u an
        # unguarded ${HOME} aborts with "unbound variable" instead,
        # which is a different bug rather than this one fixed.
        self.assertIn('Cannot find a shakenfist/actions clone',
                      result.stderr)
        # The leading slash is what separates the bare expansion from
        # the help text's "src/shakenfist/actions under your home".
        self.assertNotIn('/src/shakenfist/actions', result.stderr)
        # Stdout, because the failure message on stderr names the
        # home directory too.
        self.assertNotIn('home directory', result.stdout)
        # The candidates that do not depend on HOME are still
        # searched, and reported as the wrapper builds them.
        self.assertIn(os.path.join(self.repo, '..', 'actions', 'tools',
                                   'mermaid-lint.sh'),
                      result.stderr)


if __name__ == '__main__':
    unittest.main()
