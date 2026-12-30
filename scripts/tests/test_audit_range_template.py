#!/usr/bin/env python3

"""Tests for audit/checks/audit_range.py.

test_audit_range.py runs the template's own shell tests; this is about the
criterion that compares the fleet's copies with the template.

Run with: python3 -m unittest discover -s scripts/tests -t scripts
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import audit_range, release_rust  # noqa: E402
from audit.repo import READ_MAX_BYTES  # noqa: E402
from audit.text.workflows import strip_trailing_comment  # noqa: E402
from tests.base import CheckTestCase, repo_file  # noqa: E402


RESOLVER = 'tools/audit/audit-range.sh'
RESOLVER_TESTS = 'tools/audit/test-audit-range.sh'
INSTALLED = (RESOLVER, RESOLVER_TESTS)
LEGACY = ('tools/audit/audit-scope.sh', 'tools/audit/plan-range.sh')
STEP = f'jobs:\n  lint:\n    steps:\n      - run: {RESOLVER_TESTS}\n'


def template(destination):
    return repo_file('templates', 'audit-range', os.path.basename(destination))


class AuditRangeTemplateCheckTest(CheckTestCase):
    check_class = audit_range.AuditRangeTemplate

    def path(self, relative):
        return os.path.join(self.fixture.path, relative)

    def write_bytes(self, relative, data):
        os.makedirs(os.path.dirname(self.path(relative)), exist_ok=True)
        with open(self.path(relative), 'wb') as f:
            f.write(data)

    def adopt(self, skip=(), workflow=STEP):
        """A fresh repository that adopted the template, less what is named."""
        self.fresh_fixture()
        self.fixture.init_git()
        for destination in INSTALLED:
            if destination not in skip:
                self.write_bytes(destination, template(destination))
        if workflow is not None:
            self.fixture.workflow('ci.yml', workflow)

    def staged_check(self, **kwargs):
        self.fixture.git('add', '-A')
        return self.check(**kwargs)

    def assert_problems(self, result, *problems):
        """Exactly these problems, each named by the text it starts with."""
        self.assert_fail(result)
        found = result['details'].split('; ')
        self.assertEqual(len(problems), len(found), found)
        for expected, actual in zip(problems, found):
            self.assertTrue(actual.startswith(expected), f'{actual!r} does not start {expected!r}')
            self.assertIn(': ', actual)

    def test_an_adopted_repository_passes(self):
        self.adopt()
        self.assert_pass(self.staged_check())

    def test_not_applicable_without_a_resolver(self):
        self.adopt(skip=(RESOLVER,))
        self.assert_skip(self.staged_check(), containing='No range resolver is tracked')

    def test_an_untracked_resolver_does_not_make_it_apply(self):
        self.adopt()
        self.assert_skip(self.check())

    def test_any_resolver_makes_it_apply(self):
        for legacy in LEGACY:
            with self.subTest(legacy=legacy):
                self.adopt(skip=INSTALLED, workflow=None)
                self.write_bytes(legacy, b'#!/bin/bash\n')
                self.assert_problems(
                    self.staged_check(), f'{RESOLVER} is missing', f'{RESOLVER_TESTS} is missing',
                    f'{legacy} is still present', f'no workflow names {RESOLVER_TESTS}')

    def test_each_copy_is_compared_by_byte(self):
        for destination in INSTALLED:
            for data in (template(destination) + b'\n', template(destination).replace(b'\n', b'\r\n')):
                with self.subTest(destination=destination, size=len(data)):
                    self.adopt()
                    self.write_bytes(destination, data)
                    self.assert_problems(self.staged_check(), f'{destination} differs from its template')

    def test_missing_tests_fail(self):
        self.adopt(skip=(RESOLVER_TESTS,))
        self.assert_problems(self.staged_check(), f'{RESOLVER_TESTS} is missing')

    def test_a_deleted_resolver_beside_a_legacy_one_is_missing(self):
        self.adopt(skip=(RESOLVER,))
        self.write_bytes(LEGACY[0], b'#!/bin/bash\n')
        self.assert_problems(self.staged_check(), f'{RESOLVER} is missing', f'{LEGACY[0]} is still present')

    def test_a_legacy_resolver_beside_the_copies_fails(self):
        self.adopt()
        for legacy in LEGACY:
            self.write_bytes(legacy, b'#!/bin/bash\n')
        self.assert_problems(self.staged_check(), *(f'{legacy} is still present' for legacy in LEGACY))

    def test_a_legacy_name_left_as_a_dangling_link_is_present(self):
        self.adopt()
        os.symlink('nowhere', self.path(LEGACY[1]))
        self.assert_problems(self.staged_check(), f'{LEGACY[1]} is still present')

    def test_only_a_regular_file_is_a_copy(self):
        def link_inside(destination):
            self.write_bytes('elsewhere.sh', template(destination))
            os.symlink('../../elsewhere.sh', self.path(destination))

        def link_outside(destination):
            target = os.path.join(self.tempdir(), 'copy.sh')
            with open(target, 'wb') as f:
                f.write(template(destination))
            os.symlink(target, self.path(destination))

        shapes = {
            'link inside': link_inside,
            'link outside': link_outside,
            'dangling link': lambda destination: os.symlink('nowhere', self.path(destination)),
            'directory': lambda destination: self.write_bytes(f'{destination}/file', b''),
            'oversize': lambda destination: self.write_bytes(destination, b'#' * (READ_MAX_BYTES + 1)),
        }
        for destination in INSTALLED:
            for shape, build in shapes.items():
                with self.subTest(destination=destination, shape=shape):
                    self.adopt(skip=(destination,))
                    os.makedirs(self.path('tools/audit'), exist_ok=True)
                    build(destination)
                    self.assert_problems(self.staged_check(), f'{destination} is not a regular file')

    def test_a_workflow_has_to_name_the_tests(self):
        comment = f'jobs:\n  lint:\n    steps:\n      # {RESOLVER_TESTS}\n      - run: true\n'
        for workflow in (None, STEP.replace('test-audit-range', 'audit-range'), comment):
            with self.subTest(workflow=workflow):
                self.adopt(workflow=workflow)
                self.assert_problems(self.staged_check(), f'no workflow names {RESOLVER_TESTS}')

    def test_a_hook_is_not_a_workflow(self):
        self.adopt(workflow='jobs:\n  lint:\n    steps:\n      - run: pre-commit run --all-files\n')
        self.fixture.write('.pre-commit-config.yaml', f'        entry: {RESOLVER_TESTS}\n')
        self.assert_problems(self.staged_check(), f'no workflow names {RESOLVER_TESTS}')

    def test_any_workflow_will_do(self):
        self.adopt(workflow='jobs: {}\n')
        self.fixture.workflow('zz.yaml', STEP.replace('run: ', 'run: bash ./'))
        self.assert_pass(self.staged_check())

    def test_the_mode_is_not_checked(self):
        self.adopt()
        os.chmod(self.path(RESOLVER), 0o644)
        self.assert_pass(self.staged_check())

    def test_an_unreadable_template_is_a_tool_failure(self):
        for destination in INSTALLED:
            with self.subTest(destination=destination):
                self.adopt()
                root = self.tempdir()
                os.makedirs(os.path.join(root, 'templates', 'audit-range'))
                other = next(name for name in INSTALLED if name != destination)
                with open(os.path.join(root, 'templates', 'audit-range', os.path.basename(other)), 'wb') as f:
                    f.write(template(other))
                with mock.patch.object(audit_range, 'DEVELOPMENT_ROOT', root):
                    self.assert_tool_failure(
                        self.staged_check, containing=f'templates/audit-range/{os.path.basename(destination)}')

    def test_a_directory_git_cannot_list_is_a_tool_failure(self):
        self.fresh_fixture()
        self.write_bytes(RESOLVER, template(RESOLVER))
        self.assert_tool_failure(self.check)


class TemplateTagCommandTest(unittest.TestCase):
    def test_no_template_script_runs_a_tag_command(self):
        # shakenfist/development has no Cargo.toml, so the release-process audit never measures these files
        # here; an adopting Rust repository would, and cannot edit its byte-identical copy.
        for destination in INSTALLED:
            text = template(destination).decode()
            for number, line in enumerate(text.splitlines(), 1):
                self.assertIsNone(
                    release_rust.GIT_TAG_RE.search(strip_trailing_comment(line)),
                    f'{destination}:{number} runs a git tag command, which release-process invariant 15 '
                    'flags in an adopting Rust repository')


if __name__ == '__main__':
    unittest.main()
