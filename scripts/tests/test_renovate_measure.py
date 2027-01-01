#!/usr/bin/env python3

"""Tests for renovate-measure.py.

Run with: python3 scripts/tests/test_renovate_measure.py

Every test here is a way the measurement could produce a plausible
number that is wrong. That is the only failure of this script that
costs anything: a crash is noticed at once, while a count that is a
few percent out is pasted into a record and decides whether a change
worked.

No test reaches the network. api_get is the seam: every GitHub read
goes through that one function, so a fake keyed by the exact URLs the
script builds covers the listings, the counts and the advisory reads at
once. The one other read, of OSV, is faked at its own function.
"""

import datetime
import importlib.util
import io
import json
import os
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import github_api


SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(SCRIPT_DIR, 'renovate-measure.py')

# renovate-measure.py is not importable by name (the hyphens are not
# valid in a module identifier), so load it from its path.
_spec = importlib.util.spec_from_file_location('renovate_measure', SCRIPT)
measure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(measure)

API = github_api.API_ROOT
PAGE = github_api.PAGE_SIZE
ORG = 'shakenfist'
ALPHA = f'{ORG}/alpha'
BETA = f'{ORG}/beta'
GAMMA = f'{ORG}/gamma'

FLEET_RUNS = f'{API}/repos/{ORG}/development/actions/workflows/renovate-fleet.yml/runs'

# A 404 from the API.
MISSING = object()


class Window:
    """A window as the script will ask the API for it.

    The strings are written out by hand rather than computed with the
    script's own functions, so a mistake in those functions is a test
    failure and not a test that agrees with it.
    """

    def __init__(self, argv, created, search):
        self.argv = argv
        self.created = created
        self.search = search


# 2026-12-01 in Sydney is 2026-11-30T13:00Z up to 2026-12-01T13:00Z,
# which touches two UTC days.
SYDNEY_DAY = Window(['--from', '2026-12-01', '--to', '2026-12-01'], '2026-11-30..2026-12-01',
                    '2026-12-01T00:00:00+11:00..2026-12-01T23:59:59+11:00')

SYDNEY_TWO_DAYS = Window(['--from', '2026-12-01', '--to', '2026-12-02'], '2026-11-30..2026-12-02',
                         '2026-12-01T00:00:00+11:00..2026-12-02T23:59:59+11:00')

# The same two dates read as UTC days.
UTC_ONE_DAY = Window(['--from', '2026-11-30', '--to', '2026-11-30', '--window-timezone', 'utc'],
                     '2026-11-30..2026-11-30', '2026-11-30T00:00:00+00:00..2026-11-30T23:59:59+00:00')

SYDNEY_NOV_30 = Window(['--from', '2026-11-30', '--to', '2026-11-30'], '2026-11-29..2026-11-30',
                       '2026-11-30T00:00:00+11:00..2026-11-30T23:59:59+11:00')

# An instant start, a date end: the window begins when something
# changed rather than at the midnight before it.
INSTANT_START = Window(['--from', '2026-11-30T13:44:00Z', '--to', '2026-12-01'], '2026-11-30..2026-12-01',
                       '2026-12-01T00:44:00+11:00..2026-12-01T23:59:59+11:00')

# An instant with no offset, read in the window's own timezone.
NAIVE_INSTANT = Window(['--from', '2026-12-01T09:28:00', '--to', '2026-12-01'], '2026-11-30..2026-12-01',
                       '2026-12-01T09:28:00+11:00..2026-12-01T23:59:59+11:00')

INSTANT_END = Window(['--from', '2026-12-01', '--to', '2026-12-01T12:00:00Z'], '2026-11-30..2026-12-01',
                     '2026-12-01T00:00:00+11:00..2026-12-01T22:59:59+11:00')

UTC_TWO_DAYS = Window(['--from', '2026-12-01', '--to', '2026-12-02', '--window-timezone', 'utc'],
                      '2026-12-01..2026-12-02', '2026-12-01T00:00:00+00:00..2026-12-02T23:59:59+00:00')


def pull_request(number, branch, title, created, body='', state='open', merged_at=None):
    return {'number': number, 'title': title, 'body': body, 'state': state, 'merged_at': merged_at,
            'created_at': created, 'head': {'ref': branch}}


def run(run_id, created, branch='main', event='push', started=None, updated=None, conclusion='success'):
    return {'id': run_id, 'created_at': created, 'run_started_at': started or created,
            'updated_at': updated or created, 'head_branch': branch, 'event': event, 'conclusion': conclusion}


def day_pr(number, branch='renovate/foo', title='Update dependency foo', created='2026-12-01T05:00:00Z', **kwargs):
    return pull_request(number, branch, title, created, **kwargs)


class World:
    """Every response the script needs for a set of repositories.

    Anything a test does not set is an empty answer rather than a
    KeyError, so a test names only what it is about; a URL the script
    asks for that is not here at all is still a KeyError naming it.
    """

    def __init__(self, window, repos=(ALPHA,)):
        self.window = window
        self.repos = list(repos)
        self.responses = {}
        for full_name in self.repos:
            self.pulls(full_name, [])
            self.author(full_name, 0)
            self.runs(full_name, [])
            self.alerts(full_name, [])
        self.fleet([])

    def pulls(self, full_name, items, link=''):
        url = f'{API}/repos/{full_name}/pulls?state=all&sort=created&direction=desc&per_page={PAGE}'
        self.responses[url] = (items, link)

    def author(self, full_name, total):
        query = f'repo:{full_name} type:pr author:shakenfist-bot created:{self.window.search}'
        quoted = query.replace(':', '%3A').replace(' ', '%20').replace('+', '%2B')
        self.responses[f'{API}/search/issues?q={quoted}&per_page=1'] = ({'total_count': total, 'items': []}, '')

    def runs(self, full_name, runs, total=None):
        base = f'{API}/repos/{full_name}/actions/runs'
        self.listing(base, runs, total)
        for item in runs:
            self.jobs(full_name, item['id'], [])

    def listing(self, base, runs, total=None):
        created = self.window.created
        self.responses[f'{base}?created={created}&per_page=1'] = (
            {'total_count': len(runs) if total is None else total, 'workflow_runs': []}, '')
        self.responses[f'{base}?created={created}&per_page={PAGE}'] = ({'workflow_runs': runs}, '')

    def jobs(self, full_name, run_id, jobs):
        url = f'{API}/repos/{full_name}/actions/runs/{run_id}/jobs?per_page={PAGE}'
        self.responses[url] = ({'jobs': jobs}, '')

    def pull(self, full_name, number, branch):
        self.responses[f'{API}/repos/{full_name}/pulls/{number}'] = ({'head': {'ref': branch}}, '')

    def fleet(self, runs, oldest=None, jobs=None):
        self.listing(FLEET_RUNS, runs)
        for item in runs:
            self.jobs(f'{ORG}/development', item['id'], (jobs or {}).get(item['id'], []))
        total = len(runs)
        if oldest is None:
            oldest = min((item['created_at'] for item in runs), default=None)
        first = [{'id': 1, 'created_at': oldest}] if oldest else []
        self.responses[f'{FLEET_RUNS}?per_page=1'] = ({'total_count': total, 'workflow_runs': first}, '')
        if 1 < total <= measure.RESULT_CAP:
            self.responses[f'{FLEET_RUNS}?per_page=1&page={total}'] = ({'workflow_runs': first}, '')

    def alerts(self, full_name, alerts):
        self.responses[f'{API}/repos/{full_name}/dependabot/alerts?state=all&per_page={PAGE}'] = (alerts, '')

    def advisory(self, identifier, published):
        payload = None if published is None else {'published_at': published}
        self.responses[f'{API}/advisories/{identifier}'] = payload if payload is None else (payload, '')


class FakeApi:
    """Stands in for api_get, keyed by the exact URL the script builds."""

    def __init__(self, responses):
        self.responses = dict(responses)
        self.urls = []

    def __call__(self, url, token, allow_missing=False):
        self.urls.append(url)
        answer = self.responses[url]
        if answer is None or answer is MISSING:
            if allow_missing:
                return None, ''
            raise github_api.GitHubApiError(f'GET {url} returned HTTP 404 Not Found')
        if isinstance(answer, github_api.GitHubApiError):
            raise answer
        return answer


def alert(package, fixed, published):
    return {'security_vulnerability': {'package': {'name': package},
                                       'first_patched_version': {'identifier': fixed}},
            'security_advisory': {'published_at': published}}


def moment(text):
    return datetime.datetime.fromisoformat(text.replace('Z', '+00:00'))


class MeasureTestCase(unittest.TestCase):
    def measure(self, world, extra=(), token='a-token', osv=None):
        """Run main() against a world, returning (code, out, err, api)."""
        api = FakeApi(world.responses)
        environ = {'RENOVATE_TOKEN': token} if token is not None else {}
        out, err = io.StringIO(), io.StringIO()
        osv_fake = mock.Mock(side_effect=(lambda identifier: (osv or {}).get(identifier)))
        with mock.patch.object(github_api, 'api_get', api), \
                mock.patch.object(measure, 'osv_publication', osv_fake), \
                mock.patch.dict(os.environ, environ, clear=True), \
                redirect_stdout(out), redirect_stderr(err):
            code = measure.main(self.argv(world, extra))
        self.osv_calls = [call.args[0] for call in osv_fake.call_args_list]
        return code, out.getvalue(), err.getvalue(), api

    def argv(self, world, extra):
        repos = []
        for full_name in world.repos:
            repos.extend(['--repo', full_name])
        return [*world.window.argv, *repos, '--json', *extra]

    def json(self, world, **kwargs):
        code, out, err, api = self.measure(world, **kwargs)
        self.assertEqual(code, 0, out + err)
        self.api = api
        return json.loads(out)

    def measure_markdown(self, world):
        """Run main() without --json, returning (code, out, err, api)."""
        api = FakeApi(world.responses)
        out, err = io.StringIO(), io.StringIO()
        repos = [arg for full_name in world.repos for arg in ('--repo', full_name)]
        with mock.patch.object(github_api, 'api_get', api), \
                mock.patch.object(measure, 'osv_publication', return_value=None), \
                mock.patch.dict(os.environ, {'RENOVATE_TOKEN': 't'}, clear=True), \
                redirect_stdout(out), redirect_stderr(err):
            code = measure.main([*world.window.argv, *repos])
        return code, out.getvalue(), err.getvalue(), api


class SelectionTest(MeasureTestCase):
    def test_only_the_renovate_branch_prefix_is_selected(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [
            day_pr(1, 'renovate/foo'),
            day_pr(2, 'vm-label-for-publish-jobs', 'Update the runner label'),
            day_pr(3, 'sync-docs', 'Update docs'),
            day_pr(4, 'daily-rebase-20261201', 'Update dependency foo'),
            day_pr(5, 'not-renovate/foo', 'Update dependency foo'),
        ])
        data = self.json(world)
        self.assertEqual(data['volume']['total'], 1)
        self.assertEqual([item['number'] for item in data['volume']['pull_requests']], [1])

    def test_a_title_that_reads_like_an_update_on_another_branch_is_excluded(self):
        # The false positive the title filter produced: a hand-written
        # pull request whose title read like a pin.
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [
            day_pr(1, 'vm-label-for-publish-jobs', 'Pin the publish job to a persistent runner.'),
            day_pr(2, 'renovate/foo', 'Pin dependencies'),
        ])
        data = self.json(world)
        self.assertEqual([item['number'] for item in data['volume']['pull_requests']], [2])

    def test_the_author_count_is_reported_beside_the_branch_count(self):
        world = World(SYDNEY_DAY, [ALPHA, BETA])
        world.pulls(ALPHA, [day_pr(1), day_pr(2, 'sync-docs', 'Sync')])
        world.author(ALPHA, 4)
        world.author(BETA, 2)
        volume = self.json(world)['volume']
        self.assertEqual(volume['total'], 1)
        self.assertEqual(volume['author_total'], 6)
        self.assertEqual(volume['author_excess_percent'], 500.0)
        self.assertEqual(volume['per_repository'][ALPHA], {'renovate': 1, 'author': 4})
        self.assertEqual(volume['per_repository'][BETA], {'renovate': 0, 'author': 2})

    def test_a_repository_listing_is_abandoned_at_the_edge_of_the_window(self):
        # The second page is not in the world, so asking for it is a
        # KeyError rather than a quiet extra request.
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1), day_pr(2, created='2026-11-20T00:00:00Z')],
                    link=f'<{API}/never>; rel="next"')
        data = self.json(world)
        self.assertEqual(data['volume']['total'], 1)

    def test_a_listing_that_hits_the_cap_before_the_window_is_reported_short(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(number, created='2026-12-05T00:00:00Z') for number in range(1000)])
        data = self.json(world)
        self.assertEqual(data['volume']['total'], 0)
        self.assertTrue(any('result cap' in warning for warning in data['warnings']), data['warnings'])


class StreamTest(MeasureTestCase):
    def test_classification_of_each_stream(self):
        cases = [
            ('renovate/ci-tooling', 'Update github actions', 'ci-tooling'),
            ('renovate/ci-tooling-major', 'Update github actions', 'ci-tooling'),
            ('renovate/lock-file-maintenance', 'Update lock files', 'lock-file'),
            ('renovate/anything', 'Lock file maintenance', 'lock-file'),
            ('renovate/renovate-45.x', 'Update dependency renovate to v45', 'renovate-pin'),
            ('renovate/requests-2.x', 'Update dependency requests', 'runtime'),
            ('renovate/requests-2.x', 'Update dependency requests [SECURITY]', 'runtime'),
            ('renovate/renovate-45.x', 'Update dependency renovate [SECURITY]', 'renovate-pin'),
            ('renovate/ci-tooling', 'Update x [SECURITY]', 'ci-tooling'),
        ]
        for branch, title, stream in cases:
            with self.subTest(branch=branch, title=title):
                self.assertEqual(measure.classify(branch, title), stream)

    def test_classification_never_returns_security_as_a_stream(self):
        for title in ('Update x [SECURITY]', '[SECURITY] Update x', '', None):
            for branch in ('renovate/ci-tooling', 'renovate/renovate-1', 'renovate/foo',
                           'renovate/lock-file-maintenance'):
                with self.subTest(branch=branch, title=title):
                    self.assertIn(measure.classify(branch, title), measure.STREAM_ORDER)

    def test_the_security_marker_is_a_suffix_and_not_a_prefix(self):
        self.assertTrue(measure.is_security('Update dependency foo [SECURITY]'))
        self.assertTrue(measure.is_security('Update dependency foo [SECURITY]  '))
        self.assertFalse(measure.is_security('[SECURITY] Update dependency foo'))
        self.assertFalse(measure.is_security('Update [SECURITY] dependency foo'))
        self.assertFalse(measure.is_security('Update dependency foo'))
        self.assertFalse(measure.is_security(None))

    def test_a_security_title_with_the_marker_at_the_front_is_not_counted_as_security(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [
            day_pr(1, title='[SECURITY] Update dependency foo'),
            day_pr(2, title='Update dependency bar [SECURITY]'),
        ])
        data = self.json(world)
        self.assertEqual(data['volume']['security_total'], 1)
        self.assertEqual([entry['number'] for entry in data['security']['unresolved']], [2])

    def test_the_streams_sum_to_the_total_and_security_stays_in_its_stream(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [
            day_pr(1, 'renovate/ci-tooling', 'Update github actions'),
            day_pr(2, 'renovate/lock-file-maintenance', 'Lock file maintenance'),
            day_pr(3, 'renovate/renovate-45.x', 'Update dependency renovate to v45'),
            day_pr(4, 'renovate/requests-2.x', 'Update dependency requests to v2.32.4 [SECURITY]'),
            day_pr(5, 'renovate/flask-3.x', 'Update dependency flask'),
        ])
        volume = self.json(world)['volume']
        streams = {name: figures['count'] for name, figures in volume['per_stream'].items()}
        self.assertEqual(streams, {'renovate-pin': 1, 'ci-tooling': 1, 'runtime': 2, 'lock-file': 1})
        self.assertEqual(set(streams), {'renovate-pin', 'ci-tooling', 'runtime', 'lock-file'})
        self.assertEqual(sum(streams.values()), volume['total'])
        self.assertEqual(volume['total'], 5)
        self.assertEqual(volume['rows'], {'A': 1, 'B': 1, 'C': 2})
        self.assertEqual(volume['unlettered'], 1)
        self.assertIsNone(volume['per_stream']['lock-file']['row'])
        self.assertEqual((volume['per_stream']['renovate-pin']['row'], volume['per_stream']['ci-tooling']['row'],
                          volume['per_stream']['runtime']['row']), ('A', 'B', 'C'))
        self.assertEqual(volume['security_total'], 1)
        self.assertEqual(volume['per_stream']['runtime']['security'], 1)
        self.assertEqual(sum(figures['security'] for figures in volume['per_stream'].values()), 1)


class WindowTest(MeasureTestCase):
    def selected(self, window, created, **kwargs):
        world = World(window)
        world.pulls(ALPHA, [day_pr(number + 1, created=when) for number, when in enumerate(created)])
        return self.json(world, **kwargs)

    def test_the_window_is_read_in_sydney_by_default(self):
        # 13:48 on 11-29 UTC is 00:48 on 11-30 in Sydney, so it falls
        # inside a Sydney window starting 11-30 and outside a UTC one
        # starting the same day. A monthly batch opens in those hours.
        data = self.selected(SYDNEY_NOV_30, ['2026-11-29T13:48:00Z'])
        self.assertEqual(data['volume']['total'], 1)
        self.assertEqual(data['window']['timezone'], 'sydney')
        self.assertEqual(data['window']['start'], '2026-11-29T13:00:00+00:00')
        self.assertEqual(data['window']['end'], '2026-11-30T13:00:00+00:00')

    def test_the_same_dates_read_as_utc_exclude_that_pull_request(self):
        data = self.selected(UTC_ONE_DAY, ['2026-11-29T13:48:00Z'])
        self.assertEqual(data['volume']['total'], 0)
        self.assertEqual(data['window']['timezone'], 'utc')
        self.assertEqual(data['window']['start'], '2026-11-30T00:00:00+00:00')
        self.assertEqual(data['window']['end'], '2026-12-01T00:00:00+00:00')

    def test_a_utc_window_still_includes_what_a_utc_day_holds(self):
        data = self.selected(UTC_ONE_DAY, ['2026-11-30T00:00:00Z', '2026-11-30T23:59:59Z'])
        self.assertEqual(data['volume']['total'], 2)

    def test_the_sydney_window_includes_both_given_days_and_not_the_instants_around_them(self):
        data = self.selected(SYDNEY_TWO_DAYS, [
            '2026-11-30T12:59:59Z',  # last second of the day before --from
            '2026-11-30T13:00:00Z',  # first instant of --from
            '2026-12-02T12:59:59Z',  # last instant of --to
            '2026-12-02T13:00:00Z',  # first instant of the day after --to
        ])
        self.assertEqual(sorted(item['number'] for item in data['volume']['pull_requests']), [2, 3])

    def test_the_utc_window_boundaries_are_the_same_shape(self):
        data = self.selected(UTC_TWO_DAYS, [
            '2026-11-30T23:59:59Z',
            '2026-12-01T00:00:00Z',
            '2026-12-02T23:59:59Z',
            '2026-12-03T00:00:00Z',
        ])
        self.assertEqual(sorted(item['number'] for item in data['volume']['pull_requests']), [2, 3])

    def test_listings_are_asked_for_the_utc_days_the_window_touches(self):
        # A Sydney day starts the afternoon before in UTC, so asking
        # for the window's own dates would drop its first eleven hours.
        world = World(SYDNEY_DAY)
        data = self.json(world)
        self.assertEqual(data['window']['created_filter'], '2026-11-30..2026-12-01')
        requested = [url for url in self.api.urls if 'actions/runs?created=' in url]
        self.assertTrue(requested)
        for url in requested:
            self.assertIn('created=2026-11-30..2026-12-01&', url)

    def test_runs_outside_the_window_in_the_superset_are_filtered_out(self):
        world = World(SYDNEY_DAY)
        world.runs(ALPHA, [run(1, '2026-11-30T12:59:59Z'), run(2, '2026-11-30T13:00:00Z'),
                           run(3, '2026-12-01T13:00:00Z')])
        data = self.json(world)
        self.assertEqual(data['ci_time']['all_runs'], 1)

    def test_the_author_comparison_asks_for_exactly_the_window(self):
        # The fake has only the search URL for the window's own
        # instants, so asking for any other range is a KeyError.
        world = World(SYDNEY_DAY)
        world.author(ALPHA, 7)
        data = self.json(world)
        self.assertEqual(data['volume']['author_total'], 7)

    def test_days_are_bucketed_in_sydney_across_the_utc_boundary(self):
        data = self.selected(SYDNEY_TWO_DAYS, [
            '2026-12-01T12:59:59Z',  # 23:59:59 on the 1st in Sydney
            '2026-12-01T13:00:00Z',  # midnight on the 2nd in Sydney
            '2026-11-30T13:00:00Z',  # midnight on the 1st in Sydney
        ])
        days = {day: counts['count'] for day, counts in data['volume']['per_day'].items()}
        self.assertEqual(days, {'2026-12-01': 2, '2026-12-02': 1})

    def test_days_are_sydney_days_even_when_the_window_is_read_in_utc(self):
        data = self.selected(UTC_TWO_DAYS, ['2026-12-01T12:00:00Z', '2026-12-01T20:00:00Z'])
        days = {day: counts['count'] for day, counts in data['volume']['per_day'].items()}
        self.assertEqual(days, {'2026-12-01': 1, '2026-12-02': 1})
        self.assertEqual(data['window']['day_boundary_timezone'], 'Australia/Sydney')

    def test_each_day_reports_how_many_repositories_it_touched(self):
        world = World(SYDNEY_DAY, [ALPHA, BETA])
        world.pulls(ALPHA, [day_pr(1), day_pr(2)])
        world.pulls(BETA, [day_pr(3)])
        day = self.json(world)['volume']['per_day']['2026-12-01']
        self.assertEqual((day['count'], day['repositories'], day['names']), (3, 2, [ALPHA, BETA]))

    def test_the_window_is_stated_in_the_markdown(self):
        world = World(SYDNEY_DAY)
        code, out, err, _ = self.measure_markdown(world)
        self.assertEqual(code, 0, err)
        self.assertIn('read in `sydney`', out)
        self.assertIn('2026-11-30 13:00:00+00:00 up to but not including 2026-12-01 13:00:00+00:00', out)
        self.assertIn('2026-11-30..2026-12-01', out)

    def test_an_explicit_instant_starts_the_window_where_it_says(self):
        # A date-bounded window cannot begin at the moment a change
        # took effect, and a cadence measured from the midnight before
        # it is a measure of what the change replaced.
        data = self.selected(INSTANT_START, ['2026-11-30T13:43:00Z', '2026-11-30T13:45:00Z'])
        self.assertEqual(data['window']['start'], '2026-11-30T13:44:00+00:00')
        self.assertEqual(data['window']['end'], '2026-12-01T13:00:00+00:00')
        self.assertEqual([item['number'] for item in data['volume']['pull_requests']], [2])

    def test_an_instant_with_no_offset_is_read_in_the_window_timezone(self):
        data = self.selected(NAIVE_INSTANT, ['2026-11-30T22:27:00Z', '2026-11-30T22:29:00Z'])
        self.assertEqual(data['window']['start'], '2026-11-30T22:28:00+00:00')
        self.assertEqual(data['window']['from_read_as'], 'instant read in the window timezone')
        self.assertEqual([item['number'] for item in data['volume']['pull_requests']], [2])

    def test_a_bare_date_end_still_takes_the_whole_day(self):
        data = self.selected(INSTANT_START, ['2026-12-01T12:59:00Z'])
        self.assertEqual(data['volume']['total'], 1)
        self.assertEqual(data['window']['to_read_as'], 'whole day')
        self.assertEqual(data['window']['from_read_as'], 'instant as written')

    def test_an_instant_end_is_the_first_moment_left_out(self):
        data = self.selected(INSTANT_END, ['2026-12-01T11:59:00Z', '2026-12-01T12:00:00Z'])
        self.assertEqual(data['window']['end'], '2026-12-01T12:00:00+00:00')
        self.assertEqual(data['window']['to_read_as'], 'instant as written')
        self.assertEqual([item['number'] for item in data['volume']['pull_requests']], [1])

    def test_the_created_superset_still_covers_an_instant_window(self):
        data = self.selected(INSTANT_START, [])
        self.assertEqual(data['window']['created_filter'], '2026-11-30..2026-12-01')

    def test_how_each_edge_was_read_is_stated_in_the_markdown(self):
        code, out, err, _ = self.measure_markdown(World(NAIVE_INSTANT))
        self.assertEqual(code, 0, err)
        self.assertIn('the start taken as a instant read in the window timezone', out)
        self.assertIn('the end as a whole day', out)

    def test_an_instant_window_that_ends_before_it_starts_is_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(github_api, 'api_get', FakeApi({})), \
                mock.patch.dict(os.environ, {'RENOVATE_TOKEN': 't'}, clear=True), \
                redirect_stdout(out), redirect_stderr(err):
            code = measure.main(['--from', '2026-12-01T10:00:00Z', '--to', '2026-12-01T09:00:00Z',
                                 '--repo', ALPHA])
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue(), '')
        self.assertIn('before it starts', err.getvalue())

    def test_the_window_dates_are_validated(self):
        for argv in (['--from', 'yesterday', '--to', '2026-12-01'],
                     ['--from', '2026-12-02', '--to', '2026-12-01'],
                     ['--from', '2026-12-01']):
            with self.subTest(argv=argv):
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(github_api, 'api_get', FakeApi({})), \
                        mock.patch.dict(os.environ, {'RENOVATE_TOKEN': 't'}, clear=True), \
                        redirect_stdout(out), redirect_stderr(err):
                    code = measure.main([*argv, '--repo', ALPHA])
                self.assertEqual(code, 1)
                self.assertEqual(out.getvalue(), '')

    def test_no_token_is_an_error_and_reads_nothing(self):
        api = FakeApi({})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(github_api, 'api_get', api), mock.patch.dict(os.environ, {}, clear=True), \
                redirect_stdout(out), redirect_stderr(err):
            code = measure.main(['--from', '2026-12-01', '--to', '2026-12-01'])
        self.assertEqual(code, 1)
        self.assertEqual(api.urls, [])


class RepositorySetTest(MeasureTestCase):
    def derived_world(self):
        world = World(SYDNEY_DAY, [ALPHA, BETA])
        listing = [
            {'full_name': ALPHA, 'archived': False, 'default_branch': 'main', 'owner': {'login': ORG}},
            {'full_name': BETA, 'archived': False, 'default_branch': 'main', 'owner': {'login': ORG}},
            {'full_name': GAMMA, 'archived': False, 'default_branch': 'main', 'owner': {'login': ORG}},
            {'full_name': f'{ORG}/old', 'archived': True, 'default_branch': 'main', 'owner': {'login': ORG}},
        ]
        world.responses[f'{API}/orgs/{ORG}/repos?per_page={PAGE}'] = (listing, '')
        for name in (ALPHA, BETA):
            world.responses[f'{API}/repos/{name}/contents/renovate.json?ref=main'] = ({'name': 'renovate.json'}, '')
        world.responses[f'{API}/repos/{GAMMA}/contents/renovate.json?ref=main'] = MISSING
        return world

    def run_markdown(self, world, argv):
        api = FakeApi(world.responses)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(github_api, 'api_get', api), \
                mock.patch.dict(os.environ, {'RENOVATE_TOKEN': 't'}, clear=True), \
                redirect_stdout(out), redirect_stderr(err):
            code = measure.main(argv)
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue(), err.getvalue(), api

    def test_the_set_is_derived_from_the_organisation_by_default(self):
        world = self.derived_world()
        out, err, api = self.run_markdown(world, SYDNEY_DAY.argv)
        self.assertIn('4 repositories in shakenfist, 2 of them managed by Renovate:', out)
        self.assertIn(f'- {ALPHA}', out)
        self.assertIn(f'- {BETA}', out)
        self.assertNotIn(f'- {GAMMA}', out)
        self.assertNotIn('named on the command line', out)
        self.assertIn(f'{API}/orgs/{ORG}/repos?per_page={PAGE}', api.urls)

    def test_repo_narrows_the_set_and_skips_the_derivation(self):
        world = self.derived_world()
        out, err, api = self.run_markdown(world, [*SYDNEY_DAY.argv, '--repo', ALPHA])
        self.assertIn(f'- {ALPHA}', out)
        self.assertNotIn(f'- {BETA}', out)
        self.assertFalse([url for url in api.urls if '/orgs/' in url or 'renovate.json' in url], api.urls)
        self.assertFalse([url for url in api.urls if BETA in url], api.urls)

    def test_a_bare_name_is_read_as_being_in_the_organisation(self):
        world = self.derived_world()
        out, err, api = self.run_markdown(world, [*SYDNEY_DAY.argv, '--repo', 'alpha', '--repo', 'beta'])
        self.assertIn(f'- {ALPHA}', out)
        self.assertIn(f'- {BETA}', out)
        self.assertTrue([url for url in api.urls if url.startswith(f'{API}/repos/{ALPHA}/')])

    def test_a_qualified_name_is_not_rewritten_and_the_option_is_repeatable(self):
        world = World(SYDNEY_DAY, ['other/thing', BETA])
        out, err, api = self.run_markdown(world, [*SYDNEY_DAY.argv, '--repo', 'other/thing', '--repo', 'beta'])
        self.assertIn('- other/thing', out)
        self.assertIn(f'- {BETA}', out)
        self.assertNotIn(f'{ORG}/other/thing', out)

    def test_the_output_says_the_set_was_given_and_not_derived(self):
        world = self.derived_world()
        out, err, api = self.run_markdown(world, [*SYDNEY_DAY.argv, '--repo', 'alpha'])
        self.assertIn('1 repositories named on the command line rather than derived', out)
        self.assertIn('cover part of the fleet only', out)
        self.assertIn('narrowed to the repositories named on the command line', out)
        self.assertNotIn(' repositories in shakenfist,', out)
        self.assertIn('not the derived set', err)

    def test_the_json_says_the_set_was_given_and_not_derived(self):
        data = self.json(World(SYDNEY_DAY, [ALPHA]))
        self.assertFalse(data['repositories']['derived'])
        self.assertIsNone(data['repositories']['seen'])
        self.assertEqual(data['repositories']['managed'], [ALPHA])

    def test_the_fleet_cadence_is_read_from_the_fleet_repository_whatever_is_named(self):
        world = World(SYDNEY_DAY, [ALPHA])
        self.json(world)
        self.assertTrue([url for url in self.api.urls if url.startswith(FLEET_RUNS)])


class CiTimeTest(MeasureTestCase):
    def test_a_branch_prefix_attributes_a_run_to_renovate(self):
        world = World(SYDNEY_DAY)
        world.runs(ALPHA, [
            run(1, '2026-12-01T01:00:00Z', 'renovate/foo', updated='2026-12-01T01:30:00Z'),
            run(2, '2026-12-01T02:00:00Z', 'main', updated='2026-12-01T02:10:00Z'),
        ])
        ci = self.json(world)['ci_time']
        self.assertEqual((ci['renovate_runs'], ci['all_runs']), (1, 2))
        self.assertEqual((ci['renovate_minutes'], ci['all_minutes']), (30.0, 40.0))
        self.assertEqual((ci['run_share_percent'], ci['minute_share_percent']), (50.0, 75.0))

    def test_merge_queue_runs_are_attributed_through_the_queued_pull_request(self):
        world = World(SYDNEY_DAY)
        # 12 was selected in the pull request pass, 14 is read on demand,
        # 13 is not Renovate's, and the push event is not a queue run.
        world.pulls(ALPHA, [day_pr(12, 'renovate/foo')])
        world.pull(ALPHA, 13, 'feature/human')
        world.pull(ALPHA, 14, 'renovate/bar')
        world.runs(ALPHA, [
            run(1, '2026-12-01T01:00:00Z', 'gh-readonly-queue/main/pr-12-abc', 'merge_group'),
            run(2, '2026-12-01T01:00:00Z', 'gh-readonly-queue/main/pr-13-abc', 'merge_group'),
            run(3, '2026-12-01T01:00:00Z', 'gh-readonly-queue/main/pr-14-abc', 'merge_group'),
            run(4, '2026-12-01T01:00:00Z', 'gh-readonly-queue/main/pr-12-abc', 'push'),
            run(5, '2026-12-01T01:00:00Z', 'gh-readonly-queue/main/no-number', 'merge_group'),
        ])
        ci = self.json(world)['ci_time']
        self.assertEqual(ci['all_runs'], 5)
        self.assertEqual(ci['renovate_runs'], 2)
        self.assertEqual(ci['merge_queue_runs'], 2)

    def test_a_queued_pull_request_is_looked_up_once(self):
        world = World(SYDNEY_DAY)
        world.pull(ALPHA, 14, 'renovate/bar')
        world.runs(ALPHA, [run(number, '2026-12-01T01:00:00Z', 'gh-readonly-queue/main/pr-14-abc', 'merge_group')
                           for number in (1, 2, 3)])
        self.json(world)
        self.assertEqual(self.api.urls.count(f'{API}/repos/{ALPHA}/pulls/14'), 1)

    def test_a_pull_request_that_has_vanished_is_not_renovate(self):
        world = World(SYDNEY_DAY)
        world.responses[f'{API}/repos/{ALPHA}/pulls/15'] = MISSING
        world.runs(ALPHA, [run(1, '2026-12-01T01:00:00Z', 'gh-readonly-queue/main/pr-15-abc', 'merge_group')])
        self.assertEqual(self.json(world)['ci_time']['renovate_runs'], 0)

    def test_job_minutes_are_summed_apart_from_wall_clock(self):
        world = World(SYDNEY_DAY)
        world.runs(ALPHA, [run(1, '2026-12-01T01:00:00Z', 'renovate/foo', started='2026-12-01T01:30:00Z',
                               updated='2026-12-01T02:00:00Z')])
        world.jobs(ALPHA, 1, [
            {'started_at': '2026-12-01T01:30:00Z', 'completed_at': '2026-12-01T01:35:00Z'},
            {'started_at': '2026-12-01T01:35:00Z', 'completed_at': '2026-12-01T01:42:00Z'},
            {'started_at': None, 'completed_at': None},
        ])
        ci = self.json(world)['ci_time']
        self.assertEqual(ci['renovate_minutes'], 30.0)
        self.assertEqual(ci['renovate_job_minutes'], 12.0)

    def test_job_minutes_are_read_for_renovate_runs_only(self):
        world = World(SYDNEY_DAY)
        world.runs(ALPHA, [run(1, '2026-12-01T01:00:00Z', 'main')])
        del world.responses[f'{API}/repos/{ALPHA}/actions/runs/1/jobs?per_page={PAGE}']
        self.assertEqual(self.json(world)['ci_time']['renovate_job_minutes'], 0.0)

    def test_the_share_with_no_renovate_runs_is_zero_and_does_not_divide_by_zero(self):
        world = World(SYDNEY_DAY)
        world.runs(ALPHA, [run(1, '2026-12-01T01:00:00Z', 'main', updated='2026-12-01T01:10:00Z')])
        ci = self.json(world)['ci_time']
        self.assertEqual(ci['renovate_runs'], 0)
        self.assertEqual(ci['run_share_percent'], 0.0)
        self.assertEqual(ci['minute_share_percent'], 0.0)

    def test_the_share_with_no_runs_at_all_is_unknown_and_still_renders(self):
        world = World(SYDNEY_DAY)
        ci = self.json(world)['ci_time']
        self.assertIsNone(ci['run_share_percent'])
        self.assertIsNone(ci['minute_share_percent'])
        out = io.StringIO()
        with mock.patch.object(github_api, 'api_get', FakeApi(world.responses)), \
                mock.patch.dict(os.environ, {'RENOVATE_TOKEN': 't'}, clear=True), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(measure.main([*SYDNEY_DAY.argv, '--repo', ALPHA]), 0)
        self.assertIn('## CI time', out.getvalue())

    def test_share_is_none_not_an_error_for_an_empty_whole(self):
        self.assertIsNone(measure.share(0, 0))
        self.assertEqual(measure.share(0, 10), 0.0)
        self.assertEqual(measure.share(1, 4), 25.0)

    def test_a_window_over_the_result_cap_is_read_a_day_at_a_time(self):
        warnings = []
        base = f'{API}/repos/{ALPHA}/actions/runs'
        in_window = run(1, '2026-12-01T01:00:00Z')
        outside = run(2, '2026-11-30T01:00:00Z')
        responses = {
            f'{base}?created=2026-11-30..2026-12-01&per_page=1': ({'total_count': 1500}, ''),
            f'{base}?created=2026-11-30..2026-11-30&per_page=1': ({'total_count': 400}, ''),
            f'{base}?created=2026-12-01..2026-12-01&per_page=1': ({'total_count': 1100}, ''),
            f'{base}?created=2026-11-30..2026-11-30&per_page={PAGE}': ({'workflow_runs': [outside]}, ''),
            f'{base}?created=2026-12-01..2026-12-01&per_page={PAGE}': ({'workflow_runs': [in_window]}, ''),
        }
        start, end, _, _ = measure.window_bounds('2026-12-01', '2026-12-01', measure.SYDNEY)
        with mock.patch.object(github_api, 'api_get', FakeApi(responses)), redirect_stderr(io.StringIO()):
            runs, total = measure.runs_in_window(base, 't', start, end, 0, warnings)
        self.assertEqual(total, 1500)
        self.assertEqual([item['id'] for item in runs], [1])
        self.assertEqual(len(warnings), 1)
        self.assertIn('2026-12-01', warnings[0])


def job(job_id, created, started, completed=None):
    return {'id': job_id, 'created_at': created, 'started_at': started, 'completed_at': completed or started}


class CadenceTest(MeasureTestCase):
    def fleet_world(self, oldest=None, jobs=None):
        world = World(SYDNEY_DAY)
        # Dispatched on the hour; started late twice, so the two series
        # differ in every figure that matters.
        world.fleet([
            run(101, '2026-12-01T00:00:00Z', started='2026-12-01T00:05:00Z'),
            run(102, '2026-12-01T01:00:00Z', started='2026-12-01T01:00:00Z'),
            run(103, '2026-12-01T02:00:00Z', started='2026-12-01T02:40:00Z', conclusion='failure'),
            run(104, '2026-12-01T03:00:00Z', started='2026-12-01T03:00:00Z'),
        ], oldest=oldest, jobs=jobs)
        return world

    def queued_world(self):
        """Runs that start the moment they are dispatched, holding jobs that wait.

        This is the shape production has: a run's run_started_at
        equals its created_at while the job inside it waited over an
        hour for a runner, so every run-level figure reads zero.
        """
        world = World(SYDNEY_DAY)
        world.fleet([run(100 + index, f'2026-12-01T0{index}:00:00Z') for index in range(4)], jobs={
            100: [job(1, '2026-12-01T00:00:00Z', '2026-12-01T01:21:06Z')],
            101: [job(2, '2026-12-01T01:00:00Z', '2026-12-01T01:01:00Z')],
            102: [job(3, '2026-12-01T02:00:00Z', '2026-12-01T02:05:00Z'),
                  job(4, '2026-12-01T02:00:00Z', '2026-12-01T02:20:00Z')],
            103: [job(5, '2026-12-01T03:00:00Z', '2026-12-01T03:00:06Z')],
        })
        return world

    def test_the_dispatch_and_start_series_differ_on_one_fixture(self):
        cadence = self.json(self.fleet_world())['cadence']
        dispatch, start = cadence['dispatch'], cadence['start']
        self.assertEqual((dispatch['runs'], start['runs']), (4, 4))
        self.assertEqual((dispatch['median'], dispatch['mean'], dispatch['longest']), (60.0, 60.0, 60.0))
        self.assertEqual((start['median'], start['longest']), (55.0, 100.0))
        self.assertEqual(start['mean'], 58.3)
        self.assertEqual((dispatch['over_threshold'], start['over_threshold']), (0, 1))
        self.assertNotEqual(dispatch['median'], start['median'])

    def test_runs_per_day_is_counted_from_the_series_span(self):
        cadence = self.json(self.fleet_world())['cadence']
        self.assertEqual(cadence['dispatch']['runs_per_day'], 32.0)

    def test_the_queue_delay_is_its_own_distribution_with_its_longest_run(self):
        cadence = self.json(self.queued_world())['cadence']
        self.assertEqual(cadence['queue_delay']['count'], 4)
        self.assertEqual(cadence['queue_delay']['longest'], 81.1)
        self.assertEqual(cadence['queue_delay']['median'], 10.5)
        self.assertEqual(cadence['longest_queue_delay'], {'minutes': 81.1, 'run': 100, 'job': 1})

    def test_the_queue_delay_is_read_from_the_job_and_not_the_run(self):
        # Every run here starts when it is created, so a run-level
        # measure reports nothing at all while a job waited 81
        # minutes. That wait is the whole reason the figure exists.
        world = World(SYDNEY_DAY)
        world.fleet([run(101, '2026-12-01T05:24:42Z', started='2026-12-01T05:24:42Z')], jobs={
            101: [job(1, '2026-12-01T05:24:43Z', '2026-12-01T06:45:47Z')],
        })
        cadence = self.json(world)['cadence']
        self.assertEqual(cadence['queue_delay']['count'], 1)
        self.assertEqual(cadence['queue_delay']['longest'], 81.1)
        self.assertEqual(cadence['dispatch']['runs'], 1)
        self.assertTrue(cadence['start_matches_dispatch'])

    def test_the_longest_waiting_job_of_a_run_is_the_one_taken(self):
        # One run of the fixture holds a five-minute job and a
        # twenty-minute one, and twenty is the pass's wait.
        self.assertEqual(measure.job_queue_delay([
            job(3, '2026-12-01T02:00:00Z', '2026-12-01T02:05:00Z'),
            job(4, '2026-12-01T02:00:00Z', '2026-12-01T02:20:00Z'),
        ]), (20.0, 4))
        delays = self.json(self.queued_world())['cadence']['queue_delay']
        self.assertEqual(delays['longest'], 81.1)

    def test_the_rule_the_delay_was_taken_by_is_stated_in_the_output(self):
        code, out, err, _ = self.measure_markdown(self.queued_world())
        self.assertEqual(code, 0, err)
        self.assertIn('longest-waiting job of each run', out)
        self.assertIn('job 1', out)

    def test_an_identical_start_series_is_said_to_add_nothing(self):
        code, out, err, _ = self.measure_markdown(self.queued_world())
        self.assertEqual(code, 0, err)
        self.assertIn('identical to the dispatch series', out)

    def test_a_start_series_that_differs_is_not_called_identical(self):
        self.assertFalse(self.json(self.fleet_world())['cadence']['start_matches_dispatch'])

    def test_a_run_whose_jobs_never_started_contributes_no_delay(self):
        world = World(SYDNEY_DAY)
        world.fleet([run(101, '2026-12-01T00:00:00Z')], jobs={101: [job(1, '2026-12-01T00:00:01Z', None)]})
        self.assertEqual(self.json(world)['cadence']['queue_delay']['count'], 0)
        self.assertEqual(measure.job_queue_delay([]), (None, None))

    def test_no_runs_means_no_job_reads_at_all(self):
        data = self.json(World(SYDNEY_DAY))
        self.assertEqual(data['cadence']['queue_delay']['count'], 0)
        self.assertFalse([url for url in self.api.urls if '/jobs' in url])

    def test_every_fleet_run_has_its_jobs_read_once(self):
        self.json(self.queued_world())
        reads = [url for url in self.api.urls if f'{ORG}/development/actions/runs/' in url and '/jobs' in url]
        self.assertEqual(len(reads), 4)

    def test_successes_and_conclusions_are_counted(self):
        cadence = self.json(self.fleet_world())['cadence']
        self.assertEqual(cadence['successes'], 3)
        self.assertEqual(cadence['conclusions'], {'failure': 1, 'success': 3})

    def test_a_window_starting_before_the_oldest_retained_run_warns(self):
        data = self.json(self.fleet_world(oldest='2026-12-01T00:00:00Z'))
        self.assertEqual(data['cadence']['retained_runs'], 4)
        warnings = [warning for warning in data['warnings'] if 'the API lists' in warning]
        self.assertEqual(len(warnings), 1, data['warnings'])
        self.assertIn('oldest created 2026-12-01', warnings[0])
        self.assertIn('lists 4 runs', warnings[0])

    def test_a_window_inside_retention_does_not_warn(self):
        data = self.json(self.fleet_world(oldest='2026-11-14T00:00:00Z'))
        self.assertEqual([warning for warning in data['warnings'] if 'the API lists' in warning], [])

    def test_the_warning_reaches_stderr_as_well_as_the_record(self):
        code, out, err, _ = self.measure(self.fleet_world(oldest='2026-12-01T00:00:00Z'))
        self.assertIn('warning: the API lists 4 runs', err)

    def test_a_listing_too_large_to_walk_leaves_the_boundary_unknown_and_does_not_warn(self):
        world = self.fleet_world()
        runs = [run(101, '2026-12-01T00:00:00Z')]
        world.listing(FLEET_RUNS, runs, total=1500)
        world.responses[f'{FLEET_RUNS}?created=2026-11-30..2026-11-30&per_page=1'] = ({'total_count': 0}, '')
        world.responses[f'{FLEET_RUNS}?created=2026-12-01..2026-12-01&per_page=1'] = ({'total_count': 0}, '')
        for day in ('2026-11-30', '2026-12-01'):
            world.responses[f'{FLEET_RUNS}?created={day}..{day}&per_page={PAGE}'] = ({'workflow_runs': runs}, '')
        world.responses[f'{FLEET_RUNS}?per_page=1'] = ({'total_count': 1500, 'workflow_runs': []}, '')
        data = self.json(world)
        self.assertIsNone(data['cadence']['oldest_retained'])
        self.assertEqual(data['warnings'], [])

    def test_an_unknown_boundary_is_not_rendered_as_none(self):
        world = self.fleet_world()
        world.responses[f'{FLEET_RUNS}?per_page=1'] = ({'total_count': 1500, 'workflow_runs': []}, '')
        code, out, err, _ = self.measure_markdown(world)
        self.assertNotIn('back to None', out)
        self.assertIn('The API lists 1500 runs', out)
        self.assertIn('how far back they go is unknown', out)

    def test_no_runs_is_not_reported_as_over_the_cap_or_back_to_none(self):
        code, out, err, _ = self.measure_markdown(World(SYDNEY_DAY))
        self.assertNotIn('result cap', out)
        self.assertNotIn('back to None', out)
        self.assertIn('The API lists 0 runs', out)

    def test_no_runs_is_an_empty_series_and_not_an_error(self):
        data = self.json(World(SYDNEY_DAY))
        self.assertEqual(data['cadence']['dispatch']['runs'], 0)
        self.assertIsNone(data['cadence']['dispatch']['median'])
        self.assertEqual(data['cadence']['queue_delay']['count'], 0)

    def test_gap_series_ignores_missing_instants(self):
        series = measure.gap_series([moment('2026-12-01T00:00:00Z'), None, moment('2026-12-01T01:30:00Z')])
        self.assertEqual((series['runs'], series['median'], series['over_threshold']), (2, 90.0, 0))


class SecurityTest(MeasureTestCase):
    def security_world(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [
            day_pr(1, 'renovate/certifi-2026.x', 'Update dependency certifi to v2026.1.1 [SECURITY]',
                   '2026-12-01T06:00:00Z'),
            day_pr(2, 'renovate/urllib3-2.x', 'Update dependency urllib3 to v2.5.0 [SECURITY]',
                   '2026-12-01T10:00:00Z'),
            day_pr(3, 'renovate/foo-1.x', 'Update dependency foo to v1.2.3 [SECURITY]', '2026-12-01T08:00:00Z',
                   body='Fixes ghsa-abcd-2345-wxyz.'),
            day_pr(4, 'renovate/serde-1.x', 'Update Rust crate serde_json to v1.0.1 [SECURITY]',
                   '2026-12-01T09:00:00Z', body='RUSTSEC-2026-0007 is fixed.'),
            day_pr(5, 'renovate/bar-3.x', 'Update dependency bar to v3 [SECURITY]', '2026-12-01T11:00:00Z'),
            day_pr(6, 'renovate/baz-3.x', 'Update dependency baz to v3', '2026-12-01T12:00:00Z',
                   body='RUSTSEC-2026-0099'),
        ])
        world.alerts(ALPHA, [
            alert('certifi', '2026.1.1', '2026-12-01T00:00:00Z'),
            alert('urllib3', '2.5.0', '2026-11-30T16:00:00Z'),
        ])
        world.advisory('GHSA-ABCD-2345-WXYZ', '2026-11-30T22:00:00Z')
        return world

    def run_security(self):
        osv = {'RUSTSEC-2026-0007': moment('2026-11-30T09:00:00Z')}
        data = self.json(self.security_world(), osv=osv)
        return data['security']

    def test_each_source_is_resolved_and_attributed(self):
        security = self.run_security()
        sources = {entry['number']: entry['source'] for entry in security['resolved']}
        self.assertEqual(sources, {1: 'dependabot', 2: 'dependabot', 3: 'advisory', 4: 'osv'})
        latency = {entry['number']: entry['latency_hours'] for entry in security['resolved']}
        self.assertEqual(latency, {1: 6.0, 2: 18.0, 3: 10.0, 4: 24.0})

    def test_the_figures_are_per_source_and_never_pooled(self):
        # The osv fixture's advisory was published before this window
        # opened, so it is not part of the reaction-time sample; the
        # two that were published inside it are.
        per_source = self.run_security()['per_source']
        self.assertEqual(set(per_source), {'dependabot', 'advisory'})
        self.assertEqual(per_source['dependabot']['sample'], 2)
        self.assertEqual(per_source['dependabot']['median_hours'], 12.0)
        self.assertEqual(per_source['dependabot']['shortest_hours'], 6.0)
        self.assertEqual(per_source['dependabot']['longest_hours'], 18.0)
        self.assertEqual(per_source['advisory'], {'sample': 1, 'median_hours': 10.0, 'shortest_hours': 10.0,
                                                  'longest_hours': 10.0})
        self.assertEqual(sum(figures['sample'] for figures in per_source.values()), 3)

    def test_no_figure_is_reported_as_a_mean(self):
        for figures in self.run_security()['per_source'].values():
            self.assertNotIn('mean_hours', figures)

    def test_a_median_is_not_dragged_by_one_outlier(self):
        # Two fixes within hours and one that took a fortnight. The
        # mean of those is a fortnight; the median is hours, which is
        # what the sample actually says.
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [
            day_pr(1, title='Update dependency pysocks to v1.1 [SECURITY]', created='2026-12-01T06:00:00Z'),
            day_pr(2, title='Update dependency jinja to v2.2 [SECURITY]', created='2026-12-01T07:00:00Z'),
            day_pr(3, title='Update dependency werkzeug to v3.3 [SECURITY]', created='2026-12-01T08:00:00Z'),
        ])
        world.alerts(ALPHA, [alert('pysocks', '1.1', '2026-12-01T05:00:00Z'),
                             alert('jinja', '2.2', '2026-12-01T04:00:00Z'),
                             alert('werkzeug', '3.3', '2026-11-30T14:00:00Z')])
        per_source = self.json(world)['security']['per_source']
        self.assertEqual(per_source['dependabot']['sample'], 3)
        self.assertEqual(per_source['dependabot']['median_hours'], 3.0)
        self.assertEqual(per_source['dependabot']['longest_hours'], 18.0)

    def test_an_advisory_published_before_the_window_is_not_reaction_time(self):
        # A crate pulled forward years after its advisory was
        # published. The fix is real; the latency is not a reaction.
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1, 'renovate/rsa-0.x', 'Update Rust crate rsa to v0.10 [SECURITY]',
                                   '2026-12-01T06:00:00Z', body='RUSTSEC-2023-0071')])
        security = self.json(world, osv={'RUSTSEC-2023-0071': moment('2023-11-28T00:00:00Z')})['security']
        self.assertEqual([entry['number'] for entry in security['pre_existing']], [1])
        self.assertEqual(security['reaction'], [])
        self.assertEqual(security['per_source'], {})
        self.assertFalse(security['pre_existing'][0]['published_in_window'])
        self.assertGreater(security['pre_existing'][0]['latency_hours'], 20000)
        self.assertEqual(len(security['resolved']), 1)

    def test_the_newest_advisory_inside_the_window_is_the_one_taken(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1, 'renovate/serde-1.x', 'Update Rust crate serde to v1.0.2 [SECURITY]',
                                   '2026-12-01T06:00:00Z', body='RUSTSEC-2023-0071 and RUSTSEC-2026-0650')])
        osv = {'RUSTSEC-2023-0071': moment('2023-11-28T00:00:00Z'),
               'RUSTSEC-2026-0650': moment('2026-12-01T02:00:00Z')}
        security = self.json(world, osv=osv)['security']
        entry = security['reaction'][0]
        self.assertEqual(entry['advisory'], 'RUSTSEC-2026-0650')
        self.assertEqual(entry['latency_hours'], 4.0)
        self.assertEqual(entry['advisory_chosen_because'], 'newest advisory published inside the window')
        self.assertEqual(sorted(self.osv_calls), ['RUSTSEC-2023-0071', 'RUSTSEC-2026-0650'])

    def test_the_newest_of_two_advisories_inside_the_window_is_the_one_taken(self):
        # Two advisories against the same crate, both inside the
        # window. The newest is the one the update is answering; the
        # older one would overstate the reaction time.
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1, 'renovate/serde-1.x', 'Update Rust crate serde to v1.0.2 [SECURITY]',
                                   '2026-12-01T06:00:00Z', body='RUSTSEC-2026-0649 and RUSTSEC-2026-0650')])
        osv = {'RUSTSEC-2026-0649': moment('2026-11-30T18:00:00Z'),
               'RUSTSEC-2026-0650': moment('2026-12-01T02:00:00Z')}
        entry = self.json(world, osv=osv)['security']['reaction'][0]
        self.assertEqual(entry['advisory'], 'RUSTSEC-2026-0650')
        self.assertEqual(entry['latency_hours'], 4.0)

    def test_the_newest_advisory_is_taken_when_none_is_inside_the_window(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1, 'renovate/rsa-0.x', 'Update Rust crate rsa to v0.10 [SECURITY]',
                                   '2026-12-01T06:00:00Z', body='RUSTSEC-2023-0071 RUSTSEC-2024-0001')])
        osv = {'RUSTSEC-2023-0071': moment('2023-11-28T00:00:00Z'),
               'RUSTSEC-2024-0001': moment('2024-01-01T00:00:00Z')}
        entry = self.json(world, osv=osv)['security']['pre_existing'][0]
        self.assertEqual(entry['advisory'], 'RUSTSEC-2024-0001')
        self.assertEqual(entry['advisory_chosen_because'], 'newest advisory found, none published inside the window')

    def test_a_single_advisory_says_so_rather_than_claiming_a_choice(self):
        entry = self.run_security()['resolved'][0]
        self.assertEqual(entry['advisory_chosen_because'],
                         'the Dependabot alert for this package and fixed version')
        ghsa = [item for item in self.run_security()['resolved'] if item['source'] == 'advisory'][0]
        self.assertEqual(ghsa['advisory_chosen_because'], 'the only advisory that could be dated')

    def test_the_pre_existing_list_is_in_the_markdown_and_kept_out_of_the_figures(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1, 'renovate/rsa-0.x', 'Update Rust crate rsa to v0.10 [SECURITY]',
                                   '2026-12-01T06:00:00Z', body='RUSTSEC-2023-0071')])
        api = FakeApi(world.responses)
        out = io.StringIO()
        with mock.patch.object(github_api, 'api_get', api), \
                mock.patch.object(measure, 'osv_publication', return_value=moment('2023-11-28T00:00:00Z')), \
                mock.patch.dict(os.environ, {'RENOVATE_TOKEN': 't'}, clear=True), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(measure.main([*SYDNEY_DAY.argv, '--repo', ALPHA]), 0)
        text = out.getvalue()
        self.assertIn('Advisories published before the window opened: 1.', text)
        self.assertIn('RUSTSEC-2023-0071', text)
        self.assertIn('left out of the', text)

    def test_an_advisory_that_cannot_be_dated_is_listed_as_unresolved(self):
        security = self.run_security()
        self.assertEqual([entry['number'] for entry in security['unresolved']], [5])
        self.assertEqual(security['security_pull_requests'], 5)
        self.assertEqual(len(security['resolved']) + len(security['unresolved']), 5)

    def test_unresolved_pull_requests_appear_in_the_markdown(self):
        api = FakeApi(self.security_world().responses)
        out = io.StringIO()
        with mock.patch.object(github_api, 'api_get', api), \
                mock.patch.object(measure, 'osv_publication', return_value=None), \
                mock.patch.dict(os.environ, {'RENOVATE_TOKEN': 't'}, clear=True), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(measure.main([*SYDNEY_DAY.argv, '--repo', ALPHA]), 0)
        text = out.getvalue()
        self.assertIn('Unresolved: 2.', text)
        self.assertIn('Update dependency bar to v3 [SECURITY]', text)
        self.assertIn('Update Rust crate serde_json to v1.0.1 [SECURITY]', text)
        self.assertIn('RUSTSEC-2026-0007', text)

    def test_an_osv_identifier_is_only_sent_to_osv_and_a_ghsa_only_to_github(self):
        self.run_security()
        self.assertEqual(self.osv_calls, ['RUSTSEC-2026-0007'])
        self.assertIn(f'{API}/advisories/GHSA-ABCD-2345-WXYZ', self.api.urls)
        self.assertFalse([url for url in self.api.urls if 'RUSTSEC' in url])

    def test_a_pull_request_that_is_not_marked_security_is_not_measured(self):
        security = self.run_security()
        numbers = [entry['number'] for entry in security['resolved'] + security['unresolved']]
        self.assertNotIn(6, numbers)
        self.assertEqual(self.osv_calls.count('RUSTSEC-2026-0099'), 0)

    def test_the_stream_each_security_update_belongs_to_is_reported(self):
        per_stream = self.run_security()['per_stream']
        self.assertEqual(per_stream, {'renovate-pin': 0, 'ci-tooling': 0, 'runtime': 5, 'lock-file': 0})

    def test_a_dependabot_alert_wins_over_a_text_identifier(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1, title='Update dependency certifi to v1.0.0 [SECURITY]',
                                   body='RUSTSEC-2026-0001')])
        world.alerts(ALPHA, [alert('certifi', '1.0.0', '2026-12-01T00:00:00Z')])
        security = self.json(world, osv={'RUSTSEC-2026-0001': moment('2026-11-01T00:00:00Z')})['security']
        self.assertEqual([entry['source'] for entry in security['resolved']], ['dependabot'])
        self.assertEqual(self.osv_calls, [])

    def test_a_ghsa_with_no_advisory_falls_through_to_unresolved(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1, title='Update dependency foo to v1 [SECURITY]', body='GHSA-aaaa-bbbb-cccc')])
        world.advisory('GHSA-AAAA-BBBB-CCCC', None)
        security = self.json(world)['security']
        self.assertEqual(security['resolved'], [])
        self.assertEqual([entry['number'] for entry in security['unresolved']], [1])

    def test_a_dependabot_listing_that_cannot_be_read_is_a_warning_and_unresolved(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1, title='Update dependency foo to v1 [SECURITY]')])
        world.responses[f'{API}/repos/{ALPHA}/dependabot/alerts?state=all&per_page={PAGE}'] = \
            github_api.GitHubApiError('GET alerts returned HTTP 403 Forbidden')
        data = self.json(world)
        self.assertEqual([entry['number'] for entry in data['security']['unresolved']], [1])
        self.assertTrue(any('could not be read' in warning for warning in data['warnings']), data['warnings'])

    def test_an_alert_for_the_fixed_version_in_the_title_is_preferred_to_an_earlier_one(self):
        alerts = [alert('foo', '1.0.0', '2026-01-01T00:00:00Z'), alert('foo', '1.2.3', '2026-06-01T00:00:00Z')]
        world = World(SYDNEY_DAY)
        world.alerts(ALPHA, alerts)
        with mock.patch.object(github_api, 'api_get', FakeApi(world.responses)):
            published = measure.alert_publication(ALPHA, 'Update dependency foo to v1.2.3 [SECURITY]', 't', 0,
                                                  {}, [])
        self.assertEqual(published, moment('2026-06-01T00:00:00Z'))

    def test_an_alert_for_another_package_does_not_resolve_a_title(self):
        world = World(SYDNEY_DAY)
        world.alerts(ALPHA, [alert('certifi', '1.0.0', '2026-01-01T00:00:00Z')])
        with mock.patch.object(github_api, 'api_get', FakeApi(world.responses)):
            published = measure.alert_publication(ALPHA, 'Update dependency requests to v1.0.0', 't', 0, {}, [])
        self.assertIsNone(published)

    def test_osv_that_does_not_answer_is_none_rather_than_an_error(self):
        with mock.patch.object(measure.urllib.request, 'urlopen', side_effect=urllib.error.URLError('down')), \
                redirect_stderr(io.StringIO()):
            self.assertIsNone(measure.osv_publication('RUSTSEC-2026-0001'))

    def test_osv_is_read_from_its_published_field(self):
        response = mock.MagicMock()
        response.__enter__.return_value = io.StringIO(json.dumps({'published': '2026-11-30T09:00:00Z'}))
        with mock.patch.object(measure.urllib.request, 'urlopen', return_value=response) as opened:
            published = measure.osv_publication('RUSTSEC-2026-0001')
        self.assertEqual(published, moment('2026-11-30T09:00:00Z'))
        self.assertTrue(opened.call_args.args[0].full_url.endswith('/RUSTSEC-2026-0001'))


class ThrottleTest(MeasureTestCase):
    def test_exactly_the_cap_with_a_tail_is_flagged_and_other_shapes_are_not(self):
        world = World(SYDNEY_DAY, [ALPHA, BETA, GAMMA, f'{ORG}/delta'])
        # alpha: the cap in one pass and one more an hour later.
        world.pulls(ALPHA, [day_pr(1, created='2026-12-01T10:05:00Z'), day_pr(2, created='2026-12-01T10:20:00Z'),
                            day_pr(3, created='2026-12-01T11:10:00Z')])
        # beta: the cap, and nothing later.
        world.pulls(BETA, [day_pr(4, created='2026-12-01T10:05:00Z'), day_pr(5, created='2026-12-01T10:20:00Z')])
        # gamma: more than the cap in one pass, with a tail.
        world.pulls(GAMMA, [day_pr(6, created='2026-12-01T10:05:00Z'), day_pr(7, created='2026-12-01T10:20:00Z'),
                            day_pr(8, created='2026-12-01T10:40:00Z'), day_pr(9, created='2026-12-01T11:10:00Z')])
        # delta: one an hour, never reaching the cap.
        world.pulls(f'{ORG}/delta', [day_pr(10, created='2026-12-01T10:05:00Z'),
                                     day_pr(11, created='2026-12-01T11:05:00Z')])
        throttle = self.json(world)['throttle']
        self.assertEqual(throttle['hourly_limit'], 2)
        self.assertEqual([row['repository'] for row in throttle['flagged']], [ALPHA])
        self.assertEqual(throttle['passes_at_limit_with_a_tail'], 1)
        self.assertEqual(throttle['busiest_pass'], 3)
        self.assertEqual(sorted((row['repository'], row['count'], row['more_later'])
                                for row in throttle['passes']),
                         [(ALPHA, 2, True), (BETA, 2, False), (GAMMA, 3, True)])
        self.assertEqual(throttle['flagged'][0]['hour'], '2026-12-01T10:00:00+00:00')
        self.assertEqual(throttle['flagged'][0]['sydney_day'], '2026-12-01')

    def test_a_tail_in_an_earlier_hour_is_not_a_tail(self):
        world = World(SYDNEY_DAY)
        world.pulls(ALPHA, [day_pr(1, created='2026-12-01T09:05:00Z'), day_pr(2, created='2026-12-01T10:05:00Z'),
                            day_pr(3, created='2026-12-01T10:20:00Z')])
        self.assertEqual(self.json(world)['throttle']['passes_at_limit_with_a_tail'], 0)

    def test_an_empty_window_has_no_shape(self):
        throttle = self.json(World(SYDNEY_DAY))['throttle']
        self.assertEqual((throttle['busiest_pass'], throttle['passes_at_limit_with_a_tail'], throttle['passes']),
                         (0, 0, []))

    def test_the_table_says_what_an_empty_listing_means(self):
        world = World(SYDNEY_DAY)
        api = FakeApi(world.responses)
        out = io.StringIO()
        with mock.patch.object(github_api, 'api_get', api), \
                mock.patch.dict(os.environ, {'RENOVATE_TOKEN': 't'}, clear=True), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            measure.main([*SYDNEY_DAY.argv, '--repo', ALPHA])
        self.assertIn('not that nothing was held', out.getvalue())


class OutputTest(MeasureTestCase):
    def test_json_mode_leaves_stdout_as_one_document(self):
        code, out, err, _ = self.measure(World(SYDNEY_DAY))
        self.assertEqual(code, 0, err)
        json.loads(out)
        self.assertIn('window', err)
        self.assertNotIn('pull requests:', out)

    def test_a_github_failure_is_an_error_not_a_partial_measurement(self):
        world = World(SYDNEY_DAY)
        world.responses[f'{API}/repos/{ALPHA}/pulls?state=all&sort=created&direction=desc&per_page={PAGE}'] = \
            github_api.GitHubApiError('GET pulls returned HTTP 403 Forbidden')
        code, out, err, _ = self.measure(world)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertIn('403', err)


class DashboardTest(MeasureTestCase):
    BODY = ('This issue lists Renovate updates.\n\n## Rate-Limited\n\n - [ ] update foo\n\n'
            '## Open\n\n - update bar\n\n## Pending Status Checks\n\n - update baz\n')

    def test_only_rate_limited_and_pending_sections_are_kept_verbatim(self):
        sections = measure.dashboard_sections(self.BODY)
        self.assertEqual(len(sections), 2)
        self.assertTrue(sections[0].startswith('## Rate-Limited'))
        self.assertIn('update foo', sections[0])
        self.assertNotIn('update bar', ''.join(sections))
        self.assertTrue(sections[1].startswith('## Pending Status Checks'))

    def test_a_snapshot_says_it_is_a_point_in_time_and_skips_pull_requests(self):
        world = World(SYDNEY_DAY, [ALPHA, BETA])
        issues = f'{API}/repos/{ALPHA}/issues?state=open&per_page={PAGE}'
        world.responses[issues] = ([
            {'number': 1, 'title': 'Dependency Dashboard', 'body': 'x', 'pull_request': {'url': 'u'}},
            {'number': 2, 'title': 'dependency dashboard', 'body': self.BODY},
        ], '')
        world.responses[f'{API}/repos/{BETA}/issues?state=open&per_page={PAGE}'] = ([], '')
        argv = ['--snapshot-dashboards', '--repo', ALPHA, '--repo', BETA, '--json']
        out = io.StringIO()
        with mock.patch.object(github_api, 'api_get', FakeApi(world.responses)), \
                mock.patch.dict(os.environ, {'RENOVATE_TOKEN': 't'}, clear=True), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(measure.main(argv), 0)
        data = json.loads(out.getvalue())
        self.assertTrue(data['point_in_time'])
        by_name = {entry['repository']: entry for entry in data['dashboards']}
        self.assertEqual(by_name[ALPHA]['dashboard'], 2)
        self.assertEqual(len(by_name[ALPHA]['sections']), 2)
        self.assertIsNone(by_name[BETA]['dashboard'])

        markdown = measure.render_snapshot_markdown({**data, 'organisation': ORG})
        self.assertIn('A point-in-time read', markdown)


if __name__ == '__main__':
    unittest.main()
