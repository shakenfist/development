"""Tests for the GitHub API layer in scripts/github_api.py.

The probe's own tests reach this module only through a fake of
api_get, so the retry policy, the pagination and the installation
fallback are exercised here directly. Nothing in this file touches the
network: urlopen and sleep are replaced, and the listing tests replace
api_get.
"""

import io
import json
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import github_api

ORG = 'shakenfist'
URL = f'{github_api.API_ROOT}/repos/{ORG}/development'


class FakeResponse:
    """What urlopen returns: a context manager with a body and headers."""

    def __init__(self, payload, link=''):
        self.body = json.dumps(payload).encode()
        self.headers = {'Link': link} if link else {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, *args):
        return self.body


def http_error(code, reason='error'):
    return urllib.error.HTTPError(URL, code, reason, {}, None)


class RetryTest(unittest.TestCase):
    def get(self, replies, **kwargs):
        """api_get with urlopen answering from a list, one per attempt."""
        remaining = list(replies)
        self.slept = []

        def fake_urlopen(request, timeout=None):
            answer = remaining.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(github_api.urllib.request, 'urlopen', fake_urlopen), \
                mock.patch.object(github_api.time, 'sleep', self.slept.append), \
                redirect_stderr(io.StringIO()):
            try:
                return github_api.api_get(URL, 'a-token', **kwargs)
            finally:
                self.attempts = len(replies) - len(remaining)

    def test_a_429_is_retried(self):
        payload, _ = self.get([http_error(429), FakeResponse({'ok': True})])
        self.assertTrue(payload['ok'])
        self.assertEqual(self.attempts, 2)
        self.assertEqual(self.slept, [github_api.RETRY_BACKOFF])

    def test_a_5xx_is_retried(self):
        payload, _ = self.get([http_error(502), FakeResponse({'ok': True})])
        self.assertTrue(payload['ok'])
        self.assertEqual(self.attempts, 2)

    def test_a_url_error_is_retried(self):
        payload, _ = self.get([urllib.error.URLError('no route'), FakeResponse({'ok': True})])
        self.assertTrue(payload['ok'])
        self.assertEqual(self.attempts, 2)

    def test_the_backoff_doubles_and_the_last_failure_raises(self):
        with self.assertRaises(github_api.GitHubApiError) as raised:
            self.get([http_error(503)] * github_api.RETRY_ATTEMPTS)
        self.assertIn('503', str(raised.exception))
        self.assertEqual(self.attempts, github_api.RETRY_ATTEMPTS)
        self.assertEqual(self.slept, [github_api.RETRY_BACKOFF * 2 ** n
                                      for n in range(github_api.RETRY_ATTEMPTS - 1)])

    def test_a_non_retryable_4xx_raises_at_once(self):
        for code in (400, 401, 403, 404, 422):
            with self.subTest(code=code):
                with self.assertRaises(github_api.GitHubApiError):
                    self.get([http_error(code), FakeResponse({'ok': True})])
                self.assertEqual(self.attempts, 1)
                self.assertEqual(self.slept, [])

    def test_a_404_is_an_absence_only_when_allowed(self):
        self.assertEqual(self.get([http_error(404)], allow_missing=True), (None, ''))
        self.assertEqual(self.attempts, 1)

    def test_a_403_is_an_error_even_when_a_404_is_allowed(self):
        with self.assertRaises(github_api.GitHubApiError):
            self.get([http_error(403)], allow_missing=True)


class FakeListing:
    """A stand-in for api_get keyed by URL, recording what was asked."""

    def __init__(self, responses):
        self.responses = responses
        self.urls = []

    def __call__(self, url, token, allow_missing=False):
        self.urls.append(url)
        answer = self.responses[url]
        if isinstance(answer, Exception):
            raise answer
        return answer


def repo(name, owner=ORG, archived=False):
    return {'full_name': f'{owner}/{name}', 'archived': archived, 'default_branch': 'main',
            'owner': {'login': owner}}


ORG_LISTING = f'{github_api.API_ROOT}/orgs/{ORG}/repos?per_page={github_api.PAGE_SIZE}'
INSTALLATION_LISTING = f'{github_api.API_ROOT}/installation/repositories?per_page={github_api.PAGE_SIZE}'


class PaginationTest(unittest.TestCase):
    def test_the_link_header_is_followed_across_two_pages(self):
        page2 = f'{ORG_LISTING}&page=2'
        fake = FakeListing({
            ORG_LISTING: ([repo('a'), repo('b')], f'<{page2}>; rel="next", <{page2}>; rel="last"'),
            page2: ([repo('c')], ''),
        })
        with mock.patch.object(github_api, 'api_get', fake):
            items = github_api.api_get_all(ORG_LISTING, 'a-token')
        self.assertEqual([r['full_name'] for r in items], [f'{ORG}/a', f'{ORG}/b', f'{ORG}/c'])
        self.assertEqual(fake.urls, [ORG_LISTING, page2])

    def test_an_installation_listing_is_unwrapped(self):
        fake = FakeListing({INSTALLATION_LISTING: ({'repositories': [repo('a')]}, '')})
        with mock.patch.object(github_api, 'api_get', fake):
            items = github_api.api_get_all(INSTALLATION_LISTING, 'a-token')
        self.assertEqual(len(items), 1)


class OrganisationRepositoriesTest(unittest.TestCase):
    def test_the_organisation_listing_is_used_when_it_answers(self):
        fake = FakeListing({ORG_LISTING: ([repo('a')], '')})
        with mock.patch.object(github_api, 'api_get', fake):
            found = github_api.organisation_repositories(ORG, 'a-token')
        self.assertEqual(len(found), 1)
        self.assertEqual(fake.urls, [ORG_LISTING])

    def test_a_refused_organisation_listing_falls_back_to_the_installation(self):
        fake = FakeListing({
            ORG_LISTING: github_api.GitHubApiError('403'),
            INSTALLATION_LISTING: ({'repositories': [repo('a'), repo('b', owner='other')]}, ''),
        })
        with mock.patch.object(github_api, 'api_get', fake), redirect_stderr(io.StringIO()):
            found = github_api.organisation_repositories(ORG, 'a-token')
        self.assertEqual([r['full_name'] for r in found], [f'{ORG}/a'])
        self.assertEqual(fake.urls, [ORG_LISTING, INSTALLATION_LISTING])


class ManagedRepositoriesTest(unittest.TestCase):
    def managed(self, repos, configured):
        def config_url(r):
            return (f'{github_api.API_ROOT}/repos/{r["full_name"]}/contents/'
                    f'{github_api.CONFIG_FILE}?ref=main')

        responses = {ORG_LISTING: (repos, '')}
        for r in repos:
            responses[config_url(r)] = ({'name': github_api.CONFIG_FILE}, '') if r['full_name'] in configured \
                else (None, '')
        fake = FakeListing(responses)
        captured = io.StringIO()
        with mock.patch.object(github_api, 'api_get', fake), redirect_stdout(captured):
            managed, seen = github_api.managed_repositories(ORG, 'a-token')
        return managed, seen, fake, captured.getvalue()

    def test_only_repositories_carrying_the_config_are_kept_in_name_order(self):
        repos = [repo('zed'), repo('bare'), repo('alpha')]
        found, _, _, _ = self.managed(repos, {f'{ORG}/zed', f'{ORG}/alpha'})
        self.assertEqual(found, [f'{ORG}/alpha', f'{ORG}/zed'])

    def test_archived_repositories_are_skipped_without_being_read(self):
        repos = [repo('live'), repo('old', archived=True)]
        found, _, fake, _ = self.managed(repos, {f'{ORG}/live', f'{ORG}/old'})
        self.assertEqual(found, [f'{ORG}/live'])
        self.assertFalse([u for u in fake.urls if '/old/' in u])

    def test_the_count_seen_is_every_repository_listed_including_archived(self):
        repos = [repo('live'), repo('old', archived=True), repo('bare')]
        found, seen, _, _ = self.managed(repos, {f'{ORG}/live'})
        self.assertEqual(found, [f'{ORG}/live'])
        self.assertEqual(seen, 3)

    def test_nothing_is_written_to_stdout(self):
        # A caller emitting JSON on stdout cannot have this module
        # printing into it, so the absence of output is the contract
        # rather than an accident of the current implementation.
        _, _, _, written = self.managed([repo('live')], {f'{ORG}/live'})
        self.assertEqual(written, '')

    def test_the_config_is_read_at_the_default_branch(self):
        r = repo('odd')
        r['default_branch'] = 'release/1'
        fake = FakeListing({ORG_LISTING: ([r], ''),
                            f'{github_api.API_ROOT}/repos/{ORG}/odd/contents/{github_api.CONFIG_FILE}'
                            '?ref=release%2F1': ({}, '')})
        with mock.patch.object(github_api, 'api_get', fake):
            self.assertEqual(github_api.managed_repositories(ORG, 'a-token'), ([f'{ORG}/odd'], 1))


if __name__ == '__main__':
    unittest.main()
