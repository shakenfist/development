"""The seam between the checks and the GitHub CLI.

Some criteria read what is not in a clone -- the default branch, the
security features, the merge queue rules, run history, and the
membership of the organisation itself -- by shelling out to `gh`.
They go through one seam so that the timeout and the
`FileNotFoundError` handling live in one place, and so that a test has
something to substitute for the network.

The issue scripts go through it too: audit-manage-issues.py, which
files and closes issues across the fleet, and audit-update-docs.py,
which links them from the compliance page. Those are the calls with
the widest reach in the audit, and the seam is what lets a test watch
what they would do to a repository's issues.

`GhCli` is what runs in production. `FakeGitHub` is what the tests
use. `RecordingGitHubClient` sits in front of a real client and keeps
a transcript, so that a before-and-after snapshot over the same clones
can replay identical responses instead of asking GitHub twice and
comparing two different afternoons.

The contract is deliberately thin: `run()` returns whatever
`subprocess.run` returns and raises what it raises. `answer()` sits on
top of it for the common case, a call whose every failure is GitHub
not answering rather than answering "no": it raises ToolFailure, so the
check reports `error` instead of a verdict.

One question needs more than a single call. Nothing in the API filters
pull requests by their head repository, so provenance -- did this
repository ever merge work from a fork -- can only be read by walking
the history a page at a time. The cursor loop, the page cap and the
GraphQL document for that walk live here rather than in the criterion
that asks, so a check still has one way to talk to `gh`.
"""

import json
import os
import subprocess

from audit.check import ToolFailure


DEFAULT_TIMEOUT = 30


# Variables that hand a GitHub credential to a child process. The audit
# step holds a GitHub token, and some checks run another program over
# the audited repository or out of another one -- skillsaw, sfui's
# tools/vendor.sh -- which needs no credential and must not inherit
# one. Only `gh` itself, through GhCli, is meant to see the token.
CREDENTIAL_ENV = ('GH_TOKEN', 'GITHUB_TOKEN')


def environment_without_credentials():
    """os.environ with every CREDENTIAL_ENV variable removed."""
    return {
        name: value for name, value in os.environ.items()
        if name not in CREDENTIAL_ENV
    }


#: Pull requests read per page. 100 is GitHub's ceiling for a GraphQL
#: connection, so this is the fewest calls a walk of the history can
#: take.
PROVENANCE_PAGE_SIZE = 100


#: Pages one provenance walk may read before it gives up and says so.
#:
#: Twelve pages is 1,200 pull requests. The number that has to fit is
#: not the longest history in the fleet but the longest one that cannot
#: stop early: a repository with no fork pull request at all can only
#: answer "none" by reading to the end, and the largest of those is 457
#: pull requests, with the next at 407: a margin of better than two and
#: a half times, and above every history in the fleet bar two --
#: kerbside-patches at 2,133 and shakenfist at 3,667. Each of those two
#: has a fork pull request in its oldest hundred, so neither walk
#: reaches a second page, let alone the cap. A walk that does reach it
#: reports `error`, the honest verdict for a read that did not finish.
PROVENANCE_PAGE_CAP = 12


#: One page of pull-request provenance, oldest first.
#:
#: `headRepository` and not `headRepositoryOwner`: a fork under the base
#: repository's own owner has the same owner and a different full name,
#: so comparing owners reads such a pull request as base-branch work.
#: `totalCount` comes back with the first page, which is what lets a
#: capped walk say how much of the history it did not read.
#:
#: One line, because the argument list carrying it is a FakeGitHub key.
PULL_REQUEST_PROVENANCE_QUERY = (
    'query($owner: String!, $name: String!, $size: Int!, $after: String) '
    '{ repository(owner: $owner, name: $name) '
    '{ pullRequests(first: $size, after: $after, '
    'orderBy: {field: CREATED_AT, direction: ASC}) '
    '{ totalCount pageInfo { hasNextPage endCursor } '
    'nodes { number headRepository { nameWithOwner } } } } }'
)


def pull_request_provenance_args(org, name, page_size, cursor=None):
    """The `gh` argument list for one page of the provenance walk.

    Public so that a test scripting FakeGitHub builds the key the walk
    will ask for rather than spelling the argument list a second time:
    the key is the argument list joined with spaces, so each page's
    cursor appears in it verbatim.

    The first page passes no `after` at all, leaving the variable null,
    which is what GraphQL reads as "from the beginning".
    """
    args = [
        'api', 'graphql',
        '-f', f'query={PULL_REQUEST_PROVENANCE_QUERY}',
        '-f', f'owner={org}',
        '-f', f'name={name}',
        '-F', f'size={page_size}',
    ]
    if cursor is not None:
        args += ['-f', f'after={cursor}']
    return args


def provenance_page(result, what):
    """One page of PULL_REQUEST_PROVENANCE_QUERY, as a flat dict.

    Returns totalCount, hasNextPage, endCursor and nodes, each already
    the type the walk expects. Every other shape -- output that is not
    JSON, a null where the query asked for a value, a node missing its
    number or its headRepository key, a cursor that is not a string where another page is
    promised -- is GitHub, or `gh`, not having answered the question,
    so it raises rather than reading as an empty page. An empty page is
    evidence a verdict rests on, and this is not that.
    """
    try:
        payload = json.loads(result.stdout)
    except ValueError as e:
        raise ToolFailure(
            f'Could not read {what}: the answer was not JSON ({e})') from e

    connection = None
    if isinstance(payload, dict):
        repository = payload.get('data', {})
        repository = repository.get('repository') if isinstance(repository, dict) else None
        if isinstance(repository, dict):
            connection = repository.get('pullRequests')
    if not isinstance(connection, dict):
        raise ToolFailure(
            f'Could not read {what}: the answer carried no pull request page')

    nodes = connection.get('nodes')
    info = connection.get('pageInfo')
    total = connection.get('totalCount')
    if (not isinstance(nodes, list) or not isinstance(info, dict)
            or not isinstance(total, int)):
        raise ToolFailure(
            f'Could not read {what}: a pull request page was missing its '
            f'count, its nodes or its cursor')
    for node in nodes:
        if (not isinstance(node, dict) or not isinstance(node.get('number'), int)
                or 'headRepository' not in node
                or not isinstance(node['headRepository'], (dict, type(None)))):
            raise ToolFailure(
                f'Could not read {what}: a pull request arrived without a '
                f'number or a head repository')
        if isinstance(node.get('headRepository'), dict) and not isinstance(
                node['headRepository'].get('nameWithOwner'), str):
            raise ToolFailure(
                f'Could not read {what}: a head repository arrived without '
                f'a name')

    more = info.get('hasNextPage') is True
    cursor = info.get('endCursor')
    if more and not (isinstance(cursor, str) and cursor):
        raise ToolFailure(
            f'Could not read {what}: another page was promised with no '
            f'cursor to ask for it')
    return {
        'totalCount': total,
        'hasNextPage': more,
        'endCursor': cursor,
        'nodes': [
            {'number': node['number'],
             'headRepository': node.get('headRepository')}
            for node in nodes
        ],
    }


class CompletedCommand:
    """What a fake or replayed invocation returns.

    Carries the three attributes the checks read from
    `subprocess.CompletedProcess`, and nothing else.
    """

    def __init__(self, returncode=0, stdout='', stderr=''):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class GitHubClient:
    """Interface: run a `gh` invocation and return its result."""

    def run(self, args, timeout=DEFAULT_TIMEOUT):
        raise NotImplementedError

    def api(self, path, jq=None, timeout=DEFAULT_TIMEOUT):
        """Convenience for the `gh api <path> [--jq <expr>]` shape."""
        args = ['api', path]
        if jq is not None:
            args += ['--jq', jq]
        return self.run(args, timeout=timeout)

    def answer(self, args, what, timeout=DEFAULT_TIMEOUT):
        """Run an invocation that must succeed, and return its result.

        For the calls where any non-zero exit means GitHub did not
        answer -- an expired token, rate limiting, an outage -- rather
        than answering "no". A timeout and a missing `gh` are the same
        failure reached another way. Each raises ToolFailure naming
        `what` was being asked, so the check reports `error` rather than
        a verdict built on nothing (docs/consistency-audits.md, "What
        each status means"). A caller to whom some failing status is an
        answer -- a 404 meaning "no such repository" -- uses run()
        instead and decides for itself.
        """
        try:
            result = self.run(args, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise ToolFailure(
                f'Could not query GitHub for {what}: timed out after '
                f'{timeout} seconds') from e
        except OSError as e:
            raise ToolFailure(
                f'Could not query GitHub for {what}: {e}') from e
        if result.returncode != 0:
            # One line: the message is a details string, which renders
            # into a table cell, and gh's advice runs to several.
            reason = ' '.join((result.stderr or '').split())
            raise ToolFailure(
                f'Could not query GitHub for {what}: '
                f'{reason or "no error reported"}')
        return result

    def api_answer(self, path, what, jq=None, timeout=DEFAULT_TIMEOUT):
        """answer() for the `gh api <path> [--jq <expr>]` shape."""
        args = ['api', path]
        if jq is not None:
            args += ['--jq', jq]
        return self.answer(args, what, timeout=timeout)

    def pull_request_head_repositories(self, org, name, what,
                                       page_cap=PROVENANCE_PAGE_CAP,
                                       page_size=PROVENANCE_PAGE_SIZE,
                                       timeout=DEFAULT_TIMEOUT):
        """Yield (number, head repository full name) oldest first.

        The full name is None where GitHub reports no head repository,
        which is what a deleted fork leaves behind. The caller decides
        what that means; this only reports it.

        Oldest first because that is the cheaper order on the fleet as
        it stands -- most repositories that have ever taken a fork pull
        request took their first one early -- and not because it is
        safe in general: a repository whose only contribution is recent
        pays for the whole history either way round.

        A walk that reaches `page_cap` raises ToolFailure rather than
        returning what it has. An unfinished read is not a negative,
        and the caller's negative closes issues across the fleet. The
        message names how much of the history went unread, which is
        what tells a capped walk from a query that did not answer.

        No retry. `answer()` raises on a non-zero exit, and `gh`'s exit
        status does not separate a rate limit from a repository the
        token cannot see, so a retry here would ask again for answers
        that will not change while doubling the worst case of a walk
        that already runs once a week against every repository in the
        fleet. The criterion that asks reads the network for its
        verdict, so the scheduled run already excuses the error rather
        than failing the leg over it.
        """
        cursor = None
        read = 0
        total = None
        for _page in range(page_cap):
            result = self.answer(
                pull_request_provenance_args(org, name, page_size, cursor),
                what, timeout=timeout)
            connection = provenance_page(result, what)
            if total is None:
                total = connection['totalCount']
            for node in connection['nodes']:
                head = node['headRepository']
                yield node['number'], (
                    None if head is None else head['nameWithOwner'])
            read += len(connection['nodes'])
            if not connection['hasNextPage']:
                return
            cursor = connection['endCursor']
        raise ToolFailure(
            f'Could not read all of {what}: stopped after {page_cap} pages '
            f'of {page_size}, having read {read} of {total} pull requests')


class GhCli(GitHubClient):
    """The real thing."""

    def run(self, args, timeout=DEFAULT_TIMEOUT):
        return subprocess.run(
            ['gh'] + list(args),
            capture_output=True, text=True, timeout=timeout,
        )


class FakeGitHub(GitHubClient):
    """A scripted client for tests.

    `responses` maps the argument list, joined with spaces, to either a
    `CompletedCommand` or an exception instance to raise. An
    unscripted invocation returns a non-zero result naming what was
    asked for, which is what a test wants to see when it has forgotten
    to script something.
    """

    def __init__(self, responses=None):
        self.responses = dict(responses or {})
        self.calls = []

    def run(self, args, timeout=DEFAULT_TIMEOUT):
        key = ' '.join(args)
        self.calls.append(key)
        response = self.responses.get(key)
        if isinstance(response, BaseException):
            raise response
        if response is None:
            return CompletedCommand(
                returncode=1, stderr=f'FakeGitHub: no response for {key}')
        return response


class RecordingGitHubClient(GitHubClient):
    """Record a real client's answers, or replay a recording.

    Given a transcript it replays; given none it delegates and fills
    one in. That is what lets a snapshot taken before a change and one
    taken after it compare exactly rather than merely closely: the
    settings on GitHub can move between two runs, and a difference
    caused by somebody else's afternoon is noise in the one comparison
    this project relies on.
    """

    def __init__(self, inner=None, transcript=None):
        self.inner = inner if inner is not None else GhCli()
        self.transcript = dict(transcript or {})
        self.replaying = transcript is not None

    def run(self, args, timeout=DEFAULT_TIMEOUT):
        key = ' '.join(args)
        if self.replaying:
            recorded = self.transcript.get(key)
            if recorded is None:
                return CompletedCommand(
                    returncode=1,
                    stderr=f'RecordingGitHubClient: {key} not recorded')
            return CompletedCommand(**recorded)

        result = self.inner.run(args, timeout=timeout)
        self.transcript[key] = {
            'returncode': result.returncode,
            'stdout': result.stdout,
            'stderr': result.stderr,
        }
        return result
