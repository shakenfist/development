"""Shared machinery for the check tests.

Before this existed each test class built its own temporary directory,
its own `_repo` helper and its own `_check` wrapper: about forty
near-identical helpers over a hundred and seven temporary-directory
sites. The duplication was not the worst of it -- the variation was.
Two classes testing the same criterion could disagree about what a
fixture repository looks like, and neither would fail.
"""

import os
import re
import subprocess
import tempfile
import unittest

from audit.check import ToolFailure
from audit.github import FakeGitHub
from audit.repo import READ_MAX_BYTES, Repo

#: This repository, for the tests that check a criterion against the
#: specification page or the canonical template it is supposed to agree
#: with. Shared because every suite that does so would otherwise
#: recompute the walk up from wherever it happens to sit, and get it
#: wrong the first time it moved.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))


def repo_file(*parts):
    """The bytes of a file in this repository.

    The deployment tests compare a copy this repository runs against
    the template it was copied from, so they read the real tree rather
    than a fixture. Shared for the same reason REPO_ROOT is: each of
    them otherwise carries its own walk up out of scripts/tests/, and
    the second copy of that chain is the one a move leaves behind.
    """
    with open(os.path.join(REPO_ROOT, *parts), 'rb') as f:
        return f.read()


class RefNotFound(AssertionError):
    """No such `uses:` reference in the text.

    An AssertionError subclass so that a suite which has not heard of
    it still fails, and a distinct type so that
    `assertRaises(RefNotFound)` cannot be satisfied by an unrelated
    assertion failing inside the call.
    """


#: One `uses:` clause for a named action, as a %-format template: the
#: action goes in escaped, so `_uses_re()` is the only way to use it.
#: Anchored to the start of a line and admitting only whitespace and an
#: optional list dash before `uses:`, which is what keeps it off a
#: commented-out step -- `templates/release-automation-rust/release.yml`
#: has one, and matching it would mean mutating a comment and passing.
#:
#: The ref ends at whitespace or a quote, not at a `#`, which agrees
#: with `audit.text.workflows.STEP_USES_RE`: in YAML a comment starts
#: only at a `#` after whitespace, so `owner/action@v1#x` is one value
#: and `test_release.py` pins that reading. Trailing whitespace is
#: allowed after the clause, and the quotes are permitted
#: independently on each side rather than matched, because a shipped
#: workflow that got that wrong would fail `actionlint` long before a
#: test read it.
_USES_TEMPLATE = (
    r'(?m)^[ \t]*(?:-[ \t]+)?uses:[ \t]*'
    r'[\'"]?(?P<ref>%s@[^\s\'"]+)[\'"]?'
    r'(?:[ \t]+#.*)?[ \t]*$'
)


def _uses_re(action):
    return re.compile(_USES_TEMPLATE % re.escape(action))


def _uses_match(text, action):
    """The first match for `action`, or RefNotFound.

    First, not only: a file may use one action in two jobs. Every
    caller today mutates a reference that appears once, and
    `test_release_rust.py` pairs this with `in_job()`, which searches
    from a job's own start -- so a second, differing clause earlier in
    the file would hand `in_job()` a string it cannot find and raise
    `ValueError` rather than failing an assertion. If a caller ever
    needs a particular one, give this a scope argument rather than
    reaching for `str.index`.
    """
    found = _uses_re(action).search(text)
    if not found:
        raise RefNotFound('no "uses: %s@..." in the text' % action)
    return found


def current_ref(text, action):
    """The reference `action` carries in `text` right now.

    The suites that mutate a real shipped workflow used to write the
    ref out -- `uses: actions/checkout@v7` -- and locate it by exact
    string. `helpers:pinGitHubActionDigests` in the fleet preset broke
    every one of those on the day Renovate pinned the file, and a
    pinned literal would break them again on each digest bump, which
    now arrives monthly in the CI tooling group. Deriving the ref
    keeps such a test about the property it is checking rather than
    about today's reference. Raises rather than returning None: a test
    that silently substituted nothing would pass while measuring
    nothing.
    """
    return _uses_match(text, action).group('ref')


def uses_clause(text, action):
    """The whole `uses:` clause for `action`, trailing comment included.

    `current_ref` is enough to find a reference, but a test that
    substitutes only the reference leaves the file's own digest
    comment behind -- `uses: actions/cache@v4 # v8` -- so a fixture
    meant to carry a comment, or meant to carry none, depends on
    whether the shipped file happens to be pinned today. Replacing
    this instead gives the test both halves of the line.
    """
    found = _uses_match(text, action)
    return text[found.start():found.end()].lstrip(' \t-')


def uses_clauses(text, action):
    """Every `uses:` clause for `action` in `text`, as uses_clause() reads one.

    For the tests that hold every reference to an action to one pin,
    where the first is not enough. An empty list, not RefNotFound: a
    file that does not use the action is an ordinary answer here, and
    such a caller asserts on the files it expects to find instead.
    """
    return [found.group(0).lstrip(' \t-').rstrip() for found in _uses_re(action).finditer(text)]


def repo_text(*parts):
    """The same file, decoded, for the suites that read prose.

    The spec-agreement tests compare a page under docs/audits/ with
    the constants the check measures against, and each used to carry
    its own open() over a REPO_ROOT join because repo_file() hands
    back bytes. The walk is the part that goes wrong when a file
    moves, and there is no reason for more copies of it to exist than
    there are for the byte-comparing ones. (The callers are not listed
    here on purpose: a list of class names in a docstring rots, and
    `grep -rn repo_text scripts/tests/` is current.)
    """
    return repo_file(*parts).decode('utf-8')


def run_check(check, path, props=None, name='testrepo',
              org='shakenfist', github=None):
    """Run a check against a directory, the way the scheduler does.

    The adapter the moved tests call. They were written against the old
    `check_*(repo_path, props)` functions and are kept verbatim -- they
    are the coverage this refactor must not lose, and rewriting
    thousands of lines of assertions by hand is how coverage goes
    missing quietly. This goes through applies() and run(), so they
    exercise the real path rather than a shortcut around it.
    """
    repo = Repo(path, name, org,
                github=github if github is not None else FakeGitHub())
    if props:
        repo.props.update(props)
    reason = check.applies(repo)
    if reason is not None:
        return check.skip(reason)
    return check.run(repo)


class FixtureRepo:
    """A throwaway checkout to run a check against."""

    def __init__(self, path):
        self.path = path

    def write(self, relative, content):
        """Write a file, creating any directories it needs.

        `relative` is always a literal spelled in a test module, never
        repository content, so the join below is contained by
        construction and needs no traversal check. A case that has to
        escape the fixture builds the path itself rather than asking
        for it here -- PlanAuditPhaseTest's symlink target is written
        above the repository root for exactly that reason.
        """
        full = os.path.join(self.path, relative)
        directory = os.path.dirname(full)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(full, 'w') as f:
            f.write(content)
        return full

    def write_all(self, files):
        """Write a {repository-relative path: content} mapping.

        The shape most of the private `_repo` and `_check` helpers
        were built around: before this existed, ten of them carried
        their own copy of this loop, and the copies already disagreed
        about whether a directory was created with makedirs(path) or
        makedirs(path or tmp). Which classes those were is history and
        is not listed here, because such a list rots; the callers now
        are what `grep -rn write_all scripts/tests/` says.

        A None content means the file is absent and is skipped; an
        empty file is spelled ''. The two readings were both in use
        when this replaced the per-class loops -- DocsExternalLinksTest
        meant "empty" and PushAuditTest meant "absent" -- and a helper
        shared by ten suites cannot guess. Absence is the one that
        fails silently if guessed wrong, so it is the one that is
        spelled with the sentinel rather than with content.
        """
        return [self.write(relative, content)
                for relative, content in files.items()
                if content is not None]

    def workflow(self, name, content):
        """Write a workflow under .github/workflows/."""
        return self.write(os.path.join('.github', 'workflows', name),
                          content)

    def workflows(self, files):
        """Write a {workflow name: content} mapping.

        Several suites drive their fixtures from a mapping of
        workflows, and each used to build the directory and the loop
        itself.

        The directory is created even when the mapping is empty,
        because those helpers create it unconditionally and a check
        that walks .github/workflows/ distinguishes an empty one from
        an absent one.
        """
        os.makedirs(os.path.join(self.path, '.github', 'workflows'),
                    exist_ok=True)
        return self.write_all({
            os.path.join('.github', 'workflows', name): content
            for name, content in files.items()
        })

    def git(self, *args, env=None):
        return subprocess.run(
            ['git'] + list(args), cwd=self.path,
            check=True, capture_output=True, text=True,
            env=None if env is None else dict(os.environ, **env),
        )

    def init_git(self):
        """Make it a real checkout, for the checks that need one."""
        self.git('init', '-b', 'main')
        self.git('config', 'user.email', 'test@example.com')
        self.git('config', 'user.name', 'Test User')
        self.git('config', 'commit.gpgsign', 'false')

    def commit(self, message='fixture', when=None, author_when=None):
        """Commit everything in the fixture, dated `when` if given.

        `when` is any date git accepts, including its raw
        `<seconds> <offset>` form, and sets the author and the
        committer date together. A check that reads an age out of the
        history needs a fixture whose commits are not all a moment
        old, and setting only one of the two dates leaves whichever
        the check reads at now.

        `author_when` pulls the author date away from the committer
        date, and is how a case says which of the two a check reads.
        A commit rebased, cherry-picked or applied as a patch keeps
        the author date of the original work and takes the committer
        date of the day it landed, so a check reading the wrong one
        measures somebody else's history; with both dates set
        together, as every other fixture here sets them, the two
        readings are the same number and neither can be told from the
        other.
        """
        self.git('add', '-A')
        env = {}
        if when is not None:
            env = {'GIT_AUTHOR_DATE': when, 'GIT_COMMITTER_DATE': when}
        if author_when is not None:
            env['GIT_AUTHOR_DATE'] = author_when
        self.git('commit', '-m', message, env=env or None)

    def commit_files(self, files, message='fixture', when=None,
                     author_when=None):
        """Write a {path: content} mapping and commit it as one revision.

        The shape a synthetic history is written in: a list of
        revisions, each a mapping and a date. write_all() and commit()
        do the halves, and a caller building a history out of them
        separately puts the content of a revision and the date of the
        same revision in different statements, which is where a
        fixture starts describing a history nobody meant to write.
        """
        self.write_all(files)
        self.commit(message, when=when, author_when=author_when)


def link_outside(case, rel, content):
    """Commit-ready symlink at rel to a file outside case's checkout.

    git tracks symlinks, so this is how a repository points the walk
    at a file on the runner it does not contain. The target is in a
    tempdir() rather than written through FixtureRepo, which joins
    every path under the checkout.
    """
    target = os.path.join(case.tempdir(), 'outside.py')
    with open(target, 'w') as f:
        f.write(content)
    link = os.path.join(case.fixture.path, rel)
    os.makedirs(os.path.dirname(link), exist_ok=True)
    os.symlink(target, link)


def oversize(content):
    """content padded past READ_MAX_BYTES, the cap on every read."""
    return content + 'x' * (READ_MAX_BYTES + 1 - len(content))


class CheckTestCase(unittest.TestCase):
    """Base for a check's tests: a fixture repo and result assertions."""

    #: Subclasses set this to the Check subclass under test.
    check_class = None

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fixture = FixtureRepo(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def tempdir(self):
        """A second throwaway directory, cleaned up with the fixture.

        Every suite whose check reads a canonical shared block --
        PushAuditTest, PlanTemplateTest and PlanSharedBlocksTest as
        this is written -- builds a blocks directory that is
        deliberately not part of the repository under test, so that
        its cases do not depend on the real
        templates/shared-blocks/ content. That is a second
        TemporaryDirectory and a second addCleanup in each of them,
        which is the duplication this module exists to end rather
        than an exception to it. Stated as the rule and not only as
        the roster, because the roster has already grown once.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return tmp.name

    def fresh_fixture(self):
        """Replace self.fixture with an empty one, and return it.

        A class helper that runs the check needs this whenever a
        single test method calls it more than once: files written by
        the first call are still on disk for the second, so a case
        meaning "and now without that file" cannot say so. The bug
        that produces is a silent pass, because the check sees a
        repository the test did not describe.

        Each caller's docstring says which of its cases forced this,
        since that is the part a later reader cannot reconstruct; the
        mechanism is here.

        Deleting the rebuild below fails three tests today --
        PlanIndexTest, LlmDocStructureTest and
        RetiredCommentAddresserTest -- and no others, because the
        remaining callers' repeated calls happen to rewrite the same
        paths, so the second overwrites what the first left. That is
        a coincidence of the current cases rather than a property, so
        the rebuild belongs in all of them: MergeGroupCancellationTest
        was exactly this shape and started failing as soon as one case
        named a second workflow.
        """
        self.fixture = FixtureRepo(self.tempdir())
        return self.fixture

    def repo(self, name='testrepo', org='shakenfist', github=None,
             **props):
        """A Repo over the fixture, with properties supplied directly.

        Properties are given rather than detected so that a test can
        say what it is testing. Anything not named falls back to what
        detection would have found, so a test that does not care about
        a property does not have to enumerate it.
        """
        detected = Repo(self.fixture.path, name, org).props
        detected.update(props)
        return Repo(self.fixture.path, name, org,
                    github=github if github is not None else FakeGitHub(),
                    props=detected)

    def check(self, check_args=None, **kwargs):
        """Run the check under test against the fixture.

        Everything else named here is a property of the repository;
        check_args are constructor arguments for the check itself.
        Five checks take one: PushAudit, PlanTemplate,
        PlanSharedBlocks and MergeProcess read their canonical blocks
        from blocks_dir, and SfuiVendor clones canonical_url. This
        method is the only thing that instantiates check_class, so
        without check_args their five test classes could not use it at
        all.

        Those five are named here, where the caller lists elsewhere
        in this module are not, because five is the content of the
        sentence rather than a count of who happens to call it. That
        only stays true if a sixth cannot appear quietly, so
        test_metadata.ContractTest pins the set against the registry.
        """
        instance = self.check_class(**(check_args or {}))
        repo = self.repo(**kwargs)
        reason = instance.applies(repo)
        if reason is not None:
            return instance.skip(reason)
        return instance.run(repo)

    def assert_pass(self, result):
        self.assertEqual(result['status'], 'pass', result['details'])
        return result

    def assert_fail(self, result, containing=None):
        self.assertEqual(result['status'], 'fail', result['details'])
        if containing is not None:
            self.assertIn(containing, result['details'])
        return result

    def assert_skip(self, result, containing=None):
        self.assertEqual(result['status'], 'not_applicable',
                         result['details'])
        if containing is not None:
            self.assertIn(containing, result['details'])
        return result

    def assert_unreadable(self, result, path):
        """Assert Check.unreadable()'s verdict, naming exactly this path.

        A `fail` rather than a `skip`, because the criterion was told
        the file was there: `not_applicable` says the repository is
        not the kind of repository the criterion is about, and closes
        its open issue on the strength of a file nobody read.

        The path is asserted exactly, which is the part a substring
        cannot do. 'Cargo.toml is there but ...' is a substring of
        'src/Cargo.toml is there but ...', so a test written that way
        passed while the finding named a path the repository did not
        have -- which is how the selection bug in the two Rust
        manifest sites survived its own test.
        """
        self.assert_fail(result)
        self.assertEqual(
            result['details'],
            f'{path} is there but is not a file the audit can read (a '
            'directory, a device, a link out of the repository, a file over '
            'the 2 MB cap, or a file that cannot be opened), so the '
            'criterion could not be measured')
        return result

    def assert_tool_failure(self, run, containing=None):
        """Assert that calling run() raises ToolFailure, and return it.

        How a test asserts that a check's tooling failed: the check
        raises, and registry.run_check() turns that into `error`, so
        there is no result to assert a status on. `run` is a callable
        -- usually a lambda around self.check() -- so that anything
        else it raises still fails the test as an error.
        """
        with self.assertRaises(ToolFailure) as caught:
            run()
        if containing is not None:
            self.assertIn(containing, str(caught.exception))
        return caught.exception
