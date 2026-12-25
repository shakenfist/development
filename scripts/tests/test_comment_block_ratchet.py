#!/usr/bin/env python3

"""Tests for the comment-block half of templates/source-size-ratchet/source-size-ratchet.py.

The detector is a line rule and nothing more, so these pin what it
counts, its known false positives included: a later change to the
detector changes what every adopter is held to, and should show up
here as a changed test rather than pass quietly. They run the template
copy against throwaway repositories, with the machinery of
test_source_size_ratchet.py, which covers the length half.

Run with: python3 scripts/tests/test_comment_block_ratchet.py
"""

import ast
import os
import resource
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_source_size_ratchet import (  # noqa: E402
    BASELINE, COMMENT_BASELINE, COMMENT_EXCLUDE, EXCLUDE, HOOK, SCRIPT, THRESHOLD, RatchetTestCase, hook_entry,
    lines)

#: Written here rather than read from the script, as THRESHOLD is.
BLOCK_THRESHOLD = 15

#: The script's own read size, which the chunk-boundary cases straddle.
READ_SIZE = 1 << 20

NOT_ADOPTED = f'there is no {COMMENT_BASELINE}'


def comments(n, marker='#'):
    """n full-line comments."""
    return f'{marker} c\n' * n


def script_constant(name):
    """The AST node assigned to a module-level name in the script."""
    with open(SCRIPT) as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == name for t in node.targets):
            return node.value
    raise AssertionError(f'no {name} in {SCRIPT}')


class CommentTestCase(RatchetTestCase):

    def report(self):
        """[(path, line, length)] from --report, which must exit 0."""
        result = self.run_script('--report')
        self.assertExit(result, 0)
        listing = []
        for row in result.stdout.splitlines():
            where, length = row.rsplit(' ', 1)
            path, line = where.rsplit(':', 1)
            listing.append((path, int(line), int(length)))
        return listing

    def adopt(self):
        """Commit a comment baseline holding only its header, which is enforced."""
        self.commit({COMMENT_BASELINE: '# header only\n'})

    def read_bytes(self, path):
        with open(os.path.join(self.repo, path), 'rb') as f:
            return f.read()


class DetectionTest(CommentTestCase):

    def test_a_first_line_shebang_does_not_open_a_block(self):
        self.commit({'a.sh': '#!/bin/bash\n' + comments(BLOCK_THRESHOLD),
                     'b.sh': '#!/bin/bash\n' + comments(16)})
        self.assertEqual(self.report(), [('b.sh', 2, 16)])

    def test_a_shebang_on_a_later_line_is_a_comment(self):
        self.commit({'a.py': 'x = 1\n#!/bin/bash\n' + comments(BLOCK_THRESHOLD)})
        self.assertEqual(self.report(), [('a.py', 2, 16)])

    def test_a_marker_after_code_or_inside_a_string_is_not_a_comment_line(self):
        self.commit({
            'trailing.py': 'x = 1  # c\n' * 20,
            'string.py': 's = "# not a comment"\n' * 20,
            'url.py': "u = 'https://example.com/#anchor'\n" * 20,
            'trailing.rs': 'let x = 1; // c\n' * 20,
            'string.rs': 'let s = "// not a comment";\n' * 20,
            'string.go': 's := "// not a comment"\n' * 20,
            'url.ts': "const u = 'https://example.com/';\n" * 20,
        })
        self.assertEqual(self.report(), [])

    def test_a_line_with_a_trailing_comment_ends_a_block(self):
        self.commit({'a.py': comments(8) + 'x = 1  # c\n' + comments(8)})
        self.assertEqual(self.report(), [])

    def test_marker_lines_inside_scalars_heredocs_and_strings_are_counted(self):
        """The documented false positives: nothing but the line rule is applied."""
        self.commit({
            'ci.yml': 'steps:\n  - run: |\n' + comments(16, marker='      #'),
            'gen.sh': "cat > out.conf <<'EOF'\n" + comments(16) + 'EOF\n',
            'doc.py': 'TEXT = """\n' + comments(16) + '"""\n',
        })
        self.assertEqual(sorted(self.report()), [('ci.yml', 3, 16), ('doc.py', 2, 16), ('gen.sh', 2, 16)])

    def test_an_undecodable_byte_is_measured_not_a_failure(self):
        self.commit({'a.py': b'\xff\xfe = 1\n' + b'# \xff\xc3\n' * 16})
        self.assertEqual(self.report(), [('a.py', 2, 16)])
        self.adopt()
        self.assertExit(self.run_script(), 1)

    def test_doc_comments_are_not_comment_lines(self):
        self.commit({'outer.rs': comments(20, marker='///'),
                     'inner.rs': comments(20, marker='//!'),
                     'split.rs': comments(8, marker='//') + '/// doc\n' + comments(8, marker='//'),
                     'plain.rs': comments(16, marker='//')})
        self.assertEqual(self.report(), [('plain.rs', 1, 16)])

    def test_a_slash_ruler_is_a_comment_line_not_a_doc_comment(self):
        ruler = '/' * 40 + '\n'
        self.commit({'a.js': comments(8, marker='//') + ruler + comments(8, marker='//'),
                     'b.rs': comments(8, marker='//') + '//// ' + 'x' * 10 + '\n' + comments(8, marker='//')})
        self.assertEqual(sorted(self.report()), [('a.js', 1, 17), ('b.rs', 1, 17)])

    def test_indented_comments_count(self):
        self.commit({'a.py': 'def f():\n' + comments(16, marker='    #'),
                     'b.go': 'func f() {\n' + comments(16, marker='\t//') + '}\n'})
        self.assertEqual(sorted(self.report()), [('a.py', 2, 16), ('b.go', 2, 16)])

    def test_blank_lines_neither_split_a_block_nor_count(self):
        self.commit({'joined.py': comments(8) + '\n  \n\t\n' + comments(8),
                     'padded.py': comments(BLOCK_THRESHOLD) + '\n' * 5 + 'x = 1\n'})
        self.assertEqual(self.report(), [('joined.py', 1, 16)])

    def test_a_code_line_splits_a_block(self):
        self.commit({'a.py': comments(8) + 'x = 1\n' + comments(8)})
        self.assertEqual(self.report(), [])

    def test_a_file_of_only_comments_and_blank_lines_is_one_block(self):
        self.commit({'a.toml': '# c\n\n' * 20})
        self.assertEqual(self.report(), [('a.toml', 1, 20)])

    def test_crlf_line_endings(self):
        self.commit({'a.py': '# c\r\n' * 8 + '\r\n' + '# c\r\n' * 8 + 'x = 1\r\n'})
        self.assertEqual(self.report(), [('a.py', 1, 16)])

    def test_an_indent_across_a_read_boundary_still_finds_the_marker(self):
        self.commit({'a.py': ' ' * (READ_SIZE + 10) + '# c\n' + comments(BLOCK_THRESHOLD)})
        self.assertEqual(self.report(), [('a.py', 1, 16)])

    def test_a_doc_comment_split_by_a_read_boundary_is_still_excluded(self):
        # '//' ends the first read and '!' starts the next.
        pad = 'x' * (READ_SIZE - 3) + '\n'
        self.commit({'a.rs': pad + '//! inner doc\n' + comments(BLOCK_THRESHOLD, marker='//')})
        self.assertEqual(self.report(), [])

    def test_a_ruler_split_by_a_read_boundary_is_still_a_comment_line(self):
        # '///' ends the first read and the fourth '/' starts the next.
        pad = 'x' * (READ_SIZE - 4) + '\n'
        self.commit({'a.rs': pad + '////////\n' + comments(BLOCK_THRESHOLD, marker='//')})
        self.assertEqual(self.report(), [('a.rs', 2, 16)])


class ThresholdTest(CommentTestCase):

    def test_fifteen_lines_is_not_oversize_and_sixteen_is(self):
        self.commit({'fifteen.py': comments(BLOCK_THRESHOLD), 'sixteen.py': comments(BLOCK_THRESHOLD + 1)})
        self.assertEqual(self.report(), [('sixteen.py', 1, 16)])


class VerdictTest(CommentTestCase):

    def test_a_file_at_its_entry_passes_silently(self):
        self.commit({'a.py': comments(20), 'b.py': comments(3)})
        self.baseline({'a.py': (20, 20)}, path=COMMENT_BASELINE)
        result = self.run_script()
        self.assertExit(result, 0)
        self.assertEqual(result.stdout, '')

    def test_the_total_past_its_entry_fails(self):
        self.commit({'a.py': comments(16) + 'x = 1\n' + comments(20)})
        self.baseline({'a.py': (32, 20)}, path=COMMENT_BASELINE)
        result = self.run_script()
        self.assertExit(result, 1)
        self.assertIn('a.py: (total 36, longest 20), baseline (total 32, longest 20)', result.stdout)
        self.assertIn('line 1: a block of 16 comment lines', result.stdout)
        self.assertIn('line 18: a block of 20 comment lines', result.stdout)

    def test_the_longest_past_its_entry_fails_while_the_total_falls(self):
        self.commit({'a.py': comments(10) + 'x = 1\n' + comments(26)})
        self.baseline({'a.py': (36, 20)}, path=COMMENT_BASELINE)
        result = self.run_script()
        self.assertExit(result, 1)
        self.assertIn('a.py: (total 26, longest 26), baseline (total 36, longest 20)', result.stdout)

    def test_a_new_oversize_file_fails_naming_the_remedy(self):
        self.adopt()
        self.commit({'pkg/a.py': comments(16)})
        result = self.run_script()
        self.assertExit(result, 1)
        self.assertIn('pkg/a.py: (total 16, longest 16), not in the baseline', result.stdout)
        self.assertIn('comment-proportion', result.stdout)
        self.assertIn('docs/', result.stdout)
        self.assertIn(COMMENT_BASELINE, result.stdout)
        self.assertIn('merges them', result.stdout)

    def test_shrinking_is_noted_not_failed(self):
        self.commit({'a.py': comments(18)})
        self.baseline({'a.py': (20, 20), 'gone.py': (30, 30)}, path=COMMENT_BASELINE)
        result = self.run_script()
        self.assertExit(result, 0)
        self.assertIn(f'2 entries in {COMMENT_BASELINE} are looser', result.stdout)
        self.assertIn('a.py: baseline (total 20, longest 20), now (total 18, longest 18)', result.stdout)
        self.assertIn('gone.py: baseline (total 30, longest 30), now excluded, gone, or with no comment block',
                      result.stdout)
        self.assertIn('--update', result.stdout)

    def test_an_absent_comment_baseline_passes_with_a_note(self):
        self.commit({'a.py': comments(40), 'b.py': comments(16) + 'x = 1\n' + comments(16)})
        result = self.run_script()
        self.assertExit(result, 0)
        self.assertIn(NOT_ADOPTED, result.stdout)
        self.assertIn('3 block(s) over 15 lines in 2 file(s)', result.stdout)
        self.assertIn('--init comments', result.stdout)

    def test_a_header_only_comment_baseline_is_enforced(self):
        self.adopt()
        self.commit({'small.py': comments(BLOCK_THRESHOLD)})
        result = self.run_script()
        self.assertExit(result, 0)
        self.assertEqual(result.stdout, '')
        self.commit({'big.py': comments(16)})
        result = self.run_script()
        self.assertExit(result, 1)
        self.assertIn('big.py: (total 16, longest 16), not in the baseline', result.stdout)
        self.assertNotIn(NOT_ADOPTED, result.stdout)


class IndependenceTest(CommentTestCase):
    """Writing or tightening one baseline never rewrites the other."""

    def test_init_comments_leaves_an_existing_length_baseline_alone(self):
        self.commit({'big.py': lines(THRESHOLD + 1) + comments(16)})
        self.baseline({'big.py': THRESHOLD + 50})
        before = self.read_bytes(BASELINE)
        result = self.run_script('--init', 'comments')
        self.assertExit(result, 0)
        self.assertEqual(self.read_bytes(BASELINE), before)
        self.assertEqual(self.read_baseline(COMMENT_BASELINE), {'big.py': (16, 16)})

    def test_init_length_leaves_an_existing_comment_baseline_alone(self):
        self.commit({'big.py': lines(THRESHOLD + 1) + comments(16)})
        self.baseline({'big.py': (40, 40)}, path=COMMENT_BASELINE)
        before = self.read_bytes(COMMENT_BASELINE)
        self.assertExit(self.run_script('--init', 'length'), 0)
        self.assertEqual(self.read_bytes(COMMENT_BASELINE), before)
        self.assertEqual(self.read_baseline(), {'big.py': THRESHOLD + 17})

    def test_update_tightens_each_baseline_without_rewriting_the_other(self):
        self.commit({'big.py': lines(THRESHOLD + 1) + comments(16)})
        self.baseline({'big.py': THRESHOLD + 17})
        self.baseline({'big.py': (40, 30)}, path=COMMENT_BASELINE)
        length_before = self.read_bytes(BASELINE)
        result = self.run_script('--update')
        self.assertExit(result, 0)
        self.assertEqual(self.read_bytes(BASELINE), length_before)
        self.assertEqual(self.read_baseline(COMMENT_BASELINE), {'big.py': (16, 16)})

        self.baseline({'big.py': THRESHOLD + 90})
        comment_before = self.read_bytes(COMMENT_BASELINE)
        self.assertExit(self.run_script('--update'), 0)
        self.assertEqual(self.read_bytes(COMMENT_BASELINE), comment_before)
        self.assertEqual(self.read_baseline(), {'big.py': THRESHOLD + 17})

    def test_update_tightens_each_number_on_its_own(self):
        self.commit({'a.py': comments(16) + 'x = 1\n' + comments(30)})
        self.baseline({'a.py': (50, 30)}, path=COMMENT_BASELINE)
        self.assertExit(self.run_script('--update'), 0)
        self.assertEqual(self.read_baseline(COMMENT_BASELINE), {'a.py': (46, 30)})

    def test_update_never_raises_a_number_or_adds_a_file(self):
        self.commit({'a.py': comments(16) + 'x = 1\n' + comments(30), 'new.py': comments(16)})
        self.baseline({'a.py': (60, 20)}, path=COMMENT_BASELINE)
        result = self.run_script('--update')
        self.assertExit(result, 1)
        self.assertEqual(self.read_baseline(COMMENT_BASELINE), {'a.py': (46, 20)})
        self.assertIn('never raises', result.stdout)

    def test_a_bare_init_writes_both(self):
        self.commit({'big.py': lines(THRESHOLD + 1) + comments(16), 'c.yml': comments(20)})
        result = self.run_script('--init')
        self.assertExit(result, 0)
        self.assertEqual(self.read_baseline(), {'big.py': THRESHOLD + 17})
        self.assertEqual(self.read_baseline(COMMENT_BASELINE), {'big.py': (16, 16), 'c.yml': (20, 20)})
        self.assertExit(self.run_script(), 0)
        self.assertExit(self.run_script('--init', 'both'), 0)

    def test_the_comment_baseline_ends_with_exactly_one_newline(self):
        self.commit({'small.py': comments(3)})
        self.assertExit(self.run_script('--init', 'comments'), 0)
        empty = self.read_bytes(COMMENT_BASELINE)
        self.assertTrue(empty.endswith(b'.\n'), empty[-30:])
        self.commit({'big.py': comments(16)})
        self.assertExit(self.run_script('--init', 'comments'), 0)
        self.assertEqual(self.read_bytes(COMMENT_BASELINE), empty + b'\n16 16 big.py\n')

    def test_init_with_any_other_value_exits_2_and_writes_nothing(self):
        self.commit({'big.py': lines(THRESHOLD + 1) + comments(16)})
        for value in ('comment', 'all', ''):
            with self.subTest(value=value):
                result = self.run_script(f'--init={value}')
                self.assertExit(result, 2)
                self.assertFalse(os.path.lexists(os.path.join(self.repo, BASELINE)))
                self.assertFalse(os.path.lexists(os.path.join(self.repo, COMMENT_BASELINE)))

    def test_report_is_exclusive_with_the_other_modes(self):
        self.commit({'a.py': comments(3)})
        for other in (('--init',), ('--init', 'comments'), ('--update',)):
            with self.subTest(other=other):
                self.assertExit(self.run_script('--report', *other), 2)

    def test_without_a_comment_baseline_update_and_init_length_leave_it_absent(self):
        self.commit({'a.py': comments(20)})
        for args in (('--update',), ('--init', 'length')):
            with self.subTest(args=args):
                self.assertExit(self.run_script(*args), 0)
                self.assertFalse(os.path.lexists(os.path.join(self.repo, COMMENT_BASELINE)))


class MergeAndSplitTest(CommentTestCase):

    def test_removing_the_code_between_two_blocks_merges_them_and_fails(self):
        self.commit({'a.py': comments(16) + 'x = 1\n' + comments(20)})
        self.assertExit(self.run_script('--init', 'comments'), 0)
        self.commit({'a.py': comments(16) + comments(20)})
        result = self.run_script()
        self.assertExit(result, 1)
        self.assertIn('(total 36, longest 36), baseline (total 36, longest 20)', result.stdout)
        self.assertIn('merges them', result.stdout)

    def test_splitting_below_the_threshold_passes_and_update_drops_the_entry(self):
        self.commit({'a.py': comments(16)})
        self.assertExit(self.run_script('--init', 'comments'), 0)
        self.commit({'a.py': comments(8) + 'x = 1\n' + comments(8)})
        self.assertExit(self.run_script(), 0)
        self.assertExit(self.run_script('--update'), 0)
        self.assertEqual(self.read_baseline(COMMENT_BASELINE), {})
        self.commit({'a.py': comments(16)})
        result = self.run_script()
        self.assertExit(result, 1)
        self.assertIn('a.py: (total 16, longest 16), not in the baseline', result.stdout)


class ScopeTest(CommentTestCase):

    def test_builtin_exclusions_are_skipped(self):
        self.commit({'gen_pb2.py': comments(20), 'x.pb.go': comments(20, marker='//'),
                     'app.min.js': comments(20, marker='//')})
        self.assertEqual(self.report(), [])

    def test_tracked_paths_that_are_not_regular_files_are_skipped(self):
        self.commit({'real.txt': comments(20), 'gone.py': comments(20)})
        os.symlink('real.txt', os.path.join(self.repo, 'link.py'))
        self.git('add', 'link.py')
        os.unlink(os.path.join(self.repo, 'gone.py'))
        self.assertEqual(self.report(), [])

    def test_every_source_extension_but_css_has_a_marker(self):
        """Widening the length pass cannot leave a language outside the comment pass unnoticed."""
        source = set(ast.literal_eval(script_constant('SOURCE_EXTENSIONS')))
        markers = {key.value for key in script_constant('COMMENT_MARKERS').keys}
        self.assertEqual(source - markers, {'.css'})
        self.assertLessEqual({'.bash', '.cfg', '.toml', '.yaml', '.yml'}, markers)
        # Each marker's lines are code in the other family's files, so
        # every file holds exactly one block, whichever its marker is.
        body = comments(16, marker='#') + 'x\n' + comments(16, marker='//')
        self.commit({f'f{ext}': body for ext in markers})
        self.assertEqual(len(self.report()), len(markers))

    def test_each_extension_reads_its_own_marker(self):
        """A marker swapped for one extension shows up as a block found, or missed, in that file."""
        hashes = {'.bash', '.cfg', '.py', '.sh', '.toml', '.yaml', '.yml'}
        markers = {key.value for key in script_constant('COMMENT_MARKERS').keys}
        files = {}
        for ext in markers:
            own, other = ('#', '//') if ext in hashes else ('//', '#')
            files[f'own{ext}'] = comments(16, marker=own)
            files[f'other{ext}'] = comments(16, marker=other)
        self.commit(files)
        self.assertEqual(sorted(path for path, _, _ in self.report()), sorted(f'own{ext}' for ext in markers))

    def test_css_is_measured_for_length_but_never_for_comments(self):
        self.adopt()
        css = (comments(1, marker='//') + comments(1)) * ((THRESHOLD + 1) // 2) + '/* c */\n'
        self.commit({'style.css': css})
        self.baseline({'style.css': THRESHOLD + 1})
        self.assertEqual(self.report(), [])
        result = self.run_script()
        self.assertExit(result, 0)
        self.assertEqual(result.stdout, '')
        # 76 lines, because the growth has to clear the entry's
        # headroom and not just the entry.
        self.commit({'style.css': css + 'a {}\n' * 76})
        result = self.run_script()
        self.assertExit(result, 1)
        self.assertIn(f'style.css: {THRESHOLD + 77:,} lines, baseline', result.stdout)
        self.assertNotIn(COMMENT_BASELINE, result.stdout)

    def test_a_file_with_no_extension_is_out_of_scope(self):
        self.commit({'Dockerfile': comments(20), 'tools/run': '#!/bin/sh\n' + comments(20)})
        self.assertEqual(self.report(), [])

    def test_one_enormous_line_is_measured_without_being_held_whole(self):
        limit = 64 << 20
        self.commit({'big.py': 'x = 1\n'})
        # Tracked small, then grown in the work tree, so git never hashes it.
        with open(os.path.join(self.repo, 'big.py'), 'wb') as f:
            f.write(comments(16).encode() + b'# ' + b'x' * (2 * limit) + b'\n')

        def cap():
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

        # The cap is on address space, which an interpreter's start-up can
        # spend on its own (a mapped locale archive is enough).
        os.rename(os.path.join(self.repo, 'big.py'), os.path.join(self.repo, 'big.tmp'))
        if self.run_script('--report', preexec_fn=cap).returncode != 0:
            self.skipTest(f'the script cannot start under a {limit >> 20} MiB address space here')
        os.rename(os.path.join(self.repo, 'big.tmp'), os.path.join(self.repo, 'big.py'))

        result = self.run_script('--report', preexec_fn=cap)
        self.assertExit(result, 0)
        self.assertEqual(result.stdout, 'big.py:1 17\n')


class ExclusionTest(CommentTestCase):

    def test_the_comment_exclude_file_applies_to_the_comment_pass_alone(self):
        self.commit({'vendor/big.py': lines(THRESHOLD + 1) + comments(20),
                     COMMENT_EXCLUDE: '# Vendored.\nvendor/\n'})
        self.assertEqual(self.report(), [])
        result = self.run_script()
        self.assertExit(result, 1)
        self.assertIn('vendor/big.py: 1,521 lines, not in the baseline', result.stdout)

    def test_unused_patterns_are_noted_per_exclude_file(self):
        self.commit({'ci.yml': comments(20),
                     EXCLUDE: '# Workflows are not source.\n*.yml\n',
                     COMMENT_EXCLUDE: '# Generated.\n*.yml\nnothing/\n'})
        result = self.run_script()
        self.assertExit(result, 0)
        self.assertIn(f'1 pattern(s) in {EXCLUDE} match no tracked source file:\n  *.yml\n', result.stdout)
        self.assertIn(f'1 pattern(s) in {COMMENT_EXCLUDE} match no tracked source file:\n  nothing/\n',
                      result.stdout)
        self.assertEqual(self.report(), [])


class ToolFailureTest(CommentTestCase):

    def test_an_oversize_path_with_a_line_break_exits_2_naming_the_comment_exclude(self):
        self.commit({'odd\nname.py': comments(16)})
        result = self.run_script()
        self.assertExit(result, 2)
        self.assertIn(COMMENT_EXCLUDE, result.stderr)
        self.assertIn("'odd\\nname.py'", result.stderr)

    def test_a_small_path_with_a_line_break_is_measured(self):
        self.commit({'odd\nname.py': comments(BLOCK_THRESHOLD)})
        self.assertExit(self.run_script(), 0)

    def test_a_malformed_comment_baseline_line_exits_2_naming_it(self):
        self.commit({COMMENT_BASELINE: '# header\n\n16 a.py\n'})
        result = self.run_script()
        self.assertExit(result, 2)
        self.assertIn(f'{COMMENT_BASELINE}:3: expected "<total> <longest> <path>", got: 16 a.py', result.stderr)

    def test_a_path_listed_twice_exits_2(self):
        self.commit({COMMENT_BASELINE: '16 16 a.py\n20 20 a.py\n'})
        result = self.run_script()
        self.assertExit(result, 2)
        self.assertIn(f'{COMMENT_BASELINE}:2: a.py is listed twice', result.stderr)

    def test_a_symlinked_comment_baseline_or_exclude_is_refused(self):
        self.commit({'a.py': comments(20), 'secret': 'SECRET=hunter2\n'})
        for path in (COMMENT_BASELINE, COMMENT_EXCLUDE):
            with self.subTest(path=path):
                target = os.path.join(self.repo, path)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.symlink(os.path.join(self.repo, 'secret'), target)
                try:
                    result = self.run_script()
                    self.assertExit(result, 2)
                    self.assertIn(path, result.stderr)
                    self.assertNotIn('hunter2', result.stdout + result.stderr)
                finally:
                    os.unlink(target)

    def test_init_refuses_before_writing_either_baseline(self):
        self.commit({'big.py': lines(THRESHOLD + 1)})
        os.makedirs(os.path.join(self.repo, 'tools'))
        os.symlink(os.path.join(self.repo, 'elsewhere'), os.path.join(self.repo, COMMENT_BASELINE))
        result = self.run_script('--init')
        self.assertExit(result, 2)
        self.assertIn(COMMENT_BASELINE, result.stderr)
        self.assertFalse(os.path.lexists(os.path.join(self.repo, BASELINE)))
        self.assertFalse(os.path.lexists(os.path.join(self.repo, 'elsewhere')))


class ReportTest(CommentTestCase):

    def test_the_listing_is_longest_first(self):
        self.commit({'b.py': comments(16) + 'x = 1\n' + comments(30),
                     'a.rs': comments(16, marker='//'),
                     'c.sh': comments(20)})
        result = self.run_script('--report')
        self.assertExit(result, 0)
        self.assertEqual(result.stdout, 'b.py:18 30\nc.sh:1 20\na.rs:1 16\nb.py:1 16\n')

    def test_nothing_oversize_is_an_empty_listing(self):
        self.commit({'a.py': comments(BLOCK_THRESHOLD)})
        result = self.run_script('--report')
        self.assertExit(result, 0)
        self.assertEqual(result.stdout, '')

    def test_it_reads_neither_baseline(self):
        self.commit({'a.py': comments(20), BASELINE: 'not a baseline\n', COMMENT_BASELINE: 'nor this\n'})
        result = self.run_script('--report')
        self.assertExit(result, 0)
        self.assertEqual(result.stdout, 'a.py:1 20\n')

    def test_paths_are_escaped(self):
        self.commit({'\x1b[31mred.py': comments(16), '::error::x.py': comments(16)})
        result = self.run_script('--report')
        self.assertExit(result, 0)
        self.assertNotIn('\x1b', result.stdout)
        for line in result.stdout.splitlines():
            self.assertFalse(line.lstrip().startswith('::'), line)
        self.assertIn("'\\x1b[31mred.py':1 16", result.stdout)


class MessageTest(CommentTestCase):

    def test_the_length_failure_does_not_forbid_rewriting_a_comment(self):
        self.commit({'big.py': lines(THRESHOLD + 1)})
        result = self.run_script()
        self.assertExit(result, 1)
        self.assertIn('Deleting a reason to get under the number is not a fix', result.stdout)
        self.assertIn('comment-proportion', result.stdout)


class HookTest(CommentTestCase):

    def test_the_hook_passes_with_a_note_when_the_comment_baseline_is_absent(self):
        """The state a template resync leaves an existing adopter in."""
        os.makedirs(os.path.join(self.repo, 'tools'))
        shutil.copy(SCRIPT, os.path.join(self.repo, 'tools', 'source-size-ratchet.py'))
        self.commit({'a.py': comments(40), BASELINE: '# no entries\n'})
        result = self.run_script(argv=[sys.executable, *hook_entry(HOOK).split()[1:]])
        self.assertExit(result, 0)
        self.assertIn(NOT_ADOPTED, result.stdout)
        self.assertIn('--init comments', result.stdout)


if __name__ == '__main__':
    unittest.main()
