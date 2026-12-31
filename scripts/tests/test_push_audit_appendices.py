#!/usr/bin/env python3

"""Tests for the wave 1 greps under templates/push-audit/mechanical/.

Each command is run as its appendix spells it, against a throwaway
repository, with lines it must report and near misses it must not. An
adopter pastes these in, and a grep that matches nothing reads as a pass.

Run with: python3 scripts/tests/test_push_audit_appendices.py
"""

# audit-ok: plan-reference-file
#
# The PLAN- paths and the phase, decision and step numbers below are the
# lines the greps are tried against.
#
# audit-ok: phase-reference-file

import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import plan_references  # noqa: E402
from tests.base import REPO_ROOT, FixtureRepo, repo_text  # noqa: E402


def text(*lines):
    return ''.join(f'{line}\n' for line in lines)


def case(marker, files, hits, base=None):
    """One command: `marker` names it, and `hits` has one entry per output line.

    A file whose content is None is deleted by the change.
    """
    return marker, files, hits, base or {}


def long_path(suffix):
    """A name whose diff header is longer than any line limit."""
    return f'{"p" * 130}.{suffix}'


def debt_case(marker, path, comment):
    return case(
        marker,
        {path: text(f'{comment} TODO a', f'{comment} FIXME b', f'{comment} HACK c', f'{comment} XXX d',
                    f'{comment} TODOS e', f'{comment} xTODO f')},
        ['TODO a', 'FIXME b', 'HACK c', 'XXX d'])


def plan_case(marker, suffix, comment):
    """A plan reference in a comment is found, and not in a plan or a page."""
    hit = f'{comment} see PLAN-thing.md'
    miss = f'{comment} step 3 of a two-phase commit, per phase1'
    return case(
        marker,
        {f'src/tool.{suffix}': text(f'{comment} from phase 5', 'Phase 6 starts the line', hit, miss),
         'docs/plans/PLAN-thing.yaml': text(f'{comment} phase 7'),
         'docs/sub/plans/notes.txt': text(f'{comment} phase 8'),
         'docs/guide.md': text('phase 9'),
         # Only the diff header of this one names a phase.
         f'src/phase-3.{suffix}': text('x')},
        ['from phase 5', 'Phase 6 starts', 'see PLAN-thing.md'])


def label_case(marker, suffix, comment):
    """A bare plan label is found, and so is a byte spelt the same way.

    The grep reads one line, so case and word boundaries are all it has:
    `d8`, `0xD8` and a label soldered into an identifier are not labels
    to it, and what the line is about is not visible to it at all, so a
    hex marker written in capitals is a hit and is exempted where it
    occurs. The file named for a label is only in the diff header, which
    the pattern does not read.
    """
    return case(
        marker,
        {f'src/tool.{suffix}': text(f'{comment} D7 of the plan', f'{comment} D13, and D5.',
                                    f'{comment} the JPEG SOI marker is FF D8',
                                    f'{comment} not d8, not 0xD8, not PHASE_D13_RETRY, not D2026'),
         'docs/plans/notes.txt': text(f'{comment} D9'),
         'docs/guide.md': text('D10'),
         f'src/D7.{suffix}': text('x')},
        ['D7 of the plan', 'D13, and D5.', 'FF D8'])


def size_case(marker, suffixes, miss_suffix):
    """Files over 800 lines of the listed kinds, and no shorter or other file."""
    files = {f'long{n}.{suffix}': 'x\n' * 801 for n, suffix in enumerate(suffixes)}
    files[f'edge.{suffixes[0]}'] = 'x\n' * 800
    files[f'long.{miss_suffix}'] = 'x\n' * 801
    files[f'gone.{suffixes[0]}'] = None
    return case(marker, files, [f'long{n}.{suffix}' for n, suffix in enumerate(suffixes)],
                base={f'gone.{suffixes[0]}': 'x\n'})


NEW_PATCH = text(
    'From 1234567 Mon Sep 17 00:00:00 2001',
    'Subject: [PATCH] Add a thing',
    '',
    'TODO at the start of a message line.',
    'This needs a FIXME here.',
    '  an indented XXX is read by eye',
    '    FIXME in an indented message.',
    '    * a bullet with a HACK',
    '      XXX indented further is read by eye',
    '---',
    'diff --git a/nova/a.py b/nova/a.py',
    '--- a/nova/a.py',
    '+++ b/nova/a.py',
    '@@ -1,3 +1,3 @@ def f():  # TODO in a hunk heading',
    ' # TODO in context',
    '     # FIXME in indented context',
    '-# TODO removed',
    '+# TODO added',
    '+TODO_NOT = 1',
    '+xTODO = 1',
    '+# HACK added')

OLD_LABEL_PATCH = text(
    '@@ -1,3 +1,3 @@',
    ' # D1 kept',
    ' # keep',
    '+# D2 becomes context')
EDITED_LABEL_PATCH = text(
    '@@ -1,4 +1,4 @@',
    ' # D1 kept',
    ' # keep',
    ' # D2 becomes context',
    '-# D3 removed upstream',
    '+# D4 added upstream')

# A patch that is edited, so the diff of the diff has all four shapes.
OLD_PATCH = text(
    '@@ -1,3 +1,3 @@',
    ' # phase 1 kept',
    ' # keep',
    '+# phase 2 becomes context')
EDITED_PATCH = text(
    '@@ -1,4 +1,4 @@',
    ' # phase 1 kept',
    ' # keep',
    ' # phase 2 becomes context',
    '-# phase 3 removed upstream',
    '+# phase 4 added upstream')

PYTHON = [
    case('print',
         {'a.py': text('print(1)', '    breakpoint()', '    pdb.set_trace()', 'ipdb.set_trace()',
                       'pprint(1)', 'blueprint(1)', 'self.breakpoints()',
                       'xbreakpoint()', 'xpdb.set_trace()'),
          'print(.py': text('x'),
          'a.sh': text('print(2)')},
         ['print(1)', 'breakpoint()', ':+    pdb.set_trace()', 'ipdb.set_trace()']),
    case('noqa',
         {'a.py': text('import os  # noqa', 'x = 1  #type: ignore', 'if x:  # pragma: no cover',
                       '# audit-ok: a-reason', 'noqa = 1'),
          'a.sh': text('# shellcheck disable=SC2086', '# shellcheck source=lib.sh'),
          'a.md': text('# noqa')},
         [':+import os', 'type: ignore', 'no cover', 'audit-ok:', 'SC2086']),
    case('pyproject.toml',
         {'pyproject.toml': text('"one",'), 'requirements.txt': text('two'), 'test-requirements.txt': text('three'),
          'setup.py': text('four'), 'setup.cfg': text('five'), 'tox.ini': text('six'), 'other.toml': text('seven')},
         ['"one",', '+two', '+three', '+four', '+five', '+six']),
    size_case('wc -l', ('py', 'sh'), 'txt'),
    plan_case('PLAN-', 'py', '#'),
    label_case('D[0-9]{1,2}', 'py', '#'),
]

RUST = [
    case('.{100,}',
         {'a.rs': text('//' + 'a' * 99, '//' + 'b' * 98), 'a.txt': 'c' * 120 + '\n', long_path('rs'): text('x')},
         ['a' * 99]),
    case('dbg',
         {'a.rs': text('dbg!(x);', 'println!("a");', 'eprintln!("b");', 'print!("c");', '    eprint!("d");',
                       'writeln!(f, "e");', 'fn println_all() {}', 'my_dbg!(x);',
                       'my_print!("g");'),
          'dbg!.rs': text('x')},
         ['dbg!(x)', 'println!("a")', 'eprintln!("b")', 'print!("c")', 'eprint!("d")']),
    case('allow',
         {'a.rs': text('#[allow(dead_code)]', '#![expect(unused)]', '#[cfg_attr(test, allow(unused))]',
                       '#![cfg_attr(test, expect(unused))]', '#[rustfmt::skip]', '// audit-ok: a-reason',
                       'x.expect("why");', '#[cfg_attr(test, derive(Debug))]'),
          'a.sh': text('# shellcheck disable=SC2086')},
         ['dead_code', '#![expect(unused)]', 'test, allow', 'test, expect', 'rustfmt::skip', 'audit-ok:',
          'SC2086']),
    case("'*Cargo.toml'",
         {'Cargo.toml': text('serde = "1"'), 'lib/Cargo.toml': text('qr = "2"'), 'other.toml': text('no = "3"')},
         ['serde', 'qr = "2"']),
    case("'*Cargo.lock'",
         {'Cargo.lock': text('name = "crc"', 'version = "1"', 'rename = "x"')},
         ['name = "crc"']),
    size_case('wc -l', ('rs', 'py', 'sh'), 'txt'),
    plan_case('PLAN-', 'rs', '//'),
    label_case('D[0-9]{1,2}', 'rs', '//'),
]

DOCS = [
    case('.{80,}',
         {'a.md': text('a' * 81, 'b' * 80), 'PUSH-AUDIT.md': text('c' * 90), 'a.py': text('d' * 90),
          long_path('md'): text('x')},
         ['a' * 81]),
    case('markdownlint',
         {'a.md': text('<!-- markdownlint-disable MD001 -->', '<!-- markdownlint-configure-file -->',
                       'markdownlint is run'),
          'a.py': text('import os  # noqa', '# audit-ok: a-reason'),
          'a.sh': text('# shellcheck disable=SC2086'),
          'PUSH-AUDIT.md': text('audit-ok: quoted')},
         ['markdownlint-disable', 'markdownlint-configure', 'noqa', 'audit-ok: a-reason', 'SC2086']),
    case('install',
         {'run.sh': text('pip install a', 'sudo apt install b', 'apt-get install c', 'dnf install d',
                         'pipx installed', 'reinstall', 'gpip install f', 'pip installer'),
          'pip install.sh': text('x'),
          'compose.yml': text('    image: mariadb:11', 'baseimage: no'),
          'Dockerfile': text('FROM debian:13', '# copied from elsewhere', 'XFROM y'),
          'a.md': text('pip install e')},
         ['pip install a', 'apt install b', 'apt-get install c', 'dnf install d', 'image: mariadb', 'FROM debian']),
    size_case('wc -l', ('c', 'h', 's', 'py', 'sh'), 'md'),
]

PATCHES = [
    debt_case("':!*.patch'", 'tools/a.py', '#'),
    case('TODO|FIXME',
         {'_patches/new.patch': NEW_PATCH,
          '_patches/new.patch-message': text('Subject', '', 'XXX in a generated message'),
          'docs/plans/old.patch': text('+# TODO in a plan'),
          'tools/a.py': text('# TODO ours')},
         ['TODO at the start', 'FIXME here', 'FIXME in an indented', 'bullet with a HACK', '>+# TODO added',
          '>+# HACK added', 'XXX in a generated']),
    plan_case("':!*.patch'", 'py', '#'),
    case('PLAN-',
         {'upstream/x/series/v1/edited.patch': EDITED_PATCH,
          '_patches/new.patch-message': text(
              'See PLAN-thing.md for why.', 'A two-phase commit.', '    Done in phase 6.',
              '     phase 9 in indented context'),
          'docs/plans/old.patch': text('+# phase 7'),
          'tools/a.py': text('# phase 8 ours')},
         ['See PLAN-thing.md', 'Done in phase 6.', '>+# phase 4 added upstream'],
         base={'upstream/x/series/v1/edited.patch': OLD_PATCH}),
    label_case('D[0-9]{1,2}', 'py', '#'),
    case('D[0-9]{1,2}',
         {'upstream/x/series/v1/edited.patch': EDITED_LABEL_PATCH,
          '_patches/new.patch-message': text(
              'D7 of the plan, in a message.', 'The qcow2 clusters are D0 and D1.',
              '    Indented for D13.', '     D9 in indented context', 'Not d8, and not 0xD8.'),
          'docs/plans/old.patch': text('+# D5'),
          'tools/a.py': text('# D6 ours')},
         ['D7 of the plan', 'D0 and D1', 'Indented for D13', '>+# D4 added upstream'],
         base={'upstream/x/series/v1/edited.patch': OLD_LABEL_PATCH}),
    case('set_trace',
         {'_patches/a.patch': text(
             '+    print("a")', '+printf("b");', '+printk("c");', '+breakpoint()', '+pdb.set_trace()',
             '+x  # noqa', '+y  # type: ignore', '+z  # nosec', '+// audit-ok: a-reason',
             ' print("context")', '-print("removed")', '+pprint("near")', '+mybreakpoint()'),
          'tools/a.py': text('print("ours")')},
         ['print("a")', 'printf', 'printk', 'breakpoint', 'set_trace', 'noqa', 'type: ignore', 'nosec',
          'audit-ok']),
    case('co-authored-by',
         {'_patches/a.patch': text(
             'Co-Authored-By: A', '    Assisted-By: B', '+Co-authored-by: in content', '        Assisted-By: context'),
          '_patches/a.patch-message': text('Generated-By: C', 'Reviewed-By: D')},
         ['Co-Authored-By: A', 'Assisted-By: B', 'Generated-By: C']),
    case('Signed-off-by',
         {'upstream/x/series/v1/a.patch': text('Signed-off-by: A', 'No Signed-off-by: yet'),
          '_patches/a.patch': text('Signed-off-by: B')},
         ['Signed-off-by: A']),
    case('disposition',
         {'upstream/x/config.yaml': text('disposition: submit', 'submitted:', 'repo: y'),
          'series.yaml': text('    status: push', '    description: status'),
          'other.yaml': text('status: no')},
         ['disposition: submit', '-disposition: carry', 'submitted:', 'status: push'],
         base={'upstream/x/config.yaml': text('disposition: carry')}),
    case('bindep',
         {'_patches/a.patch': text('+++ b/requirements.txt'),
          '_patches/b.patch': text('+++ b/test-requirements.txt'),
          '_patches/c.patch': text('+++ b/lib/pyproject.toml'),
          '_patches/d.patch': text('+++ b/setup.cfg'),
          '_patches/e.patch': text('+++ b/bindep.txt'),
          '_patches/f.patch': text('+++ b/rust/Cargo.toml'),
          '_patches/g.patch': text('+++ b/nova/a.py', ' requirements.txt', ' q +++ b/requirements.txt'),
          '_patches/gone.patch': None},
         [f'{name}.patch:+++' for name in 'abcdef'], base={'_patches/gone.patch': 'x\n'}),
    case('additional_dependencies',
         {'.pre-commit-config.yaml': text('  additional_dependencies: [x]', '  id: y')},
         ['additional_dependencies']),
    case('.{120,}',
         {'tools/a.py': text('a' * 121, 'b' * 120), '_patches/a.patch': 'c' * 130 + '\n', long_path('py'): text('x')},
         ['a' * 121]),
    size_case('wc -l', ('py', 'sh'), 'patch'),
]

APPENDICES = {'docs': DOCS, 'patches': PATCHES, 'python': PYTHON, 'rust': RUST}


def commands(name):
    """The appendix's diff commands, continuation lines kept."""
    found, current = [], []
    for line in repo_text(f'templates/push-audit/mechanical/{name}.md').splitlines():
        if current or line.startswith('git diff '):
            current.append(line)
            if not line.endswith('\\'):
                found.append('\n'.join(current))
                current = []
    return found


class PushAuditAppendixGrepTest(unittest.TestCase):

    def run_command(self, command, files, base):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fixture = FixtureRepo(tmp.name)
        fixture.init_git()
        fixture.write('README', 'Fixture.\n')
        fixture.write_all(base)
        fixture.commit('base')
        for path, content in files.items():
            if content is None:
                os.remove(os.path.join(tmp.name, path))
            else:
                fixture.write(path, content)
        fixture.commit('change')
        result = subprocess.run(
            ['bash', '-c', command], cwd=tmp.name, env=dict(os.environ, AUDIT_RANGE='HEAD^..HEAD'),
            capture_output=True, text=True)
        self.assertEqual('', result.stderr)
        return result.stdout.splitlines()

    def test_every_appendix_has_cases(self):
        directory = os.path.join('templates', 'push-audit', 'mechanical')
        self.assertEqual(
            sorted(f'{name}.md' for name in APPENDICES),
            sorted(os.listdir(os.path.join(REPO_ROOT, directory))))

    def test_each_command_reports_its_hits_and_nothing_else(self):
        for name, cases in APPENDICES.items():
            found = commands(name)
            # A command without a case is a grep nobody has tried.
            self.assertEqual(len(cases), len(found), name)
            for command, (marker, files, hits, base) in zip(found, cases):
                with self.subTest(appendix=name, marker=marker, hits=hits[:1]):
                    self.assertIn(marker, command)
                    output = self.run_command(command, files, base)
                    self.assertEqual(len(hits), len(output), output)
                    for hit in hits:
                        self.assertEqual(1, sum(hit in line for line in output), (hit, output))

    def test_removed_lines_are_not_reported(self):
        for name, cases in APPENDICES.items():
            for command, (marker, files, hits, _) in zip(commands(name), cases):
                # These two list files, and read what is there now.
                if marker == 'wc -l' or 'xargs -0r grep' in command:
                    continue
                # Each line has its markers part way along, so a grep
                # that lost its anchor would match the removal.
                before = {
                    path: text(*(f'q {mark}{line}' for line in content.splitlines() for mark in '+>'))
                    for path, content in files.items() if content is not None}
                with self.subTest(appendix=name, marker=marker, hits=hits[:1]):
                    self.assertEqual([], self.run_command(command, dict.fromkeys(before, ''), before))

    def test_the_flake8_file_list_is_every_python_file_but_protobuf(self):
        lines = repo_text('templates/push-audit/mechanical/python.md').splitlines()
        found = [line for line in lines if line.startswith('git ls-files ')]
        self.assertEqual(1, len(found), found)
        self.assertIn('tox exec -e py3 -- flake8 ', found[0])
        command = found[0].replace('tox exec -e py3 -- flake8', 'printf "%s\\n"')
        files = {path: 'x\n' for path in ('a.py', 'pkg/b.py', 'pkg/c_pb2.py', 'pkg/c_pb2_grpc.py', 'd.sh')}
        output = self.run_command(command, files, {})
        self.assertEqual(['--max-line-length=120', 'a.py', 'pkg/b.py'], output)

    def test_the_plan_greps_match_the_shapes_the_audit_matches(self):
        shapes = ['phase 3', 'phases 3', 'phase 12ab', 'phase-4', 'decision 2', 'decisions 2', 'step 5f',
                  'steps 12ab', 'step 3', 'two-phase commit', 'step-5f', 'steps-2a', 'step-3', 'phase1',
                  'subphase 3', 'phase 3_x', 'subphase-4', 'phase-4x', 'indecision 2', 'decision 2x',
                  'footstep 5f', 'step 5f_x', 'footstep-5f', 'step-5f_x']
        expected = [shape for shape in shapes if plan_references.PLAN_HISTORY_RE.search(shape)]
        greps = [(name, command) for name in APPENDICES for command in commands(name) if 'PLAN-' in command]
        # The docs appendix has none, and the patches one reads its own
        # code and its patches separately.
        self.assertEqual(['patches', 'patches', 'python', 'rust'], [name for name, _ in greps])
        for name, command in greps:
            path, prefix = 'src/tool.txt', '# '
            if '--output-indicator-new' in command:
                path, prefix = '_patches/a.patch', '+# '
            with self.subTest(appendix=name, path=path):
                output = self.run_command(
                    command, {path: text(*(f'{prefix}{shape} here' for shape in shapes))}, {})
                self.assertEqual(expected, [line.split('# ')[1][:-len(' here')] for line in output])


if __name__ == '__main__':
    unittest.main()
