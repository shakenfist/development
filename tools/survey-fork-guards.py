"""Frozen 2026-12-16 sighting of fork-reachable self-hosted jobs.

Kept only as evidence for the corrections recorded against it in
docs/plans/PLAN-fork-guards.md. Do not run or harden it, and do not trust
its output as a verdict: it has no tests, and tools/fork-lane-survey.py
replaces it, at which point this file is deleted.

Its rules differ from ryll/tools/check-fork-guards.py in three ways: the
label set adds s-cluster and persistent, an unresolvable runs-on is treated
as self-hosted where ryll fails on it, and the event-pinning exclusion is
not implemented. It also ignores a workflow_call caller's guard, sees only
the literal pull_request and issue_comment triggers (a pull_request_target
workflow contributes no record at all), ignores a step-level if: when
setting the checkout flag, and truncates each runs excerpt to 120
characters, so that field is a pointer into the workflow and not evidence.
It reads workflows with a bare open() rather than the audit's contained
Repo.read(), so a symlink or oversize file in a clone is followed, not refused.
Its output is not uniformly shaped: an unparseable workflow appends a record
carrying only repo, workflow, job and error, with none of the lane, labels,
guarded, checkout or runs keys every other record has, so a consumer must
branch on shape.
"""

import json
import os
import re
import sys

import yaml

GUARD = 'github.event.pull_request.head.repo.full_name == github.repository'
GUARD_REVERSED = 'github.repository == github.event.pull_request.head.repo.full_name'

SELF_HOSTED_LABELS = frozenset({
    'self-hosted', 'claude-code', 'debian-13', 'debian-13-docker', 'static',
    'vm', 'xs', 's', 'm', 'l', 'xl', 's-cluster', 'persistent',
    'bound-debian-13-docker', 'bound-l',
})

CHECKOUT_RE = re.compile(r'actions/checkout|gh pr checkout|git fetch .*pull/')


def triggers(workflow):
    spec = workflow.get('on', workflow.get(True))
    if isinstance(spec, dict):
        return set(spec)
    if isinstance(spec, str):
        return {spec}
    if isinstance(spec, list):
        return set(spec)
    return set()


def matrix_values(job, key):
    matrix = (job.get('strategy') or {}).get('matrix') or {}
    values = []
    plain = matrix.get(key)
    if isinstance(plain, list):
        values.extend(plain)
    elif plain is not None:
        values.append(plain)
    for entry in matrix.get('include') or []:
        if isinstance(entry, dict) and key in entry:
            values.append(entry[key])
    return values


def runner_labels(job):
    spec = job.get('runs-on')
    if spec is None:
        return None
    if isinstance(spec, dict):
        labels = spec.get('labels') or []
        if isinstance(labels, str):
            labels = [labels]
        return list(labels) or None
    pending = list(spec) if isinstance(spec, list) else [spec]
    labels, resolved, unresolvable = [], set(), False
    while pending:
        item = pending.pop(0)
        if isinstance(item, list):
            pending.extend(item)
            continue
        if isinstance(item, dict) or item is None:
            return None
        item = str(item)
        ref = re.fullmatch(r'\$\{\{\s*matrix\.([A-Za-z0-9_-]+)\s*\}\}', item.strip())
        if ref:
            key = ref.group(1)
            if key in resolved:
                return None
            resolved.add(key)
            values = matrix_values(job, key)
            if not values:
                return None
            pending.extend(values)
            continue
        if '${{' in item:
            unresolvable = True
            continue
        labels.extend(item.split(','))
    labels = [x.strip() for x in labels if x.strip()]
    if unresolvable and not any(x in SELF_HOSTED_LABELS for x in labels):
        return None
    return labels or None


def normalise(expression):
    return ' '.join(str(expression).split())


def is_guarded(job):
    expression = normalise(job.get('if', ''))
    return GUARD in expression or GUARD_REVERSED in expression


def local_callee(uses):
    if not uses.startswith('./'):
        return None
    return os.path.basename(uses.split('@', 1)[0])


def job_runs_code(job):
    """Whether the job checks out or executes the pull request's own code."""
    steps = job.get('steps') or []
    checkout = False
    runs = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        uses = str(step.get('uses', ''))
        if CHECKOUT_RE.search(uses):
            checkout = True
        run = step.get('run')
        if run:
            runs.append(normalise(run)[:120])
            if CHECKOUT_RE.search(str(run)):
                checkout = True
    return checkout, runs


def survey(root, repo):
    wf_dir = os.path.join(root, '.github', 'workflows')
    findings = []
    workflows = {}
    if not os.path.isdir(wf_dir):
        return findings
    for name in sorted(os.listdir(wf_dir)):
        if not name.endswith(('.yml', '.yaml')):
            continue
        with open(os.path.join(wf_dir, name), encoding='utf-8') as f:
            try:
                workflows[name] = yaml.safe_load(f)
            except yaml.YAMLError as e:
                findings.append({'repo': repo, 'workflow': name, 'job': '-',
                                 'error': f'unparseable: {e}'})
    # Which local workflows are reachable from a pull_request event.
    pr_workflows = {n for n, w in workflows.items()
                    if isinstance(w, dict) and 'pull_request' in triggers(w)}
    comment_workflows = {n for n, w in workflows.items()
                         if isinstance(w, dict) and 'issue_comment' in triggers(w)}
    changed = True
    while changed:
        changed = False
        for name, wf in workflows.items():
            if name not in pr_workflows:
                continue
            for job in (wf.get('jobs') or {}).values():
                if not isinstance(job, dict):
                    continue
                callee = local_callee(str(job.get('uses', '')))
                if callee and callee in workflows and callee not in pr_workflows:
                    pr_workflows.add(callee)
                    changed = True
    for name, wf in workflows.items():
        if not isinstance(wf, dict):
            continue
        lane = ('pull_request' if name in pr_workflows
                else 'issue_comment' if name in comment_workflows else None)
        if lane is None:
            continue
        for job_name, job in (wf.get('jobs') or {}).items():
            if not isinstance(job, dict):
                continue
            if job.get('uses'):
                findings.append({'repo': repo, 'workflow': name, 'job': job_name,
                                 'lane': lane, 'labels': 'reusable-call',
                                 'uses': str(job.get('uses')),
                                 'guarded': is_guarded(job), 'checkout': None,
                                 'runs': []})
                continue
            labels = runner_labels(job)
            selfhosted = labels is None or any(x in SELF_HOSTED_LABELS for x in labels)
            if not selfhosted:
                continue
            checkout, runs = job_runs_code(job)
            findings.append({'repo': repo, 'workflow': name, 'job': job_name,
                             'lane': lane,
                             'labels': 'UNRESOLVABLE' if labels is None else ','.join(labels),
                             'guarded': is_guarded(job), 'checkout': checkout,
                             'runs': runs})
    return findings


def main():
    sys.exit('frozen evidence, not a tool: see docs/plans/PLAN-fork-guards.md')
    if len(sys.argv) != 2:
        sys.exit('usage: survey-fork-guards.py DIRECTORY_OF_EXPORTED_GITHUB_TREES')
    base = sys.argv[1]
    all_findings = []
    for repo in sorted(os.listdir(base)):
        all_findings.extend(survey(os.path.join(base, repo), repo))
    print(json.dumps(all_findings, indent=1))


if __name__ == '__main__':
    main()
