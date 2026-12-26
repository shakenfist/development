#!/usr/bin/env python3

"""Tests for audit/checks/docs_content.py.

Run with: python3 scripts/tests/test_docs_content.py
"""

# audit-ok: plan-reference-file
#
# The PLAN- paths below are fixtures, not pointers. These criteria are
# tested by naming plans that do not resolve, so the marker belongs to
# the file rather than to any one line of it.

import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import docs_content  # noqa: E402
from audit.checks import llm_docs as llm_docs_module  # noqa: E402
from tests.base import REPO_ROOT, CheckTestCase, repo_file, repo_text  # noqa: E402


class ReadmeStructureTest(CheckTestCase):
    check_class = docs_content.ReadmeStructure

    PITCH = (
        '# Project\n\nA short pitch.\n\n'
        '[docs](https://github.com/shakenfist/x/blob/develop/'
        'docs/index.md)\n'
    )

    def _check(self, readme=None, with_docs_dir=False):
        if readme is not None:
            self.fixture.write('README.md', readme)
        if with_docs_dir:
            os.mkdir(os.path.join(self.fixture.path, 'docs'))
        return self.check()

    def test_not_applicable_without_readme(self):
        self.assert_skip(self._check())

    def test_short_readme_with_docs_link_passes(self):
        result = self._check(self.PITCH, with_docs_dir=True)
        self.assert_pass(result)

    def test_too_many_lines_fails(self):
        readme = self.PITCH + ('filler\n' * 200)
        result = self._check(readme, with_docs_dir=True)
        self.assert_fail(result, containing='lines')

    def test_too_many_words_fails(self):
        # Few lines, but far over the word cap.
        readme = self.PITCH + (('word ' * 300) + '\n') * 5
        result = self._check(readme, with_docs_dir=True)
        self.assert_fail(result, containing='words')

    def test_missing_docs_link_fails_when_docs_exist(self):
        result = self._check(
            '# Project\n\nA short pitch.\n', with_docs_dir=True
        )
        self.assert_fail(result, containing='no link into docs/')

    def test_docs_link_not_required_without_docs_dir(self):
        result = self._check('# Project\n\nA short pitch.\n')
        self.assert_pass(result)

    def test_docs_link_in_code_block_does_not_count(self):
        readme = (
            '# Project\n\nA short pitch.\n\n'
            '```\n[docs](docs/index.md)\n```\n'
        )
        result = self._check(readme, with_docs_dir=True)
        self.assert_fail(result)


class ReadingGuideTest(CheckTestCase):
    check_class = docs_content.ReadingGuide

    GUIDE = '# Reading it\n\n' + ('A line about a file.\n' * 60)

    def _check(self, guide=None, readme=None, sources=20, **props):
        """Build a checkout with `sources` tracked source files.

        A real checkout, because the criterion asks git what the index
        holds rather than walking the tree: a file written and not
        added is not source code the repository has.
        """
        self.fresh_fixture()
        self.fixture.init_git()
        self.fixture.write_all({
            f'src/module{n}.py': 'x = 1\n' for n in range(sources)
        })
        self.fixture.write_all({
            'docs/reading-guide.md': guide,
            'README.md': readme,
        })
        self.fixture.commit()
        return self.check(**props)

    def _readme(self, target='https://github.com/shakenfist/testrepo/blob/'
                             'develop/docs/reading-guide.md'):
        return f'# Project\n\nA pitch.\n\n[reading guide]({target})\n'

    def test_not_applicable_when_docs_only(self):
        self.assert_skip(self._check(sources=40, is_docs_only=True),
                         containing='Docs-only')

    def test_not_applicable_under_the_source_threshold(self):
        self.assert_skip(self._check(sources=10), containing='10 non-test')

    def test_tests_do_not_count_towards_the_threshold(self):
        """A repository whose test suite is what puts it over the line.

        Fifty-four tracked files, thirty of them tests, is twenty-four
        source files and so under the threshold -- which is the
        distinction the count exists to make.
        """
        self.fresh_fixture()
        self.fixture.init_git()
        self.fixture.write_all({
            f'src/tests/test_module{n}.py': 'x = 1\n' for n in range(30)
        })
        self.fixture.write_all({
            f'src/module{n}.py': 'x = 1\n' for n in range(24)
        })
        self.fixture.commit()
        self.assert_skip(self.check(), containing='24 non-test')

    def test_guide_and_readme_link_passes(self):
        self.assert_pass(
            self._check(self.GUIDE, self._readme(), sources=30))

    def test_relative_readme_link_counts(self):
        """readme-absolute-links is the criterion that insists on absolute.

        Two criteria failing one README for one link would have the
        repository fix it twice.
        """
        self.assert_pass(
            self._check(self.GUIDE, self._readme('docs/reading-guide.md'),
                        sources=30))

    def test_missing_guide_fails(self):
        self.assert_fail(
            self._check(None, self._readme(), sources=30),
            containing='no docs/reading-guide.md')

    def test_readme_without_a_link_fails(self):
        self.assert_fail(
            self._check(self.GUIDE, '# Project\n\nA pitch.\n',
                        sources=30),
            containing='does not link docs/reading-guide.md')

    def test_link_in_a_code_block_does_not_count(self):
        readme = (
            '# Project\n\nA pitch.\n\n'
            '```\n[reading guide](docs/reading-guide.md)\n```\n'
        )
        self.assert_fail(self._check(self.GUIDE, readme, sources=30),
                         containing='does not link')

    def test_placeholder_guide_fails(self):
        self.assert_fail(
            self._check('# Reading it\n\nTODO.\n', self._readme(),
                        sources=30),
            containing='under the 40')

    def test_missing_readme_fails(self):
        self.assert_fail(self._check(self.GUIDE, None, sources=30),
                         containing='no README.md')

    def test_both_halves_are_reported_together(self):
        result = self.assert_fail(self._check(None, None, sources=30))
        self.assertIn('no docs/reading-guide.md', result['details'])
        self.assertIn('no README.md', result['details'])

    def test_shell_does_not_count_towards_the_threshold(self):
        self.fresh_fixture()
        self.fixture.init_git()
        self.fixture.write_all({
            f'tools/step{n}.sh': 'true\n' for n in range(30)
        })
        self.fixture.commit()
        self.assert_skip(self.check(), containing='0 non-test')

    def test_vendored_and_template_copies_do_not_count(self):
        self.fresh_fixture()
        self.fixture.init_git()
        self.fixture.write_all({
            f'vendor/lib/mod{n}.py': 'x = 1\n' for n in range(20)
        })
        self.fixture.write_all({
            f'src/module{n}.py': 'x = 1\n' for n in range(10)
        })
        self.fixture.commit()
        self.assert_skip(self.check(), containing='10 non-test')

    def test_reference_style_readme_link_counts(self):
        readme = ('# Project\n\nA pitch, see the [guide].\n\n'
                  '[guide]: docs/reading-guide.md\n')
        self.assert_pass(self._check(self.GUIDE, readme, sources=30))

    def test_a_fragment_on_the_link_counts(self):
        self.assert_pass(
            self._check(self.GUIDE,
                        self._readme('docs/reading-guide.md#start'),
                        sources=30))

    def test_another_repositorys_guide_does_not_count(self):
        readme = self._readme('https://github.com/shakenfist/andris/blob/'
                              'develop/docs/reading-guide.md')
        self.assert_fail(self._check(self.GUIDE, readme, sources=30),
                         containing='does not link')

    def test_a_path_that_only_starts_like_the_guide_does_not_count(self):
        self.assert_fail(
            self._check(self.GUIDE,
                        self._readme('docs/reading-guide.md.bak'),
                        sources=30),
            containing='does not link')

    def test_an_unreadable_guide_is_reported_as_absent(self):
        self.fresh_fixture()
        self.fixture.init_git()
        self.fixture.write_all({
            f'src/module{n}.py': 'x = 1\n' for n in range(30)
        })
        self.fixture.write('README.md', self._readme())
        os.makedirs(os.path.join(self.fixture.path,
                                 'docs', 'reading-guide.md'))
        self.fixture.commit()
        self.assert_fail(
            self.check(),
            containing='no docs/reading-guide.md that the audit can read')

    def test_the_thresholds_match_the_specification(self):
        spec = repo_text('docs', 'audits', 'reading-guide.md')
        self.assertIn(f'**{docs_content.READING_GUIDE_MIN_LINES} lines**',
                      spec)
        self.assertIn(
            f'**{docs_content.READING_GUIDE_MIN_SOURCE_FILES} or more '
            f'tracked', spec)

    def test_the_criterion_is_listed_in_the_index(self):
        index = repo_text('docs', 'audits', 'README.md')
        self.assertIn('[reading-guide.md](reading-guide.md)', index)

    def test_an_unlistable_index_is_a_tool_failure(self):
        self.fresh_fixture()
        self.fixture.write('README.md', self._readme())
        self.assert_tool_failure(self.check)


class DocsExternalLinksTest(CheckTestCase):
    check_class = docs_content.DocsExternalLinks

    def _check(self, files=None, props=None):
        """Run the check over a docs/ tree built from {path: content}.

        Paths are repo-relative. A link target is written as '': the
        check only has to find the file, so its content is beside the
        point.

        A fresh fixture per call, via CheckTestCase.fresh_fixture,
        because the excludes case runs the check twice in one method,
        and files written by the first call would otherwise still be on
        disk for the second.
        """
        self.fresh_fixture()
        self.fixture.write_all(files or {})
        return self.check(**(props or {}))

    def test_not_applicable_without_docs(self):
        self.assert_skip(self._check())

    def test_internal_relative_link_passes(self):
        result = self._check({
            'docs/index.md': '[guide](guide.md) and [up](../docs/guide.md)\n',
            'docs/guide.md': '',
        })
        self.assert_pass(result)

    def test_generated_compliance_block_links_are_not_scanned(self):
        # Same reasoning as the plan-phase-references case: a detail
        # string harvested from another repository can carry a
        # markdown link, and it is that repository's link to get
        # wrong, not ours.
        result = self._check({
            'docs/audits/renovate.md': (
                '# Audit: renovate\n'
                '\n'
                '<!-- consistency-audit:begin -->\n'
                'Details for non-compliant projects:\n'
                '\n'
                '- ryll: see [the config](../renovate.json) for why\n'
                '<!-- consistency-audit:end -->\n'
            ),
        })
        self.assert_pass(result)

    def test_markers_shown_inside_a_fence_do_not_open_a_block(self):
        """A document may show what a generated block looks like.

        docs/audits/README.md does exactly that, and is safe only
        because both fence delimiters happen to fall outside the
        marker pair. When the closing fence falls between them instead,
        blanking erases the fence delimiter, the caller's fence pass
        never sees the block close, and every link in the rest of the
        file is treated as code and skipped -- an invisible exemption,
        which is the one direction this function must never fail in.
        Blanking therefore tracks fences itself rather than relying on
        the order in which each caller composes its passes.
        """
        result = self._check({
            'docs/audits/README.md': (
                '# Audit index\n'
                '\n'
                'Each audit file follows this structure:\n'
                '\n'
                '```markdown\n'
                '## Projects\n'
                '\n'
                '<!-- consistency-audit:begin -->\n'
                '```\n'
                '<!-- consistency-audit:end -->\n'
                '\n'
                'Our own [bad link](../tools/x.sh).\n'
            ),
        })
        # Not assert_fail: the message says which defect a failure here
        # means, and assert_fail would replace it with result['details'].
        self.assertEqual(
            result['status'], 'fail',
            'a fence delimiter blanked from inside a marker pair left '
            'the rest of the file unscanned',
        )
        self.assertIn('../tools/x.sh', result['details'])

    def test_prose_naming_a_marker_does_not_open_a_real_block(self):
        # Same shape as the plan-phase-references case: the prose
        # sentence and the real table are both normal things for a
        # spec page to contain, and a loose begin match joins them
        # into one exemption covering the file's own prose.
        result = self._check({
            'docs/audits/renovate.md': (
                '# Audit: renovate\n'
                '\n'
                'The `<!-- consistency-audit:begin -->` marker opens '
                'the table.\n'
                '\n'
                'Our own [bad link](../tools/x.sh).\n'
                '\n'
                '<!-- consistency-audit:begin -->\n'
                '| ryll | PASS |\n'
                '<!-- consistency-audit:end -->\n'
            ),
        })
        # Kept for the same reason as the case above.
        self.assertEqual(
            result['status'], 'fail',
            'prose naming the begin marker was closed by the real end '
            'marker further down, exempting everything between',
        )
        self.assertIn('../tools/x.sh', result['details'])

    def test_a_link_after_a_generated_block_is_still_scanned(self):
        result = self._check({
            'docs/audits/renovate.md': (
                '<!-- consistency-audit:begin -->\n'
                '- ryll: see [x](../renovate.json)\n'
                '<!-- consistency-audit:end -->\n'
                '\n'
                'Our own [bad link](../tools/x.sh).\n'
            ),
        })
        self.assert_fail(result, containing='../tools/x.sh')

    def test_absolute_and_anchor_links_pass(self):
        result = self._check({
            'docs/index.md': (
                '[ci](https://github.com/shakenfist/x/blob/develop/'
                '.github/workflows/ci.yml)\n'
                '[top](#overview)\n'
                '[cdn](//example.com/x)\n'
                '[mail](mailto:someone@example.com)\n'
            ),
        })
        self.assert_pass(result)

    def test_escaping_link_fails(self):
        result = self._check({
            'docs/releasing.md': '[wf](../.github/workflows/release.yml)\n',
            '.github/workflows/release.yml': '',
        })
        self.assert_fail(result,
                         containing='../.github/workflows/release.yml')

    def test_escaping_link_from_subdirectory_fails(self):
        result = self._check({
            'docs/plans/PLAN-x.md': '[app](../../src/app.rs)\n',
            'src/app.rs': '',
        })
        self.assert_fail(result, containing='docs/plans/PLAN-x.md')

    def test_repo_root_relative_link_fails(self):
        # Written as if from the repository root, so it resolves to
        # docs/plans/src/app.rs, which does not exist. Dead on GitHub
        # too, and the fix is the same absolute URL.
        result = self._check({
            'docs/plans/PLAN-x.md': '[app](src/app.rs)\n',
            'src/app.rs': '',
        })
        self.assert_fail(result, containing='src/app.rs')

    def test_site_root_absolute_link_passes(self):
        # The mkdocs convention for another page of the same site.
        result = self._check({
            'docs/index.md': '[locks](/operator_guide/locks/)\n',
        })
        self.assert_pass(result)

    def test_fragment_is_not_part_of_the_path(self):
        result = self._check({
            'docs/index.md': '[guide](guide.md#setup)\n',
            'docs/guide.md': '',
        })
        self.assert_pass(result)

    def test_escaping_link_in_code_block_is_ignored(self):
        result = self._check({
            'docs/index.md': '```\n[wf](../.github/workflows/ci.yml)\n```\n',
        })
        self.assert_pass(result)

    def test_percent_encoded_target_resolves(self):
        result = self._check({
            'docs/index.md': '[note](my%20note.md)\n',
            'docs/my note.md': '',
        })
        self.assert_pass(result)

    def test_reference_definition_is_checked(self):
        result = self._check({
            'docs/index.md': 'See [wf].\n\n[wf]: ../.github/workflows/ci.yml\n',
        })
        self.assert_fail(result)

    def test_doc_content_excludes_are_skipped(self):
        files = {
            'docs/components/ryll/index.md': '[app](../../../ryll/src/app.rs)\n',
        }
        self.assert_fail(self._check(files))
        self.assert_pass(self._check(
            files, props={'doc_content_excludes': ['docs/components/']}
        ))


class DiagramFormatTest(CheckTestCase):
    """The interesting cases are the ones that must NOT be flagged.

    Every "passes" case below is a real block from this fleet that an
    earlier draft of the heuristic reported. They are kept as tests
    rather than as a note in the spec because each one is a different
    reason, and a future loosening of the rule will break exactly the
    one it should.
    """

    check_class = docs_content.DiagramFormat

    def _check(self, files, props=None):
        """files maps repo-relative paths to content.

        A fresh fixture per call, via CheckTestCase.fresh_fixture,
        because two cases run the check twice in one method, and files
        written by the first call would otherwise still be on disk for
        the second.
        """
        self.fresh_fixture()
        self.fixture.write_all(files)
        return self.check(**(props or {}))

    def _fenced(self, body):
        return f'# Page\n\nText.\n\n```\n{body}```\n'

    def test_not_applicable_without_docs(self):
        self.assert_skip(self._check({}))

    def test_prose_passes(self):
        result = self._check({
            'README.md': '# Project\n\nA pitch, with no pictures.\n',
        })
        self.assert_pass(result)

    def test_mermaid_fence_passes(self):
        result = self._check({
            'ARCHITECTURE.md': (
                '# Shape\n\n'
                '```mermaid\n'
                'flowchart TB\n'
                '    a["One"] --> b["Two"]\n'
                '```\n'
            ),
        })
        self.assert_pass(result)

    def test_ascii_box_diagram_fails_with_location(self):
        result = self._check({
            'ARCHITECTURE.md': self._fenced(
                '+-------------+     +-------------+\n'
                '| Config      |---->| Engine      |\n'
                '+-------------+     +-------------+\n'
            ),
        })
        self.assert_fail(result, containing='ARCHITECTURE.md:5')

    def test_unicode_box_diagram_fails(self):
        result = self._check({
            'docs/design.md': self._fenced(
                '┌─────────────┐\n'
                '│  Front end  │\n'
                '└─────────────┘\n'
                '       │\n'
                '       ▼\n'
                '┌─────────────┐\n'
                '│  Back end   │\n'
                '└─────────────┘\n'
            ),
        })
        self.assert_fail(result)

    def test_boxless_sequence_diagram_fails(self):
        """Two parties and labelled arrows, drawn with bare verticals."""
        result = self._check({
            'docs/protocol.md': self._fenced(
                'VMM                          Guest\n'
                ' │                            │\n'
                ' │ ──── VmmConfig ──────────> │\n'
                ' │ <──── InitMessage ──────── │\n'
            ),
        })
        self.assert_fail(result)

    def test_file_tree_passes(self):
        """A tree has tees and elbows but no corner and no edge.

        The arrow in a comment is the trap: ryll's ARCHITECTURE.md
        annotates a src/ listing with "egui::Key -> LogicalKey", and
        counting a thin arrow anywhere in the block flagged the whole
        98-line tree.
        """
        result = self._check({
            'ARCHITECTURE.md': self._fenced(
                'src/\n'
                '├── main.rs              # CLI entry\n'
                '├── app.rs               # egui App, event loop\n'
                '│                        #   and reconnect\n'
                '├── input_egui.rs        # egui::Key → LogicalKey\n'
                '└── web/                 # --web mode\n'
            ),
        })
        self.assert_pass(result)

    def test_memory_map_passes(self):
        result = self._check({
            'docs/guest.md': self._fenced(
                'Address         Size    Region\n'
                '──────────────  ──────  ──────────────────\n'
                '0x0000_1000             GDT\n'
                '0x0000_2000             Page tables\n'
                '0x0001_0000    128 KiB  core.bin\n'
            ),
        })
        self.assert_pass(result)

    def test_bit_field_with_caret_callouts_passes(self):
        """A caret points up at a field; it is not a flow connector."""
        result = self._check({
            'docs/qcow2.md': self._fenced(
                ' 63  62  61          csize_shift           0\n'
                '+---+---+------------+----------------------+\n'
                '| 0 | 1 | Sectors    |  Compressed Offset   |\n'
                '+---+---+------------+----------------------+\n'
                '      ^        ^                ^\n'
                '      |        |                |\n'
                '      |        +-- 512B sectors +-- Byte offset\n'
                '      +-- COMPRESSED = 1\n'
            ),
        })
        self.assert_pass(result)

    def test_ring_buffer_with_thin_arrow_callouts_passes(self):
        result = self._check({
            'docs/video.md': self._fenced(
                '┌───────────────────────────────┐\n'
                '│          Ring Buffer          │\n'
                '│  ┌─────┬─────┬─────┬─────┐    │\n'
                '│  │cmd 1│cmd 2│cmd 3│     │    │\n'
                '│  └─────┴─────┴─────┴─────┘    │\n'
                '│     ↑                 ↑       │\n'
                '│   (tail)            (head)    │\n'
                '└───────────────────────────────┘\n'
            ),
        })
        self.assert_pass(result)

    def test_register_map_with_thin_arrow_annotations_passes(self):
        result = self._check({
            'docs/mmio.md': self._fenced(
                '┌────────────────────────────────────────┐\n'
                '│ Control Registers (4KB, MMIO)          │\n'
                '│   0x00: command (u32)                  │\n'
                '│   0x08: data_gpa (u64)  ← guest phys   │\n'
                '│   0x28: doorbell (u32)  ← triggers work│\n'
                '└────────────────────────────────────────┘\n'
            ),
        })
        self.assert_pass(result)

    def test_audit_ok_marker_exempts_a_block(self):
        drawn = (
            '+-------------+     +-------------+\n'
            '| Config      |---->| Engine      |\n'
            '+-------------+     +-------------+\n'
        )
        self.assert_fail(self._check({'docs/x.md': self._fenced(drawn)}))
        result = self._check({
            'docs/x.md': (
                '# Page\n\n'
                '<!-- audit-ok: diagram-format -->\n'
                f'```\n{drawn}```\n'
            ),
        })
        self.assert_pass(result)

    def test_audit_ok_marker_survives_a_blank_line(self):
        """A blank line after an HTML comment is ordinary style.

        A one-line window would mean the natural way to write the
        exemption is the way that silently does not work.
        """
        result = self._check({
            'docs/x.md': (
                '# Page\n\n'
                '<!-- audit-ok: diagram-format -->\n'
                '\n'
                '```\n'
                '+---+     +---+\n'
                '| a |---->| b |\n'
                '+---+     +---+\n'
                '```\n'
            ),
        })
        self.assert_pass(result)

    def test_audit_ok_marker_is_not_inherited_from_a_paragraph_above(self):
        result = self._check({
            'docs/x.md': (
                '# Page\n\n'
                '<!-- audit-ok: diagram-format -->\n'
                '\n'
                'A paragraph about the exempt diagram further up.\n'
                '\n'
                '```\n'
                '+---+     +---+\n'
                '| a |---->| b |\n'
                '+---+     +---+\n'
                '```\n'
            ),
        })
        self.assert_fail(result)

    def test_mermaid_fence_with_an_info_string_passes(self):
        result = self._check({
            'docs/x.md': (
                '# Page\n\n'
                '```mermaid title=flow\n'
                'flowchart TB\n'
                '    a --> b\n'
                '```\n'
            ),
        })
        self.assert_pass(result)

    def test_plans_are_out_of_scope(self):
        result = self._check({
            'docs/plans/PLAN-x.md': self._fenced(
                '+-------------+     +-------------+\n'
                '| Config      |---->| Engine      |\n'
                '+-------------+     +-------------+\n'
            ),
        })
        self.assert_skip(result)

    def test_doc_content_excludes_are_skipped(self):
        """shakenfist's docs/components/ is synced from elsewhere.

        Flagging it would file an issue against the repository that
        cannot fix it: the next sync-external-docs run reverts any
        conversion made there.
        """
        files = {
            'docs/components/ryll/x.md': self._fenced(
                '+-------------+     +-------------+\n'
                '| Config      |---->| Engine      |\n'
                '+-------------+     +-------------+\n'
            ),
        }
        self.assert_fail(self._check(files))
        result = self._check(
            files, {'doc_content_excludes': ['docs/components/']}
        )
        self.assert_skip(result)

    def test_unterminated_fence_yields_nothing(self):
        result = self._check({
            'docs/x.md': (
                '# Page\n\n```\n'
                '+---+\n| a |---->\n+---+\n'
            ),
        })
        self.assert_pass(result)


class DocsLineReferencesTest(CheckTestCase):
    check_class = docs_content.DocsLineReferences

    def _check(self, files, props=None):
        self.fresh_fixture()
        self.fixture.write_all(files)
        return self.check(**(props or {}))

    def test_not_applicable_without_docs(self):
        self.assert_skip(self._check({}))

    def test_symbol_reference_passes(self):
        self.assert_pass(self._check({
            'docs/page.md': (
                '# Page\n\nThe pass lives in `_parse_sources()` in\n'
                '`kerbside/main.py`.\n'),
        }))

    def test_inline_code_line_reference_fails(self):
        result = self.assert_fail(self._check({
            'docs/page.md': '# Page\n\nSee (`kerbside/main.py:92-227`).\n',
        }), containing='docs/page.md:3')
        self.assertIn('1 line(s)', result['details'])

    def test_bare_and_list_forms_fail(self):
        for text in ('see main.py:64 for it',
                     '`spice-channel.c:1987,2743-2746`',
                     'the `tests/run.yml:451` task'):
            self.assert_fail(self._check({
                'README.md': f'# Project\n\n{text}\n',
            }), containing='README.md:3')

    def test_branch_line_anchor_fails(self):
        self.assert_fail(self._check({
            'AGENTS.md': (
                '# Agents\n\n[here](https://github.com/a/b/blob/develop/'
                'x.py#L10)\n'),
        }))

    def test_sha_pinned_permalink_passes(self):
        sha = '0123456789abcdef0123456789abcdef01234567'
        self.assert_pass(self._check({
            'AGENTS.md': (
                f'# Agents\n\n[here](https://github.com/a/b/blob/{sha}/'
                f'x.py#L10)\n'),
        }))

    def test_tool_output_with_column_passes(self):
        self.assert_pass(self._check({
            'docs/testing.md': (
                '# Testing\n\n`panicked at fuzz_planners.rs:278:17` on '
                'its own does not identify a crash.\n'),
        }))

    def test_fenced_block_passes(self):
        self.assert_pass(self._check({
            'docs/ci.md': (
                '# CI\n\n```\naction.yml:22:1: unexpected key\n'
                '"location": "path/to/file.rs:42"\n```\n'),
        }))

    def test_plans_are_out_of_scope(self):
        self.assert_pass(self._check({
            'docs/index.md': '# Docs\n',
            'docs/plans/PLAN-x.md': '# Plan\n\nAt `main.py:64` today.\n',
        }))

    def test_generated_block_passes(self):
        self.assert_pass(self._check({
            'docs/audits/compliance.md': (
                '# Compliance\n\n<!-- consistency-audit:begin -->\n'
                'Unresolved at `shakenfist/mariadb.py:3656`.\n'
                '<!-- consistency-audit:end -->\n'),
        }))

    def test_audit_ok_marker_exempts_a_line(self):
        self.assert_pass(self._check({
            'docs/page.md': (
                '# Page\n\nQuoted from `main.py:64`. '
                '<!-- audit-ok: docs-line-references -->\n'),
        }))

    def test_hostname_and_port_passes(self):
        self.assert_pass(self._check({
            'docs/page.md': (
                '# Page\n\nProbes `10.0.2.2:5900` and '
                '`kerbside.example.com:13002`.\n'),
        }))


class IssueLinkCheckDeploymentTest(unittest.TestCase):
    """This repository's copy must match the template exactly.

    templates/issue-link-check/README.md promises byte-identity for this
    repository's copy specifically -- not for an adopter's, which is
    expected to edit the with: block. Both copies are actionlinted, so a
    syntax error in either is caught either way; what drifts silently is
    a comment or a runs_on value fixed in one and not the other, and the
    template is the copy which goes to the fleet.
    """

    def test_workflow_matches_the_template(self):
        self.assertEqual(
            repo_file('.github', 'workflows', 'issue-link-check.yml'),
            repo_file('templates', 'issue-link-check',
                      'issue-link-check.yml'),
        )

    def test_the_template_asks_for_static_runners(self):
        """Byte-identity keeps both copies the same, not both right.

        The runner labels are the one risky value in the file and the
        one nothing else reads: they travel as a JSON string input
        rather than a runs-on: line, so neither actionlint nor the
        static-runner-tags criterion sees them, and a typo is not a red
        cross but a job which sits queued until GitHub expires it about
        a day later. The template is the copy that goes to the fleet.
        """
        workflow = repo_file('templates', 'issue-link-check',
                             'issue-link-check.yml').decode('utf-8')
        values = re.findall(r"^\s*runs_on:\s*'(.*)'\s*$", workflow,
                            re.MULTILINE)
        self.assertEqual(len(values), 1, values)
        self.assertEqual(json.loads(values[0]), ['self-hosted', 'static'])


class ReviewTrackingDeploymentTest(unittest.TestCase):
    """This repository's copies must match the template exactly.

    templates/review-tracking/README.md promises that the files copy
    byte-for-byte into every adopted repository, this one included for
    the workflow and its script. As with mermaid-lint, the reason is
    import rather than lint coverage: shellcheck lints the template
    script in place, while an identical copy inherits this
    repository's review of the template, and a drifted one means the
    copy shipped is not the copy run. tools/review-tracking.sh is
    deliberately not a copy of the template wrapper, and is not
    checked here.
    """

    TEMPLATES = ('prune-reviews.yml', 'ci-prune-reviews.sh', 'review-tracking.sh')

    def test_script_matches_the_template(self):
        self.assertEqual(
            repo_file('tools', 'ci-prune-reviews.sh'),
            repo_file('templates', 'review-tracking', 'ci-prune-reviews.sh'),
        )

    def test_workflow_matches_the_template(self):
        self.assertEqual(
            repo_file('.github', 'workflows', 'prune-reviews.yml'),
            repo_file('templates', 'review-tracking', 'prune-reviews.yml'),
        )

    def test_the_templates_name_no_branch(self):
        """The default branch differs across the fleet, so it must come from the event.

        A branch written into any of the three would make the copy in
        a repository with the other default either wrong or different,
        and a different copy cannot import this repository's review of
        the template. URLs are stripped first: the documentation link
        names this repository's own branch, which is not a parameter.
        """
        for name in self.TEMPLATES:
            text = repo_file('templates', 'review-tracking', name).decode('utf-8')
            text = re.sub(r'https://\S+', '', text)
            self.assertEqual(re.findall(r'\b(main|develop|master)\b', text), [], name)


class CriterionFileListRestatementTest(unittest.TestCase):
    """PLAN-TEMPLATE.md restates the criterion file list; it must agree.

    *Adding a criterion* in docs/consistency-audits.md says it is "the
    one list of them", and AGENTS.md links there rather than keeping
    its own. PLAN-TEMPLATE.md does keep its own -- twice, in the
    worked brief and in Success criteria -- because a plan written
    from the template is read without the audit documentation beside
    it.

    Two copies of a list drift, and this one did: the template said
    five files and omitted the test module while the canonical list
    said six, and every plan written from the template inherited the
    five. Nothing failed, because no check reads prose. This test is
    that reading, done on every run: the count the template states is
    computed from the canonical list rather than written here, so
    adding a seventh file to docs/consistency-audits.md fails until
    the template is brought along.
    """

    # The canonical list is a numbered list whose every item opens
    # with the bolded path it is about.
    CANONICAL_RE = re.compile(r'^\d+\. \*\*`([^`]+)`\*\*', re.MULTILINE)

    # The two sentences in PLAN-TEMPLATE.md that state the count, with
    # every number word in each one captured so all of them can be
    # compared rather than only the trailing one, and the offset from
    # the canonical list's length that each is expected to be. The
    # worked brief's sentence states two counts: how many files the
    # defective brief names, which is the list one short, and how many
    # the criterion has. Capturing only the second left the first as an
    # unchecked `\w+`, so a seventh canonical file would have demanded
    # "seven files" while "five" stayed -- an example defect describing
    # a brief that omits two files rather than the one it is about.
    COUNT_RES = (
        (re.compile(r"names (\w+) of the criterion's (\w+)\s+files"),
         (-1, 0)),
        (re.compile(r'has all (\w+) of its files in step'), (0,)),
    )

    NUMBER_WORDS = {
        1: 'one', 2: 'two', 3: 'three', 4: 'four', 5: 'five',
        6: 'six', 7: 'seven', 8: 'eight', 9: 'nine', 10: 'ten',
    }

    # The phrases these two documents are sliced on. Named and
    # asserted before being used, which is what AGENTS.md asks of any
    # parse of a document by phrase: a reword then fails saying which
    # sentence moved, rather than raising ValueError out of the middle
    # of a test body.
    CANONICAL_HEADING = '## Adding a criterion'
    RESTATEMENT_ANCHOR = 'has all '
    RESTATEMENT_END = '\n*'

    def _anchored(self, text, anchor, where, start=0):
        """The offset of anchor in text, asserted rather than assumed."""
        found = text.find(anchor, start)
        self.assertNotEqual(
            -1, found,
            f'{where} no longer carries {anchor!r}; this test slices on '
            f'that phrase, so reword the test with the document')
        return found

    def _canonical(self):
        """The paths *Adding a criterion* names, in its own order."""
        page = repo_file('docs', 'consistency-audits.md').decode('utf-8')
        start = self._anchored(
            page, self.CANONICAL_HEADING, 'docs/consistency-audits.md')
        section = page[start:]
        end = section.find('\n## ', 1)
        if end != -1:
            section = section[:end]
        paths = self.CANONICAL_RE.findall(section)
        self.assertTrue(paths, 'no numbered file list under Adding a criterion')
        return paths

    def _template(self):
        return repo_file('PLAN-TEMPLATE.md').decode('utf-8')

    def test_the_canonical_list_is_the_six_files_agents_md_promises(self):
        # A guard on the guard: if the canonical list stops being
        # readable by CANONICAL_RE the tests below pass vacuously, so
        # the shape it depends on is asserted once, here.
        self.assertEqual(6, len(self._canonical()))

    def test_every_stated_count_matches_the_canonical_list(self):
        canonical = len(self._canonical())
        template = self._template()
        for pattern, offsets in self.COUNT_RES:
            with self.subTest(pattern=pattern.pattern):
                found = list(pattern.finditer(template))
                self.assertEqual(
                    1, len(found),
                    'expected exactly one count sentence matching '
                    f'{pattern.pattern!r} in PLAN-TEMPLATE.md')
                groups = found[0].groups()
                self.assertEqual(
                    len(offsets), len(groups),
                    f'{pattern.pattern!r} captures {len(groups)} number(s) '
                    f'but {len(offsets)} expectation(s) are declared for it')
                expected = tuple(
                    self.NUMBER_WORDS[canonical + offset]
                    for offset in offsets)
                self.assertEqual(
                    expected, groups,
                    'PLAN-TEMPLATE.md states a criterion file count that '
                    'docs/consistency-audits.md does not')

    def test_the_restatement_names_every_canonical_file(self):
        # The count agreeing is not the list agreeing: the omission
        # that was found was a correct-looking list of five.
        template = self._template()
        start = self._anchored(
            template, self.RESTATEMENT_ANCHOR, 'PLAN-TEMPLATE.md')
        end = self._anchored(
            template, self.RESTATEMENT_END, 'PLAN-TEMPLATE.md', start)
        bullet = template[start:end]
        for canonical in self._canonical():
            with self.subTest(path=canonical):
                self.assertIn(
                    canonical, bullet,
                    f'PLAN-TEMPLATE.md\'s Success criteria bullet does not '
                    f'name {canonical}')


class TestPlacementRuleTest(unittest.TestCase):
    """The suite-placement rule stays stated where it is enforced from.

    `SuiteLocationTest` in scripts/tests/test_hooks.py derives the rule
    from the suites and fails on a tripwire written into a check's
    suite. That reading is only half of it: a contributor who has not
    hit the failure learns the rule from
    docs/consistency-audits.md, and a rule enforced by a test nobody
    can find the words for gets argued with rather than followed.

    So this asserts the sentences the enforcement rests on are still
    there -- the suite's name, and that the *subject* decides it and
    not the instrument, which is the half the rule lost and regained:
    stated as "no fixture tree", it evicted a tripwire that builds one
    to run a command the document spells.
    """

    PAGE = ('docs', 'consistency-audits.md')

    def _flat(self):
        page = repo_file(*self.PAGE).decode('utf-8')
        return ' '.join(page.split())

    def test_the_rule_names_the_documents_suite(self):
        self.assertIn('test_plan_documents.py', self._flat())

    def test_the_rule_turns_on_the_subject_and_not_the_instrument(self):
        flat = self._flat()
        self.assertIn('A test whose subject is a check stays with its '
                      'check', flat)
        self.assertIn('The subject decides it and not the instrument',
                      flat)

    def test_the_rule_names_the_tripwire_that_builds_a_fixture(self):
        # The worked example, which is what stops the rule being
        # restated as a ban on fixtures the next time it is edited.
        self.assertIn('PushAuditPlanReferenceGrepTest', self._flat())


class ReadmeAbsoluteLinksTest(CheckTestCase):
    """README.md is rendered off the landing page, where relative breaks."""

    check_class = docs_content.ReadmeAbsoluteLinks

    def test_without_a_readme_it_does_not_apply(self):
        self.assert_skip(self.check(), containing='No top-level README.md')

    def test_absolute_links_pass(self):
        self.fixture.write('README.md', (
            '# Thing\n\n'
            'See [the docs](https://github.com/shakenfist/x/blob/main/'
            'docs/usage.md).\n'))
        self.assert_pass(self.check())

    def test_a_relative_link_fails_and_names_it(self):
        self.fixture.write('README.md', '# Thing\n\nSee [docs](docs/usage.md).\n')
        self.assert_fail(self.check(), containing='docs/usage.md')

    def test_a_reference_definition_is_checked_too(self):
        self.fixture.write('README.md',
                           '# Thing\n\nSee [docs][d].\n\n[d]: docs/usage.md\n')
        self.assert_fail(self.check(), containing='docs/usage.md')

    def test_a_link_inside_a_fence_is_a_sample_not_a_link(self):
        self.fixture.write('README.md',
                           '# Thing\n\n```\n[docs](docs/usage.md)\n```\n')
        self.assert_pass(self.check())

    def test_an_anchor_is_not_a_relative_path(self):
        self.fixture.write('README.md', '# Thing\n\n[top](#thing)\n')
        self.assert_pass(self.check())


class LlmToolingTest(CheckTestCase):
    check_class = llm_docs_module.LlmTooling

    def test_both_files_present_passes(self):
        self.fixture.write('AGENTS.md', '# Agents\n')
        self.fixture.write('ARCHITECTURE.md', '# Architecture\n')
        self.assert_pass(self.check())

    def test_a_missing_file_is_named(self):
        self.fixture.write('AGENTS.md', '# Agents\n')
        result = self.assert_fail(self.check(), containing='ARCHITECTURE.md')
        self.assertEqual(result['missing'], ['ARCHITECTURE.md'])

    def test_both_missing_are_named(self):
        result = self.assert_fail(self.check())
        self.assertEqual(result['missing'], ['AGENTS.md', 'ARCHITECTURE.md'])


class StandardsAlignmentSkillPathsTest(unittest.TestCase):
    """The skill sends a pass to copy templates; each must exist."""

    def test_every_ci_review_automation_template_it_names_exists(self):
        skill = repo_text('.claude', 'skills', 'standards-alignment', 'SKILL.md')
        # Only the instruction to copy: a retired name appears in the
        # sentence telling a pass to delete it, which follows.
        self.assertEqual(skill.count('Delete any'), 1, 'the skill\'s delete sentence moved')
        copy_part = skill.split('Delete any')[0]
        copied = re.findall(r'`(pr-[a-z-]+\.yml)`[^.]*?(?:verbatim|edited)', copy_part)
        self.assertTrue(copied, 'the skill no longer names a template to copy')
        for name in copied:
            path = os.path.join(REPO_ROOT, 'templates', 'ci-review-automation', name)
            self.assertTrue(os.path.exists(path), 'the skill tells a pass to copy '
                            'templates/ci-review-automation/%s, which does not exist' % name)


if __name__ == '__main__':
    unittest.main()
