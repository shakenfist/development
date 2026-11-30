#!/usr/bin/env python3

"""Tests for audit/checks/mermaid_lint.py, and for the template it measures.

Run with: python3 scripts/tests/test_mermaid_lint.py
"""

import os
import re
import sys
import unittest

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

    def _check(self, files):
        self.fixture.write_all(files)
        self.fixture.commit()
        return self.check()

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
    # what several cases below exist to pin.
    WRAPPER = '#!/bin/bash\nexec "${SHAKENFIST_ACTIONS}/tools/mermaid-lint.sh"\n'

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
        The wrapper is held to the template by
        MermaidLintDeploymentTest instead, which is where a comparison
        of bytes belongs.
        """
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            '.github/workflows/mermaid-lint.yml': self.WORKFLOW,
        })
        self.assert_pass(result)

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
        self.assert_fail(result)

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
        self.assertIn('SHAKENFIST_ACTIONS', wrapper)
        self.assertIn('tools/mermaid-lint.sh', wrapper)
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


if __name__ == '__main__':
    unittest.main()
