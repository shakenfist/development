#!/usr/bin/env python3
"""Measure what Renovate costs the organisation over a date window.

Four measurements over one window, so a figure quoted later can be
re-derived rather than remembered: how many pull requests Renovate
opened and of what kind, how much of the fleet's CI time they consumed,
how regularly the fleet runner fired, and how long a security fix took
to arrive after its advisory was published.

Selection is the `renovate/` branch prefix and nothing else. The bot
account also opens documentation syncs, rebase branches and generated
data updates, so counting by author overstates the load by about a
third; matching the title forms instead picks up hand-written pull
requests whose title happens to read like an update. The branch prefix
is the one part Renovate controls. The author-filtered count is
reported beside the branch-filtered one, so the gap between the two
stays visible rather than asserted here.

The window is read in the timezone the update schedule is written in,
and so are the day buckets. A group scheduled for the first day of the
month fires at a local midnight, which is the afternoon of the day
before in UTC, so a window bounded on UTC dates cuts a monthly batch in
half and reports a fraction of it. `--window-timezone utc` is there for
reconciling against a figure counted on UTC dates, and the resolved
instants are printed either way: no figure here is reported without
saying which span produced it.

The API's `created=` filter takes whole UTC dates, so each listing is
asked for a superset of the window and then filtered against the
instants in this process. Every measurement filters against the same
pair of instants, so no two sections can disagree about what the
window was.

Either edge of the window may be given as an instant instead of a
date, for a window that has to begin when something changed rather
than at the midnight before it.

Usage:
    RENOVATE_TOKEN=... python3 scripts/renovate-measure.py \
        --from 2027-01-01 --to 2027-01-31

Every read is a read: nothing here writes to GitHub. Standard library
only, like the scripts it sits beside, plus the shared API layer.
"""

import argparse
import datetime
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zoneinfo

import github_api


# Renovate names every branch it opens with this prefix, and nothing
# else in the fleet does.
BRANCH_PREFIX = 'renovate/'

# A security update is marked by a suffix, not a prefix: the title
# begins like any other update and ends with the marker.
SECURITY_SUFFIX = '[SECURITY]'

CI_TOOLING_BRANCH = 'renovate/ci-tooling'
LOCK_FILE_BRANCH = 'renovate/lock-file-maintenance'
LOCK_FILE_TITLE = 'Lock file maintenance'

# The runner's own version is bumped by a custom manager, on a branch
# named for the package it pins, so it is told apart from the fleet's
# other updates by the branch rather than by the manager.
PIN_BRANCH_PREFIX = 'renovate/renovate-'

# The account the fleet runner authenticates as. Used only for the
# comparison count, never for selection.
BOT_AUTHOR = 'shakenfist-bot'

FLEET_REPOSITORY = 'development'
FLEET_WORKFLOW = 'renovate-fleet.yml'

# The issue Renovate keeps up to date in each repository it manages.
DASHBOARD_TITLE = 'Dependency Dashboard'

SCHEDULE_TIMEZONE = 'Australia/Sydney'

# A pass is expected about hourly, so a gap much longer than that is
# worth counting rather than averaging away.
GAP_ALERT_MINUTES = 90

# How the queue wait is picked when a run holds several jobs.
QUEUE_DELAY_RULE = 'the longest-waiting job of each run, from the job being created to it starting'

# The hourly cap the fleet preset sets. A repository that reaches
# exactly this many in one pass and has more arriving later was
# throttled rather than finished.
HOURLY_LIMIT = 2

# Every listing stops at a thousand results however it is paged, so a
# window that holds more has to be asked for in slices.
RESULT_CAP = 1000

OSV_ROOT = 'https://api.osv.dev/v1/vulns'

# Generic on purpose: this is an unauthenticated read of a public
# service and carries nothing about who is running it.
OSV_USER_AGENT = 'renovate-measure'

GHSA_RE = re.compile(r'GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}', re.IGNORECASE)
RUSTSEC_RE = re.compile(r'RUSTSEC-\d{4}-\d{4}')
QUEUED_PR_RE = re.compile(r'/pr-(\d+)-')
SECTION_RE = re.compile(r'^#{1,4} ', re.MULTILINE)

# The fleet's update volume is estimated from three streams, labelled
# A, B and C: the runner's own version, CI tooling, and everything a
# project depends on at runtime. Lock file maintenance is a fourth
# stream that no estimate covers, so it is counted and left unlettered.
STREAM_ROWS = {
    'renovate-pin': 'A',
    'ci-tooling': 'B',
    'runtime': 'C',
    'lock-file': None,
}

STREAM_ORDER = ['renovate-pin', 'ci-tooling', 'runtime', 'lock-file']

SYDNEY = zoneinfo.ZoneInfo(SCHEDULE_TIMEZONE)
UTC = datetime.timezone.utc
WINDOW_TIMEZONES = {'sydney': SYDNEY, 'utc': UTC}


def note(message):
    """Say something to the operator without touching stdout.

    Stdout carries the measurement, which in --json mode has to parse
    as one document, so progress and diagnostics go to stderr always
    rather than only when that mode is on.
    """
    print(message, file=sys.stderr)


def parse_timestamp(text):
    """A GitHub timestamp as an aware datetime, or None when absent."""
    if not text:
        return None
    return datetime.datetime.fromisoformat(text.replace('Z', '+00:00'))


def window_edge(text, tzinfo, is_end):
    """One edge of the window, from an ISO date or an ISO instant.

    A bare date is a whole day in the window's timezone, so `--to`
    takes the end of the day it names. An instant is taken as written,
    which is what it takes to begin a window at the moment something
    changed rather than at the midnight before it. An instant with no
    offset is read in the window's timezone, because that is the
    timezone the rest of the window is in.

    Returns the instant and which of the two readings produced it, so
    the output can say which one was used.
    """
    try:
        day = datetime.date.fromisoformat(text)
    except ValueError:
        moment = datetime.datetime.fromisoformat(text.replace('Z', '+00:00'))
        if moment.tzinfo is None:
            return moment.replace(tzinfo=tzinfo).astimezone(UTC), 'instant read in the window timezone'
        return moment.astimezone(UTC), 'instant as written'
    if is_end:
        day += datetime.timedelta(days=1)
    return datetime.datetime.combine(day, datetime.time.min, tzinfo=tzinfo).astimezone(UTC), 'whole day'


def window_bounds(from_text, to_text, tzinfo):
    """The window as half-open instants, with both edges' readings.

    Read in the given timezone rather than in UTC, because the update
    schedule is written in one: a monthly group fires at a local
    midnight, and a window whose first instant is a UTC midnight
    therefore starts eleven hours after the batch it was chosen to
    contain.
    """
    start, from_kind = window_edge(from_text, tzinfo, is_end=False)
    end, to_kind = window_edge(to_text, tzinfo, is_end=True)
    return start, end, from_kind, to_kind


def created_filter_dates(start, end):
    """The UTC dates to ask a listing for, as a superset of the window.

    `created=` takes whole UTC dates, so a window in another timezone
    cannot be expressed in it. Asking for the days it touches and
    filtering in this process is exact; narrowing the request to the
    window's own dates would drop the hours either side.
    """
    return start.date(), (end - datetime.timedelta(microseconds=1)).date()


def search_window(start, end, tzinfo):
    """The window as a search-API date range, written in its own timezone.

    The search API takes an instant with an offset, unlike `created=`,
    so the author comparison can be asked for exactly the window the
    rest of the measurement filters to.
    """
    last = (end - datetime.timedelta(seconds=1)).astimezone(tzinfo)
    return f'{start.astimezone(tzinfo).isoformat()}..{last.isoformat()}'


def within(moment, start, end):
    """Whether an instant falls inside the half-open window."""
    return moment is not None and start <= moment < end


def sydney_day(moment):
    """The calendar day the instant fell on where the schedule is written."""
    return moment.astimezone(SYDNEY).date().isoformat()


def minutes_between(earlier, later):
    """Elapsed minutes, or None when either end is missing."""
    if earlier is None or later is None:
        return None
    return (later - earlier).total_seconds() / 60.0


def distribution(values, threshold=GAP_ALERT_MINUTES):
    """Count, median, mean, longest and how many exceeded a threshold."""
    if not values:
        return {'count': 0, 'median': None, 'mean': None, 'longest': None, 'over_threshold': 0}
    return {
        'count': len(values),
        'median': round(statistics.median(values), 1),
        'mean': round(statistics.fmean(values), 1),
        'longest': round(max(values), 1),
        'over_threshold': sum(1 for value in values if value > threshold),
    }


def rounded(counts):
    """A tally with its minute figures cut to one decimal place."""
    return {key: round(value, 1) if isinstance(value, float) else value for key, value in counts.items()}


def share(part, whole):
    """A percentage, or None when there is nothing to divide by."""
    if not whole:
        return None
    return round(100.0 * part / whole, 1)


def pages(url, token, delay=0.0):
    """Each page of a listing, following the Link header.

    A generator rather than a list, so a caller reading a listing
    newest first can stop at the edge of its window instead of paging
    the whole history of a repository.
    """
    while url:
        payload, link = github_api.api_get(url, token)
        yield payload
        match = github_api.NEXT_LINK_RE.search(link)
        url = match.group(1) if match else None
        if url and delay:
            time.sleep(delay)


def listing_total(url, token):
    """The `total_count` of a listing, read with a single result.

    GitHub reports this accurately above the result cap, so a count
    that is only a count costs one request however large it is.
    """
    payload, _ = github_api.api_get(url, token)
    return payload.get('total_count', 0)


def date_slices(from_date, to_date):
    """One (from, to) pair per day in the window, inclusive."""
    slices = []
    day = from_date
    while day <= to_date:
        slices.append((day, day))
        day += datetime.timedelta(days=1)
    return slices


def runs_in_window(runs_url, token, start, end, delay, warnings):
    """Every workflow run created in the window, sliced under the result cap.

    The count is read first, because it is accurate above the cap and
    says whether the listing can be paged at all. A window with more
    runs than the cap is asked for a day at a time instead; a single
    day over the cap is reported as short rather than silently
    truncated. The listing is asked for the UTC days the window
    touches and then filtered to the window itself.
    """
    from_date, to_date = created_filter_dates(start, end)
    total = listing_total(f'{runs_url}?created={from_date}..{to_date}&per_page=1', token)
    slices = [(from_date, to_date)] if total <= RESULT_CAP else date_slices(from_date, to_date)
    if len(slices) > 1:
        note(f'  {total} runs in the window exceeds the {RESULT_CAP} result cap, reading day by day')
    runs = []
    for slice_from, slice_to in slices:
        if len(slices) > 1:
            slice_total = listing_total(f'{runs_url}?created={slice_from}..{slice_to}&per_page=1', token)
            if slice_total > RESULT_CAP:
                warnings.append(f'{runs_url} holds {slice_total} runs on {slice_from}, above the '
                                f'{RESULT_CAP} result cap: that day is counted short')
        url = f'{runs_url}?created={slice_from}..{slice_to}&per_page={github_api.PAGE_SIZE}'
        for payload in pages(url, token, delay):
            runs.extend(run for run in payload.get('workflow_runs') or []
                        if within(parse_timestamp(run.get('created_at')), start, end))
    return runs, total


def classify(branch, title):
    """Which stream a Renovate pull request belongs to.

    The streams are exclusive and the branch decides which one, so
    they sum to the volume. Whether an update is urgent is a separate
    question, asked by is_security: a security bump of a runtime
    dependency is a runtime update that jumped the queue, and moving
    it out of its stream would leave the streams no longer accounting
    for what was opened.
    """
    stripped = (title or '').strip()
    if branch.startswith(CI_TOOLING_BRANCH):
        return 'ci-tooling'
    if branch.startswith(LOCK_FILE_BRANCH) or stripped == LOCK_FILE_TITLE:
        return 'lock-file'
    if branch.startswith(PIN_BRANCH_PREFIX):
        return 'renovate-pin'
    return 'runtime'


def is_security(title):
    """Whether Renovate marked this update as fixing an advisory.

    The marker is a suffix: the title reads like any other update and
    ends with it, so a title that merely begins with the word is not
    one of these.
    """
    return (title or '').strip().endswith(SECURITY_SUFFIX)


def describe_pull_request(full_name, payload, branch, created):
    """What a selected pull request contributes to every later figure.

    The body is read for advisory identifiers and then dropped: the
    identifiers are what the latency measurement needs, and a copy of
    every body would be most of the output.
    """
    title = payload.get('title') or ''
    body = payload.get('body') or ''
    advisories = sorted({match.group(0).upper() for match in GHSA_RE.finditer(body)})
    advisories += sorted({match.group(0) for match in RUSTSEC_RE.finditer(body)})
    stream = classify(branch, title)
    return {
        'repository': full_name,
        'number': payload.get('number'),
        'title': title,
        'branch': branch,
        'created': created,
        'sydney_day': sydney_day(created),
        'stream': stream,
        'row': STREAM_ROWS[stream],
        'security': is_security(title),
        'state': payload.get('state'),
        'merged': bool(payload.get('merged_at')),
        'advisories': advisories,
    }


def renovate_pull_requests(repositories, token, start, end, delay, warnings):
    """Every pull request Renovate opened in the window, classified.

    The pull request listing takes no date filter, so it is read newest
    first and abandoned at the first one older than the window. That
    keeps a thirty-day window to a page or two per repository, well
    under the result cap; a repository that reached the cap without
    reaching the window's start is reported, because its count would
    otherwise be short without looking it.
    """
    selected = []
    for full_name in repositories:
        note(f'  pull requests: {full_name}')
        url = (f'{github_api.API_ROOT}/repos/{full_name}/pulls'
               f'?state=all&sort=created&direction=desc&per_page={github_api.PAGE_SIZE}')
        seen = 0
        reached_start = False
        for payload in pages(url, token, delay):
            for item in payload:
                seen += 1
                created = parse_timestamp(item.get('created_at'))
                if created is None:
                    continue
                if created < start:
                    reached_start = True
                    continue
                if created >= end:
                    continue
                branch = ((item.get('head') or {}).get('ref')) or ''
                if not branch.startswith(BRANCH_PREFIX):
                    continue
                selected.append(describe_pull_request(full_name, item, branch, created))
            if reached_start:
                break
        if not reached_start and seen >= RESULT_CAP:
            warnings.append(f'{full_name} reached the {RESULT_CAP} result cap before the start of the '
                            'window, so its pull request count is short')
    return selected


def author_counts(repositories, token, created_range, delay):
    """How many pull requests the bot account opened, per repository.

    The comparison the branch-prefix rule is justified by. Read through
    the search API with a single result, so each repository costs one
    request whatever its volume, and over the window's own instants
    rather than whole UTC days, so the two counts are comparable.
    """
    counts = {}
    for full_name in repositories:
        query = urllib.parse.quote(f'repo:{full_name} type:pr author:{BOT_AUTHOR} '
                                   f'created:{created_range}')
        counts[full_name] = listing_total(f'{github_api.API_ROOT}/search/issues?q={query}&per_page=1', token)
        if delay:
            time.sleep(delay)
    return counts


def pull_request_branch(full_name, number, token, cache):
    """The head branch of one pull request, remembered once read."""
    key = (full_name, number)
    if key not in cache:
        payload, _ = github_api.api_get(f'{github_api.API_ROOT}/repos/{full_name}/pulls/{number}', token,
                                        allow_missing=True)
        cache[key] = ((payload or {}).get('head') or {}).get('ref') or ''
    return cache[key]


def run_is_renovate(full_name, run, token, cache):
    """Whether a workflow run belongs to a Renovate pull request.

    A merge-queue run is named for the queue rather than for the branch
    that entered it, so its attribution is carried from the pull
    request whose number the queue branch holds.
    """
    branch = run.get('head_branch') or ''
    if branch.startswith(BRANCH_PREFIX):
        return True
    if run.get('event') != 'merge_group':
        return False
    match = QUEUED_PR_RE.search(branch)
    if not match:
        return False
    return pull_request_branch(full_name, int(match.group(1)), token, cache).startswith(BRANCH_PREFIX)


def run_minutes(run):
    """Wall-clock minutes a run occupied, from its start to its last update."""
    started = parse_timestamp(run.get('run_started_at')) or parse_timestamp(run.get('created_at'))
    finished = parse_timestamp(run.get('updated_at'))
    elapsed = minutes_between(started, finished)
    return max(elapsed, 0.0) if elapsed is not None else 0.0


def run_jobs(full_name, run_id, token, delay):
    """Every job of one run."""
    url = f'{github_api.API_ROOT}/repos/{full_name}/actions/runs/{run_id}/jobs?per_page={github_api.PAGE_SIZE}'
    jobs = []
    for payload in pages(url, token, delay):
        jobs.extend(payload.get('jobs') or [])
    return jobs


def job_minutes(full_name, run_id, token, delay):
    """Minutes the jobs of one run spent executing.

    Summed separately from the run's wall clock because the two differ
    whenever a run waited for a runner, and the difference is the queue
    rather than the work.
    """
    total = 0.0
    for job in run_jobs(full_name, run_id, token, delay):
        elapsed = minutes_between(parse_timestamp(job.get('started_at')), parse_timestamp(job.get('completed_at')))
        if elapsed and elapsed > 0:
            total += elapsed
    return total


def job_queue_delay(jobs):
    """How long a run's jobs waited for a runner, and which waited longest.

    Measured on the job and not on the run. A run's `run_started_at`
    tracks the moment it was created even when the job inside it then
    waited over an hour for a runner, so a run-level figure is blind to
    exactly the delay worth knowing about. The longest-waiting job is
    taken, because one job left queued is the pass left queued.
    """
    longest = (None, None)
    for job in jobs:
        waited = minutes_between(parse_timestamp(job.get('created_at')), parse_timestamp(job.get('started_at')))
        if waited is None:
            continue
        waited = max(waited, 0.0)
        if longest[0] is None or waited > longest[0]:
            longest = (waited, job.get('id'))
    return longest


def ci_time(repositories, token, start, end, delay, warnings, branch_cache):
    """Renovate's share of the fleet's CI time over the window.

    Wall clock on a mixed pool of self-hosted runners, not cost: the
    billable-minutes endpoints answer only for GitHub-hosted runners,
    and this fleet's runs are not on them. Numerator and denominator
    come from the same listing in the same slice, so the share is a
    share of something.
    """
    per_repository = {}
    totals = {'renovate_runs': 0, 'all_runs': 0, 'renovate_minutes': 0.0, 'all_minutes': 0.0,
              'renovate_job_minutes': 0.0, 'merge_queue_runs': 0}
    for full_name in repositories:
        note(f'  CI time: {full_name}')
        runs, _ = runs_in_window(f'{github_api.API_ROOT}/repos/{full_name}/actions/runs', token,
                                 start, end, delay, warnings)
        counts = {'renovate_runs': 0, 'all_runs': len(runs), 'renovate_minutes': 0.0,
                  'all_minutes': 0.0, 'renovate_job_minutes': 0.0, 'merge_queue_runs': 0}
        renovate_ids = []
        for run in runs:
            counts['all_minutes'] += run_minutes(run)
            if not run_is_renovate(full_name, run, token, branch_cache):
                continue
            counts['renovate_runs'] += 1
            counts['renovate_minutes'] += run_minutes(run)
            if run.get('event') == 'merge_group':
                counts['merge_queue_runs'] += 1
            renovate_ids.append(run['id'])
        for run_id in renovate_ids:
            counts['renovate_job_minutes'] += job_minutes(full_name, run_id, token, delay)
        for key, value in counts.items():
            totals[key] += value
        per_repository[full_name] = rounded(counts)
    result = rounded(totals)
    result['run_share_percent'] = share(totals['renovate_runs'], totals['all_runs'])
    result['minute_share_percent'] = share(totals['renovate_minutes'], totals['all_minutes'])
    result['per_repository'] = per_repository
    return result


def oldest_retained_run(runs_url, token):
    """When the oldest run the API lists was created, and how many it lists.

    Read by walking to the last page with one result per page, which
    the result cap bounds: beyond it the oldest run cannot be asked
    for, and the boundary is reported as unknown rather than guessed.
    """
    url = f'{runs_url}?per_page=1'
    payload, _ = github_api.api_get(url, token)
    total = payload.get('total_count', 0)
    runs = payload.get('workflow_runs') or []
    if total <= 1:
        return (parse_timestamp(runs[0].get('created_at')) if runs else None), total
    if total > RESULT_CAP:
        return None, total
    payload, _ = github_api.api_get(f'{url}&page={total}', token)
    runs = payload.get('workflow_runs') or []
    return (parse_timestamp(runs[0].get('created_at')) if runs else None), total


def gap_series(moments):
    """The gaps between consecutive instants, with the series' shape."""
    ordered = sorted(moment for moment in moments if moment is not None)
    gaps = [minutes_between(ordered[index], ordered[index + 1]) for index in range(len(ordered) - 1)]
    result = distribution(gaps)
    result['runs'] = len(ordered)
    result['first'] = ordered[0] if ordered else None
    result['last'] = ordered[-1] if ordered else None
    if len(ordered) > 1:
        span_days = minutes_between(ordered[0], ordered[-1]) / (60.0 * 24.0)
        result['runs_per_day'] = round(len(ordered) / span_days, 1) if span_days else None
    else:
        result['runs_per_day'] = None
    return result


def fleet_cadence(org, token, start, end, delay, warnings):
    """How often the fleet pass fired, as dispatches and as starts.

    The gap between creations says whether the dispatcher kept time.
    The gap between run starts is reported beside it, but a run's start
    tracks its creation on this workflow, so the series is usually the
    same one twice and the output says when it is. What the dispatch
    series cannot see is a pass that was dispatched on time and then
    waited for a runner, and that wait is a property of the job rather
    than of the run, so it is read from the jobs and reported as its
    own distribution.
    """
    runs_url = (f'{github_api.API_ROOT}/repos/{org}/{FLEET_REPOSITORY}/actions/workflows/'
                f'{FLEET_WORKFLOW}/runs')
    note(f'  cadence: {org}/{FLEET_REPOSITORY} {FLEET_WORKFLOW}')
    runs, _ = runs_in_window(runs_url, token, start, end, delay, warnings)
    oldest, retained = oldest_retained_run(runs_url, token)
    if oldest is not None and start < oldest:
        warnings.append(f'the API lists {retained} runs of {FLEET_WORKFLOW}, the oldest created '
                        f'{oldest.date().isoformat()}: the window starts before that, so the cadence '
                        'figures cover the listed part of it only')
    delays = []
    longest_delay = {'minutes': None, 'run': None, 'job': None}
    for run in runs:
        waited, job_id = job_queue_delay(run_jobs(f'{org}/{FLEET_REPOSITORY}', run['id'], token, delay))
        if waited is None:
            continue
        delays.append(waited)
        if longest_delay['minutes'] is None or waited > longest_delay['minutes']:
            longest_delay = {'minutes': round(waited, 1), 'run': run.get('id'), 'job': job_id}
    dispatch = gap_series(parse_timestamp(run.get('created_at')) for run in runs)
    started = gap_series(parse_timestamp(run.get('run_started_at')) for run in runs)
    return {
        'retained_runs': retained,
        'oldest_retained': oldest,
        'dispatch': dispatch,
        'start': started,
        'start_matches_dispatch': started == dispatch,
        'queue_delay': distribution(delays, threshold=GAP_ALERT_MINUTES),
        'queue_delay_rule': QUEUE_DELAY_RULE,
        'longest_queue_delay': longest_delay,
        'successes': sum(1 for run in runs if run.get('conclusion') == 'success'),
        'conclusions': {conclusion: sum(1 for run in runs if run.get('conclusion') == conclusion)
                        for conclusion in sorted({run.get('conclusion') or 'none' for run in runs})},
    }


def dependabot_alerts(full_name, token, delay, cache, warnings):
    """Every Dependabot alert the repository holds, read once."""
    if full_name in cache:
        return cache[full_name]
    url = f'{github_api.API_ROOT}/repos/{full_name}/dependabot/alerts?state=all&per_page={github_api.PAGE_SIZE}'
    alerts = []
    try:
        for payload in pages(url, token, delay):
            alerts.extend(payload)
    except github_api.GitHubApiError as error:
        warnings.append(f'Dependabot alerts for {full_name} could not be read ({error}), so any '
                        'advisory that only they would have resolved is unresolved')
        alerts = []
    cache[full_name] = alerts
    return alerts


def alert_publication(full_name, title, token, delay, cache, warnings):
    """The advisory publication date a Dependabot alert gives for this update.

    Matched on the package the alert names appearing in the title, and
    preferring an alert whose fixed version is the version the title
    moves to, because a package with two advisories open would
    otherwise resolve to whichever came back first.
    """
    lowered = title.lower()
    best = None
    for alert in dependabot_alerts(full_name, token, delay, cache, warnings):
        vulnerability = alert.get('security_vulnerability') or {}
        package = ((vulnerability.get('package') or {}).get('name') or '').lower()
        if not package or package not in lowered:
            continue
        published = parse_timestamp((alert.get('security_advisory') or {}).get('published_at'))
        if published is None:
            continue
        fixed = ((vulnerability.get('first_patched_version') or {}).get('identifier') or '')
        exact = bool(fixed) and fixed.lstrip('v') in title
        candidate = (exact, published)
        if best is None or (candidate[0], -candidate[1].timestamp()) > (best[0], -best[1].timestamp()):
            best = candidate
    return best[1] if best else None


def advisory_publication(identifier, token):
    """The publication date GitHub holds for a GHSA advisory, or None."""
    payload, _ = github_api.api_get(f'{github_api.API_ROOT}/advisories/{identifier}', token, allow_missing=True)
    if not payload:
        return None
    return parse_timestamp(payload.get('published_at'))


def osv_publication(identifier):
    """The publication date OSV holds for an advisory, or None.

    The only read in this script that does not go to GitHub, and the
    only one that is unauthenticated. It exists because a Rust
    advisory can reach OSV days before it has a GitHub advisory to
    read, and those days are exactly what is being measured.
    """
    request = urllib.request.Request(f'{OSV_ROOT}/{identifier}', headers={
        'Accept': 'application/json',
        'User-Agent': OSV_USER_AGENT,
    })
    try:
        with urllib.request.urlopen(request, timeout=github_api.HTTP_TIMEOUT) as response:
            payload = json.load(response)
    except (urllib.error.URLError, ValueError, TimeoutError) as error:
        note(f'  OSV did not answer for {identifier}: {error}')
        return None
    return parse_timestamp(payload.get('published'))


def advisory_candidates(item, token, delay, cache, warnings):
    """Every publication date that could be this update's advisory.

    A matching Dependabot alert answers on its own: it names the
    package and the version the update moves to, so nothing in the
    body can be a better match, and asking further would be a request
    for an answer already held. Otherwise every identifier the body
    carries is dated, because a body can name several and they are not
    interchangeable.
    """
    published = alert_publication(item['repository'], item['title'], token, delay, cache, warnings)
    if published is not None:
        return [{'source': 'dependabot', 'advisory': None, 'published': published}]
    candidates = []
    for identifier in item['advisories']:
        if identifier.startswith('GHSA-'):
            published = advisory_publication(identifier, token)
            source = 'advisory'
        elif identifier.startswith('RUSTSEC-'):
            published = osv_publication(identifier)
            source = 'osv'
        else:
            continue
        if published is not None:
            candidates.append({'source': source, 'advisory': identifier, 'published': published})
    return candidates


def choose_advisory(candidates, start, end):
    """Which of an update's advisories dates it, and why that one.

    The newest advisory published inside the window, when there is
    one: that is the advisory the update is a reaction to. A crate
    pulled forward years after its advisory was published carries the
    old identifier too, and dating the update from that measures how
    long the advisory had existed rather than how fast the fleet
    reacted.
    """
    if not candidates:
        return None, None
    inside = [entry for entry in candidates if start <= entry['published'] < end]
    if inside:
        chosen = max(inside, key=lambda entry: entry['published'])
        reason = 'newest advisory published inside the window'
    else:
        chosen = max(candidates, key=lambda entry: entry['published'])
        reason = 'newest advisory found, none published inside the window'
    if chosen['source'] == 'dependabot':
        reason = 'the Dependabot alert for this package and fixed version'
    elif len(candidates) == 1:
        reason = 'the only advisory that could be dated'
    return chosen, reason


def security_latency(pull_requests, token, delay, warnings, start, end):
    """How long each security update took to arrive, by the source that raised it.

    Reported per source and never pooled: the sources publish on
    different pipelines, so one figure across them describes neither.
    Medians rather than means, because the sample holds both a fix
    that landed in hours and a years-old advisory fixed in passing,
    and no average of those two says anything.

    An advisory published before the window opened is reported in its
    own list and kept out of the reaction-time figure. It is a real
    fix, but what it measures is how long the advisory had been
    waiting, not how quickly the fleet answered it. An update whose
    advisory cannot be dated at all is listed as unresolved rather
    than dropped.
    """
    alert_cache = {}
    resolved = []
    unresolved = []
    for item in sorted(pull_requests, key=lambda item: item['created']):
        if not item['security']:
            continue
        candidates = advisory_candidates(item, token, delay, alert_cache, warnings)
        chosen, reason = choose_advisory(candidates, start, end)
        entry = {
            'repository': item['repository'],
            'number': item['number'],
            'title': item['title'],
            'created': item['created'],
            'stream': item['stream'],
            'row': item['row'],
            'advisories': item['advisories'],
        }
        if chosen is None:
            unresolved.append(entry)
            continue
        entry['source'] = chosen['source']
        entry['published'] = chosen['published']
        entry['advisory'] = chosen['advisory']
        entry['advisory_chosen_because'] = reason
        entry['published_in_window'] = start <= chosen['published'] < end
        entry['latency_hours'] = round(minutes_between(chosen['published'], item['created']) / 60.0, 1)
        resolved.append(entry)
    reaction = [entry for entry in resolved if entry['published_in_window']]
    pre_existing = [entry for entry in resolved if not entry['published_in_window']]
    by_source = {}
    for source in sorted({entry['source'] for entry in reaction}):
        latencies = [entry['latency_hours'] for entry in reaction if entry['source'] == source]
        by_source[source] = {
            'sample': len(latencies),
            'median_hours': round(statistics.median(latencies), 1),
            'shortest_hours': round(min(latencies), 1),
            'longest_hours': round(max(latencies), 1),
        }
    entries = resolved + unresolved
    per_stream = {stream: sum(1 for entry in entries if entry['stream'] == stream) for stream in STREAM_ORDER}
    return {'per_source': by_source, 'resolved': resolved, 'reaction': reaction, 'pre_existing': pre_existing,
            'unresolved': unresolved, 'per_stream': per_stream, 'security_pull_requests': len(entries)}


def throttle_shape(pull_requests):
    """What the hourly cap left behind in the creation timestamps.

    A cap cannot be read after the fact: the dashboard that showed it
    has been rewritten. What survives is the shape it leaves, a
    repository opening exactly the cap's worth in one pass and the
    rest in later ones, which is evidence of a held update rather than
    a measure of how many were held.
    """
    passes = {}
    for item in pull_requests:
        key = (item['repository'], item['created'].astimezone(UTC).replace(minute=0, second=0, microsecond=0))
        passes[key] = passes.get(key, 0) + 1
    busy = []
    flagged = []
    for (full_name, hour), count in sorted(passes.items(), key=lambda entry: (entry[0][0], entry[0][1])):
        if count < HOURLY_LIMIT:
            continue
        later = any(other[0] == full_name and other[1] > hour for other in passes)
        row = {'repository': full_name, 'hour': hour, 'sydney_day': sydney_day(hour), 'count': count,
               'more_later': later}
        busy.append(row)
        if count == HOURLY_LIMIT and later:
            flagged.append(row)
    return {
        'hourly_limit': HOURLY_LIMIT,
        'listing_threshold': HOURLY_LIMIT,
        'busiest_pass': max((row['count'] for row in busy), default=0),
        'passes_at_limit_with_a_tail': len(flagged),
        'passes': busy,
        'flagged': flagged,
    }


def dashboard_sections(body):
    """The rate-limited and pending sections of a dashboard, verbatim."""
    sections = []
    headings = list(SECTION_RE.finditer(body or ''))
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        block = body[match.start():end].strip()
        heading = block.splitlines()[0].lstrip('# ').strip().lower()
        if 'rate' in heading or 'pending' in heading:
            sections.append(block)
    return sections


def snapshot_dashboards(repositories, token, delay):
    """Read each repository's dependency dashboard as it stands right now.

    A point-in-time read and nothing more. Renovate rewrites the
    dashboard issue in place and GitHub serves no history of an issue
    body, so what a dashboard said last month cannot be recovered;
    this is only worth running while the window is open.
    """
    taken_at = datetime.datetime.now(tz=UTC)
    snapshots = []
    for full_name in repositories:
        note(f'  dashboard: {full_name}')
        url = f'{github_api.API_ROOT}/repos/{full_name}/issues?state=open&per_page={github_api.PAGE_SIZE}'
        dashboard = None
        for payload in pages(url, token, delay):
            for issue in payload:
                if issue.get('pull_request'):
                    continue
                if (issue.get('title') or '').strip().lower() == DASHBOARD_TITLE.lower():
                    dashboard = issue
                    break
            if dashboard:
                break
        if dashboard is None:
            snapshots.append({'repository': full_name, 'dashboard': None, 'sections': [],
                              'detail': 'no open dependency dashboard issue'})
            continue
        sections = dashboard_sections(dashboard.get('body') or '')
        snapshots.append({
            'repository': full_name,
            'dashboard': dashboard.get('number'),
            'sections': sections,
            'detail': 'no rate-limited or pending section' if not sections else None,
        })
    return {'taken_at': taken_at, 'point_in_time': True, 'dashboards': snapshots}


def table(headings, rows):
    """A markdown table, or a line saying there was nothing to put in one."""
    if not rows:
        return ['', '_Nothing to report._']
    lines = ['', '| ' + ' | '.join(headings) + ' |', '|' + '|'.join(['---'] * len(headings)) + '|']
    for row in rows:
        lines.append('| ' + ' | '.join('' if cell is None else str(cell) for cell in row) + ' |')
    return lines


def render_volume(result, lines):
    """The pull request volume tables."""
    volume = result['volume']
    lines.append('')
    lines.append(f'## Renovate pull requests: {volume["total"]}')
    lines.append('')
    lines.append(f'Selected by the `{BRANCH_PREFIX}` branch prefix. The same window by author '
                 f'`{BOT_AUTHOR}` alone gives {volume["author_total"]}, a difference of '
                 f'{volume["author_excess_percent"]}%.')
    lines.extend(table(['Repository', 'Renovate', f'Author {BOT_AUTHOR}'],
                       [(full_name, counts['renovate'], counts['author'])
                        for full_name, counts in sorted(volume['per_repository'].items())
                        if counts['renovate'] or counts['author']]))
    lines.extend(table(['Stream', 'Row', 'Pull requests', 'Of which security'],
                       [(stream, volume['per_stream'][stream]['row'] or '-',
                         volume['per_stream'][stream]['count'], volume['per_stream'][stream]['security'])
                        for stream in STREAM_ORDER]))
    lines.append('')
    lines.append(f'The streams are exclusive and sum to {volume["total"]}. Rows A, B and C are '
                 f'{volume["rows"]["A"]}, {volume["rows"]["B"]} and {volume["rows"]["C"]}; lock file '
                 'maintenance is counted and belongs to no row. Security is an attribute rather than a '
                 f'stream, so the {volume["security_total"]} security pull requests are already counted '
                 'in the streams they updated.')
    lines.extend(table([f'{SCHEDULE_TIMEZONE} day', 'Pull requests', 'Repositories'],
                       [(day, counts['count'], counts['repositories'])
                        for day, counts in sorted(volume['per_day'].items())]))


def render_ci_time(result, lines):
    """The CI-time share tables."""
    ci = result['ci_time']
    lines.append('')
    lines.append('## CI time')
    lines.append('')
    lines.append('Wall clock on a mixed pool of self-hosted runners, not billable minutes and not cost. '
                 'Merge-queue runs are included and attributed through the queued pull request.')
    lines.extend(table(['Measure', 'Renovate', 'All runs', 'Share'], [
        ('Runs', ci['renovate_runs'], ci['all_runs'], f'{ci["run_share_percent"]}%'),
        ('Wall-clock minutes', ci['renovate_minutes'], ci['all_minutes'], f'{ci["minute_share_percent"]}%'),
        ('Job minutes (Renovate only)', ci['renovate_job_minutes'], None, None),
        ('Merge-queue runs', ci['merge_queue_runs'], None, None),
    ]))


def render_cadence(result, lines):
    """The two cadence series and the queue delay."""
    cadence = result['cadence']
    lines.append('')
    lines.append('## Fleet run cadence')
    lines.append('')
    if cadence['retained_runs'] > RESULT_CAP:
        lines.append(f'The API lists {cadence["retained_runs"]} runs of `{FLEET_WORKFLOW}` in total, more than '
                     'the result cap, so the oldest cannot be asked for and how far back they go is unknown.')
    elif cadence['oldest_retained'] is None:
        lines.append(f'The API lists {cadence["retained_runs"]} runs of `{FLEET_WORKFLOW}` in total and the '
                     'oldest could not be read.')
    else:
        lines.append(f'The API lists {cadence["retained_runs"]} runs of `{FLEET_WORKFLOW}` in total, '
                     f'back to {cadence["oldest_retained"]}.')
    lines.append('')
    lines.append(f'This figure always reads `{FLEET_WORKFLOW}` in {result["organisation"]}/'
                 f'{FLEET_REPOSITORY}, because that is where the fleet pass runs.')
    if not result['repositories']['derived']:
        lines.append('')
        lines.append('Every figure above was narrowed to the repositories named on the command line. '
                     'This one was not: the fleet pass is one workflow whatever is being measured.')
    lines.extend(table(['Series', 'Runs', 'Per day', 'Median gap', 'Mean gap', 'Longest gap',
                        f'Gaps over {GAP_ALERT_MINUTES}m'],
                       [(name, series['runs'], series['runs_per_day'], series['median'], series['mean'],
                         series['longest'], series['over_threshold'])
                        for name, series in (('dispatch (created_at)', cadence['dispatch']),
                                             ('start (run_started_at)', cadence['start']))]))
    delay = cadence['queue_delay']
    longest = cadence['longest_queue_delay']
    lines.append('')
    if cadence['start_matches_dispatch']:
        lines.append('The start series is identical to the dispatch series here: a run of this workflow '
                     'starts when it is created, so the run-level figure adds nothing. The wait below is '
                     'what the dispatch series cannot see.')
        lines.append('')
    lines.append(f'Queue delay over {delay["count"]} runs, taken from {cadence["queue_delay_rule"]}: '
                 f'median {delay["median"]}m, mean {delay["mean"]}m, longest {delay["longest"]}m on run '
                 f'{longest["run"]} job {longest["job"]}. Successes: {cadence["successes"]}.')


def render_security(result, lines):
    """Security latency, per source, with the unresolved list."""
    security = result['security']
    lines.append('')
    lines.append('## Security latency')
    lines.append('')
    lines.append(f'Pull requests marked `{SECURITY_SUFFIX}`: {security["security_pull_requests"]}, of '
                 f'which {len(security["reaction"])} answer an advisory published inside the window. '
                 'Medians per source, because the sources publish on different pipelines and because a '
                 'sample holding both a same-day fix and a years-old advisory has no useful mean.')
    lines.extend(table(['Source', 'Sample', 'Median hours', 'Shortest hours', 'Longest hours'],
                       [(source, figures['sample'], figures['median_hours'], figures['shortest_hours'],
                         figures['longest_hours'])
                        for source, figures in sorted(security['per_source'].items())]))
    lines.extend(table(['Repository', 'PR', 'Source', 'Advisory', 'Published', 'Opened', 'Latency hours'],
                       [(entry['repository'], entry['number'], entry['source'], entry['advisory'] or '-',
                         entry['published'], entry['created'], entry['latency_hours'])
                        for entry in security['reaction']]))
    lines.append('')
    lines.append(f'Advisories published before the window opened: {len(security["pre_existing"])}. These '
                 'are real fixes, but their latency measures how long the advisory had been waiting '
                 'rather than how quickly it was answered, so they are listed and left out of the '
                 'figures above.')
    lines.extend(table(['Repository', 'PR', 'Source', 'Advisory', 'Published', 'Opened', 'Hours since published'],
                       [(entry['repository'], entry['number'], entry['source'], entry['advisory'] or '-',
                         entry['published'], entry['created'], entry['latency_hours'])
                        for entry in security['pre_existing']]))
    lines.extend(table(['PR', 'Advisory taken', 'Why that one'],
                       [(f'{entry["repository"]}#{entry["number"]}', entry['advisory'] or 'none',
                         entry['advisory_chosen_because'])
                        for entry in security['resolved'] if len(entry['advisories']) > 1]))
    lines.append('')
    lines.append(f'Unresolved: {len(security["unresolved"])}.')
    lines.extend(table(['Repository', 'PR', 'Title', 'Advisories'],
                       [(entry['repository'], entry['number'], entry['title'],
                         ', '.join(entry['advisories']) or 'none found')
                        for entry in security['unresolved']]))
    lines.append('')
    lines.append('By the stream each one updated: ' + ', '.join(
        f'{stream} {count}' for stream, count in security['per_stream'].items()) + '.')


def render_throttle(result, lines):
    """What the hourly cap's signature looks like in the window."""
    throttle = result['throttle']
    lines.append('')
    lines.append('## Held updates')
    lines.append('')
    lines.append(f'Inferred from creation timestamps against an hourly cap of '
                 f'{throttle["hourly_limit"]}: {throttle["passes_at_limit_with_a_tail"]} passes opened '
                 'exactly the cap and had more arrive later. That is evidence an update was held, not '
                 'a count of how many were.')
    lines.append('')
    lines.append(f'The table lists only passes that opened {throttle["listing_threshold"]} or more pull '
                 'requests in one hour, so an empty table means no repository reached the cap in a '
                 'single pass -- not that nothing was held.')
    lines.extend(table(['Repository', 'Hour (UTC)', f'{SCHEDULE_TIMEZONE} day', 'Pull requests', 'More later'],
                       [(row['repository'], row['hour'], row['sydney_day'], row['count'], row['more_later'])
                        for row in throttle['passes']]))


def render_markdown(result):
    """The whole measurement as markdown, ready to paste into a record."""
    window = result['window']
    lines = [f'# Renovate measurement: {result["organisation"]} '
             f'{window["from"]} to {window["to"]}']
    lines.append('')
    lines.append(f'The window dates are read in `{window["timezone"]}`, which resolves to '
                 f'{window["start"]} up to but not including {window["end"]} -- the start taken as a '
                 f'{window["from_read_as"]} and the end as a {window["to_read_as"]}. Day buckets below '
                 f'are {SCHEDULE_TIMEZONE} days. Listings were asked for the UTC days '
                 f'{window["created_filter"]} and filtered to those instants.')
    lines.append('')
    repositories = result['repositories']
    if repositories['derived']:
        lines.append(f'{repositories["seen"]} repositories in {result["organisation"]}, '
                     f'{len(repositories["managed"])} of them managed by Renovate:')
    else:
        lines.append(f'{len(repositories["managed"])} repositories named on the command line rather '
                     'than derived, so these figures cover part of the fleet only:')
    lines.append('')
    for full_name in repositories['managed']:
        lines.append(f'- {full_name}')
    render_volume(result, lines)
    render_ci_time(result, lines)
    render_cadence(result, lines)
    render_security(result, lines)
    render_throttle(result, lines)
    if result['warnings']:
        lines.append('')
        lines.append('## Warnings')
        lines.append('')
        for warning in result['warnings']:
            lines.append(f'- {warning}')
    return '\n'.join(lines)


def render_snapshot_markdown(result):
    """The dashboard snapshot as markdown."""
    lines = [f'# Dependency dashboard snapshot: {result["organisation"]}', '',
             f'Read at {result["taken_at"]}. A point-in-time read: Renovate rewrites these issues in '
             'place and GitHub serves no history of an issue body, so this cannot be taken later.']
    for entry in result['dashboards']:
        lines.append('')
        lines.append(f'## {entry["repository"]}')
        lines.append('')
        if entry['dashboard'] is None or not entry['sections']:
            lines.append(f'_{entry["detail"]}: nothing recorded for this repository, which is not the '
                         'same as nothing being held._')
            continue
        for section in entry['sections']:
            lines.append('')
            lines.append(section)
    return '\n'.join(lines)


def summarise_volume(pull_requests, repositories, authors):
    """The volume figures, from the selected pull requests and the author counts."""
    per_repository = {}
    for full_name in repositories:
        renovate = sum(1 for item in pull_requests if item['repository'] == full_name)
        per_repository[full_name] = {'renovate': renovate, 'author': authors.get(full_name, 0)}
    per_stream = {}
    for stream in STREAM_ORDER:
        members = [item for item in pull_requests if item['stream'] == stream]
        per_stream[stream] = {'count': len(members), 'row': STREAM_ROWS[stream],
                              'security': sum(1 for item in members if item['security'])}
    per_day = {}
    for item in pull_requests:
        day = per_day.setdefault(item['sydney_day'], {'count': 0, 'repositories': 0, 'names': set()})
        day['count'] += 1
        day['names'].add(item['repository'])
    for day in per_day.values():
        day['repositories'] = len(day['names'])
        day['names'] = sorted(day['names'])
    author_total = sum(authors.values())
    total = len(pull_requests)
    return {
        'total': total,
        'author_total': author_total,
        'author_excess_percent': share(author_total - total, total),
        'security_total': sum(1 for item in pull_requests if item['security']),
        'per_repository': per_repository,
        'per_stream': per_stream,
        'per_day': per_day,
        'rows': {row: sum(figures['count'] for stream, figures in per_stream.items()
                          if STREAM_ROWS[stream] == row)
                 for row in ('A', 'B', 'C')},
        'unlettered': sum(figures['count'] for stream, figures in per_stream.items()
                          if STREAM_ROWS[stream] is None),
        'pull_requests': pull_requests,
    }


def repository_set(args, token):
    """The repositories to measure, derived unless the operator named some.

    Derived by the same rule Renovate applies, so the set measured is
    the set managed. A named set is for narrowing a run to one
    repository; it says so in the output, because a figure measured
    over part of the fleet is not the fleet's figure.
    """
    if args.repo:
        managed = sorted(name if '/' in name else f'{args.org}/{name}' for name in args.repo)
        note(f'measuring {len(managed)} repositories named on the command line, not the derived set')
        return {'seen': None, 'managed': managed, 'derived': False}
    managed, seen = github_api.managed_repositories(args.org, token)
    note(f'{seen} repositories in {args.org}, {len(managed)} of them managed by Renovate')
    for full_name in managed:
        note(f'  {full_name}')
    return {'seen': seen, 'managed': managed, 'derived': True}


def emit(result, as_json, renderer):
    """Write the result to stdout, as JSON or as markdown.

    In JSON mode stdout carries one document and nothing else, so that
    the output of a run can be fed to something that parses it.
    """
    if as_json:
        json.dump(result, sys.stdout, indent=2, sort_keys=True, default=_jsonable)
        print()
    else:
        print(renderer(result))


def _jsonable(value):
    """Datetimes as ISO strings; anything else is a bug worth seeing."""
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    raise TypeError(f'cannot serialise {type(value).__name__}')


def build_parser():
    parser = argparse.ArgumentParser(description='Measure the load Renovate puts on the organisation')
    parser.add_argument('--org', default='shakenfist', help='GitHub organisation to measure')
    parser.add_argument('--from', dest='from_date', metavar='WHEN',
                        help='where the window starts: an ISO date, meaning midnight in '
                             '--window-timezone, or an ISO instant, taken as written')
    parser.add_argument('--to', dest='to_date', metavar='WHEN',
                        help='where the window ends: an ISO date, whose whole day is included, or an '
                             'ISO instant, which is the first moment left out')
    parser.add_argument('--window-timezone', dest='window_timezone', default='sydney',
                        choices=sorted(WINDOW_TIMEZONES),
                        help='the timezone the window dates are read in. The default is the one the '
                             'update schedule is written in, which is the only one whose day '
                             'boundaries fall where the batches do; utc is for reconciling against a '
                             'figure that was counted on UTC dates')
    parser.add_argument('--json', action='store_true', dest='as_json',
                        help='write the measurement as JSON on stdout, with nothing else on it')
    parser.add_argument('--delay', type=float, default=0.0, metavar='SECONDS',
                        help='wait this long between requests, to stay clear of the rate limit')
    parser.add_argument('--repo', action='append', default=[], metavar='OWNER/NAME',
                        help='measure only these repositories instead of the derived set, for a '
                             'narrow run; repeatable, and a bare name is read as being in --org')
    parser.add_argument('--snapshot-dashboards', action='store_true', dest='snapshot',
                        help='instead of measuring a window, record each dependency dashboard as it '
                             'stands right now, which is the only time it can be read')
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)

    token = os.environ.get('RENOVATE_TOKEN')
    if not token:
        note('RENOVATE_TOKEN is not set, so there is nothing to measure')
        return 1

    if not args.snapshot and not (args.from_date and args.to_date):
        note('--from and --to are both required unless --snapshot-dashboards is given')
        return 1

    tzinfo = WINDOW_TIMEZONES[args.window_timezone]
    bounds = None
    if args.from_date and args.to_date:
        try:
            bounds = window_bounds(args.from_date, args.to_date, tzinfo)
        except ValueError as error:
            note(f'the window is not a pair of ISO dates or instants: {error}')
            return 1
        if bounds[1] <= bounds[0]:
            note(f'the window ends ({bounds[1].isoformat()}) before it starts ({bounds[0].isoformat()})')
            return 1

    try:
        repositories = repository_set(args, token)
        if args.snapshot:
            result = {'organisation': args.org, 'repositories': repositories}
            result.update(snapshot_dashboards(repositories['managed'], token, args.delay))
            emit(result, args.as_json, render_snapshot_markdown)
            return 0

        start, end, from_kind, to_kind = bounds
        note(f'window {args.from_date}..{args.to_date} read in {args.window_timezone} is '
             f'{start.isoformat()} to {end.isoformat()}, from the start as a {from_kind} and the end '
             f'as a {to_kind}')
        warnings = []
        branch_cache = {}
        pull_requests = renovate_pull_requests(repositories['managed'], token, start, end, args.delay, warnings)
        for item in pull_requests:
            branch_cache[(item['repository'], item['number'])] = item['branch']
        authors = author_counts(repositories['managed'], token, search_window(start, end, tzinfo), args.delay)
        result = {
            'organisation': args.org,
            'window': {'from': args.from_date, 'to': args.to_date, 'timezone': args.window_timezone,
                       'start': start, 'end': end, 'from_read_as': from_kind, 'to_read_as': to_kind,
                       'created_filter': '..'.join(str(day) for day in created_filter_dates(start, end)),
                       'day_boundary_timezone': SCHEDULE_TIMEZONE},
            'repositories': repositories,
            'volume': summarise_volume(pull_requests, repositories['managed'], authors),
            'ci_time': ci_time(repositories['managed'], token, start, end, args.delay, warnings,
                               branch_cache),
            'cadence': fleet_cadence(args.org, token, start, end, args.delay, warnings),
            'security': security_latency(pull_requests, token, args.delay, warnings, start, end),
            'throttle': throttle_shape(pull_requests),
            'warnings': warnings,
        }
    except github_api.GitHubApiError as error:
        note(f'{error}')
        return 1

    emit(result, args.as_json, render_markdown)
    for warning in warnings:
        note(f'warning: {warning}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
