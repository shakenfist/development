#!/usr/bin/env python3

"""Tests for the audit package's seams: Check, Repo, the client, the registry.

Run with: python3 scripts/tests/test_audit_seams.py
"""

import ast
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.check import Check, ERROR, FAIL, NOT_APPLICABLE, PASS, ToolFailure, run_tool  # noqa: E402
from audit.github import (  # noqa: E402
    CompletedCommand, FakeGitHub, GhCli, PROVENANCE_PAGE_CAP,
    PROVENANCE_PAGE_SIZE, PULL_REQUEST_PROVENANCE_QUERY,
    RecordingGitHubClient, pull_request_provenance_args,
)
from audit.registry import run_all, run_check  # noqa: E402
from audit.repo import READ_MAX_BYTES, Repo  # noqa: E402
from tests.base import REPO_ROOT  # noqa: E402


class Sample(Check):
    """A check that reports whatever it is told to."""

    id = 'sample'
    spec = 'docs/audits/sample.md'
    issue_title = 'Consistency: sample'

    def __init__(self, outcome='ok', skip_reason=None):
        self.outcome = outcome
        self.skip_reason = skip_reason
        self.ran = False

    def applies(self, repo):
        return self.skip_reason

    def run(self, repo):
        self.ran = True
        if isinstance(self.outcome, Exception):
            raise self.outcome
        if self.outcome == 'ok':
            return self.ok('all good')
        return self.fail('not good', missing=['a thing'])


def fixture_repo(tmp, name='testrepo', **props):
    """A Repo over an empty directory with props supplied directly."""
    base = {
        'only_checks': [],
        'has_workflows_dir': False,
    }
    base.update(props)
    return Repo(tmp, name, 'shakenfist', github=FakeGitHub(), props=base)


class CheckResultTest(unittest.TestCase):
    def test_the_id_comes_from_the_class(self):
        self.assertEqual(Sample().ok('fine')['id'], 'sample')

    def test_key_order_matches_the_handwritten_dicts(self):
        """The JSON is a contract; key order is part of the diff."""
        result = Sample().fail('bad', missing=['x'])
        self.assertEqual(list(result), ['id', 'status', 'details', 'missing'])

    def test_the_three_constructors_set_their_statuses(self):
        check = Sample()
        self.assertEqual(check.ok('a')['status'], PASS)
        self.assertEqual(check.fail('b')['status'], FAIL)
        self.assertEqual(check.skip('c')['status'], NOT_APPLICABLE)

    def test_applies_defaults_to_running(self):
        class Bare(Check):
            id = 'bare'

            def run(self, repo):
                return self.ok('ran')

        self.assertIsNone(Bare().applies(None))

    def test_run_is_abstract(self):
        class Incomplete(Check):
            id = 'incomplete'

        with self.assertRaises(TypeError):
            Incomplete()


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = fixture_repo(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, content):
        full = os.path.join(self.tmp.name, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w') as f:
            f.write(content)

    def test_exists_and_read(self):
        self.write('AGENTS.md', 'hello\n')
        self.assertTrue(self.repo.exists('AGENTS.md'))
        self.assertEqual(self.repo.read('AGENTS.md'), 'hello\n')

    def test_a_missing_file_reads_as_none(self):
        self.assertFalse(self.repo.exists('nope.md'))
        self.assertIsNone(self.repo.read('nope.md'))

    def test_reads_are_cached(self):
        """Forty-one open() sites became one, so the cache has to hold."""
        self.write('AGENTS.md', 'first\n')
        self.assertEqual(self.repo.read('AGENTS.md'), 'first\n')
        self.write('AGENTS.md', 'second\n')
        self.assertEqual(self.repo.read('AGENTS.md'), 'first\n')

    def test_a_missing_file_is_cached_too(self):
        self.assertIsNone(self.repo.read('later.md'))
        self.write('later.md', 'now here\n')
        self.assertIsNone(self.repo.read('later.md'))

    def test_undecodable_bytes_do_not_raise(self):
        full = os.path.join(self.tmp.name, 'binary.md')
        with open(full, 'wb') as f:
            f.write(b'\xff\xfe not utf-8')
        self.assertIn('not utf-8', self.repo.read('binary.md'))

    def test_workflows_lists_yml_and_yaml_only(self):
        self.write('.github/workflows/ci.yml', 'on: push\n')
        self.write('.github/workflows/release.yaml', 'on: push\n')
        self.write('.github/workflows/notes.txt', 'ignore me\n')
        self.assertEqual(sorted(self.repo.workflows()),
                         ['ci.yml', 'release.yaml'])

    def test_workflows_is_empty_without_the_directory(self):
        self.assertEqual(self.repo.workflows(), [])

    def test_workflows_is_cached(self):
        self.assertEqual(self.repo.workflows(), [])
        self.write('.github/workflows/ci.yml', 'on: push\n')
        self.assertEqual(self.repo.workflows(), [])

    def test_workflow_reads_by_name(self):
        self.write('.github/workflows/ci.yml', 'on: push\n')
        self.assertEqual(self.repo.workflow('ci.yml'), 'on: push\n')

    def test_properties_are_detected_when_not_supplied(self):
        repo = Repo(self.tmp.name, 'development', 'shakenfist')
        self.assertTrue(repo.props['not_python'])
        self.assertIn('publishes no releases',
                      repo.props['default_branch_exception'])


class UnreadableVerdictTest(unittest.TestCase):
    """The verdict for a file the check was told is there and is not.

    `Repo.props` and `Repo.exists()` ask whether a name is occupied;
    `Repo.read()` asks whether the audit will read what occupies it.
    What sits in the gap between the two questions used to be reported
    with the same `skip()` as the absent case, which states the
    opposite of what is true and closes the criterion's open issue on
    the strength of it.

    Which shapes are in that gap is asserted here rather than assumed,
    because the issue that asked for this listed two that are not: a
    dangling symlink and a symlink out of the checkout are absent to
    `exists_within()` as well, since it resolves and follows, so such
    a repository skips at the first gate and never reaches the read.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = fixture_repo(self.tmp.name)
        self.check = Sample()

    def path(self, *parts):
        return os.path.join(self.tmp.name, *parts)

    def test_each_unreadable_shape_is_a_finding_against_the_repository(self):
        """One case per shape the properties call present and read refuses.

        Each is built as a real file in a real directory rather than
        faked, because the point is a disagreement between two readers
        of the filesystem, and a stubbed read cannot disagree with
        anything. The `exists()` assertion in the loop is half the
        test: a shape the properties also call absent is one the read
        is never reached for, and asserting on the verdict alone would
        not notice the difference.
        """
        shapes = {}

        os.mkdir(self.path('a-directory.toml'))
        shapes['a directory'] = 'a-directory.toml'

        with open(self.path('oversize.toml'), 'w') as f:
            f.write('x' * (READ_MAX_BYTES + 1))
        shapes['a file over the read cap'] = 'oversize.toml'

        # Mode 0 denies every user but root, which ignores the
        # permission bits entirely: as root the open succeeds, read()
        # returns the content, and this shape asserts the opposite of
        # what the filesystem does. The directory and over-cap shapes
        # below hold for any user, so the suite still covers the
        # disagreement when this one is left out.
        if not (hasattr(os, 'geteuid') and os.geteuid() == 0):
            with open(self.path('unopenable.toml'), 'w') as f:
                f.write('[package]\n')
            os.chmod(self.path('unopenable.toml'), 0)
            shapes['a file that cannot be opened'] = 'unopenable.toml'

        os.mkdir(self.path('inside'))
        os.symlink(self.path('a-directory.toml'),
                   self.path('inside', 'link.toml'))
        shapes['a symlink inside the checkout to one of them'] = (
            'inside/link.toml')

        for name, rel in shapes.items():
            with self.subTest(shape=name):
                self.assertTrue(self.repo.exists(rel), name)
                self.assertIsNone(self.repo.read(rel), name)
                result = self.check.unreadable(self.repo, rel)
                self.assertEqual(result['status'], FAIL)
                self.assertIn(rel, result['details'])
                self.assertIn('is there but is not a file the audit can '
                              'read', result['details'])

    def test_it_is_a_verdict_and_not_an_audit_error(self):
        """Which is the decision behind this helper, so it is pinned.

        development#472 asked for `error` via ToolFailure. A
        non-transient tool failure fails the whole audit leg
        (`scripts/audit-raised.py`), which holds back the compliance
        page for the fleet, so raising here would let any audited
        repository do that by committing a directory called
        `pyproject.toml`. test_containment.py forbids exactly that,
        and a verdict is available because the unreadable file is the
        audited repository's own content rather than an outage on
        ours.
        """
        os.mkdir(self.path('Cargo.toml'))
        result = self.check.unreadable(self.repo, 'Cargo.toml')
        self.assertEqual(result['status'], FAIL)
        self.assertNotEqual(result['status'], ERROR)
        self.assertNotEqual(result['status'], NOT_APPLICABLE)
        self.assertNotIn('tool_failure', result)

    def test_it_does_not_claim_a_path_is_there_without_looking(self):
        """The claim "{path} is there" is checked, not asserted.

        It rests on the caller having gated on the same name it reads,
        and the two Rust manifest sites did not: they chose between
        `Cargo.toml` and `src/Cargo.toml` by which one `read()` would
        return, so a root `Cargo.toml` occupied by a directory sent
        them to `src/Cargo.toml` -- absent -- and the verdict asserted
        the presence of a path that was not there, in an issue filed
        against that repository. rust_root_manifest() fixes the
        selection; this refuses the false sentence whatever a future
        caller does.

        Still a `fail`: `error` fails the whole leg and
        `not_applicable` closes the issue, so the honest thing is to
        reach a verdict and say in it that the audit, not the
        repository, is the one with the problem.
        """
        result = self.check.unreadable(self.repo, 'nowhere.toml')
        self.assertEqual(result['status'], FAIL)
        self.assertIn('nowhere.toml', result['details'])
        self.assertIn('it is not there at all', result['details'])
        self.assertIn('an audit bug', result['details'])
        self.assertNotIn('is there but', result['details'])

    def test_a_name_occupied_by_a_link_out_is_reported_as_occupied(self):
        """A dangling or escaping link takes the name without existing.

        No gate sends a criterion here for one -- the properties call
        both absent, which the test below asserts -- so this is about
        what the helper says if one arrives anyway. The name is taken,
        so "is there but is not a file the audit can read" is the true
        sentence and `os.path.lexists` rather than `Repo.exists` is
        what distinguishes it from a name that is free.
        """
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        outside = os.path.join(elsewhere.name, 'escapee.toml')
        with open(outside, 'w') as f:
            f.write('[package]\n')
        os.symlink(self.path('nowhere.toml'), self.path('dangling.toml'))
        os.symlink(outside, self.path('escaping.toml'))

        for rel in ('dangling.toml', 'escaping.toml'):
            with self.subTest(shape=rel):
                self.assertFalse(self.repo.exists(rel))
                result = self.check.unreadable(self.repo, rel)
                self.assertEqual(result['status'], FAIL)
                self.assertIn('is there but is not a file the audit can '
                              'read', result['details'])

    def test_a_shape_the_properties_also_call_absent_never_gets_here(self):
        """Why the gap is narrower than the issue asking for this said.

        `exists_within()` resolves and follows symlinks, so a dangling
        link and a link that leaves the checkout are absent to the
        properties as well. A repository shaped that way skips at the
        criterion's first gate, correctly, and the read is never
        reached.
        """
        # The escape target gets a temporary directory of its own
        # rather than a fixed name beside this test's: writing
        # `<tmp>/../escapee.toml` puts a predictably named file in
        # whatever TMPDIR points at, where a concurrent run of this
        # suite collides with it and a leftover from a crashed run is
        # what the next run's open() truncates.
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        outside = os.path.join(elsewhere.name, 'escapee.toml')
        with open(outside, 'w') as f:
            f.write('[package]\n')

        os.symlink(self.path('nowhere.toml'), self.path('dangling.toml'))
        os.symlink(outside, self.path('escaping.toml'))

        for rel in ('dangling.toml', 'escaping.toml'):
            with self.subTest(shape=rel):
                self.assertFalse(self.repo.exists(rel))
                self.assertIsNone(self.repo.read(rel))


class DeclaredReadsAreGuardedTest(unittest.TestCase):
    """No criterion may answer `not_applicable` for a file it cannot read.

    The shape is `content = repo.read(path)` followed by
    `if content is None: return self.skip(...)`, and six sites were
    written that way, one in each of six criteria. Where the presence
    of the file has already been established -- by a `Repo.props`
    entry or by `applies()` -- that branch is reached only when the
    file is there and unreadable, so `not_applicable` is a false
    statement about the repository and `self.unreadable(repo, path)`
    is what the site wants instead.

    Asserted over the source because the mistake is local and
    plausible at every new read: the two-line form looks like
    defensive coding, and nothing about it says that the caller had
    already asked whether the file was there.

    A lint rather than a proof. It matches the adjacent two-line form
    specifically: an `ast.Assign` of a one-argument `repo.read()` to a
    single name, immediately followed by an `if <name> is None` whose
    only statement returns `self.skip(...)`. A walrus, a tuple target,
    an intervening statement and a multi-statement body all pass it,
    so a new spelling of the mistake is still the reviewer's to catch.
    That is the right scope for it: it refuses the form which was
    actually written six times, in the module where it was written,
    without claiming to recognise the mistake in general. Four sites
    in the tree match today and all four are ALLOWED.
    """

    #: The reads allowed to keep answering `not_applicable`, and the
    #: two reasons they are honest.
    #:
    #: docs_content.py's two reads of README.md (readme-structure and
    #: its link rule) are the first: nothing established the file's
    #: presence before them, so "no such file" is the honest reading
    #: of a `None` and there is no second question to disagree with.
    #:
    #: The two reads of the plan index -- plan_audit_phase.py's and
    #: plan_blocks.py's -- are the second, and it is not that: both
    #: criteria gate on the index. They are honest because
    #: `plan_index_unreadable_detail(repo)` above each has already
    #: failed for an index that is there and unreadable, so by the
    #: read the only `None` left is the absent one. That is also why
    #: `plan_blocks.py` is on this list rather than keeping its own
    #: `unreadable_file_detail` call: the wrapper is what makes the
    #: two criteria say the same thing about a `docs/plans` that is a
    #: link out of the clone.
    ALLOWED = {
        ('docs_content.py', "'README.md'"),
        ('plan_audit_phase.py', 'PLAN_INDEX_PATH'),
        ('plan_blocks.py', 'PLAN_INDEX_PATH'),
    }

    @staticmethod
    def _read_target(node):
        """The argument of a `repo.read(...)`/`repo.read_blob(...)` call."""
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            return None
        target, value = node.targets[0], node.value
        if not isinstance(target, ast.Name) or not isinstance(value, ast.Call):
            return None
        func = value.func
        if (isinstance(func, ast.Attribute)
                and func.attr in ('read', 'read_blob')
                and isinstance(func.value, ast.Name)
                and func.value.id == 'repo'
                and len(value.args) == 1):
            return target.id, ast.unparse(value.args[0])
        return None

    @staticmethod
    def _skips_on_none(node, name):
        """Is this `if <name> is None: return self.skip(...)`?"""
        if not isinstance(node, ast.If) or len(node.body) != 1:
            return False
        test = node.test
        if not (isinstance(test, ast.Compare)
                and isinstance(test.left, ast.Name)
                and test.left.id == name
                and len(test.ops) == 1
                and isinstance(test.ops[0], ast.Is)
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value is None):
            return False
        returned = node.body[0]
        return (isinstance(returned, ast.Return)
                and isinstance(returned.value, ast.Call)
                and isinstance(returned.value.func, ast.Attribute)
                and returned.value.func.attr == 'skip'
                and isinstance(returned.value.func.value, ast.Name)
                and returned.value.func.value.id == 'self')

    def test_no_check_skips_a_file_it_could_not_read(self):
        checks = os.path.join(
            REPO_ROOT, 'scripts', 'audit', 'checks')
        found = []
        for name in sorted(os.listdir(checks)):
            if not name.endswith('.py'):
                continue
            with open(os.path.join(checks, name), encoding='utf-8') as f:
                tree = ast.parse(f.read(), filename=name)
            for node in ast.walk(tree):
                body = getattr(node, 'body', None)
                if not isinstance(body, list):
                    continue
                for first, second in zip(body, body[1:]):
                    read = self._read_target(first)
                    if not read:
                        continue
                    variable, path = read
                    if not self._skips_on_none(second, variable):
                        continue
                    if (name, path) in self.ALLOWED:
                        continue
                    found.append(f'{name}:{second.lineno}: reads {path} and '
                                 f'reports not_applicable when it cannot')
        self.assertEqual(
            found, [],
            'use Check.unreadable() for a file whose presence the '
            'criterion has already established:\n  ' + '\n  '.join(found))


class GitHubClientTest(unittest.TestCase):
    def test_api_builds_the_gh_argument_list(self):
        seen = []

        class Recorder(GhCli):
            def run(self, args, timeout=30):
                seen.append((list(args), timeout))
                return CompletedCommand()

        Recorder().api('repos/shakenfist/ryll', jq='.default_branch')
        self.assertEqual(
            seen[0][0],
            ['api', 'repos/shakenfist/ryll', '--jq', '.default_branch'])

    def test_api_omits_the_jq_flag_when_there_is_no_expression(self):
        seen = []

        class Recorder(GhCli):
            def run(self, args, timeout=30):
                seen.append(list(args))
                return CompletedCommand()

        Recorder().api('repos/shakenfist/ryll/rules/branches/main')
        self.assertEqual(
            seen[0], ['api', 'repos/shakenfist/ryll/rules/branches/main'])

    def test_a_scripted_response_comes_back(self):
        client = FakeGitHub({
            'api repos/shakenfist/ryll --jq .default_branch':
                CompletedCommand(stdout='develop\n'),
        })
        result = client.api('repos/shakenfist/ryll', jq='.default_branch')
        self.assertEqual(result.stdout.strip(), 'develop')

    def test_an_unscripted_call_fails_loudly_rather_than_passing(self):
        """A forgotten stub must not read as a healthy repository."""
        result = FakeGitHub().api('repos/shakenfist/ryll')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no response for', result.stderr)

    def test_a_scripted_exception_is_raised(self):
        client = FakeGitHub({
            'api repos/shakenfist/ryll':
                subprocess.TimeoutExpired(cmd='gh', timeout=30),
        })
        with self.assertRaises(subprocess.TimeoutExpired):
            client.api('repos/shakenfist/ryll')

    def test_calls_are_recorded_for_assertions(self):
        client = FakeGitHub()
        client.api('repos/shakenfist/ryll', jq='.private')
        self.assertEqual(
            client.calls, ['api repos/shakenfist/ryll --jq .private'])

    def test_recording_then_replaying_gives_the_same_answer(self):
        inner = FakeGitHub({
            'api repos/shakenfist/ryll': CompletedCommand(stdout='yes'),
        })
        recorder = RecordingGitHubClient(inner=inner)
        first = recorder.api('repos/shakenfist/ryll')

        replay = RecordingGitHubClient(transcript=recorder.transcript)
        second = replay.api('repos/shakenfist/ryll')

        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(second.returncode, 0)

    def test_replaying_something_unrecorded_does_not_reach_the_network(self):
        replay = RecordingGitHubClient(transcript={})
        result = replay.api('repos/shakenfist/instar')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not recorded', result.stderr)


class AnswerTest(unittest.TestCase):
    """GitHubClient.answer(): a call whose every failure is GitHub not answering."""

    def test_an_answer_comes_back(self):
        client = FakeGitHub({'api repos/x --jq .y': CompletedCommand(stdout='z\n')})
        self.assertEqual(client.api_answer('repos/x', 'y', jq='.y').stdout, 'z\n')

    def test_a_non_zero_exit_raises_naming_what_was_asked(self):
        client = FakeGitHub({'api repos/x': CompletedCommand(
            returncode=1, stderr='gh: Bad credentials (HTTP 401)\n')})
        with self.assertRaises(ToolFailure) as caught:
            client.api_answer('repos/x', 'the thing')
        self.assertEqual(str(caught.exception),
                         'Could not query GitHub for the thing: gh: Bad credentials (HTTP 401)')

    def test_a_multi_line_reason_is_folded_onto_one_line(self):
        # The message is a details string, which renders in a table
        # cell, and gh's advice on a missing login runs to two lines.
        client = FakeGitHub({'api repos/x': CompletedCommand(
            returncode=4, stderr='To get started, run:  gh auth login\nOr set GH_TOKEN.\n')})
        with self.assertRaises(ToolFailure) as caught:
            client.api_answer('repos/x', 'the thing')
        self.assertEqual(str(caught.exception), 'Could not query GitHub for the thing: '
                         'To get started, run: gh auth login Or set GH_TOKEN.')

    def test_a_silent_failure_still_says_something(self):
        client = FakeGitHub({'api repos/x': CompletedCommand(returncode=1, stderr='  \n')})
        with self.assertRaises(ToolFailure) as caught:
            client.api_answer('repos/x', 'the thing')
        self.assertIn('no error reported', str(caught.exception))

    def test_a_timeout_and_a_missing_gh_raise(self):
        for raised, said in ((subprocess.TimeoutExpired('gh', 30), 'timed out after 30 seconds'),
                             (FileNotFoundError('gh'), 'gh')):
            with self.subTest(raised=type(raised).__name__):
                client = FakeGitHub({'repo list x': raised})
                with self.assertRaises(ToolFailure) as caught:
                    client.answer(['repo', 'list', 'x'], 'the listing')
                self.assertIn(said, str(caught.exception))
                self.assertIs(caught.exception.__cause__, raised)


class ProvenanceWalkTest(unittest.TestCase):
    """pull_request_head_repositories(): the one paged read in the seam.

    Nothing in the API filters pull requests by their head repository,
    so the only way to learn whether a repository has ever taken work
    from a fork is to walk its history. The cursor loop, the page cap
    and the query live in the client so that the criterion asking has
    one way to talk to `gh`, and so that these cases exist at all:
    against a check they would be reachable only through a fixture
    repository.
    """

    ORG = 'shakenfist'
    NAME = 'ryll'

    def key(self, cursor=None, page_size=2):
        """The FakeGitHub key for one page, built the way the walk builds it."""
        return ' '.join(
            pull_request_provenance_args(self.ORG, self.NAME, page_size, cursor))

    @staticmethod
    def page(nodes, next_cursor=None, total=None):
        """One scripted answer: nodes, and a cursor if another page follows."""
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

    def walk(self, client, page_cap=4, page_size=2):
        return list(client.pull_request_head_repositories(
            self.ORG, self.NAME, 'the history', page_cap=page_cap,
            page_size=page_size))

    def test_the_first_page_asks_from_the_beginning(self):
        """No `after` at all, which GraphQL reads as the start of the list."""
        self.assertNotIn('after=', self.key())
        self.assertIn('after=CURSOR1', self.key(cursor='CURSOR1'))

    def test_the_query_selects_the_head_repository_by_full_name(self):
        # headRepositoryOwner cannot tell a fork under the base
        # repository's own owner from the base repository.
        self.assertIn('nameWithOwner', PULL_REQUEST_PROVENANCE_QUERY)
        self.assertNotIn('headRepositoryOwner', PULL_REQUEST_PROVENANCE_QUERY)

    def test_one_page_comes_back_as_numbers_and_full_names(self):
        client = FakeGitHub({
            self.key(): self.page([(1, 'shakenfist/ryll'), (2, 'alice/ryll')]),
        })
        self.assertEqual(
            self.walk(client),
            [(1, 'shakenfist/ryll'), (2, 'alice/ryll')])

    def test_a_deleted_fork_comes_back_as_no_head_repository(self):
        client = FakeGitHub({self.key(): self.page([(7, None)])})
        self.assertEqual(self.walk(client), [(7, None)])

    def test_the_cursor_of_one_page_asks_for_the_next(self):
        client = FakeGitHub({
            self.key(): self.page([(1, 'shakenfist/ryll')], next_cursor='c1',
                                  total=3),
            self.key(cursor='c1'): self.page([(2, 'shakenfist/ryll')],
                                             next_cursor='c2', total=3),
            self.key(cursor='c2'): self.page([(3, 'bob/ryll')], total=3),
        })
        self.assertEqual(
            [number for number, _head in self.walk(client)], [1, 2, 3])
        self.assertEqual(len(client.calls), 3)

    def test_a_walk_that_reaches_the_cap_raises_rather_than_looping(self):
        """An unfinished read is not a negative, and a negative closes issues."""
        client = FakeGitHub({
            self.key(): self.page([(1, 'shakenfist/ryll')], next_cursor='c1',
                                  total=9),
            self.key(cursor='c1'): self.page([(2, 'shakenfist/ryll')],
                                             next_cursor='c1', total=9),
        })
        with self.assertRaises(ToolFailure) as caught:
            self.walk(client, page_cap=2)
        self.assertEqual(
            str(caught.exception),
            'Could not read all of the history: stopped after 2 pages of 2, '
            'having read 2 of 9 pull requests')
        self.assertEqual(len(client.calls), 2)

    def test_a_capped_walk_reads_differently_from_a_query_that_failed(self):
        failed = FakeGitHub({self.key(): CompletedCommand(
            returncode=1, stderr='gh: Bad credentials (HTTP 401)')})
        with self.assertRaises(ToolFailure) as caught:
            self.walk(failed)
        self.assertIn('Could not query GitHub for the history',
                      str(caught.exception))
        self.assertNotIn('stopped after', str(caught.exception))

    def test_an_answer_that_is_not_json_raises(self):
        client = FakeGitHub({self.key(): CompletedCommand(stdout='not json')})
        with self.assertRaises(ToolFailure) as caught:
            self.walk(client)
        self.assertIn('was not JSON', str(caught.exception))

    def test_an_answer_carrying_no_page_raises(self):
        client = FakeGitHub({
            self.key(): CompletedCommand(stdout='{"data": {"repository": null}}'),
        })
        with self.assertRaises(ToolFailure) as caught:
            self.walk(client)
        self.assertIn('carried no pull request page', str(caught.exception))

    def test_a_page_missing_its_count_or_its_nodes_raises(self):
        for page in ('{"totalCount": 1, "pageInfo": {}}',
                     '{"pageInfo": {}, "nodes": []}',
                     '{"totalCount": 1, "nodes": []}'):
            with self.subTest(page=page):
                client = FakeGitHub({self.key(): CompletedCommand(
                    stdout='{"data": {"repository": {"pullRequests": '
                           + page + '}}}')})
                with self.assertRaises(ToolFailure) as caught:
                    self.walk(client)
                self.assertIn('missing its', str(caught.exception))

    def test_a_pull_request_without_a_number_raises(self):
        client = FakeGitHub({self.key(): CompletedCommand(stdout=json.dumps(
            {'data': {'repository': {'pullRequests': {
                'totalCount': 1,
                'pageInfo': {'hasNextPage': False, 'endCursor': None},
                'nodes': [{'headRepository': None}]}}}}))})
        with self.assertRaises(ToolFailure) as caught:
            self.walk(client)
        self.assertIn('without a number', str(caught.exception))

    def test_a_promised_page_with_no_cursor_raises_rather_than_stopping(self):
        """Silently stopping here would report a short history as the whole one."""
        client = FakeGitHub({self.key(): CompletedCommand(stdout=json.dumps(
            {'data': {'repository': {'pullRequests': {
                'totalCount': 9,
                'pageInfo': {'hasNextPage': True, 'endCursor': None},
                'nodes': []}}}}))})
        with self.assertRaises(ToolFailure) as caught:
            self.walk(client)
        self.assertIn('no cursor to ask for it', str(caught.exception))

    def test_an_unscripted_page_raises_instead_of_reading_as_the_end(self):
        client = FakeGitHub({
            self.key(): self.page([(1, 'shakenfist/ryll')], next_cursor='c1',
                                  total=4),
        })
        with self.assertRaises(ToolFailure) as caught:
            self.walk(client)
        self.assertIn('no response for', str(caught.exception))

    def test_the_cap_leaves_room_for_the_longest_history_that_cannot_stop(self):
        # A repository with no fork pull request answers "none" only by
        # reading to the end, and the longest such history in the fleet
        # is 457 pull requests. The margin is what keeps growth from
        # turning a verdict into an error without anybody deciding.
        self.assertGreater(
            PROVENANCE_PAGE_CAP * PROVENANCE_PAGE_SIZE, 2 * 457)


class RunToolTest(unittest.TestCase):
    """run_tool(): a subprocess that never answered raises; one that did returns."""

    def test_a_non_zero_exit_is_returned_not_raised(self):
        # Only the caller knows which statuses are answers.
        result = run_tool([sys.executable, '-c', 'import sys; sys.exit(1)'], 'the tool', timeout=30)
        self.assertEqual(result.returncode, 1)

    def test_a_timeout_raises(self):
        with self.assertRaises(ToolFailure) as caught:
            run_tool([sys.executable, '-c', 'import time; time.sleep(5)'], 'the tool', timeout=0.1)
        self.assertEqual(str(caught.exception), 'the tool timed out after 0.1 seconds')

    def test_a_missing_binary_raises(self):
        with self.assertRaises(ToolFailure) as caught:
            run_tool(['/nonexistent/binary'], 'the tool', timeout=30)
        self.assertIn('the tool could not run', str(caught.exception))

    def test_an_unusable_working_directory_raises(self):
        with self.assertRaises(ToolFailure):
            run_tool([sys.executable, '-c', 'pass'], 'the tool', timeout=30, cwd='/nonexistent/dir')


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = fixture_repo(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_check_that_applies_runs(self):
        check = Sample()
        result = run_check(check, self.repo)
        self.assertTrue(check.ran)
        self.assertEqual(result['status'], PASS)

    def test_a_check_that_does_not_apply_is_never_run(self):
        """The whole reason applies() is separate from run()."""
        check = Sample(skip_reason='No pyproject.toml')
        result = run_check(check, self.repo)
        self.assertFalse(check.ran)
        self.assertEqual(result['status'], NOT_APPLICABLE)
        self.assertEqual(result['details'], 'No pyproject.toml')
        self.assertEqual(result['id'], 'sample')

    def test_a_tool_failure_is_an_error_saying_what_could_not_be_asked(self):
        with contextlib.redirect_stderr(io.StringIO()):
            result = run_check(Sample(outcome=ToolFailure('Could not query GitHub for x: HTTP 502')),
                               self.repo)
        self.assertEqual(result['status'], ERROR)
        self.assertTrue(result['tool_failure'])
        self.assertEqual(
            result['details'],
            'Could not query GitHub for x: HTTP 502. The audit could not measure this '
            'criterion, so this is not a finding about testrepo.')

    def test_a_message_that_ends_in_a_stop_gets_no_second_one(self):
        # gh's stderr usually ends in one, and the details are a table
        # cell on the compliance page. An ellipsis is left alone rather
        # than trimmed and stopped again.
        for message, expected in (
                ('Could not query GitHub for x: Or set GH_TOKEN.', 'Or set GH_TOKEN. The audit'),
                ('scope-orphans failed: usage: ...', 'usage: ... The audit')):
            with self.subTest(message=message):
                with contextlib.redirect_stderr(io.StringIO()):
                    result = run_check(Sample(outcome=ToolFailure(message)), self.repo)
                self.assertIn(expected, result['details'])
                self.assertNotIn('..', result['details'].replace('...', ''))

    def test_a_bug_whose_message_ends_in_a_stop_gets_no_second_one(self):
        with contextlib.redirect_stderr(io.StringIO()):
            result = run_check(Sample(outcome=ValueError('No such file.')), self.repo)
        self.assertIn('ValueError: No such file. This is a bug', result['details'])

    def test_any_other_exception_is_an_error_blaming_the_audit(self):
        with contextlib.redirect_stderr(io.StringIO()):
            result = run_check(Sample(outcome=KeyError('k')), self.repo)
        self.assertEqual(result['status'], ERROR)
        self.assertNotIn('tool_failure', result)
        self.assertIn('This is a bug in the audit', result['details'])

    def test_run_all_summarises(self):
        document = run_all(
            self.repo,
            checks=[Sample(), Sample(outcome='bad'),
                    Sample(skip_reason='n/a')],
        )
        self.assertEqual(document['repo'], 'testrepo')
        self.assertEqual(document['org'], 'shakenfist')
        self.assertEqual(document['summary'],
                         {'total': 3, 'pass': 1, 'fail': 1,
                          'not_applicable': 1, 'error': 0})

    def test_a_scoped_repository_skips_without_running(self):
        """Scoping must not pay for the check it is skipping.

        Several checks reach the network, and on a private repository
        those calls fail for reasons that say nothing about
        compliance.
        """
        repo = fixture_repo(self.tmp.name, name='private-ci',
                            only_checks=['sfui-vendor'])
        skipped = Sample()
        document = run_all(repo, checks=[skipped])

        self.assertFalse(skipped.ran)
        self.assertEqual(document['checks'][0]['status'], NOT_APPLICABLE)
        self.assertEqual(document['checks'][0]['details'],
                         'private-ci is audited for sfui-vendor only')

    def test_a_scoped_repository_still_reports_every_check(self):
        """A check missing from the JSON renders as "unknown"."""
        repo = fixture_repo(self.tmp.name, name='private-ci',
                            only_checks=['nothing-matches'])
        document = run_all(repo, checks=[Sample()])
        self.assertEqual(document['summary']['total'], 1)
        self.assertEqual(document['summary']['not_applicable'], 1)

    def test_the_timestamp_is_present_and_utc(self):
        document = run_all(self.repo, checks=[])
        self.assertIn('+00:00', document['timestamp'])


if __name__ == '__main__':
    unittest.main()
