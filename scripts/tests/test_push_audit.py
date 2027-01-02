#!/usr/bin/env python3

"""Tests for the PushAudit check in audit/checks/required_blocks.py.

Run with: python3 scripts/tests/test_push_audit.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import required_blocks  # noqa: E402
from tests.base import REPO_ROOT, CheckTestCase, link_outside, oversize, repo_text  # noqa: E402

PUSH_AUDIT_BLOCKS = required_blocks.PUSH_AUDIT_BLOCKS


class PushAuditTest(CheckTestCase):
    check_class = required_blocks.PushAudit

    def setUp(self):
        super().setUp()
        # A private canonical blocks directory so the tests do not
        # depend on the real templates/shared-blocks/ content.
        self.blocks_dir = self.tempdir()
        self.readme_block = (
            '<!-- shared-block: readme-discipline v2 -->\n'
            'Canonical wording.\n'
            '<!-- shared-block-end -->\n'
        )
        # A different version number, so the tests prove versions are
        # tracked per block rather than globally.
        self.comment_block = (
            '<!-- shared-block: comment-proportion v3 -->\n'
            'Comment wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.phase_block = (
            '<!-- shared-block: plan-phase-references v1 -->\n'
            'Phase wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.llm_doc_block = (
            '<!-- shared-block: llm-doc-discipline v1 -->\n'
            'Agent doc wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.path_block = (
            '<!-- shared-block: path-traversal-review v1 -->\n'
            'Path wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.python_block = (
            '<!-- shared-block: python-version-discipline v1 -->\n'
            'Python wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.log_block = (
            '<!-- shared-block: log-context v1 -->\n'
            'Log context wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.tests_block = (
            '<!-- shared-block: functional-test-coverage v1 -->\n'
            'Testing wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.diagram_block = (
            '<!-- shared-block: diagram-discipline v1 -->\n'
            'Diagram wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.size_block = (
            '<!-- shared-block: source-file-size v1 -->\n'
            'File size wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.code_refs_block = (
            '<!-- shared-block: plan-references-in-code v2 -->\n'
            'Code plan reference wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.reading_guide_block = (
            '<!-- shared-block: reading-guide-discipline v1 -->\n'
            'Reading guide wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.separation_block = (
            '<!-- shared-block: test-tooling-separation v1 -->\n'
            'Separation wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.evidence_block = (
            '<!-- shared-block: evidence-controls v1 -->\n'
            'Evidence wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.embedded_block = (
            '<!-- shared-block: embedded-languages v1 -->\n'
            'Embedded wording.\n'
            '<!-- shared-block-end -->\n'
        )
        self.range_block = (
            '<!-- shared-block: audit-range-rule v1 -->\n'
            'Range wording.\n'
            '<!-- shared-block-end -->\n'
        )
        for name, block in (
            ('readme-discipline', self.readme_block),
            ('llm-doc-discipline', self.llm_doc_block),
            ('diagram-discipline', self.diagram_block),
            ('comment-proportion', self.comment_block),
            ('source-file-size', self.size_block),
            ('plan-references-in-code', self.code_refs_block),
            ('plan-phase-references', self.phase_block),
            ('path-traversal-review', self.path_block),
            ('python-version-discipline', self.python_block),
            ('log-context', self.log_block),
            ('functional-test-coverage', self.tests_block),
            ('reading-guide-discipline', self.reading_guide_block),
            ('test-tooling-separation', self.separation_block),
            ('evidence-controls', self.evidence_block),
            ('embedded-languages', self.embedded_block),
            ('audit-range-rule', self.range_block),
        ):
            with open(
                os.path.join(self.blocks_dir, f'{name}.md'), 'w'
            ) as f:
                f.write(block)
        self.canonical = (
            f'{self.readme_block}\n{self.llm_doc_block}\n'
            f'{self.diagram_block}\n{self.comment_block}\n'
            f'{self.size_block}\n{self.code_refs_block}\n'
            f'{self.phase_block}\n'
            f'{self.log_block}\n'
            f'{self.path_block}\n{self.python_block}\n'
            f'{self.tests_block}\n{self.reading_guide_block}\n'
            f'{self.separation_block}\n'
            f'{self.evidence_block}\n'
            f'{self.embedded_block}\n'
            f'{self.range_block}'
        )

    def _check(self, files):
        # A referencing AGENTS.md is supplied unless the case brings
        # its own, so the block-validation cases below keep testing
        # block validation instead of all failing on the reference
        # check. The reference check has its own cases.
        files = dict(files)
        named = None
        for candidate in ('PUSH-AUDIT.md', 'PUSH-TEMPLATE.md'):
            # `is not None` rather than `in`, so a case using the
            # absent-file sentinel selects the same filename the
            # check will.
            if files.get(candidate) is not None:
                named = candidate
                break
        if named and 'AGENTS.md' not in files:
            files['AGENTS.md'] = f'# Agents\n\nSee {named}.\n'
        # None means "this file is absent", which is how a case opts
        # out of the default AGENTS.md above, and is what write_all
        # means by it too -- so the mapping goes over as it stands.
        self.fixture.write_all(files)
        return self.check(check_args={'blocks_dir': self.blocks_dir})

    def test_an_absent_runbook_fails_naming_the_skeletons(self):
        result = self._check({})
        self.assert_fail(result, containing='no PUSH-AUDIT.md')
        self.assertIn("development's templates/push-audit/README.md", result['details'])
        # A reference to a file which does not exist is not a second problem.
        self.assertNotIn('AGENTS.md', result['details'])

    def test_an_oversize_runbook_fails_rather_than_being_absent(self):
        for name in ('PUSH-AUDIT.md', 'PUSH-TEMPLATE.md'):
            with self.subTest(name=name):
                self.fresh_fixture()
                result = self._check({name: oversize(self.canonical)})
                self.assert_fail(result, containing=f'{name} could not be read')
                self.assertIn('2 MB read limit', result['details'])

    def test_a_runbook_linked_out_of_the_clone_fails_rather_than_being_absent(self):
        for name in ('PUSH-AUDIT.md', 'PUSH-TEMPLATE.md'):
            with self.subTest(name=name):
                self.fresh_fixture()
                link_outside(self, name, self.canonical)
                result = self._check({})
                self.assert_fail(result, containing=f'{name} could not be read')
                self.assertIn('link out of the repository', result['details'])

    def test_an_unreadable_legacy_file_does_not_stop_a_readable_runbook(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'PUSH-TEMPLATE.md': oversize(self.canonical),
        })
        self.assert_fail(result, containing='legacy filename PUSH-TEMPLATE.md')
        self.assertNotIn('could not be read', result['details'])
        self.assertNotIn('missing shared block', result['details'])

    def test_current_block_passes(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
        })
        self.assert_pass(result)

    def test_legacy_filename_fails(self):
        result = self._check({
            'PUSH-TEMPLATE.md': f'# Audit\n\n{self.canonical}\n',
        })
        self.assert_fail(result, containing='legacy filename')

    def test_missing_block_fails(self):
        result = self._check({'PUSH-AUDIT.md': '# Audit\n'})
        self.assert_fail(result,
                         containing='missing shared block readme-discipline')
        self.assertIn(
            'missing shared block comment-proportion',
            result['details'],
        )

    def test_missing_comment_proportion_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.readme_block}\n',
        })
        self.assert_fail(result,
                         containing='missing shared block comment-proportion')

    def test_missing_llm_doc_discipline_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': (
                f'# Audit\n\n{self.readme_block}\n'
                f'{self.comment_block}\n{self.phase_block}\n'
            ),
        })
        self.assert_fail(result,
                         containing='missing shared block llm-doc-discipline')

    def test_missing_plan_phase_references_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': (
                f'# Audit\n\n{self.readme_block}\n'
                f'{self.comment_block}\n'
            ),
        })
        self.assert_fail(
            result,
            containing='missing shared block plan-phase-references')

    def test_stale_version_fails(self):
        stale = self.canonical.replace('v2', 'v1')
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{stale}\n',
        })
        self.assert_fail(
            result, containing='stale (v1 embedded, v2 current; copy it verbatim')
        self.assertIn(
            'copy it verbatim from templates/shared-blocks/'
            'readme-discipline.md in the development repository',
            result['details'])

    def test_drifted_content_fails(self):
        drifted = self.canonical.replace(
            'Canonical wording.', 'Mutated wording.'
        )
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{drifted}\n',
        })
        self.assert_fail(result, containing='drifted')

    def test_trailing_whitespace_is_ignored(self):
        padded = self.canonical.replace(
            'Canonical wording.', 'Canonical wording.   '
        )
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{padded}\n',
        })
        self.assert_pass(result)

    def test_unknown_block_fails(self):
        content = (
            f'# Audit\n\n{self.canonical}\n'
            '<!-- shared-block: no-such-block v1 -->\n'
            'Words.\n'
            '<!-- shared-block-end -->\n'
        )
        result = self._check({'PUSH-AUDIT.md': content})
        self.assert_fail(result,
                         containing='unknown shared block no-such-block')

    def test_missing_end_marker_fails(self):
        content = (
            '# Audit\n\n'
            '<!-- shared-block: readme-discipline v2 -->\n'
            'Canonical wording.\n'
        )
        result = self._check({'PUSH-AUDIT.md': content})
        self.assert_fail(result, containing='no <!-- shared-block-end -->')
        # The last block in a file has no next block, so the hint must
        # not depend on one.
        self.assertIn('add one after the block', result['details'])

    def test_both_files_fails_even_with_current_block(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'PUSH-TEMPLATE.md': '# Old\n',
        })
        self.assert_fail(result, containing='legacy filename')

    def test_unreferenced_audit_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'AGENTS.md': '# Agents\n\nNothing about the audit here.\n',
        })
        self.assert_fail(
            result,
            containing='AGENTS.md does not reference PUSH-AUDIT.md')

    def test_missing_agents_file_fails(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'AGENTS.md': None,
        })
        self.assert_fail(result, containing='no AGENTS.md to reference')

    def test_legacy_name_reference_names_the_legacy_file(self):
        # A repository still on the old name gets told to rename it,
        # not told twice about a file it does not have.
        result = self._check({
            'PUSH-TEMPLATE.md': f'# Audit\n\n{self.canonical}\n',
            'AGENTS.md': '# Agents\n\nSee PUSH-TEMPLATE.md.\n',
        })
        self.assert_fail(result, containing='legacy filename')
        self.assertNotIn('does not reference', result['details'])

    def test_reference_is_reported_alongside_block_problems(self):
        # Both failures at once, so a repository fixing one is not
        # surprised by the other on the next scheduled run.
        result = self._check({
            'PUSH-AUDIT.md': '# Audit\n',
            'AGENTS.md': '# Agents\n\nNothing here.\n',
        })
        self.assert_fail(result, containing='missing shared block')
        self.assertIn('does not reference', result['details'])

    def test_both_files_with_only_the_legacy_name_referenced(self):
        # The code resolves filename to the new name when both are
        # present, so an AGENTS.md naming only the legacy file gets
        # both a rename message and a reference message. Pinning the
        # behaviour rather than asserting it is desirable.
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'PUSH-TEMPLATE.md': '# Old\n',
            'AGENTS.md': '# Agents\n\nSee PUSH-TEMPLATE.md.\n',
        })
        self.assert_fail(result, containing='legacy filename')
        self.assertIn(
            'AGENTS.md does not reference PUSH-AUDIT.md',
            result['details'],
        )

    def test_shallowness_is_deliberate(self):
        # The spec says the check looks for the filename and not for
        # particular wording, so a mention inside a fenced code block
        # counts. That is a known false positive, kept on purpose:
        # this test exists so a later tightening is a deliberate
        # decision rather than a quiet one.
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
            'AGENTS.md': (
                '# Agents\n\n```\ncat PUSH-AUDIT.md\n```\n'
            ),
        })
        self.assert_pass(result)

    def test_pass_details_mention_the_reference(self):
        result = self._check({
            'PUSH-AUDIT.md': f'# Audit\n\n{self.canonical}\n',
        })
        self.assert_pass(result)
        self.assertIn('referenced from AGENTS.md', result['details'])

    def test_source_file_size_is_required(self):
        # The line of this change with the widest fleet consequence:
        # naming the block here is what marks seven currently
        # compliant repositories non-compliant.
        self.assertIn('source-file-size', PUSH_AUDIT_BLOCKS)

    def test_plan_references_in_code_is_required(self):
        # Like source-file-size, naming the block here marks every
        # repository carrying a PUSH-AUDIT.md without it non-compliant.
        self.assertIn('plan-references-in-code', PUSH_AUDIT_BLOCKS)

    def test_reading_guide_discipline_is_required(self):
        # Named here for the same reason and at the same cost: the
        # block carries the half of the reading-guide criterion no
        # grep can reach -- whether the guide still describes the
        # code, and whether what it had to explain should have been
        # refactored instead.
        self.assertIn('reading-guide-discipline', PUSH_AUDIT_BLOCKS)

    def test_test_tooling_separation_is_required(self):
        # Naming the block here marks every repository carrying a
        # PUSH-AUDIT.md without it non-compliant.
        self.assertIn('test-tooling-separation', PUSH_AUDIT_BLOCKS)

    def test_evidence_controls_is_required(self):
        # Naming the block here marks every repository carrying a
        # PUSH-AUDIT.md without it non-compliant.
        self.assertIn('evidence-controls', PUSH_AUDIT_BLOCKS)

    def test_embedded_languages_is_required(self):
        # Naming the block here marks every repository carrying a
        # PUSH-AUDIT.md without it non-compliant.
        self.assertIn('embedded-languages', PUSH_AUDIT_BLOCKS)

    def test_audit_range_rule_is_required(self):
        # Naming the block here marks every repository carrying a
        # PUSH-AUDIT.md without it non-compliant.
        self.assertIn('audit-range-rule', PUSH_AUDIT_BLOCKS)

    def test_every_required_block_has_a_canonical_copy(self):
        # A name in the list with no file under
        # templates/shared-blocks would report every repository as
        # carrying an unknown block.
        for name in PUSH_AUDIT_BLOCKS:
            with self.subTest(block=name):
                self.assertTrue(os.path.exists(os.path.join(
                    REPO_ROOT, 'templates', 'shared-blocks',
                    f'{name}.md')))

    def test_every_required_block_is_named_in_the_spec(self):
        # A criterion spans four files that must stay in sync. A
        # block required here but absent from the spec page files a
        # fleet issue naming something that page never mentions,
        # which is exactly the cross-file drift this suite exists to
        # catch.
        with open(os.path.join(
                REPO_ROOT, 'docs', 'audits', 'push-audit.md')) as f:
            spec = f.read()
        for name in PUSH_AUDIT_BLOCKS:
            with self.subTest(block=name):
                self.assertIn(name, spec)

    def test_every_required_block_is_named_in_the_blocks_readme(self):
        # templates/shared-blocks/README.md is the page a repository
        # fixing one of these issues is pointed at to learn what it
        # must embed. It named five of the nine required here until a
        # review round counted them, which is the same cross-file
        # drift the spec-page guard above exists to catch -- one file
        # further out.
        readme = repo_text('templates', 'shared-blocks', 'README.md')
        for name in PUSH_AUDIT_BLOCKS:
            with self.subTest(block=name):
                self.assertIn(name, readme)

    def test_the_fixture_covers_every_required_block(self):
        # Otherwise a block added to the list is never exercised
        # here: self.canonical would simply be missing it and every
        # case in this class would fail for the same reason.
        self.assertEqual(
            sorted(PUSH_AUDIT_BLOCKS),
            sorted(os.path.splitext(name)[0]
                   for name in os.listdir(self.blocks_dir)),
        )


if __name__ == '__main__':
    unittest.main()
