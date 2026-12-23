#!/usr/bin/env python3

"""Tests for audit/checks/suite_layout.py.

Run with: python3 -m unittest discover -s scripts/tests -t scripts
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import suite_layout  # noqa: E402
from tests.base import CheckTestCase  # noqa: E402


TOOLING = "import subprocess\n\nSCRIPT = 'tools/build.sh'\n"
PRODUCT = 'from widget import engine\n'


class ToolingSeparationTest(CheckTestCase):
    check_class = suite_layout.ToolingSeparation

    def _check(self, files, **props):
        """Run the check over a committed `widget` package plus files.

        A fresh fixture each time, because a case calling this twice
        (`test_a_ci_suite_is_tooling_only_where_the_repository_has_one`)
        must not see the first call's modules in the second.
        """
        self.fresh_fixture()
        tree = {
            'pyproject.toml': '[project]\nname = "widget"\n',
            'widget/__init__.py': '',
            'widget/engine.py': '',
            'widget/tests/__init__.py': '',
        }
        tree.update(files)
        self.fixture.init_git()
        self.fixture.commit_files(tree)
        return self.check(**props)

    def test_not_applicable(self):
        files = {'widget/tests/test_build.py': TOOLING}
        self.assert_skip(self._check(files, is_docs_only=True), containing='Documentation-only')
        self.assert_skip(self._check(files, not_python=True), containing='Not a Python')
        self.assert_skip(
            self._check(files, has_pyproject_toml=False), containing='No pyproject.toml')

    def test_not_applicable_without_a_test_inside_a_package(self):
        for path in ('tests/test_build.py', 'scripts/tests/test_build.py'):
            with self.subTest(path=path):
                self.assert_skip(self._check({path: TOOLING}), containing='No test modules')

    def test_a_misplaced_tooling_test_fails(self):
        for source in (
            "X = 'tools/build.sh'\n",
            "X = './tools/build.sh'\n",
            "X = ROOT / 'tools' / 'build.sh'\n",
            "X = ('.github', 'workflows')\n",
            "X = '.github/workflows/ci.yml'\n",
            "X = f'tools/{name}'\n",
            "from widget.tests import base\nX = 'tools/build.sh'\n",
            "from .. import tests\nX = 'tools/build.sh'\n",
        ):
            with self.subTest(source=source):
                self.assert_fail(
                    self._check({'widget/tests/test_build.py': source}),
                    containing='widget/tests/test_build.py')

    def test_a_ci_suite_is_tooling_only_where_the_repository_has_one(self):
        files = {'widget/tests/test_wait.py': "X = ('deploy', 'widget_ci', 'wait.py')\n"}
        self.assert_pass(self._check(files))
        files['widget/deploy/widget_ci/wait.py'] = ''
        self.assert_fail(self._check(files), containing='widget/tests/test_wait.py')

    def test_a_tooling_test_in_its_directory_passes(self):
        for path in ('widget/tests/tools/test_build.py',
                     'widget/tests/unit/tools/test_build.py'):
            with self.subTest(path=path):
                self.assert_pass(self._check({path: TOOLING}))

    def test_a_tools_directory_above_tests_is_not_the_tooling_one(self):
        self.assert_fail(
            self._check({
                'widget/tools/__init__.py': '',
                'widget/tools/tests/test_build.py': TOOLING}),
            containing='widget/tools/tests/test_build.py')

    def test_a_test_importing_product_code_is_left_to_the_reviewer(self):
        for source in (
            PRODUCT + TOOLING,
            'import widget.engine\n' + TOOLING,
            'from .. import engine\n' + TOOLING,
            TOOLING + '\n\ndef test_x():\n    import widget\n',
        ):
            with self.subTest(source=source):
                self.assert_pass(self._check({'widget/tests/test_build.py': source}))

    def test_the_product_is_the_outermost_package(self):
        self.assert_pass(self._check({
            'widget/deep/__init__.py': '',
            'widget/deep/tests/test_build.py': PRODUCT + TOOLING}))

    def test_prose_naming_a_tool_is_not_a_path_to_it(self):
        for source in (
            '"""tools/build.sh is tested elsewhere."""\n',
            '# tools/build.sh\n',
            'def test_x():\n    "tools/build.sh"\n',
            "X = 'widget/tools/build.sh'\n",
            "X = 'toolshed/x'\n",
        ):
            with self.subTest(source=source):
                self.assert_pass(self._check({'widget/tests/test_x.py': source}))

    def test_a_product_test_importing_from_the_tooling_tests_fails(self):
        for source in (
            'from widget.tests.tools.test_build import SCRIPT\n',
            'from widget.tests.tools import test_build\n',
            'from widget.tests import tools\n',
            'import widget.tests.tools.test_build\n',
            'from .tools import test_build\n',
        ):
            with self.subTest(source=source):
                self.assert_fail(
                    self._check({
                        'widget/tests/tools/test_build.py': TOOLING,
                        'widget/tests/test_x.py': PRODUCT + source}),
                    containing='import from the tooling tests')

    def test_a_tooling_test_may_import_product_tests_and_its_siblings(self):
        self.assert_pass(self._check({
            'widget/tests/test_x.py': PRODUCT,
            'widget/tests/tools/test_a.py': TOOLING,
            'widget/tests/tools/test_b.py': (
                'from widget.tests import test_x\nfrom widget.tests.tools import test_a\n')}))

    def test_the_marker_excuses_a_misplaced_test(self):
        marker = '# audit-ok: test-tooling-separation -- compares shipped data with CI\n'
        self.assert_pass(self._check({'widget/tests/test_x.py': marker + TOOLING}))

    def test_the_marker_needs_a_reason(self):
        for marker in ('# audit-ok: test-tooling-separation\n',
                       '# audit-ok: test-tooling-separation --\n'):
            with self.subTest(marker=marker):
                self.assert_fail(
                    self._check({'widget/tests/test_x.py': marker + TOOLING}),
                    containing='no reason')

    def test_a_marker_in_a_string_excuses_nothing(self):
        source = "X = '# audit-ok: test-tooling-separation -- because'\n" + TOOLING
        self.assert_fail(
            self._check({'widget/tests/test_x.py': source}), containing='not in a tools/')

    def test_the_marker_does_not_excuse_an_import(self):
        self.assert_fail(
            self._check({
                'widget/tests/tools/test_a.py': TOOLING,
                'widget/tests/test_x.py': (
                    '# audit-ok: test-tooling-separation -- because\n'
                    'from widget.tests.tools import test_a\n')}),
            containing='import from the tooling tests')

    def test_an_unparsable_test_is_named_and_not_failed(self):
        result = self.assert_pass(self._check({'widget/tests/test_x.py': 'def (\n'}))
        self.assertIn('1 could not be read or parsed: widget/tests/test_x.py', result['details'])

    def test_an_unreadable_test_is_named_and_not_failed(self):
        # A tracked module that is now a link out of the clone, which
        # the audit will not read.
        outside = os.path.join(tempfile.mkdtemp(), 'outside.py')
        self.addCleanup(shutil.rmtree, os.path.dirname(outside))
        with open(outside, 'w') as f:
            f.write(TOOLING)
        self.fresh_fixture()
        self.fixture.init_git()
        self.fixture.commit_files({
            'pyproject.toml': '[project]\nname = "widget"\n',
            'widget/__init__.py': '',
            'widget/tests/__init__.py': '',
            'widget/tests/test_x.py': '',
        })
        link = os.path.join(self.fixture.path, 'widget/tests/test_x.py')
        os.remove(link)
        os.symlink(outside, link)
        result = self.assert_pass(self.check())
        self.assertIn('1 could not be read or parsed: widget/tests/test_x.py', result['details'])

    def test_a_long_list_is_summarised(self):
        shown = suite_layout.MAX_SHOWN
        files = {f'widget/tests/test_{i}.py': TOOLING for i in range(shown + 2)}
        result = self.assert_fail(self._check(files), containing='and 2 more')
        self.assertTrue(result['details'].startswith(f'{shown + 2} test module(s)'))

    def test_an_unlistable_index_is_a_tool_failure(self):
        self.fixture.write_all({'pyproject.toml': '[project]\nname = "widget"\n'})
        self.assert_tool_failure(self.check, containing='git ls-files')


if __name__ == '__main__':
    unittest.main()
