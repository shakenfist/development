"""The criteria about what a fork's pull request can reach.

fork-guards holds a repository to the posture it declares, and
fork-inventory to a written entry for each self-hosted job a fork can
start. Both read the same jobs, through fork_lane_jobs(). How one job is
read is in audit/text/fork_jobs.py.
"""

import json
import os

from audit.check import Check
from audit.text.fork_jobs import (
    FORK_GUARD_RE, fork_event_pin, fork_guard_allowlisted, fork_lane_self_hosted,
    fork_trigger_events, job_runs_head_content,
)
from audit.text.markdown import iter_markdown_headings, normalise_heading
from audit.text.workflows import job_level_keys, workflow_job_blocks, workflow_job_key_lines


#: Where a repository declares how it handles fork pull requests.
FORK_POSTURE_FILE = '.github/fork-posture.json'


#: The postures a declaration may state: `guards` refuses forks job by
#: job, `approval` holds every external contributor's run for a
#: maintainer, `both` does each. A value outside these three is a typo
#: rather than a fourth posture, and is reported as one.
FORK_POSTURES = ('guards', 'approval', 'both')


def fork_lane_jobs(repo):
    """Every job a fork's pull request reaches, with what decides its verdict.

    Reachability is re-derived here rather than read from a survey
    file: the audit runs against one repository's checkout, so no
    cross-repository reading of the question is present or
    authoritative. A workflow is reachable when it declares a fork
    event, or when a job in a reachable workflow calls it locally and
    that calling job is itself neither guarded nor pinned to another
    event; a callee reached only through guarded or pinned callers
    inherits nothing.

    Returns a record per job of a reachable workflow, pinned jobs
    excluded, each carrying the events that reach it, whether its
    runner is self-hosted (None where the value does not resolve),
    whether a guard makes it skip for a fork, whether its `runs-on:`
    carries the allowlist marker, and whether it runs head content.
    """
    contents = {name: repo.workflow(name) for name in sorted(repo.workflows())}
    jobs = {name: workflow_job_blocks(content)
            for name, content in contents.items() if content is not None}
    key_lines = {name: workflow_job_key_lines(contents[name]) for name in jobs}

    events = {name: set(fork_trigger_events(contents[name])) for name in jobs}
    events = {name: found for name, found in events.items() if found}
    changed = True
    while changed:
        changed = False
        for name, blocks in jobs.items():
            inherited = events.get(name)
            if not inherited:
                continue
            for _job, body in blocks:
                uses = (job_level_keys(body).get('uses') or '').strip().strip('"').strip("'")
                if not uses.startswith('./'):
                    continue
                callee = os.path.basename(uses.split('@', 1)[0])
                if callee not in jobs:
                    continue
                if FORK_GUARD_RE.search(job_level_keys(body).get('if') or ''):
                    continue
                if fork_event_pin(body):
                    continue
                target = events.setdefault(callee, set())
                if not inherited <= target:
                    target |= inherited
                    changed = True

    records = []
    for name in sorted(jobs):
        for job, body in jobs[name]:
            reached = sorted(events.get(name, ()))
            if not reached or fork_event_pin(body):
                continue
            value, self_hosted = fork_lane_self_hosted(body)
            records.append({
                'workflow': name,
                'job': job,
                'events': reached,
                'runs_on': value,
                'self_hosted': self_hosted,
                'guarded': bool(FORK_GUARD_RE.search(job_level_keys(body).get('if') or '')),
                'allowlisted': fork_guard_allowlisted(body, key_lines[name].get(job, '')),
                'uses': (job_level_keys(body).get('uses') or '').strip(),
                'head_content': job_runs_head_content(body),
            })
    return records


def repository_has_self_hosted_job(repo):
    """Is there a self-hosted job anywhere, whatever reaches it?

    What separates the two reasons a repository is out of scope: no
    fleet runner is used at all, or one is and no fork event reaches
    it. They read the same on a compliance page unless the skip says
    which.
    """
    for name in sorted(repo.workflows()):
        content = repo.workflow(name)
        if content is None:
            continue
        for _job, body in workflow_job_blocks(content):
            value, self_hosted = fork_lane_self_hosted(body)
            if value is not None and self_hosted is not False:
                return True
    return False


def fork_lane_runner_text(job):
    """How a finding names a job's runner, hedged where the runner is not resolved."""
    if job['self_hosted'] is None:
        if job['runs_on']:
            return f'a runner this check cannot resolve ({job["runs_on"]})'
        return 'a runner this check cannot resolve (a runs-on mapping or no labels)'
    return job['runs_on']


def runner_of_head_job(job):
    """The runner a head-content finding names: the callee's when the job has none of its own."""
    if job['runs_on'] is None:
        return 'the runner of ' + job['uses']
    return fork_lane_runner_text(job)


def fork_posture_value(repo):
    """The declared posture and the declaration it came from, or a reason it is not readable.

    Returns (posture, declaration, None) or (None, None, reason). The
    posture alone, for a criterion gated on it; a missing documentation
    pointer is `fork-guards`' finding, not a reason to stop reading it.
    """
    content = repo.read(FORK_POSTURE_FILE)
    if content is None:
        if repo.exists(FORK_POSTURE_FILE):
            return None, None, (
                f'{FORK_POSTURE_FILE} exists but cannot be read: it is a directory, a symlink '
                f'out of the repository, or larger than the audit reads')
        return None, None, f'there is no {FORK_POSTURE_FILE}'
    try:
        declared = json.loads(content)
    except ValueError as e:
        return None, None, f'{FORK_POSTURE_FILE} does not parse as JSON: {e}'
    if not isinstance(declared, dict):
        return None, None, (
            f'{FORK_POSTURE_FILE} holds a {type(declared).__name__} rather than an '
            f'object with "posture" and "documented" keys')

    posture = declared.get('posture')
    if not isinstance(posture, str):
        return None, None, (
            f'{FORK_POSTURE_FILE} declares no "posture" string; it is required, and '
            f'is one of {", ".join(FORK_POSTURES)}')
    if posture not in FORK_POSTURES:
        return None, None, (
            f'{FORK_POSTURE_FILE} declares posture "{posture}", which is none of '
            f'{", ".join(FORK_POSTURES)}')
    return posture, declared, None


def fork_posture_declaration(repo):
    """The declared posture and documentation pointer, or a reason it is not readable.

    Returns (posture, documented, None) for a declaration this check
    can act on, and (None, None, reason) for every way the file can
    fail to say what it has to. Each reason is the whole of a finding:
    the file is the audited repository's own, a pull request can fix
    any of these, and a check error would park that in a column nobody
    sweeps.
    """
    posture, declared, problem = fork_posture_value(repo)
    if problem is not None:
        return None, None, problem

    documented = declared.get('documented')
    if not isinstance(documented, str) or not documented.strip():
        return None, None, (
            f'{FORK_POSTURE_FILE} declares no "documented" string; it is required, and '
            f'names the repository-relative path to the prose that states the posture, '
            f'with an optional #anchor')

    path, _, anchor = documented.strip().partition('#')
    prose = repo.read(path) if path else None
    if prose is None:
        return None, None, (
            f'{FORK_POSTURE_FILE} points "documented" at {documented}, and {path or documented} '
            f'is not a file in this repository')
    if anchor:
        headings = {normalise_heading(text) for _level, text, _line
                    in iter_markdown_headings(prose, levels=range(1, 7))}
        if normalise_heading(anchor) not in headings:
            return None, None, (
                f'{FORK_POSTURE_FILE} points "documented" at {documented}, and {path} has no '
                f'heading matching the anchor #{anchor}')
    return posture, documented, None


class ForkGuards(Check):
    id = 'fork-guards'
    spec = 'docs/audits/fork-guards.md'
    template = None
    issue_title = 'Fork guards'

    def applies(self, repo):
        if not repo.props['has_workflows_dir']:
            return 'No .github/workflows/ directory'
        if not repo.workflows():
            return 'No workflow files found'
        return None

    def run(self, repo):
        """Check the repository declares a fork posture its jobs match.

        What is measured is the posture rather than the guard. Refusing
        forks job by job and holding every external contributor's run
        for a maintainer are both careful, and a criterion requiring
        one would fail a repository that chose the other. What fails is
        a repository that has not decided, has decided and not written
        it down, or has written one thing down and does another.

        The population is the self-hosted jobs a fork's pull request
        reaches, plus any `pull_request_target` job running the head
        whatever its runner, because the secrets that trigger carries
        do not depend on the runner. Guard coverage is scoped to the
        self-hosted jobs, because this fleet's runners hold the key that reaches
        every node in the CI mesh while a GitHub-hosted runner carries
        none of the fleet's credentials and is destroyed after the job.
        A repository with no such job is `not_applicable`, and the
        reason says which of the two reasons it is.

        The coverage a `guards` posture promises is read against the
        `pull_request` lanes, the ones a guard can make skip. A
        `pull_request_target` lane is judged by what it checks out
        instead: the trigger carries the base repository's secrets with
        no approval prompt, and a job reading the head as data while
        running base-branch tooling is the fork-safe lane that gives a
        fork a CI signal at all, so requiring a guard there would
        forbid the arrangement the posture depends on.

        Whether `fork-pr-contributor-approval` really is
        `all_external_contributors` is the fact an `approval` verdict
        rests on, and the audit's token cannot read it. The
        specification carries it as a line a reviewer confirms, which
        is weaker than a check and is named as such there.
        """
        # A job calling a reusable workflow has no runner of its own and
        # stays in the population only for what it hands the callee.
        # A head-content `pull_request_target` job stays in whatever its
        # runner: the base repository's secrets reach fork code there too.
        lanes = [job for job in fork_lane_jobs(repo)
                 if (job['self_hosted'] is not False and (job['runs_on'] is not None or job['head_content']))
                 or (job['head_content'] and 'pull_request_target' in job['events'])]
        if not lanes:
            if repository_has_self_hosted_job(repo):
                return self.skip(
                    'No self-hosted job a fork pull request reaches: every self-hosted job '
                    'is pinned to an event a fork cannot raise, or sits in a workflow no '
                    'fork event reaches and no unguarded caller calls')
            return self.skip('No self-hosted job in any workflow')

        where = f'{len(lanes)} fork-reachable job(s) this criterion measures'
        posture, documented, problem = fork_posture_declaration(repo)
        if problem is not None:
            return self.fail(
                f'This repository has {where} and no readable statement of how it handles '
                f'fork pull requests: {problem}. Declare posture "guards", "approval" or '
                f'"both" in {FORK_POSTURE_FILE}, pointing "documented" at the prose that '
                f'says so for a contributor',
                findings=[f'{job["workflow"]}: job {job["job"]}' for job in lanes])

        findings = []
        if posture in ('guards', 'both'):
            findings += [
                f'{job["workflow"]}: job {job["job"]} runs on {fork_lane_runner_text(job)} for a '
                f'fork pull request with no guard and no "audit-ok: fork-guards" marker'
                for job in lanes
                if job['self_hosted'] is not False
                and job['runs_on'] is not None and 'pull_request' in job['events']
                and not job['guarded'] and not job['allowlisted']]
        findings += [
            f'{job["workflow"]}: job {job["job"]} runs on pull_request_target and checks '
            f'out the pull request\'s own head, so a fork\'s code runs on '
            f'{runner_of_head_job(job)} '
            f'with this repository\'s secrets and nothing holds it'
            for job in lanes
            if 'pull_request_target' in job['events'] and job['head_content']
            and not job['guarded']]

        if findings:
            return self.fail(
                f'{FORK_POSTURE_FILE} declares posture "{posture}", documented at '
                f'{documented}, and {len(findings)} finding(s) across its {where} do not match it',
                findings=findings)
        return self.ok(
            f'Posture "{posture}" is declared in {FORK_POSTURE_FILE}, documented at '
            f'{documented}, and {where} match it')


#: Where a repository inventories the self-hosted jobs a fork can reach.
FORK_EXPOSURE_FILE = '.github/fork-exposure.json'


#: The levels an entry's `exposure` may take. The same five, in the same
#: spelling, as `EXPOSURES` in tools/fork-lane-survey.py: a test holds
#: the two equal, so a level added to one fails on the other.
FORK_EXPOSURES = ('RUNS_PR_CODE', 'READS_PR_CODE', 'NO_CHECKOUT', 'ELSEWHERE', 'UNREACHABLE')


class ForkInventory(Check):
    id = 'fork-inventory'
    spec = 'docs/audits/fork-inventory.md'
    template = None
    issue_title = 'Fork inventory'

    def applies(self, repo):
        """Ask only of a repository that declares it relies on approval.

        Cheap and local, so it is answered here: one file read, with
        the reason naming `fork-guards` wherever that criterion is the
        one that owns the finding.
        """
        posture, _declared, problem = fork_posture_value(repo)
        if problem is not None:
            if not repo.exists(FORK_POSTURE_FILE):
                return (f'No posture declared, so fork-guards has the open finding where it has a fork-reachable job: '
                        f'there is no {FORK_POSTURE_FILE}')
            return (f'The posture declaration is unreadable, which fork-guards reports where it has '
                    f'a fork-reachable job: {problem}')
        if posture == 'guards':
            return (f'Posture "guards" in {FORK_POSTURE_FILE}: a guard on every job is the '
                    f'same assurance by another route, and fork-guards measures it')
        return None

    def run(self, repo):
        """Check each self-hosted job a fork can reach has a written entry.

        The entries are read, never evaluated: a complete inventory is
        not a safe one, and the specification says so where a reader of
        the compliance page will find it. The one exception is an
        entry saying a `pull_request_target` job runs the pull
        request's code, which the trigger alone makes a finding.

        The population is `fork-guards`' lane list, and a job is in it
        for the same reasons, but it is built from every job a fork
        event reaches rather than from its measured subset: that check
        also measures a GitHub-hosted head-content job, which this one
        does not ask about, and a job with no runner of its own stays
        out here because its callee's jobs are asked about where they
        are written.

        Every way the declaration can be wrong is a `fail` with a
        reason. The file is the audited repository's own and a pull
        request can fix any of them, so none is a check error parked
        where nobody looks.
        """
        posture = fork_posture_value(repo)[0]

        reached = fork_lane_jobs(repo)
        asked = sorted(
            (job['workflow'], job['job']) for job in reached
            if job['self_hosted'] is not False and job['runs_on'] is not None)
        if not asked:
            return self.skip(
                f'Posture "{posture}", and nothing to describe: no self-hosted job '
                f'a fork pull request reaches')
        needed = [f'{workflow}:{job}' for workflow, job in asked]
        where = f'{len(needed)} self-hosted job(s) a fork pull request reaches'

        content = repo.read(FORK_EXPOSURE_FILE)
        if content is None:
            if repo.exists(FORK_EXPOSURE_FILE):
                reason = (f'{FORK_EXPOSURE_FILE} exists but cannot be read: it is a directory, a '
                          f'symlink out of the repository, or larger than the audit reads')
            else:
                reason = f'there is no {FORK_EXPOSURE_FILE}'
            return self.fail(
                f'Posture "{posture}" needs an entry for each of {where}, and {reason}',
                findings=needed)
        try:
            entries = json.loads(content)
        except ValueError as e:
            return self.fail(
                f'{FORK_EXPOSURE_FILE} does not parse as JSON: {e}. It needs an entry '
                f'for each of {where}',
                findings=needed)
        if not isinstance(entries, dict):
            return self.fail(
                f'{FORK_EXPOSURE_FILE} holds a {type(entries).__name__} rather than an object '
                f'keyed by "<workflow file>:<job id>". It needs an entry for each of {where}',
                findings=needed)

        levels = ', '.join(FORK_EXPOSURES)
        findings = []
        for key, entry in entries.items():
            workflow, _, job = key.partition(':')
            if not workflow or not job or '/' in workflow:
                findings.append(
                    f'{key}: not a job key; write it as <workflow file>:<job id>, with the '
                    f'file name alone and no directory')
            if not isinstance(entry, dict):
                findings.append(f'{key}: the entry is a {type(entry).__name__}, not an object '
                                f'with "exposure" and "reason"')
                continue
            exposure = entry.get('exposure')
            if not isinstance(exposure, str):
                findings.append(f'{key}: "exposure" is missing or not a string; it is one of {levels}')
            elif exposure not in FORK_EXPOSURES:
                findings.append(f'{key}: exposure "{exposure}" is none of {levels}')
            reason = entry.get('reason')
            if not isinstance(reason, str) or not reason.strip():
                findings.append(f'{key}: "reason" is required, and is a non-empty string')

        findings += [f'{key}: no entry for this job' for key in needed if key not in entries]

        # Whatever the runner and whatever the guard: the entry is the
        # maintainer's own statement that the job executes a fork's code
        # under the one trigger no approval gate stands in front of.
        for job in reached:
            key = f'{job["workflow"]}:{job["job"]}'
            entry = entries.get(key)
            if ('pull_request_target' in job['events'] and isinstance(entry, dict)
                    and entry.get('exposure') == 'RUNS_PR_CODE'):
                findings.append(
                    f'{key}: entered as RUNS_PR_CODE but reached by pull_request_target, which '
                    f'runs with this repository\'s secrets and no approval gate; either the '
                    f'entry or the job is wrong, and both are worth reading')

        if findings:
            return self.fail(
                f'Posture "{posture}" needs {FORK_EXPOSURE_FILE} to describe {where}, and it '
                f'has {len(findings)} problem(s)',
                findings=findings)
        return self.ok(
            f'{FORK_EXPOSURE_FILE} has a well-formed entry for each of {where}. That the '
            f'inventory is complete says nothing of whether any entry is true of its job')
