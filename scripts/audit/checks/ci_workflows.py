"""The criteria about what CI does and how it is wired.

Permissions, linting, secret scanning, the devpi fallback the
self-hosted runners depend on, what a workflow hands to one it calls,
and whether a workflow that fires unattended has ever actually worked.

These are the criteria most often about a workflow's shape rather than
its content. The larger ones have modules of their own, each named for
what it measures.
"""

import base64
import json
import os
import re
import urllib.parse

from audit.check import Check, ToolFailure
from audit.files import SECRET_SCANNERS, workflow_has_permissions
from audit.text.pre_commit import item_value, scan_pre_commit_yaml
from audit.text.workflows import jobs_inheriting_secrets


# The local devpi PyPI cache. A job that points pip at it via
# PIP_INDEX_URL must also set PIP_EXTRA_INDEX_URL (pypi) as a fallback:
# devpi's root/pypi mirror serves an empty index the first time it is
# asked for a package it has not cached, so without a fallback pip
# reports "from versions: none" and the job fails on that cold-cache
# miss. Matches both the LAN address and the TLS hostname.
DEVPI_INDEX_RE = re.compile(
    r'PIP_INDEX_URL\s*:\s*\S*'
    r'(?:192\.168\.1\.15:3141|devpi\.home\.stillhq\.com)'
)


PIP_EXTRA_INDEX_RE = re.compile(r'PIP_EXTRA_INDEX_URL\s*:')


# The devpi PyPI cache moved to 192.168.1.15 some time ago; the old
# 192.168.1.4 address no longer resolves to a running server, so any
# workflow still pointing pip at it fails every install. The negative
# lookahead stops 192.168.1.4 from also matching 192.168.1.40 through
# 192.168.1.49.
DEVPI_STALE_IP_RE = re.compile(r'192\.168\.1\.4(?!\d)')


DEVPI_CURRENT_IP = '192.168.1.15'


def env_mapping_has_sibling(lines, idx, pattern):
    """Whether a sibling key in the same YAML mapping matches pattern.

    `lines[idx]` is a mapping key (e.g. PIP_INDEX_URL). We scan the
    contiguous run of lines belonging to the same mapping -- those
    indented at least as far as `lines[idx]`, with blank lines treated
    as continuation -- and return True if any line at exactly that
    key's indentation matches `pattern`. Scoping to a single env block
    means an unrelated job elsewhere in the same workflow file cannot
    mask a missing fallback.
    """
    def indent_of(s):
        return len(s) - len(s.lstrip())

    indent = indent_of(lines[idx])

    start = idx
    while start > 0:
        prev = lines[start - 1]
        if prev.strip() == '' or indent_of(prev) >= indent:
            start -= 1
        else:
            break
    end = idx
    while end + 1 < len(lines):
        nxt = lines[end + 1]
        if nxt.strip() == '' or indent_of(nxt) >= indent:
            end += 1
        else:
            break

    for j in range(start, end + 1):
        line = lines[j]
        if (line.strip() and indent_of(line) == indent
                and pattern.search(line)):
            return True
    return False


class WorkflowPermissions(Check):
    id = 'workflow-permissions'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards'
    column = 'Permissions'

    def run(self, repo):
        """Check all workflows have top-level permissions blocks."""
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        missing = [
            wf for wf in workflows
            if not workflow_has_permissions(repo, wf)
        ]

        if missing:
            return self.fail(
                f'{len(missing)} workflow(s) missing top-level '
                f'permissions: {", ".join(sorted(missing))}', missing=sorted(missing))
        return self.ok(
            f'All {len(workflows)} workflows have '
            f'top-level permissions')


class PreCommitConfig(Check):
    id = 'pre-commit-config'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (linting)'
    column = 'Linting'

    def run(self, repo):
        """Check for .pre-commit-config.yaml."""
        if not repo.exists('.pre-commit-config.yaml'):
            return self.fail('Missing .pre-commit-config.yaml')
        return self.ok('.pre-commit-config.yaml exists')


class DevpiFallback(Check):
    id = 'devpi-fallback'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (devpi cache fallback)'
    column = 'devpi fallback'

    def run(self, repo):
        """Check devpi-backed jobs set a pypi fallback index.

        A job that points pip at the local devpi cache via PIP_INDEX_URL
        must also set PIP_EXTRA_INDEX_URL in the same env block so a devpi
        cold-cache miss (an empty index for a first-touch package) falls
        back to pypi instead of failing the job with "from versions:
        none".
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        devpi_seen = False
        offenders = []
        for wf in sorted(repo.workflows()):
            lines = repo.workflow(wf).splitlines()

            for i, line in enumerate(lines):
                if not DEVPI_INDEX_RE.search(line):
                    continue
                devpi_seen = True
                if not env_mapping_has_sibling(
                    lines, i, PIP_EXTRA_INDEX_RE
                ):
                    offenders.append(f'{wf}:{i + 1}')

        if not devpi_seen:
            return self.skip('No jobs use the local devpi cache')
        if offenders:
            return self.fail(
                f'{len(offenders)} devpi-backed env block(s) missing '
                f'a PIP_EXTRA_INDEX_URL pypi fallback: '
                f'{", ".join(offenders)}. Add '
                f'"PIP_EXTRA_INDEX_URL: https://pypi.org/simple/" '
                f'alongside PIP_INDEX_URL so a devpi cold-cache miss '
                f'(empty index for a first-touch package) falls back '
                f'to pypi instead of failing with '
                f'"from versions: none"')
        return self.ok('All devpi-backed jobs set a PIP_EXTRA_INDEX_URL fallback')


class DevpiStaleIp(Check):
    id = 'devpi-stale-ip'
    spec = 'docs/audits/workflow-standards.md'
    template = None
    issue_title = 'Workflow standards (devpi cache address)'
    column = 'devpi IP'

    def run(self, repo):
        """Check workflows do not reference the retired devpi address.

        The devpi PyPI cache moved to 192.168.1.15; the old 192.168.1.4
        host no longer exists, so a job still pointing pip at it (via
        PIP_INDEX_URL, PIP_TRUSTED_HOST, or anywhere else) fails every
        install. Flag any workflow line referencing the retired address.
        """
        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        offenders = []
        for wf in sorted(repo.workflows()):
            lines = repo.workflow(wf).splitlines()

            for i, line in enumerate(lines):
                if DEVPI_STALE_IP_RE.search(line):
                    offenders.append(f'{wf}:{i + 1}')

        if offenders:
            return self.fail(
                f'{len(offenders)} reference(s) to the retired devpi '
                f'address 192.168.1.4: {", ".join(offenders)}. The '
                f'devpi PyPI cache now lives at {DEVPI_CURRENT_IP}; '
                f'point PIP_INDEX_URL/PIP_TRUSTED_HOST there instead '
                f'(192.168.1.4 no longer exists, so pip fails every '
                f'install against it)')
        return self.ok('No references to the retired devpi address')


class SecretScanningCi(Check):
    id = 'secret-scanning-ci'
    spec = 'docs/audits/secret-handling.md'
    template = None
    issue_title = 'Secret scanning in CI'

    def run(self, repo):
        """Check a repository secret scanner runs in CI.

        Any of the scanners in SECRET_SCANNERS, invoked from any
        workflow, satisfies this. We deliberately do not check how it
        is invoked or on which triggers -- a scanner running at all is
        the step change, and pinning the invocation would make the
        check brittle against reasonable variation.

        Note this covers only the scanner. The credential handling
        patterns in docs/audits/secret-handling.md are review criteria; a
        pass here does not mean a project keeps credentials out of its
        logs.
        """
        if repo.props['is_docs_only']:
            return self.skip('Documentation-only repository')

        if not repo.props['has_workflows_dir']:
            return self.skip('No .github/workflows/ directory')

        workflows = repo.workflows()
        if not workflows:
            return self.skip('No workflow files found')

        for workflow in workflows:
            content = repo.workflow(workflow)

            # Full-line comments do not count. Workflows routinely mention
            # a scanner in a header comment explaining that some other
            # workflow runs it, and matching those would report a project
            # as compliant for describing the thing it does not do.
            content = '\n'.join(
                line for line in content.splitlines()
                if not line.lstrip().startswith('#')
            )

            for scanner in SECRET_SCANNERS:
                if scanner in content:
                    return self.ok(f'{scanner} runs in {workflow}')

        return self.fail(
            f'No secret scanner in CI; expected one of '
            f'{", ".join(SECRET_SCANNERS)} in a workflow')


# The events that fire with nobody watching. A pull_request or
# merge_group run fails in front of whoever opened the pull request,
# and a workflow_dispatch run in front of whoever started it; a
# scheduled run, or one fired by a push to the default branch, fails in
# front of nobody. Those are the ones that can sit broken for a week.
UNWATCHED_EVENTS = frozenset({'schedule', 'push'})


# The conclusions that mean the workflow ran and did not work.
# `cancelled` is left out because concurrency groups cancel superseded
# runs as a matter of course, and `skipped` because a run whose jobs
# were all guarded off -- the review automation on a comment that was
# not a command, say -- is a workflow deciding not to act, not one
# failing to.
FAILED_CONCLUSIONS = frozenset({'failure', 'startup_failure', 'timed_out'})


# How many unwatched failures, with no success ever, make a finding.
# One failure is a workflow installed an hour ago whose first run hit a
# flake; three is a pattern. An hourly workflow reaches it within the
# day it was installed and a daily one within three days, but the
# finding only appears at the next scheduled audit, which runs weekly:
# up to about ten days for a daily workflow, and three weeks or more
# for a weekly one.
NEVER_SUCCEEDED_MIN_FAILURES = 3


class ScheduledWorkflowHealth(Check):
    id = 'scheduled-workflow-health'
    spec = 'docs/audits/scheduled-workflow-health.md'
    template = None
    issue_title = 'Scheduled workflow health'

    def applies(self, repo):
        if not repo.props['has_workflows_dir']:
            return 'No .github/workflows/ directory'
        if not repo.workflows():
            return 'No workflow files found'
        return None

    def run(self, repo):
        """Check no unwatched workflow has failed and never succeeded.

        A scheduled workflow that has never worked is indistinguishable,
        from outside, from one nobody has needed yet: both are silent
        (shakenfist/development#165). Every other criterion that looks
        at a workflow looks at its shape, and a workflow missing the
        secret it needs has a perfect shape.

        Only a workflow that has *never* succeeded on the default
        branch is a finding. One that worked for months and broke
        yesterday is a different defect with a different fix, and
        reporting it here would make the criterion noisy enough to be
        ignored. A success from any event counts -- a manual dispatch
        that worked proves the installation was finished -- while only
        unwatched failures count towards the threshold, and a workflow
        that has never fired at all (release.yml before the first
        release) has no failures to count.

        The finding does not diagnose. The reason is in the run's log,
        which needs more access than the audit has, and "this has never
        worked" is what the reader needs to know to go and look.
        """
        client = repo.github
        base = f'repos/{repo.org}/{repo.name}'
        result = client.api_answer(base, 'the default branch', jq='.default_branch')
        branch = result.stdout.strip()

        result = client.api_answer(f'{base}/actions/workflows?per_page=100', 'workflows')
        try:
            registered = json.loads(result.stdout)['workflows']
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            raise ToolFailure(f'Could not parse the workflows response: {e!r}') from e
        if not isinstance(registered, list) or not all(
                isinstance(w, dict) and 'id' in w for w in registered):
            raise ToolFailure('Could not parse the workflows response: expected a list of workflows')

        # GitHub keeps a workflow registered after its file is
        # deleted, and lists dynamic ones (Pages, Dependabot) that
        # have no file at all. Only the files in the checkout are
        # this repository's to fix.
        present = set(repo.workflows())
        examined = 0
        findings = []
        for workflow in sorted(registered, key=lambda w: w.get('path', '')):
            path = workflow.get('path', '')
            name = os.path.basename(path)
            if path != f'.github/workflows/{name}' or name not in present:
                continue
            if workflow.get('state') != 'active':
                continue
            examined += 1

            runs = f'{base}/actions/workflows/{workflow["id"]}/runs?branch={branch}'
            result = client.api_answer(
                f'{runs}&status=success&per_page=1', f'the runs of {name}', jq='.total_count')
            if result.stdout.strip() != '0':
                continue

            result = client.api_answer(
                f'{runs}&per_page=100', f'the runs of {name}',
                jq='[.workflow_runs[] | {event, conclusion, created_at, html_url}]')
            try:
                history = json.loads(result.stdout)
            except json.JSONDecodeError as e:
                raise ToolFailure(f'Could not parse the runs of {name}: {e}') from e
            if not isinstance(history, list) or not all(isinstance(run, dict) for run in history):
                raise ToolFailure(f'Could not parse the runs of {name}: expected a list of runs')

            failed = [
                run for run in history
                if run.get('event') in UNWATCHED_EVENTS
                and run.get('conclusion') in FAILED_CONCLUSIONS
            ]
            if len(failed) < NEVER_SUCCEEDED_MIN_FAILURES:
                continue
            latest = failed[0]
            events = '/'.join(sorted({run['event'] for run in failed}))
            findings.append(
                f'{name}: {len(failed)} {events} run(s) on {branch} '
                f'failed and none has ever succeeded; most recent '
                f'{latest.get("created_at", "")[:10]} '
                f'{latest.get("html_url", "")}'.rstrip())

        if findings:
            return self.fail(
                f'{len(findings)} workflow(s) that fire unattended have '
                f'failed on {branch} at least '
                f'{NEVER_SUCCEEDED_MIN_FAILURES} times and never once '
                f'succeeded, so whatever they are meant to do has never '
                f'happened. The usual cause is an installation that was '
                f'not finished -- a missing secret, or an organisation '
                f'secret not granted to this repository -- and the '
                f'reason is in the log of the linked run',
                findings=findings)
        return self.ok(
            f'No unattended workflow among {examined} has failed '
            f'without ever succeeding')


# Callees whose "secrets: inherit" is already a finding under their own
# criterion, with an explanation specific to that workflow. Reporting
# them here as well would file two issues for one line.
SECRETS_INHERIT_OWNED_ELSEWHERE = {
    'export-repo-config.yml': 'export-repo-config',
    'pr-auto-review.yml': 'ci-review-automation',
}


class ReusableWorkflowSecrets(Check):
    id = 'reusable-workflow-secrets'
    spec = 'docs/audits/reusable-workflow-secrets.md'
    template = None
    issue_title = 'Reusable workflow secrets'

    def applies(self, repo):
        if not repo.props['has_workflows_dir']:
            return 'No .github/workflows/ directory'
        if not repo.workflows():
            return 'No workflow files found'
        return None

    def run(self, repo):
        """Check no job calls a reusable workflow with "secrets: inherit".

        "secrets: inherit" hands the callee every secret the calling
        job can see, and most of the fleet's callees live in
        shakenfist/actions and are called at @main, so what can read
        them is whatever that branch holds at the time rather than
        anything reviewed in the calling repository
        (shakenfist/development#153). The fleet convention is instead
        that a reusable workflow declares each secret it reads under
        on.workflow_call.secrets and the caller passes it by name. A
        callee that reads none is passed nothing. Which callees read
        what is not this check's business: it reports the inherit, and
        the spec records what the fleet's callees were found to read.

        Local callees ("uses: ./.github/workflows/...") are measured
        too. The moving-ref half does not apply to them, but a declared
        list is still what makes a secret being read visible in review,
        and one rule is easier to hold than one with an exception.

        The two callees with criteria of their own are left to those
        criteria (SECRETS_INHERIT_OWNED_ELSEWHERE).
        """
        findings = []
        for wf in sorted(repo.workflows()):
            content = repo.read(os.path.join('.github', 'workflows', wf))
            if content is None:
                continue
            for job, callee in jobs_inheriting_secrets(content):
                name = callee.split('@')[0].rsplit('/', 1)[-1]
                if name in SECRETS_INHERIT_OWNED_ELSEWHERE:
                    continue
                findings.append(f'{wf}: job {job} calls {callee}')

        if findings:
            return self.fail(
                f'{len(findings)} job(s) pass "secrets: inherit" to a '
                f'reusable workflow, handing it every secret this '
                f'repository holds. Declare the secrets the called '
                f'workflow reads under on.workflow_call.secrets and pass '
                f'those by name; if it reads none, delete the line',
                findings=findings)
        return self.ok('No job passes "secrets: inherit" to a reusable workflow')


# The Node versions that send nodeenv to the newest release on
# nodejs.org. `default` is pre-commit's own value when nothing pins one:
# it uses a system Node where `node` and `npm` are on the PATH, and
# otherwise downloads, which is the case on a runner without Node.
# `latest` always downloads. The newest release can be one nodeenv cannot
# parse -- `v27.0.0-alpha.0.0.0` stopped every such runner before any
# hook ran -- and it moves under the repository whatever it pins.
UNPINNED_NODE_VERSIONS = ('default', 'latest')


# A hook repository pre-commit would clone from GitHub, in the spellings
# a config uses for one. Only these can be read through the API.
GITHUB_HOOK_REPO_RE = re.compile(
    r'^(?:https?://|ssh://git@|git@)github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$')


def hook_manifest(client, owner, name, rev):
    """The hooks a GitHub repository's .pre-commit-hooks.yaml declares at rev.

    Returns {hook id: (language, language_version)}, with None for a
    key the manifest does not set or leaves empty. GitHub not answering, and a rev or
    manifest that does not exist, both raise ToolFailure: pre-commit
    could not install from that rev either, and which language the hook
    would have used is not something the audit can guess.
    """
    ref = urllib.parse.quote(rev, safe='')
    path = f'repos/{owner}/{name}/contents/.pre-commit-hooks.yaml?ref={ref}'
    what = f'the hook manifest of {owner}/{name} at {rev}'
    result = client.api_answer(path, what, jq='.content')
    try:
        text = base64.b64decode(result.stdout).decode('utf-8', errors='replace')
    except ValueError as e:
        raise ToolFailure(f'Could not decode {what}: {e}') from e
    return {item_value(hook, 'id'): (item_value(hook, 'language') or None,
                                     item_value(hook, 'language_version') or None)
            for hook in scan_pre_commit_yaml(text).hooks()}


class PreCommitNodeVersion(Check):
    id = 'pre-commit-node-version'
    spec = 'docs/audits/pre-commit-node-version.md'
    template = None
    issue_title = 'Pre-commit Node version'

    def applies(self, repo):
        if not repo.isfile('.pre-commit-config.yaml'):
            return 'No .pre-commit-config.yaml'
        return None

    def run(self, repo):
        """Check every pre-commit hook built with nodeenv pins its Node.

        A hook is built with nodeenv when its language is `node`. A
        local hook states its language in the config. A remote hook's
        comes from the hook repository's .pre-commit-hooks.yaml at the
        pinned rev, unless the config overrides it, so the manifest is
        fetched for every remote hook whose language or Node version
        the config alone does not settle.

        The effective version follows pre-commit's own precedence: the
        hook's `language_version` in the config, then the manifest's,
        then `default_language_version.node`, then `default`. Only
        `default` and `latest` fail; `lts`, an explicit version and
        `system` all name what will run.

        A `default_language_version` the scanner cannot read as a
        mapping is an error rather than a verdict: read as absent, it
        would fail a repository that may well pin Node there.
        """
        config = scan_pre_commit_yaml(repo.read('.pre-commit-config.yaml') or '')
        defaults = config.top.get('default_language_version', [])
        if defaults and defaults[-1] and 'default_language_version' not in config.sections:
            raise ToolFailure(f'Could not read default_language_version: {defaults[-1]} '
                              f'as a mapping in .pre-commit-config.yaml')
        default_node = config.sections.get('default_language_version', {}).get('node')
        manifests = {}
        pinned = []
        unpinned = []
        unmeasured = []
        for hook in config.hooks():
            hook_id = item_value(hook, 'id')
            entry = hook['parent']
            source = item_value(entry, 'repo') if entry is not None else None
            # An empty value is YAML's null: the key is as good as unset.
            language = item_value(hook, 'language') or None
            version = item_value(hook, 'language_version') or None

            remote = source not in (None, 'local', 'meta')
            if remote and (language is None or (language == 'node' and version is None)):
                found = GITHUB_HOOK_REPO_RE.match(source)
                rev = item_value(entry, 'rev')
                if not found or not rev:
                    unmeasured.append(f'{hook_id} ({source})')
                    continue
                key = (found.group(1), found.group(2), rev)
                if key not in manifests:
                    manifests[key] = hook_manifest(repo.github, *key)
                if hook_id not in manifests[key]:
                    unmeasured.append(f'{hook_id} (not in {source} at {rev})')
                    continue
                manifest_language, manifest_version = manifests[key][hook_id]
                language = language or manifest_language
                version = version if version is not None else manifest_version

            if language != 'node':
                continue
            if version in (None, 'default'):
                version = default_node or 'default'
            (unpinned if version in UNPINNED_NODE_VERSIONS else pinned).append(f'{hook_id} ({version})')

        note = f'; not measured: {", ".join(unmeasured)}' if unmeasured else ''
        if unpinned:
            return self.fail(
                f'{", ".join(unpinned)} build(s) Node with nodeenv from the newest '
                f'release on nodejs.org; set language_version: lts on the hook, or '
                f'default_language_version: node: lts{note}',
                findings=unpinned)
        if not pinned:
            return self.skip(f'No pre-commit hook is built with Node{note}')
        return self.ok(f'Node is pinned for {", ".join(pinned)}{note}')
