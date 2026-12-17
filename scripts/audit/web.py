"""The seam between the checks and plain HTTP.

One criterion reads a public web page rather than a clone or the
GitHub API: mach33labs-links asks mach33labs.com which projects have a
sheet. It goes through this seam for the reasons `audit/github.py`
exists: the timeout and the failure handling live in one place, and a
test has something to substitute for the network.

`HttpWeb` is what runs in production and `FakeWeb` is what the tests
use. `answer()` is the call a check makes, and it raises ToolFailure
for anything but a 200, marked transient: a site that did not answer
says nothing about the repository being audited.
"""

import urllib.error
import urllib.request

from audit.check import ToolFailure


DEFAULT_TIMEOUT = 30

# A page larger than this is not a sitemap, and reading it whole is
# how a hostile or broken server would make the audit read without end.
MAX_BYTES = 2 * 1024 * 1024

USER_AGENT = 'shakenfist-consistency-audit'


class WebResponse:
    """What a GET returns: the status, and the body when there was one."""

    def __init__(self, status, body=b''):
        self.status = status
        self.body = body


class WebClient:
    """Interface: fetch a URL."""

    def get(self, url, timeout=DEFAULT_TIMEOUT):
        raise NotImplementedError

    def answer(self, url, what, timeout=DEFAULT_TIMEOUT):
        """GET a URL that must answer 200, and return the body as text.

        Anything else is the site not answering: an error status, a
        refused connection, a timeout, or a body over MAX_BYTES. Each
        raises a transient ToolFailure naming `what` was being asked,
        so the check reports `error` rather than a verdict.
        """
        try:
            response = self.get(url, timeout=timeout)
        except OSError as e:
            raise ToolFailure(f'Could not fetch {what} from {url}: {e}', transient=True) from e
        if response.status != 200:
            raise ToolFailure(f'Could not fetch {what} from {url}: HTTP {response.status}', transient=True)
        if len(response.body) > MAX_BYTES:
            raise ToolFailure(f'Could not read {what} from {url}: more than {MAX_BYTES} bytes', transient=True)
        return response.body.decode('utf-8', errors='replace')


class HttpWeb(WebClient):
    """The real thing."""

    def get(self, url, timeout=DEFAULT_TIMEOUT):
        request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return WebResponse(response.status, response.read(MAX_BYTES + 1))
        except urllib.error.HTTPError as e:
            return WebResponse(e.code)


class FakeWeb(WebClient):
    """A scripted client for tests.

    `responses` maps a URL to a `WebResponse` or an exception instance
    to raise. An unscripted URL answers 404, which is what a test sees
    when it has forgotten to script one, and is also what the real
    site answers until it publishes a sitemap.
    """

    def __init__(self, responses=None):
        self.responses = dict(responses or {})
        self.calls = []

    def get(self, url, timeout=DEFAULT_TIMEOUT):
        self.calls.append(url)
        response = self.responses.get(url)
        if isinstance(response, BaseException):
            raise response
        if response is None:
            return WebResponse(404)
        return response
