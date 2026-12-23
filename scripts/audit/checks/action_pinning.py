"""The criterion for the actions a repository runs from other people.

A tag or a branch is a pointer its owner can move, so a workflow naming
one runs whatever it points at on the day. This family asks that every
third-party `uses:` names a commit sha. The fleet's own `shakenfist/`
references are exempt, as they are in the Renovate preset: they are
consumed at a moving ref on purpose.

What is measured is what runs. Workflows are read only from
.github/workflows/, so a workflow copy under templates/ or vendored is not
read, and a pass does not mean every workflow `uses:` in the tree is
pinned; a template copy is measured in the repository that adopts it.
Every tracked composite action manifest (action.yml, action.yaml) is read
wherever it sits, templates/ and vendored trees included, because a
manifest beside its code is the action.
"""

import os
import re

from audit.check import Check
from audit.checks.ci_workflows import COMPOSITE_ACTION_MANIFESTS
from audit.files import require_tracked_paths
from audit.text.workflows import (
    JOB_USES_RE, indented_block, step_uses, strip_yaml_comments, workflow_job_blocks, workflow_step_blocks,
)


#: A full commit sha. Lower case only, which is how git and Renovate write one.
COMMIT_SHA_RE = re.compile(r'[0-9a-f]{40}')

#: The owner whose references are exempt, compared case-insensitively
#: because GitHub resolves an owner name that way.
FIRST_PARTY_OWNER = 'shakenfist'


def is_unpinned(ref):
    """Is this `uses:` reference a third party's, and not at a commit sha?

    A `./` path is this repository's own code and `docker://` names an
    image, so neither is a reference to somebody's git history. A
    reference with no `@` names no commit at all.
    """
    if ref.startswith(('./', 'docker://')):
        return False
    if ref.split('/')[0].lower() == FIRST_PARTY_OWNER:
        return False
    return COMMIT_SHA_RE.fullmatch(ref.partition('@')[2]) is None


def job_call(body):
    """The reusable workflow a job calls, or None.

    Only the job's own keys, the shallowest in its body, are read: a
    `uses:` any deeper belongs to a step or to a `with:` input.
    """
    lines = [line for line in strip_yaml_comments(body).splitlines() if line.strip()]
    if not lines:
        return None
    indent = min(len(line) - len(line.lstrip()) for line in lines)
    for line in lines:
        if len(line) - len(line.lstrip()) != indent:
            continue
        match = JOB_USES_RE.match(line.lstrip())
        if match:
            return match.group(1)
    return None


def step_references(body):
    """The actions invoked by the `steps:` of a job or a `runs:` block."""
    return [ref for ref in map(step_uses, workflow_step_blocks(body)) if ref is not None]


def action_manifests(repo):
    """The tracked composite action manifests, as repository paths.

    git is asked only when the tree holds a manifest. With none on disk
    there is nothing to read, and a repository with no action is then
    answered without depending on the index. The walk prunes nothing
    but .git, and WALK_SKIP is deliberately not used: a manifest under
    vendor/ or templates/ is still an action, and skipping it would hide
    a tracked manifest. The answer is kept on the Repo, so applies() and
    run() share one walk.
    """
    if 'action-manifests' not in repo.memo:
        repo.memo['action-manifests'] = find_action_manifests(repo)
    return repo.memo['action-manifests']


def find_action_manifests(repo):
    for _, directories, files in os.walk(repo.path):
        directories[:] = [name for name in directories if name != '.git']
        if any(name in files for name in COMPOSITE_ACTION_MANIFESTS):
            break
    else:
        return []
    pathspec = [f'{prefix}{name}' for name in COMPOSITE_ACTION_MANIFESTS for prefix in ('', '*/')]
    return sorted(
        path for path in require_tracked_paths(repo.path, *pathspec)
        if os.path.basename(path) in COMPOSITE_ACTION_MANIFESTS)


class ThirdPartyActionPinning(Check):
    id = 'third-party-action-pinning'
    spec = 'docs/audits/third-party-action-pinning.md'
    template = None
    issue_title = 'Third-party action pinning'

    def applies(self, repo):
        if repo.workflows() or action_manifests(repo):
            return None
        return 'No workflow files and no tracked action.yml or action.yaml'

    def run(self, repo):
        """Check every third-party `uses:` names a full commit sha.

        The trailing comment naming the release is not asked for: the
        sha is what fixes the code that runs.
        """
        findings = []
        for name in sorted(repo.workflows()):
            path = os.path.join('.github', 'workflows', name)
            content = repo.read(path)
            if content is None:
                continue
            for job, body in workflow_job_blocks(content):
                refs = [job_call(body)] + step_references(body)
                findings.extend(f'{path}: {job}: {ref}' for ref in refs if ref and is_unpinned(ref))

        for path in action_manifests(repo):
            content = repo.read(path)
            if content is None:
                return self.unreadable(repo, path)
            # Trailing comments go first: indented_block() does not
            # recognise a `runs:` key which carries one, and the manifest
            # would then pass unread.
            runs = indented_block(strip_yaml_comments(content, trailing=True), 'runs')
            if runs is None:
                continue
            action = os.path.basename(os.path.dirname(path)) or repo.name
            findings.extend(f'{path}: {action}: {ref}' for ref in step_references(runs) if is_unpinned(ref))

        # One fix clears every repeat, so the count below is of distinct
        # references, not occurrences.
        findings = list(dict.fromkeys(findings))
        if findings:
            return self.fail(
                f'{len(findings)} third-party "uses:" reference(s) not '
                'pinned to a commit sha. A tag or branch can be moved to '
                'other code by whoever owns it. Write each as '
                'owner/repo@<40 lowercase hex> # <tag>',
                findings=findings)
        return self.ok('Every third-party "uses:" is pinned to a commit sha')
