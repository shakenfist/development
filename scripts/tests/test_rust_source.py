#!/usr/bin/env python3

"""Tests for audit/text/rust_source.py.

Run with: python3 scripts/tests/test_rust_source.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.text.rust_source import (  # noqa: E402
    mask_comments, mask_comments_and_strings, mask_source, mask_strings,
)


def newline_offsets(text):
    return [i for i, c in enumerate(text) if c == '\n']


class MaskOffsetsTest(unittest.TestCase):
    """Masking is only usable if it preserves every offset.

    A finding cites the line its match sits on, and a caller reads one
    view for structure and another for the text it masked. A mask that
    changed one length would keep matching every fixture below while
    reporting the wrong line and pairing the views off by a character.
    """

    SOURCES = (
        '// line comment\nlet a = 1;\n',
        '/// doc comment\n//! inner doc\nfn f() {}\n',
        'let a = 1; /* one line */ let b = 2;\n',
        '/* outer /* inner */ still outer\n*/ let c = 3;\n',
        'let s = "a \\" quote\nsecond line";\n',
        'let c = \'\\\'\'; let s = "x";\n',
        'let c = \'"\'; let s = "x";\n',
        'fn f(x: &\'a str) -> &\'a str { x }\n',
        'let b = b"bytes\\n";\n',
        'let r = r"raw */ body\n";\n',
        'let r = r#"say "hi" */"#; let r2 = r##"a "# b"##;\n',
        'let r = r#"never closed\nsecond line\n',
        '/* never closed\nsecond line\n',
        '"never closed\nsecond line\n',
        '// trailing comment without a newline',
        'let s = "trailing backslash \\\\";\n',
        '',
    )

    def test_every_view_preserves_length_and_line_breaks(self):
        views = (
            mask_comments_and_strings, mask_strings, mask_comments,
            lambda text: mask_source(text, comments=False, strings=False),
        )
        for view in views:
            for source in self.SOURCES:
                with self.subTest(source=source):
                    masked = view(source)
                    self.assertEqual(len(masked), len(source))
                    self.assertEqual(newline_offsets(masked), newline_offsets(source))

    def test_masking_nothing_returns_the_source(self):
        for source in self.SOURCES:
            with self.subTest(source=source):
                self.assertEqual(mask_source(source, comments=False, strings=False), source)

    def test_code_outside_comments_and_strings_is_untouched(self):
        source = 'use std::io; // note\nlet p = "/tmp/x";\nfn f() {}\n'
        masked = mask_comments_and_strings(source)
        self.assertIn('use std::io;', masked)
        self.assertIn('let p = "', masked)
        self.assertIn('fn f() {}', masked)
        self.assertNotIn('note', masked)
        self.assertNotIn('/tmp/x', masked)


class CommentTest(unittest.TestCase):
    """Every comment form hides its body from the code view."""

    def test_line_and_doc_comments_are_masked(self):
        for opener in ('//', '///', '//!'):
            with self.subTest(opener=opener):
                source = f'{opener} secret_name\nlet x = 1;\n'
                masked = mask_comments_and_strings(source)
                self.assertNotIn('secret_name', masked)
                self.assertIn('let x = 1;', masked)

    def test_block_comment_on_one_line_leaves_the_code_around_it(self):
        masked = mask_comments_and_strings('let a = 1; /* secret_name */ let b = 2;\n')
        self.assertNotIn('secret_name', masked)
        self.assertIn('let a = 1;', masked)
        self.assertIn('let b = 2;', masked)

    def test_block_comments_nest(self):
        source = '/* outer /* inner */ still_comment */ let live = 1;\n'
        masked = mask_comments_and_strings(source)
        self.assertNotIn('still_comment', masked)
        self.assertNotIn('inner', masked)
        self.assertIn('let live = 1;', masked)

    def test_a_comment_marker_inside_a_string_is_not_a_comment(self):
        source = 'let u = "http://host/x"; let live = 1;\n'
        masked = mask_strings(source)
        self.assertIn('let live = 1;', masked)
        self.assertNotIn('host', masked)

    def test_an_unterminated_block_comment_is_masked_to_the_end(self):
        self.assertEqual('/*' + ' ' * 12, mask_comments_and_strings('/* never close'))
        self.assertEqual('/* ', mask_comments_and_strings('/*/'))

    def test_delimiters_survive_so_the_construct_is_still_visible(self):
        masked = mask_comments_and_strings('/* x */ // y\n')
        self.assertTrue(masked.startswith('/*'))
        self.assertIn('*/', masked)
        self.assertIn('//', masked)


class StringTest(unittest.TestCase):
    """Literals that a naive masker takes for the start of a string.

    Each case below is one where reading a quote wrongly swallows the
    code after it, or releases text that belongs to a string.
    """

    def test_a_quote_char_literal_does_not_open_a_string(self):
        source = 'let q = \'"\'; let live = 1; let s = "body_text";\n'
        masked = mask_comments_and_strings(source)
        self.assertIn('let live = 1;', masked)
        self.assertNotIn('body_text', masked)

    def test_an_escaped_quote_char_literal_does_not_open_a_string(self):
        source = 'let q = \'\\\'\'; let live = 1; let s = "body_text";\n'
        masked = mask_comments_and_strings(source)
        self.assertIn('let live = 1;', masked)
        self.assertNotIn('body_text', masked)

    def test_a_lifetime_is_not_a_char_literal(self):
        source = 'fn f<\'a>(x: &\'a str) -> &\'a str { let s = "body_text"; x }\n'
        masked = mask_comments_and_strings(source)
        self.assertIn('&\'a str', masked)
        self.assertIn('{ let s = "', masked)
        self.assertNotIn('body_text', masked)

    def test_a_byte_string_is_masked(self):
        masked = mask_comments_and_strings('let b = b"body_text"; let live = 1;\n')
        self.assertNotIn('body_text', masked)
        self.assertIn('b"', masked)
        self.assertIn('let live = 1;', masked)

    def test_an_escaped_quote_does_not_end_a_string(self):
        masked = mask_comments_and_strings('let s = "a \\" body_text"; let live = 1;\n')
        self.assertNotIn('body_text', masked)
        self.assertIn('let live = 1;', masked)

    def test_a_raw_string_may_contain_a_block_comment_closer(self):
        source = 'let r = r"body_text */ more"; let live = 1;\n'
        masked = mask_comments_and_strings(source)
        self.assertNotIn('body_text', masked)
        self.assertNotIn('more', masked)
        self.assertIn('let live = 1;', masked)

    def test_a_hashed_raw_string_ends_only_at_its_own_hashes(self):
        source = 'let r = r#"one "quoted" body_one"#; let r2 = r##"two "# body_two"##; let live = 1;\n'
        masked = mask_comments_and_strings(source)
        for text in ('one', 'quoted', 'body_one', 'two', 'body_two'):
            self.assertNotIn(text, masked)
        self.assertIn('let live = 1;', masked)

    def test_an_identifier_ending_in_r_is_not_a_raw_string(self):
        masked = mask_comments_and_strings('let bar"x" = 1;\nlet live = 2;\n')
        self.assertIn('let live = 2;', masked)

    def test_a_comment_marker_inside_a_raw_string_is_not_a_comment(self):
        source = 'let r = r#"// not_a_comment"#; let live = 1;\n'
        masked = mask_comments(source)
        self.assertIn('not_a_comment', masked)
        self.assertIn('let live = 1;', masked)

    def test_a_raw_string_opener_needs_a_boundary_before_it(self):
        # A backslash is literal in a raw string, so the same text ends
        # earlier than it does as an ordinary string.
        body = 'x\\"; code'
        for prefix in ('bar', '_', 'a1'):
            masked = mask_comments_and_strings(prefix + 'r"' + body + '"')
            self.assertEqual(prefix + 'r"' + ' ' * len(body) + '"', masked, prefix)

    def test_a_raw_string_may_open_at_the_start_of_the_file(self):
        self.assertEqual('r"  " y"', mask_comments_and_strings('r"x\\" y"'))

    def test_a_byte_raw_string_ends_at_its_first_quote(self):
        self.assertEqual('br"  " y"', mask_comments_and_strings('br"x\\" y"'))

    def test_an_unterminated_raw_string_is_masked_to_the_end(self):
        self.assertEqual('r#"' + ' ' * 9 + '\n' + ' ' * 6, mask_comments_and_strings('r#"never end\nx // y'))

    def test_an_unterminated_string_is_masked_to_the_end(self):
        self.assertEqual('let s = "' + ' ' * 3, mask_comments_and_strings('let s = "abc'))

    def test_a_string_ending_in_a_backslash_is_masked_to_the_end(self):
        self.assertEqual('let s = "' + ' ' * 4, mask_comments_and_strings('let s = "abc\\'))

    def test_an_escaped_quote_char_does_not_swallow_the_next_char_literal(self):
        masked = mask_comments_and_strings('[\'\\\'\',\'"\']; let s = "x";')
        self.assertEqual('[\'\\\'\',\'"\']; let s = " ";', masked)


class ViewTest(unittest.TestCase):
    """The two views are complements, and neither may leak the other.

    A metric name is read from the string view and an audit-ok marker
    from the comment view. The doc comment below is the shape already
    in a Rust tree, naming a metric the function beneath it never
    registers; counting it files a finding against a name nothing
    exports.
    """

    DOC_COMMENT = (
        '/// Like the relay, it firewalls the client\'s messages with `policy`,\n'
        '/// counts the bytes on the client leg in `kerbside_proxy_bytes_relayed_total`,\n'
        '/// records one coalesced firewall-verdict audit event at the end, and\n'
        '/// returns `Ok(())` however it ended: the caller closes both legs either way.\n'
        '#[allow(clippy::too_many_arguments)]\n'
        'pub async fn run() {}\n'
    )
    NAME = 'kerbside_proxy_bytes_relayed_total'

    def test_a_metric_named_in_a_doc_comment_is_absent_from_the_string_view(self):
        masked = mask_comments(self.DOC_COMMENT)
        self.assertNotIn(self.NAME, masked)
        self.assertIn('pub async fn run() {}', masked)
        self.assertIn('#[allow(clippy::too_many_arguments)]', masked)

    def test_a_metric_named_in_a_doc_comment_is_present_in_the_comment_view(self):
        self.assertIn(self.NAME, mask_strings(self.DOC_COMMENT))

    def test_a_metric_named_in_a_string_is_the_reverse(self):
        source = 'let c = Counter::new("registered_total", "help");\n'
        self.assertIn('registered_total', mask_comments(source))
        self.assertNotIn('registered_total', mask_strings(source))
        self.assertNotIn('registered_total', mask_comments_and_strings(source))

    def test_a_marker_in_a_string_does_not_survive_the_comment_view(self):
        source = 'let s = "audit-ok: x"; // audit-ok: y\n'
        masked = mask_strings(source)
        self.assertIn('audit-ok: y', masked)
        self.assertNotIn('audit-ok: x', masked)

    def test_a_quote_inside_a_comment_does_not_open_a_string(self):
        source = '// the "name" field\nlet live = 1;\n/* it\'s "odd */ let more = 2;\n'
        masked = mask_comments(source)
        self.assertIn('let live = 1;', masked)
        self.assertIn('let more = 2;', masked)

    def test_the_code_view_is_both_views_combined(self):
        source = 'let s = "str_text"; // comment_text\n'
        self.assertEqual(mask_comments_and_strings(source), mask_comments(mask_strings(source)))


class PathologicalInputTest(unittest.TestCase):
    """Unterminated constructs must be walked once, not rescanned.

    The audit reads files from every repository in the fleet inside a
    capped job. These return at all only if no step restarts a search
    from each opener. Time is deliberately not asserted: it is flaky
    on a shared runner, and a quadratic walk over this much input does
    not return in any case.
    """

    SIZE = 64 * 1024

    def check(self, source):
        for view in (mask_comments_and_strings, mask_strings, mask_comments):
            masked = view(source)
            self.assertEqual(len(masked), len(source))
            self.assertEqual(newline_offsets(masked), newline_offsets(source))

    def test_raw_string_openers_with_no_close(self):
        self.check('r#' * (self.SIZE // 2))

    def test_raw_string_openers_with_quotes_and_no_close(self):
        self.check('r#"' * (self.SIZE // 3))

    def test_nested_block_comment_openers_with_no_close(self):
        self.check('/*' * (self.SIZE // 2))

    def test_nested_openers_across_many_lines(self):
        self.check('/* x\n' * (self.SIZE // 5))

    def test_quotes_with_no_close(self):
        self.check('"' * self.SIZE)
        self.check('\'' * self.SIZE)


if __name__ == '__main__':
    unittest.main()
