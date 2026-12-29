"""Runs the shell tests that templates/audit-range/ ships.

The cases are in test-audit-range.sh, because an adopter has to be able to run
them. What is here is the environment: an adopter runs them from a git hook, in
the middle of an audit, with a developer's own git configuration.
"""

import os
import shutil
import subprocess
import tempfile
import unittest

TEMPLATE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'templates', 'audit-range')
SCRIPTS = ('audit-range.sh', 'test-audit-range.sh')


def snapshot(root):
    """Map every file under root to its content."""
    found = {}
    for directory, _, names in os.walk(root):
        for name in names:
            path = os.path.join(directory, name)
            with open(path, 'rb') as f:
                found[os.path.relpath(path, root)] = f.read()
    return found


class AuditRangeTemplateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def _installed(self):
        """Put the scripts where an adopter does, with nothing else there."""
        installed = os.path.join(self.tmp, 'tools', 'audit')
        os.makedirs(installed)
        for name in SCRIPTS:
            shutil.copy(os.path.join(TEMPLATE, name), installed)
        return installed

    def _bystander(self):
        """A repository that a leaked GIT_DIR would point the tests at."""
        path = os.path.join(self.tmp, 'bystander')
        env = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
        subprocess.run(['git', 'init', '-q', '-b', 'main', path], check=True, env=env)
        return path

    def test_the_scripts_are_executable(self):
        for name in SCRIPTS:
            self.assertTrue(os.access(os.path.join(TEMPLATE, name), os.X_OK), name)

    def test_its_own_tests_pass_from_a_hook_in_an_audit(self):
        installed = self._installed()
        bystander = self._bystander()
        before = snapshot(bystander)

        config = os.path.join(self.tmp, 'gitconfig')
        with open(config, 'w', encoding='utf-8') as f:
            f.write('[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /bin/false\n[color]\n\tui = always\n'
                    '[init]\n\tdefaultBranch = elsewhere\n')
        env = dict(os.environ)
        env.update({
            'GIT_DIR': os.path.join(bystander, '.git'),
            'GIT_WORK_TREE': bystander,
            'GIT_INDEX_FILE': os.path.join(bystander, '.git', 'index'),
            'GIT_CONFIG_GLOBAL': config,
            'AUDIT_RANGE': 'nosuch..HEAD',
        })
        result = subprocess.run(
            [os.path.join(installed, 'test-audit-range.sh')], cwd=self.tmp, env=env, timeout=180,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        self.assertEqual(0, result.returncode, result.stdout)
        # Exiting early is not passing.
        self.assertRegex(result.stdout.splitlines()[-1], r'^all [1-9][0-9]+ audit-range cases passed$')
        self.assertEqual(before, snapshot(bystander))


if __name__ == '__main__':
    unittest.main()
