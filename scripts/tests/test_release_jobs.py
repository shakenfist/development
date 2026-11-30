#!/usr/bin/env python3

"""Tests for audit/text/release_jobs.py's reading of a release job.

The shared reader both halves of release-process rest on: which job
starts from a workspace checkout has cleaned, which decides whether
that job's workspace can be trusted. Its own module, because
test_release.py and test_release_rust.py each reach it only through
the rules they test, and the question "what counts as cleaned" is one
question with one answer.

Run with: python3 scripts/tests/test_release_jobs.py
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks.release import (  # noqa: E402
    release_container_path_issues, release_workspace_issues,
)
from audit.github import FakeGitHub  # noqa: E402
from audit.repo import Repo  # noqa: E402
from audit.text.release_jobs import (  # noqa: E402
    is_workspace_root, job_checks_out,
)
from audit.text.workflows import workflow_job_blocks  # noqa: E402


def one_job(steps):
    """A one-job release workflow whose job holds these steps."""
    return (
        'on:\n'
        '  push:\n'
        'jobs:\n'
        '  github-release:\n'
        '    runs-on: [self-hosted, static]\n'
        '    steps:\n' + steps
    )


CHECKOUT = (
    '      - uses: actions/checkout@v7\n'
)
CHECKOUT_INTO_SRC = (
    '      - uses: actions/checkout@v7\n'
    '        with:\n'
    '          path: src\n'
)
DOWNLOAD_TO_WORKSPACE = (
    '      - uses: actions/download-artifact@v8\n'
    '        with:\n'
    '          pattern: release-*\n'
    '          path: dist/\n'
)
DOWNLOAD_TO_RUNNER_TEMP = (
    '      - uses: actions/download-artifact@v8\n'
    '        with:\n'
    '          pattern: release-*\n'
    '          path: ${{ runner.temp }}/dist/\n'
)
PUBLISH_TO_PYPI = (
    '      - uses: pypa/gh-action-pypi-publish@v1\n'
    '        with:\n'
    '          packages-dir: dist/\n'
)


def job_body(steps):
    """The one job's body, as the rules receive it."""
    jobs = dict(workflow_job_blocks(one_job(steps)))
    return jobs['github-release']


class JobChecksOutTest(unittest.TestCase):
    """What counts as a workspace that checkout has cleaned.

    The whole exemption rests on the cleaning rather than on the
    checkout, so every input that takes the cleaning away has to take
    the exemption with it.
    """

    def test_a_plain_checkout_cleans(self):
        self.assertTrue(job_checks_out(job_body(CHECKOUT)))

    def test_no_checkout_does_not(self):
        self.assertFalse(job_checks_out(job_body(DOWNLOAD_TO_WORKSPACE)))

    def test_clean_false_does_not(self):
        steps = (
            '      - uses: actions/checkout@v7\n'
            '        with:\n'
            '          clean: false\n'
        )
        self.assertFalse(job_checks_out(job_body(steps)))

    def test_a_path_scoped_checkout_does_not(self):
        """`path: src` cleans src/, not the workspace around it.

        checkout runs its `git clean -ffdx` inside the directory it
        checks out into, so a job that checks out to `src/` and then
        downloads into `dist/` inherits whatever the previous job on
        that persistent runner left in `dist/` -- while reading, to
        this function, exactly like a job that had cleaned.
        """
        self.assertFalse(job_checks_out(job_body(CHECKOUT_INTO_SRC)))

    def test_a_path_naming_the_workspace_root_still_cleans(self):
        """`.` is where checkout puts the repository by default.

        So `path: .` is the same checkout as no path at all, and
        rejecting it would report a finding against a workflow that
        spelled the default out.
        """
        for spelling in ('.', './', '"."', "'.'", './/', './.', 'src/..',
                         '${{ github.workspace }}'):
            with self.subTest(path=spelling):
                steps = (
                    '      - uses: actions/checkout@v7\n'
                    '        with:\n'
                    f'          path: {spelling}\n'
                )
                self.assertTrue(job_checks_out(job_body(steps)))

    def test_a_second_cleaning_checkout_still_counts(self):
        """One cleaning checkout is enough, wherever it sits.

        A job may check out its own tree into a subdirectory and a
        shared one at the root; the root one cleans.
        """
        self.assertTrue(
            job_checks_out(job_body(CHECKOUT_INTO_SRC + CHECKOUT)))


class IsWorkspaceRootTest(unittest.TestCase):
    """Which `path` spellings name the workspace root itself.

    Normalised rather than matched against a list, because the rule
    fails towards a finding: an unrecognised spelling of the root
    reads as a subdirectory, and the job is then told its workspace
    is dirty when checkout cleaned all of it. None of these spellings
    appears in the fleet today, which is why the list of literals was
    defensible -- and why the normalisation is cheap insurance against
    the first one that does.
    """

    def test_the_root_however_it_is_spelled(self):
        for value in ('', '.', './', './/', './.', 'src/..', '"."', "'.'",
                      ' . ', './/.', '${{ github.workspace }}',
                      '${{  github.workspace  }}'):
            with self.subTest(path=value):
                self.assertTrue(is_workspace_root(value), value)

    def test_a_subdirectory_however_it_is_spelled(self):
        for value in ('src', 'src/', './src', 'a/b', '..',
                      '${{ github.workspace }}/src'):
            with self.subTest(path=value):
                self.assertFalse(is_workspace_root(value), value)


class ReleaseContainerPathIssuesTest(unittest.TestCase):
    """The other rule reading the same predicate, and its wording.

    This rule asks for the opposite of the workspace rule --
    workspace-relative paths, and therefore a checkout to clean the
    workspace they sit in -- so a `path:`-scoped checkout is newly
    reachable here. Its finding used to say the job "does not check
    out ... Add actions/checkout", written when the predicate meant
    "this job checks out": a job with `path: src` would have been told
    it does not check out, which is false, and told to add an action
    it already has.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def repo(self, steps):
        path = os.path.join(self.tmp.name, '.github', 'workflows')
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, 'release.yml'), 'w') as f:
            f.write(one_job(steps))
        return Repo(self.tmp.name, 'testrepo', 'shakenfist',
                    github=FakeGitHub(),
                    props={'only_checks': [], 'has_workflows_dir': True})

    def test_a_path_scoped_checkout_is_a_finding_that_says_why(self):
        issues = release_container_path_issues(
            self.repo(CHECKOUT_INTO_SRC + PUBLISH_TO_PYPI))
        self.assertEqual(len(issues), 1, issues)
        self.assertIn('does not start from a checkout that cleans the '
                      'workspace', issues[0])
        self.assertIn('workspace root', issues[0])
        # The two false sentences the old wording carried.
        self.assertNotIn('it does not check out', issues[0])
        self.assertNotIn('Add "actions/checkout"', issues[0])

    def test_a_root_checkout_is_not_a_finding(self):
        self.assertEqual(
            [],
            release_container_path_issues(
                self.repo(CHECKOUT + PUBLISH_TO_PYPI)))

    def test_no_checkout_at_all_is_still_a_finding(self):
        issues = release_container_path_issues(
            self.repo(PUBLISH_TO_PYPI))
        self.assertEqual(len(issues), 1, issues)
        self.assertIn('does not start from a checkout that cleans the '
                      'workspace', issues[0])


class ReleaseWorkspaceIssuesTest(unittest.TestCase):
    """The rule the reading above decides, end to end."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def repo(self, steps):
        path = os.path.join(
            self.tmp.name, '.github', 'workflows')
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, 'release.yml'), 'w') as f:
            f.write(one_job(steps))
        return Repo(self.tmp.name, 'testrepo', 'shakenfist',
                    github=FakeGitHub(),
                    props={'only_checks': [], 'has_workflows_dir': True})

    def test_a_path_scoped_checkout_no_longer_exempts_the_job(self):
        """The finding this criterion exists to make, previously skipped.

        `job_checks_out` returned True for the `path: src` checkout,
        so the rule exempted the job and never looked at where the
        download went.
        """
        issues = release_workspace_issues(
            self.repo(CHECKOUT_INTO_SRC + DOWNLOAD_TO_WORKSPACE))
        self.assertEqual(len(issues), 1, issues)
        self.assertIn('does not start from a cleaned checkout', issues[0])
        self.assertIn('dist/', issues[0])

    def test_a_path_scoped_checkout_downloading_to_runner_temp_passes(self):
        """andris's actual shape, which is right for andris's reason.

        Its release.yml checks out `scripts/` into `src/` to run one
        script, says in a comment that this cleans `src/` alone, and
        downloads the wheels into `runner.temp` because of it. The
        narrower reading must not turn that into a finding: the job
        does the thing the rule asks for.
        """
        self.assertEqual(
            [],
            release_workspace_issues(
                self.repo(CHECKOUT_INTO_SRC + DOWNLOAD_TO_RUNNER_TEMP)))

    def test_a_root_checkout_still_exempts_the_job(self):
        self.assertEqual(
            [],
            release_workspace_issues(
                self.repo(CHECKOUT + DOWNLOAD_TO_WORKSPACE)))


if __name__ == '__main__':
    unittest.main()
