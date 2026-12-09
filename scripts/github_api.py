"""The GitHub API layer shared by the scripts that read the organisation.

Everything here is a read. It holds the one retry policy, the one way of
listing an organisation's repositories (including the fallback for a
GitHub App installation token) and the one rule for which of them
Renovate manages, so that a second script reading the same fleet cannot
drift from the first on any of them.

The token is passed in by the caller; this module reads no environment
variable and holds no credential.

Standard library only, like the scripts that import it: the runner image
has python3 and git but no gh, and nothing here installs anything.
"""

import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


API_ROOT = 'https://api.github.com'

# The header the fleet's scripts have always sent. Named here rather
# than written into the request, so that a second importer sends the
# same one and a reader can find who GitHub sees.
USER_AGENT = 'renovate-push-probe'

# The API version header pins the response shape. Without it GitHub
# serves whatever the current default is, so `permissions` could change
# underneath a probe whose whole job is to read one field of it.
API_VERSION = '2022-11-28'

# Long enough that a slow response is not a failed run, short enough
# that a hung connection cannot hold a VM for the job's whole timeout.
HTTP_TIMEOUT = 30

# This probe gates Renovate for the whole fleet, so a transient failure
# here costs every repository its pass rather than one of them. A 5xx,
# a 429 and a dropped connection are all infrastructure rather than an
# answer about permissions, and they are retried. A 403 and a push
# permission that is false are answers, and stay immediately fatal: a
# token that cannot see a repository is the finding the probe exists to
# report, and retrying it would only delay it.
RETRY_ATTEMPTS = 3

# Seconds before the first retry, doubling after that. Small on purpose:
# the point is to ride out a blip, and three attempts over six seconds
# is still a gate that fails in seconds rather than minutes.
RETRY_BACKOFF = 2

# `requireConfig: "required"` manages a repository that carries any of
# renovate.json, .json5 or .jsonc, the same three under .github/ or
# .gitlab/, .renovaterc, .renovaterc with those three suffixes, or a
# renovate key in package.json. Only renovate.json is checked here.
# Every one of the managed repositories carries it, because that is the
# file the `renovate` consistency audit requires of them, and reading
# part of the longer list would buy confidence the probe has not
# earned: a repository configured one of the other ways would be
# managed without being probed either way, and the audit criterion is
# what keeps that from happening unnoticed.
CONFIG_FILE = 'renovate.json'

# GitHub pages repository listings at 30 by default, and the
# organisation is larger than that: a probe that read only the first
# page would report a smaller fleet than it manages and pass.
PAGE_SIZE = 100

NEXT_LINK_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


class GitHubApiError(Exception):
    """GitHub could not give an answer, so the caller cannot report one."""


def api_get(url, token, allow_missing=False):
    """GET one API URL, returning (payload, link header).

    With allow_missing, a 404 returns (None, '') instead of raising:
    that is how a repository without a Renovate configuration is told
    apart from one the token cannot see, which is a 403 and an error.
    """
    request = urllib.request.Request(url, headers={
        'Accept': 'application/vnd.github+json',
        'Authorization': f'Bearer {token}',
        'User-Agent': USER_AGENT,
        'X-GitHub-Api-Version': API_VERSION,
    })
    delay = RETRY_BACKOFF
    for attempt in range(RETRY_ATTEMPTS):
        last = attempt == RETRY_ATTEMPTS - 1
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
                return json.load(response), response.headers.get('Link', '')
        except urllib.error.HTTPError as e:
            if allow_missing and e.code == 404:
                return None, ''
            failure = GitHubApiError(f'GET {url} returned HTTP {e.code} {e.reason}')
            # Everything that is not a 5xx or a rate limit is an answer
            # from GitHub about this token and this repository, so it is
            # reported rather than asked again.
            if last or not (e.code == 429 or e.code >= 500):
                raise failure from e
        except urllib.error.URLError as e:
            # HTTPError is a subclass of this, so the clause above has
            # already taken every response that arrived. What is left
            # never reached GitHub at all.
            failure = GitHubApiError(f'GET {url} failed: {e.reason}')
            if last:
                raise failure from e
        print(f'  {failure}, retrying in {delay} seconds', file=sys.stderr)
        time.sleep(delay)
        delay *= 2


def api_get_all(url, token):
    """Every item of a paginated listing, following the Link header.

    The installation listing wraps its items in an object while the
    organisation listing is a bare array, so both shapes are unwrapped
    here rather than in each caller.
    """
    items = []
    while url:
        payload, link = api_get(url, token)
        items.extend(payload['repositories'] if isinstance(payload, dict) else payload)
        match = NEXT_LINK_RE.search(link)
        url = match.group(1) if match else None
    return items


def organisation_repositories(org, token):
    """Every repository in the organisation the token can see.

    Two endpoints, because which one answers is a property of whoever
    minted the token rather than of anything here: a personal access
    token lists an organisation's repositories, while a GitHub App
    installation token is refused there and lists its installation
    instead. The installation can span owners, so its answer is
    filtered back to this organisation.
    """
    try:
        return api_get_all(f'{API_ROOT}/orgs/{org}/repos?per_page={PAGE_SIZE}', token)
    except GitHubApiError as e:
        print(f'  the organisation listing did not answer ({e})', file=sys.stderr)
        print('  trying the installation listing instead', file=sys.stderr)
        return [repo for repo in api_get_all(f'{API_ROOT}/installation/repositories?per_page={PAGE_SIZE}', token)
                if (repo.get('owner') or {}).get('login') == org]


def has_renovate_config(full_name, default_branch, token):
    """True when the repository's default branch carries a Renovate config.

    Read at the default branch by name rather than at the API's own
    default, so that a configuration added on a branch -- which
    Renovate does not read either -- does not make a repository look
    managed.
    """
    ref = urllib.parse.quote(default_branch, safe='')
    payload, _ = api_get(f'{API_ROOT}/repos/{full_name}/contents/{CONFIG_FILE}?ref={ref}', token,
                         allow_missing=True)
    return payload is not None


def managed_repositories(org, token):
    """The repositories Renovate manages, in name order, and how many were seen.

    Returns `(managed, seen)`, where `seen` counts every repository the
    token could list. Nothing here prints: a caller whose stdout is
    machine-readable cannot have a library writing lines into it, and
    the caller is also the only one that knows which of these two
    numbers its reader wants. Diagnostics that are not output -- a
    retry, the installation fallback -- still go to stderr.
    """
    managed = []
    repositories = organisation_repositories(org, token)
    for repo in sorted(repositories, key=lambda repo: repo['full_name']):
        if repo.get('archived'):
            continue
        if has_renovate_config(repo['full_name'], repo['default_branch'], token):
            managed.append(repo['full_name'])
    return managed, len(repositories)
