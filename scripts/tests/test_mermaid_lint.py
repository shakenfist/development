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
    WORKFLOW = (
        'name: Mermaid lint\non:\n  pull_request:\n'
        'permissions:\n  contents: read\njobs:\n'
        '  lint:\n    runs-on: [self-hosted, vm, debian-12-docker, s]\n'
        '    steps:\n      - run: ./tools/mermaid-lint.sh\n'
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
        self.assert_fail(self.check(), containing='tools/mermaid-lint.sh')

    def test_fails_without_the_script(self):
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            '.github/workflows/mermaid-lint.yml': self.WORKFLOW,
        })
        self.assert_fail(result, containing='tools/mermaid-lint.sh')

    def test_fails_without_a_workflow(self):
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': '#!/bin/bash\n',
        })
        self.assert_fail(result, containing='CI workflow')

    def test_passes_with_both(self):
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': '#!/bin/bash\n',
            '.github/workflows/mermaid-lint.yml': self.WORKFLOW,
        })
        self.assert_pass(result)

    def test_a_workflow_that_only_mentions_it_in_a_comment_fails(self):
        """Describing what something else does is not doing it."""
        result = self._check({
            'ARCHITECTURE.md': self.DIAGRAM,
            'tools/mermaid-lint.sh': '#!/bin/bash\n',
            '.github/workflows/ci.yml': (
                '# Diagrams are linted by tools/mermaid-lint.sh in\n'
                '# its own workflow.\nname: CI\n'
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
        narrow form the script selects on.

        The two then part company about what to do with such a block:
        the audit declines to count it, the script refuses it. See
        MermaidLintScriptTest.test_a_tilde_fence_is_refused, which
        pins the other half of that deliberate disagreement.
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
        tools/mermaid-lint.sh lists by `git ls-files`, not by a list of
        names, and the audit has to agree with it about what it renders.
        """
        result = self._check({'vendor/notes.md': self.DIAGRAM})
        self.assert_fail(result, containing='tools/mermaid-lint.sh')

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
    """

    def test_script_matches_the_template(self):
        self.assertEqual(
            repo_file('tools', 'mermaid-lint.sh'),
            repo_file('templates', 'mermaid-lint', 'mermaid-lint.sh'),
        )

    def test_workflow_matches_the_template(self):
        self.assertEqual(
            repo_file('.github', 'workflows', 'mermaid-lint.yml'),
            repo_file('templates', 'mermaid-lint', 'mermaid-lint.yml'),
        )

    def test_the_skill_pins_the_same_image(self):
        """The image is named in two places, so it can be bumped in one.

        The skill hands an agent a copy-pasteable docker run. A tag is
        mutable, so both references carry the digest; a bump that
        moves only one of them leaves the other pulling something
        nobody chose, which is the whole reason for pinning.
        """
        script = repo_file('tools', 'mermaid-lint.sh').decode('utf-8')
        skill = repo_file('.claude', 'skills', 'diagram-conversion',
                          'SKILL.md').decode('utf-8')

        # The script composes the reference from a tag and a digest,
        # so that neither line has to be 129 characters wide.
        script_tags = re.findall(r'mermaid-cli:([0-9][^"@\s]*)', script)
        script_digests = re.findall(r'@(sha256:[0-9a-f]{64})', script)
        skill_refs = re.findall(
            r'mermaid-cli:([0-9][^@\s]*)@(sha256:[0-9a-f]{64})', skill)

        self.assertEqual(len(script_tags), 1, script_tags)
        self.assertEqual(len(script_digests), 1, script_digests)
        self.assertEqual(len(skill_refs), 1, skill_refs)
        self.assertEqual([(script_tags[0], script_digests[0])], skill_refs)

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

    def test_the_script_excludes_what_the_workflow_excludes(self):
        """The two halves of the REVIEWS.md exclusion travel together.

        The workflow decides when the lane runs; the script decides
        what it reads, and it reads the whole tree. A file excluded
        from one and not the other is a diagram that merges green on
        its own pull request and then fails somebody else's.
        """
        script = repo_file('templates', 'mermaid-lint',
                           'mermaid-lint.sh').decode('utf-8')
        negated = [p[1:] for p in self._path_filters()[0]
                   if p.startswith('!')]
        self.assertEqual(negated, ['REVIEWS.md'], negated)
        for name in negated:
            self.assertIn(':(exclude)%s' % name, script)


if __name__ == '__main__':
    unittest.main()
