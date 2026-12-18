#!/usr/bin/env python3

"""Tests for audit/checks/contribution.py.

Run with: python3 scripts/tests/test_contribution.py
"""

import importlib.util
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import contribution  # noqa: E402
from audit.github import (  # noqa: E402
    CompletedCommand, FakeGitHub, PROVENANCE_PAGE_CAP, PROVENANCE_PAGE_SIZE,
    pull_request_provenance_args,
)
from audit.repo import READ_MAX_BYTES, path_is_within  # noqa: E402
from tests.base import REPO_ROOT, CheckTestCase  # noqa: E402


MERGE_PROCESS_BLOCKS = contribution.MERGE_PROCESS_BLOCKS
MERGE_TEMPLATE = contribution.MERGE_TEMPLATE

#: The fixture repository CheckTestCase builds, as the provenance query
#: names it: the walk asks about repo.org and repo.name, and the check
#: compares every head repository against their join.
ORG = 'shakenfist'
NAME = 'testrepo'
BASE = f'{ORG}/{NAME}'

#: The scanner the fixture's Wave 0 step runs, and the configuration it
#: is pinned to: one path invoked as a command and one named as data,
#: which are the two kinds the step is read for.
SCANNER = 'tools/wave0-scan.sh'
SCANNER_CONFIG = '.gitleaks.toml'

#: How the copies run a scanner out of the base branch rather than out
#: of the branch under review, which is the form the step is written in
#: wherever one exists.
DEFAULT_COMMANDS = (f'bash <(git show origin/develop:{SCANNER})',)

#: One canonical block is at v2 so that a stale embedded copy of it can
#: be spelled v1, and a test cannot pass by comparing every block
#: against one global version.
NEWER_BLOCK = 'merge-process-triage'


def canonical_version(name):
    return 2 if name == NEWER_BLOCK else 1


def block_text(name, version=None, body=None):
    """A shared block as a repository embeds one: markers and wording."""
    return (
        f'<!-- shared-block: {name} '
        f'v{canonical_version(name) if version is None else version} -->\n'
        f'{body if body is not None else f"Wording for {name}."}\n'
        '<!-- shared-block-end -->\n'
    )


def wave0_step(table=None, commands=DEFAULT_COMMANDS, prose=None,
               heading='## Step 1 -- Wave 0: the deterministic scanners'):
    """A Wave 0 section, followed by the step that ends it.

    The trailing `##` heading is part of every case rather than of the
    ones about boundaries, because a section that runs to the end of
    the document would pass the table and command assertions while
    saying nothing about where the step stops.
    """
    body = [heading, '']
    if prose is not None:
        body += [prose, '']
    if table is not None:
        body += [table.rstrip('\n'), '']
    if commands:
        body += ['```sh', *commands, '```', '']
    body += ['## Step 2 -- read the diff', '', 'Then read it.', '']
    return '\n'.join(body)


def scanner_table(rows=None):
    """The table the step is recognised by, with its Tool column."""
    rows = [f'| Secrets | `{SCANNER}` | credentials in the diff |'] \
        if rows is None else rows
    return '\n'.join([
        '| Check | Tool | Looks for |',
        '|---|---|---|',
        *rows,
    ]) + '\n'


def provenance_answer(nodes, next_cursor=None, total=None):
    """One scripted page of the provenance query.

    `nodes` is a list of (number, head repository full name), where a
    None full name is what GitHub reports for a pull request whose fork
    has been deleted.
    """
    return CompletedCommand(stdout=json.dumps({
        'data': {'repository': {'pullRequests': {
            'totalCount': len(nodes) if total is None else total,
            'pageInfo': {
                'hasNextPage': next_cursor is not None,
                'endCursor': next_cursor,
            },
            'nodes': [
                {'number': number,
                 'headRepository': (
                     None if head is None else {'nameWithOwner': head})}
                for number, head in nodes
            ],
        }}},
    }))


def manage_issues():
    """Load audit-manage-issues.py, whose hyphen makes it unimportable."""
    path = os.path.join(REPO_ROOT, 'scripts', 'audit-manage-issues.py')
    spec = importlib.util.spec_from_file_location('audit_manage_issues', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RecordingOs:
    """os as contribution.py uses it, recording its own stat calls.

    `path` is the real module, so the existence tests inside
    Repo.exists() -- which stat a candidate to learn whether anything
    occupies it -- are not recorded. What is left is the check's own
    read of the executable bit, which must be reached only for a path
    that has already been found inside the clone.
    """

    def __init__(self):
        self.stat_paths = []
        self.path = os.path

    def stat(self, path):
        self.stat_paths.append(path)
        return os.stat(path)


class MergeProcessTest(CheckTestCase):
    check_class = contribution.MergeProcess

    def setUp(self):
        super().setUp()
        # A private canonical blocks directory, so these cases do not
        # depend on the real templates/shared-blocks/ wording.
        self.blocks_dir = self.tempdir()
        self.canonical = {}
        for name in MERGE_PROCESS_BLOCKS:
            self.canonical[name] = block_text(name)
            with open(os.path.join(self.blocks_dir, f'{name}.md'), 'w') as f:
                f.write(self.canonical[name])
        self.executable(SCANNER)

    def executable(self, relative, content='#!/bin/sh\nexit 0\n'):
        full = self.fixture.write(relative, content)
        os.chmod(full, 0o755)
        return full

    def blocks(self, variants=None):
        """Every required block, with named ones replaced or dropped.

        A variant of None drops that block, which is how a case says
        the document is missing one.
        """
        variants = variants or {}
        return '\n'.join(
            variants.get(name, self.canonical[name])
            for name in MERGE_PROCESS_BLOCKS
            if variants.get(name, self.canonical[name]) is not None
        )

    def document(self, blocks=None, wave0=None):
        blocks = self.blocks() if blocks is None else blocks
        step = wave0_step(table=scanner_table()) if wave0 is None else wave0
        return f'# Merging an external contribution\n\n{blocks}\n\n{step}'

    def provenance(self, pages, more_after_last=False, total=None):
        """A FakeGitHub answering one page of the walk per list in `pages`.

        Each page but the last promises the next, so the walk asks for
        exactly as many as are given. With more_after_last the final
        page promises one more and nothing answers it, which is the
        shape a walk that reaches its cap sees.
        """
        counted = sum(len(page) for page in pages) if total is None else total
        responses = {}
        for index, nodes in enumerate(pages):
            last = index == len(pages) - 1
            cursor = None if index == 0 else f'cursor{index}'
            following = (f'cursor{index + 1}'
                         if not last or more_after_last else None)
            responses[self.key(cursor)] = provenance_answer(
                nodes, next_cursor=following, total=counted)
        return FakeGitHub(responses)

    def key(self, cursor=None):
        """The FakeGitHub key for one page, built the way the walk builds it."""
        return ' '.join(pull_request_provenance_args(
            ORG, NAME, PROVENANCE_PAGE_SIZE, cursor))

    def forked(self):
        """A history whose second pull request came from somebody's fork."""
        return self.provenance([[(1, BASE), (2, 'alice/testrepo')]])

    def verdict(self, content=None, github=None):
        """Run the criterion over a fixture carrying `content`.

        None writes no MERGE-TEMPLATE.md at all, which is what
        write_all() means by it too.
        """
        self.fixture.write_all({MERGE_TEMPLATE: content})
        return self.check(check_args={'blocks_dir': self.blocks_dir},
                          github=self.forked() if github is None else github)

    # --- Applicability: provenance, decided in run() ---

    def test_a_history_with_no_fork_pull_request_is_not_applicable(self):
        result = self.verdict(
            github=self.provenance([[(1, BASE), (2, BASE)]]))
        self.assert_skip(
            result, containing='No pull request has ever come from a fork')

    def test_a_pull_request_with_no_head_repository_counts_as_a_fork(self):
        """A branch of the base repository always has a head repository.

        The shape is a contributor who deleted their fork, and reading
        it as base-branch work would report not_applicable and close
        this criterion's open issue.
        """
        check = contribution.MergeProcess(blocks_dir=self.blocks_dir)
        repo = self.repo(github=self.provenance([[(1, BASE), (9, None)]]))
        self.assertIsNone(check.applies(repo))
        result = check.run(repo)
        self.assert_fail(result, containing='pull request #9 came from')
        self.assertIn('a fork that has since been deleted', result['details'])

    def test_a_fork_under_the_base_repositorys_own_owner_counts(self):
        """Compared by full name: a fork can share the base's owner.

        The base-repository branch beside it in the same history is
        what shows the comparison is not simply "any head repository".
        """
        result = self.verdict(github=self.provenance(
            [[(1, BASE), (2, f'{ORG}/{NAME}-fork')]]))
        self.assert_fail(result, containing=f'came from {ORG}/{NAME}-fork')
        self.assertIn('pull request #2', result['details'])

    def test_a_provenance_query_that_does_not_answer_is_an_error(self):
        """Not a negative: not_applicable would close the issue."""
        shapes = {
            'non-zero exit': CompletedCommand(
                returncode=1, stderr='gh: Bad credentials (HTTP 401)'),
            'timeout': subprocess.TimeoutExpired(cmd='gh', timeout=30),
        }
        for what, response in shapes.items():
            with self.subTest(failure=what):
                self.fresh_fixture()
                self.executable(SCANNER)
                github = FakeGitHub({self.key(): response})
                failure = self.assert_tool_failure(
                    lambda: self.verdict(self.document(), github=github),
                    containing='Could not query GitHub for')
                self.assertNotIn('stopped after', str(failure))

    def test_a_walk_that_exhausts_the_page_cap_is_an_error(self):
        """And says so differently from a query that did not answer.

        A capped read and a failed query are both `error`, but only one
        of them is fixed by re-measuring the cap, so the message has to
        tell them apart.
        """
        github = self.provenance(
            [[(number, BASE)] for number in range(1, PROVENANCE_PAGE_CAP + 1)],
            more_after_last=True, total=9999)
        failure = self.assert_tool_failure(
            lambda: self.verdict(self.document(), github=github),
            containing=f'stopped after {PROVENANCE_PAGE_CAP} pages of '
                       f'{PROVENANCE_PAGE_SIZE}')
        self.assertIn('having read', str(failure))
        self.assertNotIn('Could not query GitHub for', str(failure))
        self.assertEqual(PROVENANCE_PAGE_CAP, len(github.calls))

    def test_a_history_read_to_its_end_just_under_the_cap_is_not_applicable(self):
        """The boundary case the cap's margin exists for.

        One page short of the cap and finished is an answer; one page
        further and unfinished is not.
        """
        github = self.provenance(
            [[(number, BASE)] for number in range(1, PROVENANCE_PAGE_CAP)])
        result = self.verdict(github=github)
        self.assert_skip(result, containing='No pull request has ever come')
        self.assertEqual(PROVENANCE_PAGE_CAP - 1, len(github.calls))

    def test_the_walk_stops_at_the_first_fork_pull_request(self):
        """The early exit, and the reason the walk is a generator.

        Pages beyond the first are promised and not scripted, so a
        consumer that drained the history would raise instead of
        reporting a verdict.
        """
        github = self.provenance([[(1, 'alice/testrepo')]],
                                 more_after_last=True, total=400)
        self.assert_pass(self.verdict(self.document(), github=github))
        self.assertEqual(1, len(github.calls))

    # --- The document ---

    def test_a_history_and_no_merge_template_fails(self):
        result = self.verdict()
        self.assert_fail(result, containing=f'no {MERGE_TEMPLATE}')
        self.assertIn('pull request #2 came from alice/testrepo',
                      result['details'])
        self.assertIn('templates/merge-process/README.md', result['details'])

    def test_a_document_that_cannot_be_read_fails_rather_than_being_absent(self):
        """Told the file is there, an audit that cannot read it has a finding.

        Each of these is a `fail` naming the document, and the absent
        case says something else entirely -- which is the distinction a
        verdict built on an unread file would lose.
        """
        for shape in ('directory', 'dangling link', 'over the read cap'):
            with self.subTest(shape=shape):
                self.fresh_fixture()
                self.executable(SCANNER)
                full = os.path.join(self.fixture.path, MERGE_TEMPLATE)
                if shape == 'directory':
                    os.makedirs(full)
                elif shape == 'dangling link':
                    os.symlink(os.path.join(self.fixture.path, 'gone.md'),
                               full)
                else:
                    self.fixture.write(
                        MERGE_TEMPLATE, 'x' * (READ_MAX_BYTES + 1))
                result = self.check(
                    check_args={'blocks_dir': self.blocks_dir},
                    github=self.forked())
                self.assert_fail(
                    result, containing=f'{MERGE_TEMPLATE} could not be read')
                self.assertNotIn(f'no {MERGE_TEMPLATE}', result['details'])

    def test_a_missing_block_names_the_block_and_the_file_to_copy(self):
        result = self.verdict(self.document(
            blocks=self.blocks({'merge-process-philosophy': None})))
        self.assert_fail(
            result, containing='missing shared block merge-process-philosophy')
        self.assertIn(
            'templates/shared-blocks/merge-process-philosophy.md',
            result['details'])

    def test_a_block_at_an_older_version_is_stale(self):
        result = self.verdict(self.document(blocks=self.blocks(
            {NEWER_BLOCK: block_text(NEWER_BLOCK, version=1)})))
        self.assert_fail(
            result,
            containing=f'shared block {NEWER_BLOCK} is stale (v1 embedded, '
                       f'v2 current')

    def test_a_block_at_the_current_version_with_altered_wording_has_drifted(self):
        result = self.verdict(self.document(blocks=self.blocks(
            {'merge-process-triage': block_text(
                'merge-process-triage', body='Reworded locally.')})))
        self.assert_fail(
            result,
            containing='shared block merge-process-triage has drifted from '
                       'the canonical wording')

    def test_a_block_embedded_twice_is_reported_once(self):
        name = 'merge-process-philosophy'
        result = self.verdict(self.document(blocks=self.blocks(
            {name: self.canonical[name] + '\n' + self.canonical[name]})))
        self.assert_fail(
            result, containing=f'shared block {name} is embedded 2 times')
        self.assertEqual(
            1, result['details'].count(f'shared block {name} is embedded'))

    def test_a_begin_marker_with_no_end_marker_is_reported(self):
        name = 'merge-process-philosophy'
        opened = self.canonical[name].replace(
            '<!-- shared-block-end -->\n', '')
        result = self.verdict(self.document(
            blocks=self.blocks({name: opened})))
        self.assert_fail(
            result,
            containing=f'shared block {name} has no <!-- shared-block-end '
                       f'--> marker of its own')

    def test_every_kind_of_block_failure_names_the_canonical_file(self):
        """A finding nobody can act on is a finding that stays open.

        The repository being told is not this one, so the fix is always
        a file in this one, named in the details.
        """
        name = 'merge-process-wave0-tooling'
        variants = {
            'missing': None,
            'stale': block_text(name, version=0),
            'drifted': block_text(name, body='Reworded locally.'),
        }
        for kind, variant in variants.items():
            with self.subTest(block=kind):
                self.fresh_fixture()
                self.executable(SCANNER)
                result = self.verdict(
                    self.document(blocks=self.blocks({name: variant})))
                self.assert_fail(
                    result,
                    containing=f'templates/shared-blocks/{name}.md')

    def test_a_complete_document_passes(self):
        result = self.assert_pass(self.verdict(self.document()))
        self.assertIn('carries the current shared blocks', result['details'])

    # --- The Wave 0 step ---

    def test_every_block_and_no_wave_0_heading_fails(self):
        """The failure the step is read for: the wording without the step."""
        result = self.verdict(
            f'# Merging an external contribution\n\n{self.blocks()}\n')
        self.assert_fail(result, containing=f'heading in {MERGE_TEMPLATE}')
        self.assertIn('Wave 0', result['details'])
        self.assertIn(
            'templates/shared-blocks/merge-process-wave0-tooling.md',
            result['details'])

    def test_two_headings_naming_wave_0_fail(self):
        result = self.verdict(self.document(
            wave0=wave0_step(table=scanner_table())
            + wave0_step(table=scanner_table())))
        self.assert_fail(result, containing='2 headings naming "Wave 0"')

    def test_a_wave_0_heading_that_no_longer_introduces_the_table_fails(self):
        """The anchor is there and delimits nothing, which is this repository's bug.

        A `fail` rather than an `error`: an `error` touches no issue,
        so it would let an adopter silence the criterion by breaking
        its own heading.
        """
        result = self.verdict(self.document(
            wave0=wave0_step(prose='The scanners are described elsewhere.')))
        self.assert_fail(
            result, containing='no longer introduces a "| Check | Tool | '
                               'Looks for |" table')

    def test_a_console_fence_is_not_read_as_commands(self):
        step = wave0_step(table=scanner_table(), commands=[])
        step = step.replace(
            '## Step 2', '```console\n$ tools/foo.py:12: error\n```\n\n## Step 2')
        self.assert_pass(self.verdict(self.document(wave0=step)))

    def test_a_four_column_scanner_table_is_not_the_scanner_table(self):
        table = ('| Check | Tool | Looks for | Notes |\n|---|---|---|---|\n'
                 f'| Secrets | `{SCANNER}` | x | y |\n')
        result = self.verdict(self.document(wave0=wave0_step(table=table)))
        self.assert_fail(result, containing='no longer introduces')

    def test_a_command_the_repository_does_not_have_fails(self):
        result = self.verdict(self.document(wave0=wave0_step(
            table=scanner_table(), commands=['tools/absent.sh'])))
        self.assert_fail(
            result,
            containing='the Wave 0 step runs tools/absent.sh, which is not '
                       'in this repository')

    def test_a_command_without_the_executable_bit_fails(self):
        self.fixture.write('tools/unarmed.sh', '#!/bin/sh\n')
        os.chmod(os.path.join(self.fixture.path, 'tools/unarmed.sh'), 0o644)
        result = self.verdict(self.document(wave0=wave0_step(
            table=scanner_table(), commands=['tools/unarmed.sh'])))
        self.assert_fail(
            result,
            containing='the Wave 0 step runs tools/unarmed.sh, which is not '
                       'executable')

    def test_a_command_that_is_a_directory_fails(self):
        """exists() admits a directory, so the regular-file test is separate."""
        os.makedirs(os.path.join(self.fixture.path, 'tools/scan.sh'))
        result = self.verdict(self.document(wave0=wave0_step(
            table=scanner_table(), commands=['tools/scan.sh'])))
        self.assert_fail(
            result,
            containing='the Wave 0 step runs tools/scan.sh, which is not a '
                       'regular file')

    def test_an_oversize_command_passes(self):
        """The regular-file test cannot be repo.isfile(), which reads a cap.

        A scanner larger than the read cap is a file the repository has
        and the audit will not open, and reporting it absent would be a
        false finding.
        """
        self.executable('tools/huge.sh', 'x' * (READ_MAX_BYTES + 1))
        self.assert_pass(self.verdict(self.document(wave0=wave0_step(
            table=scanner_table(), commands=['tools/huge.sh']))))

    def test_a_git_show_substitution_reads_the_path_and_not_the_ref(self):
        """`bash <(git show <ref>:<path>)` is the form the copies use."""
        recorder = RecordingOs()
        with mock.patch.object(contribution, 'os', recorder):
            self.assert_pass(self.verdict(self.document()))
        self.assertEqual([os.path.join(self.fixture.path, SCANNER)],
                         recorder.stat_paths)

    def test_a_git_show_substitution_naming_a_missing_file_fails(self):
        result = self.verdict(self.document(wave0=wave0_step(
            table=scanner_table(),
            commands=['bash <(git show origin/develop:tools/gone.sh)'])))
        self.assert_fail(
            result,
            containing='the Wave 0 step runs tools/gone.sh, which is not in '
                       'this repository')
        self.assertNotIn('origin/develop', result['details'])

    def test_a_command_the_criterion_cannot_classify_fails(self):
        """A token it cannot read is a tool it did not check."""
        result = self.verdict(self.document(wave0=wave0_step(
            table=scanner_table(), commands=['"$SCANNERS/run.sh" --all'])))
        self.assert_fail(
            result,
            containing='which is neither a program name nor a path in this '
                       'repository, so the criterion cannot check it')

    def test_a_program_on_the_operators_path_is_not_looked_for(self):
        """A bare word with no separator is not a file this repository has."""
        self.assert_pass(self.verdict(self.document(wave0=wave0_step(
            table=scanner_table(), commands=['gitleaks detect --no-banner']))))

    def test_a_data_path_in_the_tool_column_need_not_be_executable(self):
        """Configuration is read by the step rather than run by it."""
        self.fixture.write(SCANNER_CONFIG, 'title = "rules"\n')
        self.assert_pass(self.verdict(self.document(wave0=wave0_step(
            table=scanner_table([
                f'| Secrets | `{SCANNER}` | credentials in the diff |',
                f'| Rules | `{SCANNER_CONFIG}` | the pinned rule set |',
            ])))))

    def test_a_data_path_the_repository_does_not_have_fails(self):
        result = self.verdict(self.document(wave0=wave0_step(
            table=scanner_table([
                f'| Rules | `{SCANNER_CONFIG}` | the pinned rule set |']))))
        self.assert_fail(
            result,
            containing=f'the Wave 0 step names {SCANNER_CONFIG}, which is '
                       f'not in this repository')

    def test_an_oversize_data_path_is_not_reported_missing(self):
        """exists() has no read cap, which is why existence is asked of it."""
        self.fixture.write(SCANNER_CONFIG, 'x' * (READ_MAX_BYTES + 1))
        self.assert_pass(self.verdict(self.document(wave0=wave0_step(
            table=scanner_table([
                f'| Rules | `{SCANNER_CONFIG}` | the pinned rule set |'])))))

    def test_a_path_outside_the_tool_column_is_not_reported(self):
        """The other columns and the prose are about the contributor's branch.

        All three copies name the fork's own scanner configuration, the
        files a reviewer should watch for being added, and rule ids that
        are not paths at all. Reading them would report a repository
        missing files it is right not to have.
        """
        places = {
            'prose': wave0_step(
                prose='A branch adding its own `.gitleaks.toml` or '
                      '`tools/scan.sh` is the shape to look out for.',
                table=scanner_table()),
            'another column': wave0_step(table=scanner_table([
                f'| Secrets | `{SCANNER}` | `tools/not-here.sh` appearing |'])),
        }
        for where, step in places.items():
            with self.subTest(named_in=where):
                self.fresh_fixture()
                self.executable(SCANNER)
                self.assert_pass(self.verdict(self.document(wave0=step)))

    def test_a_padded_code_span_names_the_path_it_spells(self):
        """Whitespace inside a span is decoration, not part of the name."""
        result = self.verdict(self.document(wave0=wave0_step(
            table=scanner_table([
                f'| Secrets | `{SCANNER}` | credentials in the diff |',
                '| Rules | ` tools/padded.toml ` | the pinned rule set |',
            ]))))
        self.assert_fail(
            result,
            containing='the Wave 0 step names tools/padded.toml, which is '
                       'not in this repository')
        self.assertNotIn(' tools/padded.toml ', result['details'])

    def test_a_finding_about_an_awkward_path_renders_in_an_issue_body(self):
        """The details reach an issue body the bot signs.

        A backtick closes a code span early and lets the tail render as
        markdown, so what the criterion harvests out of somebody else's
        document has to survive defuse_item().
        """
        defuse_item = manage_issues().defuse_item
        result = self.verdict(self.document(wave0=wave0_step(
            table=scanner_table(), commands=['tools/`whoami`/scan.sh'])))
        self.assert_fail(result, containing='the criterion cannot check it')
        self.assertIn('`whoami`', result['details'])
        rendered = defuse_item(result['details'])
        self.assertIn(' '.join(result['details'].split()), rendered)
        self.assertTrue(rendered.startswith('`` ')
                        and rendered.endswith(' ``'), rendered)

    def test_a_path_leaving_the_clone_is_refused_rather_than_stat_ed(self):
        """Containment is inside exists(), and the stat never happens.

        A `..`, an absolute path and a symlink pointing out of the
        clone each name a real executable file on this machine, and the
        audit must report the repository as not having it rather than
        read whatever is there.
        """
        outside = os.path.join(self.tempdir(), 'outside.sh')
        with open(outside, 'w') as f:
            f.write('#!/bin/sh\nexit 0\n')
        os.chmod(outside, 0o755)
        os.symlink(outside, os.path.join(self.fixture.path, 'tools/link.sh'))
        escapes = {
            'relative': os.path.relpath(outside, self.fixture.path),
            'absolute': outside,
            'symlink': 'tools/link.sh',
        }
        for shape, command in escapes.items():
            with self.subTest(escape=shape):
                recorder = RecordingOs()
                with mock.patch.object(contribution, 'os', recorder):
                    result = self.verdict(self.document(wave0=wave0_step(
                        table=scanner_table(), commands=[command])))
                self.assert_fail(
                    result,
                    containing=f'the Wave 0 step runs {command}, which is '
                               f'not in this repository')
                self.assertEqual([], [
                    path for path in recorder.stat_paths
                    if not path_is_within(self.fixture.path, path)])
                self.assertEqual([], recorder.stat_paths,
                                 'a refused path reaches no stat at all')

    # --- The required-block list ---

    def test_every_required_block_has_a_canonical_copy(self):
        # A name in the list with no file under templates/shared-blocks
        # would report every repository as carrying an unknown block.
        for name in MERGE_PROCESS_BLOCKS:
            with self.subTest(block=name):
                self.assertTrue(os.path.exists(os.path.join(
                    REPO_ROOT, 'templates', 'shared-blocks', f'{name}.md')))

    def test_every_required_block_is_named_in_the_spec(self):
        # A block required here but absent from the spec page files a
        # fleet issue naming something that page never mentions.
        with open(os.path.join(
                REPO_ROOT, 'docs', 'audits', 'merge-process.md')) as f:
            spec = f.read()
        for name in MERGE_PROCESS_BLOCKS:
            with self.subTest(block=name):
                self.assertIn(name, spec)


if __name__ == '__main__':
    unittest.main()
