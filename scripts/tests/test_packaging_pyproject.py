#!/usr/bin/env python3

"""Tests for pyproject-usage, in audit/checks/packaging.py.

Its own module rather than more of test_packaging.py, which is over the
source-size threshold already; test_packaging_renovate.py and
test_packaging_unreadable.py are the precedent for splitting that file
by theme, and a criterion is a seam.

Run with: python3 scripts/tests/test_packaging_pyproject.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import packaging  # noqa: E402
from audit.files import template_python_blobs  # noqa: E402
from tests.base import REPO_ROOT, CheckTestCase, repo_file  # noqa: E402


class PyprojectUsageTest(CheckTestCase):
    check_class = packaging.PyprojectUsage

    def test_a_docs_only_repository_does_not_apply(self):
        self.assert_skip(self.check(is_docs_only=True), containing='Docs-only')

    def test_a_rust_project_does_not_apply(self):
        self.assert_skip(self.check(has_cargo_toml=True), containing='Rust')

    def test_an_override_can_exclude_a_project(self):
        self.assert_skip(self.check(not_python=True), containing='overrides')

    def test_pyproject_alone_passes(self):
        self.fixture.write('pyproject.toml', '[project]\nname = "x"\n')
        self.assert_pass(self.check(has_pyproject_toml=True))

    def test_legacy_packaging_alongside_pyproject_fails(self):
        self.fixture.write('pyproject.toml', '[project]\nname = "x"\n')
        self.fixture.write('setup.py', 'from setuptools import setup\n')
        self.assert_fail(self.check(has_pyproject_toml=True),
                         containing='setup.py')

    def test_setup_cfg_counts_as_legacy_too(self):
        self.fixture.write('pyproject.toml', '[project]\nname = "x"\n')
        self.fixture.write('setup.cfg', '[metadata]\n')
        self.assert_fail(self.check(has_pyproject_toml=True),
                         containing='setup.cfg')

    def test_a_repository_with_no_python_does_not_apply(self):
        self.fixture.init_git()
        self.fixture.write('README.md', '# Thing\n')
        self.fixture.commit()
        self.assert_skip(self.check(), containing='No Python code')

    def test_python_without_pyproject_fails(self):
        self.fixture.init_git()
        self.fixture.write('thing.py', 'x = 1\n')
        self.fixture.commit()
        self.assert_fail(self.check())

    def test_a_directory_that_is_not_a_checkout_is_a_tool_failure(self):
        # Read as an empty listing, this is "No Python code": an
        # exemption for a repository git was never able to list.
        self.fixture.write('thing.py', 'x = 1\n')
        self.assert_tool_failure(self.check, containing='git ls-files failed')

    RATCHET = ('templates', 'source-size-ratchet', 'source-size-ratchet.py')

    def write_bytes(self, relative, content):
        full = os.path.join(self.fixture.path, relative)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'wb') as f:
            f.write(content)

    def test_an_exact_copy_of_a_template_is_not_python_code(self):
        """A TypeScript repository that adopted the ratchet is not a Python project."""
        self.fixture.init_git()
        self.write_bytes('tools/source-size-ratchet.py', repo_file(*self.RATCHET))
        self.fixture.commit()
        self.assert_skip(self.check(), containing='No Python code')

    def test_a_template_copy_under_another_name_is_still_a_copy(self):
        self.fixture.init_git()
        self.write_bytes('scripts/ratchet.py', repo_file(*self.RATCHET))
        self.fixture.commit()
        self.assert_skip(self.check(), containing='No Python code')

    def test_a_copy_that_has_drifted_counts_as_python(self):
        """Only an exact copy is set aside; a drifted one is counted, and nothing reports the drift."""
        self.fixture.init_git()
        self.write_bytes('tools/source-size-ratchet.py', repo_file(*self.RATCHET) + b'# local\n')
        self.fixture.commit()
        self.assert_fail(self.check(), containing='1 Python file(s)')

    def test_a_template_copy_beside_python_of_its_own_still_fails(self):
        """The copy is set aside, not the repository: only its own Python is counted."""
        self.fixture.init_git()
        self.write_bytes('tools/source-size-ratchet.py', repo_file(*self.RATCHET))
        self.fixture.write('thing.py', 'x = 1\n')
        self.fixture.commit()
        self.assert_fail(self.check(), containing='1 Python file(s)')

    def test_every_python_template_is_recognised(self):
        """A second Python template is exempt the moment it is added, with no list to update."""
        found = {
            os.path.relpath(os.path.join(root, name), REPO_ROOT)
            for root, _, names in os.walk(os.path.join(REPO_ROOT, 'templates'))
            for name in names if name.endswith('.py')}
        self.assertIn(os.path.join(*self.RATCHET), found)
        for path in sorted(found):
            self.assertIn(repo_file(path), template_python_blobs(), path)


if __name__ == '__main__':
    unittest.main()
