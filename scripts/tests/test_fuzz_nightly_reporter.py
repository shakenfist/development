#!/usr/bin/env python3

"""Tests for how FuzzNightlyReporting traces a lane to an issue filing.

The check is in audit/checks/ci_workflows.py. What counts as a scheduled
lane is tested in test_fuzz_nightly.py.

Run with: python3 scripts/tests/test_fuzz_nightly_reporter.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import ci_workflows  # noqa: E402
from tests.fuzz_nightly_fixtures import FuzzNightlyTestCase, GOOD_NIGHTLY  # noqa: E402


class FuzzNightlyReportingTest(FuzzNightlyTestCase):
    """Whether a scheduled lane can file an issue, through however many scripts."""

    check_class = ci_workflows.FuzzNightlyReporting

    def test_an_inline_gh_issue_create_passes(self):
        """The script indirection is recommended, not required."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"',
                'gh issue create --title "crash"'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_nightly_that_cannot_file_an_issue_fails(self):
        """Nobody reads a scheduled workflow's result."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                '      - run: tools/ci/report-fuzz-crash.sh '
                '"$TARGET" "$CRASH" "$LOG"\n', ''))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_issues_write_without_a_reporter_fails(self):
        """The permission alone tells nobody anything."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"',
                'echo "crashed"'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_without_issues_write_fails(self):
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz.yml', GOOD_NIGHTLY.replace('  issues: write\n', ''))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_only_mentioned_in_a_yaml_comment_fails(self):
        """A TODO describes reporting rather than doing it."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                '      - run: tools/ci/report-fuzz-crash.sh '
                '"$TARGET" "$CRASH" "$LOG"',
                '      # TODO: gh issue create for crashes'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_script_that_only_comments_about_filing_fails(self):
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\n# TODO: gh issue create --title x\necho crashed\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_script_that_is_not_in_the_repository_fails(self):
        """The workflow names a script the checkout does not have."""
        self._targets()
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_script_path_reaching_outside_the_checkout_is_never_read(self):
        """An audited repository's YAML does not get to pick the file.

        Asserted on the reads rather than on the result: the file is
        not there either way, so a check that walked out of the clone
        and found nothing would look exactly like one that refused to.
        """
        requested = []

        class RecordingRepo:
            def read(self, path):
                requested.append(path)
                return None

        for escape in ('tools/../../../../etc/report-fuzz-crash.sh',
                       '../../etc/report-fuzz-crash.sh',
                       '/etc/report-fuzz-crash.sh'):
            content = GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh', escape)
            self.assertFalse(
                ci_workflows.reaches_issue_filing(RecordingRepo(), content),
                escape)
            self.assertEqual([], requested, escape)

    def test_a_reporter_that_splits_into_two_scripts_passes(self):
        """The walker and the filer are allowed to be separate files.

        This is ryll's shape: the workflow names a script that walks
        the crash markers, and that script hands each one to a second
        script that decides what the issue says. Stopping at the first
        script failed a repository for splitting a reporter that the
        criterion asked to be testable in the first place.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\nfor c in "$@"; do\n'
            '  tools/ci/file-fuzz-issue.sh "$c"\ndone\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_sibling_named_through_a_variable_is_followed(self):
        """`${SCRIPT_DIR}/helper.sh` is how a script finds its helper.

        The literal text a pattern can see there begins at the `/`,
        which reads as an absolute path and would be refused. ryll's
        report-fuzz-run.sh defaults its reporter exactly that way.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\nSCRIPT_DIR="$(dirname "$0")"\n'
            'REPORTER="${REPORTER:-${SCRIPT_DIR}/file-fuzz-issue.sh}"\n'
            '"${REPORTER}" "$1"\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_chain_of_scripts_that_never_files_fails(self):
        """Following further must not turn silence into a pass."""
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\ntools/ci/file-fuzz-issue.sh "$1"\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\necho "would have filed"\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_scripts_that_name_each_other_terminate(self):
        """A cycle is a repository's own file naming its own caller."""
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\ntools/ci/file-fuzz-issue.sh "$1"\n')
        self.fixture.write(
            'tools/ci/file-fuzz-issue.sh',
            '#!/bin/bash\ntools/ci/report-fuzz-crash.sh "$1"\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_deeper_than_the_depth_limit_fails(self):
        """The bound is real, so a repository cannot be walked forever."""
        self._targets()
        self.fixture.write('tools/ci/report-fuzz-crash.sh',
                           '#!/bin/bash\ntools/ci/a.sh\n')
        self.fixture.write('tools/ci/a.sh', '#!/bin/bash\ntools/ci/b.sh\n')
        self.fixture.write('tools/ci/b.sh', '#!/bin/bash\ntools/ci/c.sh\n')
        self.fixture.write('tools/ci/c.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_taking_gh_from_a_variable_passes(self):
        """`GH="${GH:-gh}"` is a test seam, not an evasion.

        ryll spells the call that way so that
        tools/test-report-fuzz-failure.sh can stub `gh` and assert on
        what the reporter would have filed. Requiring the literal
        command name fails a repository for making its reporter
        testable, which is what this criterion asked of it.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\nGH="${GH:-gh}"\n'
            '"${GH}" issue create --title x --body-file b\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_prose_about_creating_an_issue_is_not_a_call(self):
        """Only a variable expansion stands in for the command."""
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\necho "somebody should issue create for this"\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_variable_at_the_end_of_a_line_is_not_a_call(self):
        """A command and its sub-commands sit on a single line.

        Whitespace that spans the newline between them would take a
        usage heredoc ending a line in an expansion, and beginning the
        next with the words, for a call -- and so would a `${x:-y}`
        default allowed to run past the line it is written on.
        Asserted against the pattern because each of these shapes
        would otherwise cost a whole check to drive from a fixture,
        and it is the set of them that pins the property.
        """
        for prose in ('echo "$MSG"\nissue create is the plan\n',
                      'echo $FOO\n  issue create would be nice\n',
                      'TMP=$DIR:-fallback\necho "issue create something"\n',
                      'cat <<EOF\nusage: $PROG\nissue create <title>\nEOF\n'):
            self.assertIsNone(
                ci_workflows.FILES_AN_ISSUE_RE.search(prose), prose)
        # The seam the alternative exists for still reads as a call.
        self.assertIsNotNone(ci_workflows.FILES_AN_ISSUE_RE.search(
            'GH="${GH:-gh}"\n"${GH}" issue create --title x\n'))

    def test_the_variable_standing_in_for_the_command_is_an_expansion(self):
        """What that alternative holds, and what it does not.

        It holds that the position is a balanced expansion: `${GH` and
        `$GH}` are not shell and are not calls. It does not hold that
        the expansion is the command -- any expansion sharing the line
        with the words matches, so a usage message naming its own
        program through a variable reads as a call. That is the
        permissive direction the rest of this module takes, and the
        spec page says so; it is asserted here so that a later tighten
        of the pattern is a deliberate change rather than a surprise.
        """
        for unbalanced in ('${GH issue create --title x\n',
                           '$GH} issue create --title x\n'):
            with self.subTest(unbalanced=unbalanced):
                self.assertIsNone(
                    ci_workflows.FILES_AN_ISSUE_RE.search(unbalanced))
        for accepted in ('echo "usage: $PROG issue create <title>"\n',
                         'echo "we should $TOOL issue create later"\n'):
            with self.subTest(accepted=accepted):
                self.assertIsNotNone(
                    ci_workflows.FILES_AN_ISSUE_RE.search(accepted))

    def test_a_caller_reaches_a_reporter_two_scripts_deep(self):
        """The caller side is walked as far as the callee side.

        lane_can_report runs the walk twice, once per side, with a
        visited set each. Every other multi-level test drives the side
        the schedule is on, so a walk that went deep on one side only
        would pass all of them.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\ntools/ci/file-fuzz-issue.sh "$1"\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow(
            'fuzz-nightly.yml',
            "on:\n  schedule:\n    - cron: '0 4 * * *'\n"
            'permissions:\n  issues: write\njobs:\n'
            '  call:\n    uses: ./.github/workflows/fuzz-run.yml\n'
            '  report:\n    needs: [call]\n    steps:\n'
            '      - run: tools/ci/report-fuzz-crash.sh "$TARGET"\n')
        self.fixture.workflow(
            'fuzz-run.yml',
            GOOD_NIGHTLY.replace(
                "  schedule:\n    - cron: '0 4 * * *'", '  workflow_call:')
            .replace('  issues: write\n', '')
            .replace('      - run: tools/ci/report-fuzz-crash.sh '
                     '"$TARGET" "$CRASH" "$LOG"\n',
                     '      - uses: actions/upload-artifact@v4\n'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_reporter_named_under_a_workspace_variable_is_followed(self):
        """`${{ github.workspace }}/tools/ci/x.sh` names a path.

        The directories between the variable and the file are part of
        the reference. Keeping only the basename looks for the
        reporter at the repository root, where it is not, and fails a
        repository for a spelling `run:` blocks use routinely.
        """
        self._targets()
        for rooted in ('${{ github.workspace }}/tools/ci/report-fuzz-crash.sh',
                       '$GITHUB_WORKSPACE/tools/ci/report-fuzz-crash.sh'):
            with self.subTest(rooted=rooted):
                self._reporter()
                self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY.replace(
                    'tools/ci/report-fuzz-crash.sh', rooted))
                self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_reporter_at_the_depth_limit_passes(self):
        """Three scripts from the workflow is inside the bound.

        The limit is only pinned from one side by the test above it: a
        walk that stopped one short would still fail that one, and
        nothing here would notice.
        """
        self._targets()
        self.fixture.write('tools/ci/report-fuzz-crash.sh',
                           '#!/bin/bash\ntools/ci/a.sh\n')
        self.fixture.write('tools/ci/a.sh', '#!/bin/bash\ntools/ci/b.sh\n')
        self.fixture.write('tools/ci/b.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_python_reporter_is_followed_past_the_first_script(self):
        """.py is one of the two extensions, at every depth.

        The shell leg carries the multi-level tests, so a walk that
        only followed .sh past the first script would pass all of
        them.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\npython3 tools/ci/file_fuzz_issue.py "$1"\n')
        self.fixture.write(
            'tools/ci/file_fuzz_issue.py',
            'import subprocess\n'
            "subprocess.run(['gh', 'issue', 'create', '--title', 'x'])\n")
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_reference_from_a_nested_script_cannot_leave_the_checkout(self):
        """The guard holds for the directory-relative resolution too.

        The escape test above drives the workflow, whose references
        are resolved against the repository root. Resolving against a
        referring script's own directory is a second way into the same
        guard, and joining a base onto the reference is exactly the
        step that would defeat it.

        Each case names what it yields rather than asserting inside a
        loop over it. Three of the four yield nothing, so a loop body
        would not run at all, and the whole test would be satisfied by
        a referenced_scripts that yielded nothing for anything -- which
        is a real failure mode for a guard written this way and not one
        a test pinning the guard should be blind to. The positive
        control is here for the same reason.
        """
        cases = (
            # Refused outright: absolute, or climbing from the base.
            ('/etc/x.sh', []),
            ('../../../../etc/x.sh', []),
            # Variable-rooted, but the tail climbs: the sibling reading
            # is not offered for a tail containing `..`, and the two
            # path readings both leave the clone.
            ('"${SCRIPT_DIR}/../../../../etc/x.sh"', []),
            # The base absorbs the climb, so this one stays inside --
            # at a path the repository did name.
            ('tools/../../../etc/x.sh', ['etc/x.sh']),
            # Positive control: the shape the walk exists to follow.
            ('${SCRIPT_DIR}/helper.sh', ['tools/ci/helper.sh', 'helper.sh']),
        )
        for reference, expected in cases:
            with self.subTest(reference=reference):
                self.assertEqual(
                    expected,
                    list(ci_workflows.referenced_scripts(
                        reference, 'tools/ci')))

    def test_a_quoted_expansion_before_the_separator_is_followed(self):
        """`"${SCRIPT_DIR}"/helper.sh` is the same reference.

        Quoting the expansion and leaving the rest of the path outside
        it is as common as quoting the whole path, and `"$(dirname
        "$0")"/helper.sh` computes the same thing inline. Reading the
        single character before the reference finds the quote rather
        than the `}` or `)`, and the reference then resolves to
        nothing at all -- so a repository that split its reporter the
        way this criterion recommends would fail the check.
        """
        for spelling in ('"${SCRIPT_DIR}"/helper.sh "$1"',
                         "'${SCRIPT_DIR}'/helper.sh",
                         '"$(dirname "$0")"/helper.sh'):
            with self.subTest(spelling=spelling):
                self.assertEqual(
                    ['tools/ci/helper.sh', 'helper.sh'],
                    list(ci_workflows.referenced_scripts(
                        spelling, 'tools/ci')))
        # A quote does not make an absolute path relative.
        self.assertEqual(
            [], list(ci_workflows.referenced_scripts(
                'echo "/etc/x.sh"', 'tools/ci')))

    def test_a_quoted_expansion_reaches_the_reporter(self):
        """The same spelling, driven through the check."""
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\nSCRIPT_DIR="$(dirname "$0")"\n'
            '"${SCRIPT_DIR}"/file-fuzz-issue.sh "$1"\n')
        self.fixture.write('tools/ci/file-fuzz-issue.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_variable_rooted_tail_with_directories_names_no_sibling(self):
        """A tail that names directories means them.

        The sibling reading exists because a script computing a
        directory is nearly always computing its own, which is only
        the case where nothing follows the variable but a file name.
        Offering the basename for a tail that names directories --
        whether it climbs out of the referring file's directory or
        descends past it -- fabricates a path the repository never
        named, and can hand the walk an unrelated file of the right
        name and turn a repository that files nothing into a pass.
        """
        for reference, expected in (
                ('"${TOOLS}/../shared/report.sh"',
                 ['tools/shared/report.sh']),
                ('"${SCRIPT_DIR}/sub/dir/report.sh"',
                 ['tools/ci/sub/dir/report.sh', 'sub/dir/report.sh']),
                # Nothing but a file name after the variable, so the
                # sibling is what was meant.
                ('${SCRIPT_DIR}/report.sh',
                 ['tools/ci/report.sh', 'report.sh'])):
            with self.subTest(reference=reference):
                self.assertEqual(
                    expected,
                    list(ci_workflows.referenced_scripts(
                        reference, 'tools/ci')))

    def test_a_bare_sibling_is_resolved_against_its_own_directory(self):
        """`helper.sh "$1"` inside tools/ci means tools/ci/helper.sh.

        The reading relative to the repository root is offered too,
        because a script run from the root may well name a path from
        there, but the sibling is the one a script writing a bare name
        means.
        """
        self.assertEqual(
            ['tools/ci/helper.sh', 'helper.sh'],
            list(ci_workflows.referenced_scripts('helper.sh "$1"',
                                                 'tools/ci')))

    def test_filing_the_issue_with_an_action_passes(self):
        """`gh issue create` is the fleet's spelling, not the criterion."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                '      - run: tools/ci/report-fuzz-crash.sh '
                '"$TARGET" "$CRASH" "$LOG"',
                '      - uses: peter-evans/create-issue-from-file@v5'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_filing_the_issue_through_the_rest_api_passes(self):
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"',
                'gh api repos/${{ github.repository }}/issues -f title=crash'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_reporter_on_the_scheduling_caller_passes(self):
        """The callee may fuzz and upload while the caller files."""
        self._targets()
        self._reporter()
        self.fixture.workflow(
            'fuzz-nightly.yml',
            "on:\n  schedule:\n    - cron: '0 4 * * *'\n"
            'permissions:\n  issues: write\njobs:\n'
            '  call:\n    uses: ./.github/workflows/fuzz-run.yml\n'
            '  report:\n    needs: [call]\n    steps:\n'
            '      - run: tools/ci/report-fuzz-crash.sh "$TARGET"\n')
        self.fixture.workflow(
            'fuzz-run.yml',
            GOOD_NIGHTLY.replace(
                "  schedule:\n    - cron: '0 4 * * *'", '  workflow_call:')
            .replace('  issues: write\n', '')
            .replace('      - run: tools/ci/report-fuzz-crash.sh '
                     '"$TARGET" "$CRASH" "$LOG"\n',
                     '      - uses: actions/upload-artifact@v4\n'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_reporter_in_a_trailing_yaml_comment_fails(self):
        """A TODO on the end of a line describes filing, not filing."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                '      - run: tools/ci/report-fuzz-crash.sh '
                '"$TARGET" "$CRASH" "$LOG"',
                '      - run: echo crashed  # TODO: gh issue create for this'))
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_reporter_script_commenting_about_filing_inline_fails(self):
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\necho crashed  # TODO: gh issue create --title x\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='cannot file an issue')

    def test_a_hash_glued_to_a_word_is_not_a_comment(self):
        """`${#crashes[@]}` is how a bash reporter counts what it found.

        A `#` opens a comment only where it follows whitespace. Cut on
        every `#` instead and the filing call that follows a length
        expansion on the same line disappears, which fails a reporter
        that works.
        """
        self._targets()
        self.fixture.write(
            'tools/ci/report-fuzz-crash.sh',
            '#!/bin/bash\n'
            '[ ${#CRASHES[@]} -gt 0 ] && gh issue create --title crash\n')
        self.fixture.workflow('fuzz.yml', GOOD_NIGHTLY)
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_hash_inside_a_quoted_argument_is_not_a_comment(self):
        """Stripping trailing comments must not eat the command itself."""
        self._targets()
        self.fixture.workflow(
            'fuzz.yml',
            GOOD_NIGHTLY.replace(
                'tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"',
                'echo "see # below" && gh issue create --title crash'))
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_python_reporter_script_counts(self):
        """The reporter belongs in a script; the language is not the point.

        Both spellings a Python reporter reaches for: `gh` through
        subprocess as an argv list, where the sub-commands are
        separated by quotes and commas rather than spaces, and a
        client library's own call.
        """
        for body in (
                'import subprocess\n'
                "subprocess.run(['gh', 'issue', 'create', '--title', 'x'])\n",
                'from github import Github\n'
                "Github().get_repo(name).create_issue(title='crash')\n"):
            with self.subTest(body=body.splitlines()[0]):
                self.setUp()
                self._targets()
                self.fixture.write('tools/ci/report-fuzz-crash.py', body)
                self.fixture.workflow(
                    'fuzz.yml',
                    GOOD_NIGHTLY.replace('report-fuzz-crash.sh',
                                         'report-fuzz-crash.py'))
                self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_second_scheduled_lane_that_cannot_report_fails(self):
        """Every scheduled lane is held to this, not one of them.

        Nothing in a workflow file separates a silent crash campaign
        from a corpus-minimisation lane with nothing to say, and the
        permissive reading loses exactly the crash this criterion
        exists to surface. An `any()` over the lanes would pass the
        rest of this suite.
        """
        self._targets()
        self._reporter()
        self.fixture.workflow('coverage-fuzz.yml', GOOD_NIGHTLY)
        self.fixture.workflow(
            'fuzz-min.yml',
            "on:\n  schedule:\n    - cron: '0 5 * * *'\njobs:\n  min:\n"
            '    steps:\n      - run: cargo fuzz cmin $TARGET\n')
        result = self.assert_fail(self.check(has_workflows_dir=True),
                                  containing='cannot file an issue')
        self.assertIn('fuzz-min.yml', result['details'])
        self.assertNotIn('coverage-fuzz.yml', result['details'])


if __name__ == '__main__':
    unittest.main()
