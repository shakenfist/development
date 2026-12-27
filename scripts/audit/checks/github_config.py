"""The criteria about a repository's settings on GitHub.

The default branch, the security features, whether merged branches are
deleted, whether the merge queue is serialised, whether the environment
a release waits in is protected, and whether the settings are exported
into the repository where a diff can show them moving.

All but one ask the GitHub API rather than the checkout, which is
why they were the last family to move and why none of them had a test
before the client seam existed. export-repo-config is here for what it
is about rather than how it works: it reads the filesystem.
security-policy reads both, because the file it checks is only useful
while a setting is on.

scope-coverage is here because it asks the API too, but it is the odd
one in the package: every other check measures the repository it was
handed, and that one measures the organisation the repository belongs
to.
"""

import json
import os
import re
import subprocess
import urllib.parse

from audit import scope
from audit.check import Check, ToolFailure
from audit.files import outside_marked_section, workflows_inheriting_secrets_into
from audit.repo import DEVELOPMENT_ROOT, read_within
from audit.text.workflows import job_environment, workflow_job_blocks


def merge_queue_rules(rules):
    """The merge_queue rules among a branch's effective rules."""
    return [r for r in rules if r.get('type') == 'merge_queue']


def default_branch(repo):
    """The repository's default branch name.

    Reads /repos/{org}/{repo}. Every failure here is GitHub not
    answering, and is a ToolFailure.
    """
    result = repo.github.api_answer(
        f'repos/{repo.org}/{repo.name}', 'the default branch',
        jq='.default_branch')
    return result.stdout.strip()


def branch_rules(repo, branch):
    """The effective rules on one branch.

    Reads /repos/{org}/{repo}/rules/branches/{branch}. A branch with no
    rules answers an empty list rather than an error, so every failure
    here is GitHub not answering, and is a ToolFailure.
    """
    result = repo.github.api_answer(
        f'repos/{repo.org}/{repo.name}/rules/branches/{branch}',
        'branch rules')
    try:
        rules = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        raise ToolFailure(
            f'Could not parse the branch rules response: {e}') from e
    if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
        raise ToolFailure(
            'Could not parse the branch rules response: expected a list of rules')
    return rules


def default_branch_rules(repo):
    """The default branch's name and its effective rules, as a tuple."""
    branch = default_branch(repo)
    return branch, branch_rules(repo, branch)


def evaluate_merge_queue_rules(rules):
    """Evaluate effective branch rules for merge queue reasonability.

    Takes the rule list returned by the
    /repos/{org}/{repo}/rules/branches/{branch} endpoint. Returns a
    list of problem strings (empty when compliant), or None when no
    merge queue rule is present.

    The expectations encode two mechanics that are easy to get wrong
    (learned on shakenfist/shakenfist, August 2026):

    * max_entries_to_build > 1 enables speculative stacking: entry
      N+1 builds on top of entry N, so any failure ahead of it
      ejects that work and rebuilds the group on a new SHA. On CI
      that fails under cluster load, the speculative builds both
      waste runs (entries observed rebuilding five times in a day)
      and add the load that causes the failures.
    * min_entries_to_merge > 1 makes the queue idle for up to
      min_entries_to_merge_wait_minutes hoping to batch merges, but
      batching saves no CI (the queue builds one merge group and one
      CI run per entry regardless of how merges are batched), so it
      is pure latency. With min_entries_to_merge = 1 the wait timer
      never engages.
    """
    merge_queue = merge_queue_rules(rules)
    if not merge_queue:
        return None

    problems = []
    for rule in merge_queue:
        params = rule.get('parameters') or {}

        build = params.get('max_entries_to_build')
        if build != 1:
            problems.append(
                f'max_entries_to_build is {build}, expected 1: '
                f'speculative stacked builds are ejected and rebuilt '
                f'whenever an entry ahead of them fails, wasting CI '
                f'and adding load'
            )

        min_merge = params.get('min_entries_to_merge')
        if min_merge != 1:
            problems.append(
                f'min_entries_to_merge is {min_merge}, expected 1: '
                f'waiting to batch merges adds up to the configured '
                f'wait time to every merge and saves no CI, which '
                f'runs once per queue entry regardless'
            )
    return problems


EXPORT_REPO_CONFIG_WORKFLOW = '.github/workflows/export-repo-config.yml'
EXPORT_REPO_CONFIG_TEMPLATE = 'templates/export-repo-config/export-repo-config.yml'

# The repository holding the reusable workflow every adopter calls.
SHARED_WORKFLOW_REPOSITORY = ('shakenfist', 'actions')


class ExportRepoConfig(Check):
    id = 'export-repo-config'
    spec = 'docs/audits/export-repo-config.md'
    template = 'templates/export-repo-config/'
    issue_title = 'Export repo config'

    def run(self, repo):
        """Check for the repo config export caller workflow.

        The shared export-repo-config.yml reads no secrets: it
        authenticates with github.token under the caller's permissions:
        block. So "secrets: inherit" on the calling job buys nothing and
        hands every secret the repository holds to a workflow in another
        repository, called at a moving @main. The template carried that
        line until September 2026, which is how every caller came to,
        so it is checked rather than left to the template being right
        from here on -- the same reasoning, and the same matcher, as the
        pr-auto-review.yml finding under ci-review-automation.

        The caller has nothing to adapt per repository, so it must be
        the template byte for byte; that is what holds the callee, the
        schedule and the permissions in place.

        shakenfist/actions carries the reusable workflow itself at the
        caller's path, so it is not compared: copying the stub over it
        would break every adopter. The exemption is on the
        repository's org and name, not on anything in the file, so a
        fork or another organisation's `actions` is judged as an
        adopter.
        """
        if not repo.isfile(EXPORT_REPO_CONFIG_WORKFLOW):
            return self.fail(f'Missing {EXPORT_REPO_CONFIG_WORKFLOW}')

        problems = []
        inheriting = workflows_inheriting_secrets_into(
            repo, os.path.basename(EXPORT_REPO_CONFIG_WORKFLOW))
        if inheriting:
            problems.append(
                'Passing "secrets: inherit" to export-repo-config.yml: '
                f'{", ".join(inheriting)}. The shared workflow reads no '
                'secrets and authenticates with github.token, so every '
                'secret this repository holds is handed to a workflow in '
                'another repository for no benefit. Delete the line.')

        is_callee = (repo.org, repo.name) == SHARED_WORKFLOW_REPOSITORY
        if not is_callee:
            canonical = read_within(
                DEVELOPMENT_ROOT,
                os.path.join(DEVELOPMENT_ROOT, EXPORT_REPO_CONFIG_TEMPLATE),
                binary=True)
            if canonical is None:
                raise ToolFailure(
                    f'Could not read {EXPORT_REPO_CONFIG_TEMPLATE} in the audit\'s own checkout')
            if repo.read_blob(EXPORT_REPO_CONFIG_WORKFLOW) != canonical:
                problems.append(
                    f'{EXPORT_REPO_CONFIG_WORKFLOW} differs from '
                    f'{EXPORT_REPO_CONFIG_TEMPLATE} in shakenfist/development. '
                    f'Copy it byte for byte')

        if problems:
            return self.fail(' '.join(problems))
        if is_callee:
            return self.ok(
                'export-repo-config.yml exists and no caller inherits secrets; this '
                'is the repository holding the shared workflow, so it is not '
                'compared with the caller template')
        return self.ok(
            f'export-repo-config.yml matches {EXPORT_REPO_CONFIG_TEMPLATE} and no caller inherits secrets')


class DefaultBranchNaming(Check):
    id = 'default-branch-naming'
    spec = 'docs/audits/default-branch-naming.md'
    template = None
    issue_title = 'Default branch naming'

    def applies(self, repo):
        """Exempt docs-only repositories and documented exceptions.

        Both may use main: a documented exception is a reason in
        REPO_OVERRIDES. Decided here rather than after the API call, because neither
        exemption depends on the answer: asking first would make an
        exempt repository's verdict hostage to GitHub being reachable.
        """
        if repo.props['is_docs_only']:
            return 'Docs-only repo (exception allowed)'
        if repo.props['default_branch_exception']:
            return f'Exempt: {repo.props["default_branch_exception"]}'
        return None

    def run(self, repo):
        """Check default branch is 'develop' via GitHub API."""
        result = repo.github.api_answer(
            f'repos/{repo.org}/{repo.name}', 'the default branch',
            jq='.default_branch')
        branch = result.stdout.strip()
        if branch != 'develop':
            return self.fail(
                f'Default branch is "{branch}", '
                f'expected "develop"')
        return self.ok('Default branch is "develop"')


class GithubSecurity(Check):
    id = 'github-security'
    spec = 'docs/audits/github-security.md'
    template = 'templates/codeql/'
    issue_title = 'GitHub security settings'

    def run(self, repo):
        """Check GitHub security settings and CodeQL workflow.

        A query that fails, or answers without the settings, is an
        error rather than a verdict. Read as "no settings", either
        would pass wherever the CodeQL workflow is present -- there
        would be nothing to find wrong with settings nobody saw -- so a
        token that cannot see them would report secret scanning as
        compliant everywhere at once. GitHub returns
        security_and_analysis as null to a token without admin access,
        which is the realistic way to arrive there.
        """
        issues = []

        # Fetch visibility and security settings in one API call.
        # Visibility is queried live rather than hardcoded because repos
        # change visibility over time and a stale override would silently
        # skip the CodeQL check.
        result = repo.github.api_answer(
            f'repos/{repo.org}/{repo.name}', 'the security settings',
            jq='{private: .private, security: .security_and_analysis}')
        try:
            repo_info = json.loads(result.stdout)
        except json.JSONDecodeError as e:
            raise ToolFailure(
                f'Could not parse the security settings response: {e}') from e
        if not isinstance(repo_info, dict):
            raise ToolFailure(
                'Could not parse the security settings response: '
                'expected an object')
        is_private = repo_info.get('private')
        security = repo_info.get('security')
        if not isinstance(is_private, bool):
            raise ToolFailure(
                'GitHub did not say whether the repository is private')
        if not isinstance(security, dict):
            raise ToolFailure(
                'GitHub returned no security_and_analysis settings; the '
                'token may lack admin access to the repository')

        # Check CodeQL workflow (file-based, not API)
        if is_private:
            pass  # Private repos can't use CodeQL without GHAS
        elif repo.props['is_docs_only']:
            pass  # No code to scan
        elif not repo.isfile('.github/workflows/codeql-analysis.yml'):
            issues.append('Missing .github/workflows/codeql-analysis.yml')

        secret_scanning = security.get('secret_scanning', {})
        if secret_scanning.get('status') != 'enabled':
            issues.append('Secret scanning not enabled')

        push_protection = security.get(
            'secret_scanning_push_protection', {}
        )
        if push_protection.get('status') != 'enabled':
            issues.append(
                'Secret scanning push protection not enabled'
            )

        if issues:
            return self.fail('; '.join(issues))
        return self.ok('Security settings and CodeQL are compliant')


SECURITY_POLICY_TEMPLATE = 'templates/security-policy/SECURITY.md'
SECURITY_POLICY_START = b'<!-- per-repository section: begin -->'
SECURITY_POLICY_END = b'<!-- per-repository section: end -->'
#: Where else GitHub looks for a security policy. A copy in one of these
#: is published, but is not the file the audit or a reader of the
#: checkout expects.
SECURITY_POLICY_ELSEWHERE = ('.github/SECURITY.md', 'docs/SECURITY.md')


class SecurityPolicy(Check):
    id = 'security-policy'
    spec = 'docs/audits/security-policy.md'
    template = 'templates/security-policy/'
    issue_title = 'Security policy'

    def run(self, repo):
        """Check SECURITY.md matches the template and private reporting is on.

        Both halves are one criterion because each is useless without the
        other: the file sends reporters to the private reporting form, and
        that form answers 404 to anyone outside the repository when the
        setting is off.

        Visibility is asked first and live, as github-security asks it.
        GitHub offers private vulnerability reporting on public
        repositories only, and a private repository has no outside
        reporter to direct. That is why this decides in run() rather
        than applies(): the answer that exempts a repository is an API
        call.
        """
        result = repo.github.api_answer(
            f'repos/{repo.org}/{repo.name}', 'the repository visibility', jq='.private')
        visibility = result.stdout.strip()
        if visibility == 'true':
            return self.skip('Private repository: GitHub offers private vulnerability reporting on '
                             'public repositories only')
        if visibility != 'false':
            raise ToolFailure(f'GitHub did not say whether the repository is private (answered '
                              f'"{visibility or "nothing"}")')

        issues = self.file_issues(repo)

        result = repo.github.api_answer(
            f'repos/{repo.org}/{repo.name}/private-vulnerability-reporting',
            'the private vulnerability reporting setting', jq='.enabled')
        enabled = result.stdout.strip()
        if enabled == 'false':
            issues.append('Private vulnerability reporting is not enabled, so the reporting link in '
                          'SECURITY.md answers 404 to anyone outside the repository')
        elif enabled != 'true':
            raise ToolFailure(f'Could not determine the private vulnerability reporting setting (API '
                              f'returned "{enabled or "null"}")')

        if issues:
            return self.fail('; '.join(issues))
        return self.ok('SECURITY.md matches the template and private vulnerability reporting is enabled')

    def file_issues(self, repo):
        """Findings for SECURITY.md at the root of the checkout."""
        template = read_within(DEVELOPMENT_ROOT, os.path.join(DEVELOPMENT_ROOT, SECURITY_POLICY_TEMPLATE),
                               binary=True)
        if template is None:
            raise ToolFailure(f'Could not read {SECURITY_POLICY_TEMPLATE} in the audit\'s own checkout')
        template = template.replace(b'{{REPO}}', repo.name.encode())
        expected = outside_marked_section(template, SECURITY_POLICY_START, SECURITY_POLICY_END)
        if expected is None:
            raise ToolFailure(f'{SECURITY_POLICY_TEMPLATE} in the audit\'s own checkout has no '
                              'per-repository section markers')

        copy = repo.read_blob('SECURITY.md')
        if copy is None:
            elsewhere = [path for path in SECURITY_POLICY_ELSEWHERE if repo.isfile(path)]
            if elsewhere:
                return [f'The security policy is at {elsewhere[0]}; copy {SECURITY_POLICY_TEMPLATE} '
                        'to SECURITY.md at the top of the repository instead']
            return [f'No SECURITY.md: copy {SECURITY_POLICY_TEMPLATE}, with {{{{REPO}}}} replaced by '
                    'the repository name']

        if b'{{' in copy:
            return ['SECURITY.md still holds a {{ placeholder from the template']
        actual = outside_marked_section(copy, SECURITY_POLICY_START, SECURITY_POLICY_END)
        if actual is None:
            return ['SECURITY.md does not have its per-repository section markers once each, so it '
                    'cannot be compared with the template']
        if actual != expected:
            return [f'SECURITY.md differs from {SECURITY_POLICY_TEMPLATE} outside its per-repository '
                    'section']
        return []


# One line, so the argument list a test scripts is the one this sends.
DELETE_BRANCH_ON_MERGE_QUERY = (
    'query($owner: String!, $name: String!) '
    '{ repository(owner: $owner, name: $name) { deleteBranchOnMerge } }')


class DeleteBranchOnMerge(Check):
    id = 'delete-branch-on-merge'
    spec = 'docs/audits/delete-branch-on-merge.md'
    template = None
    issue_title = 'Delete branch on merge'

    def run(self, repo):
        """Check head branches are deleted automatically when a PR merges.

        Read through GraphQL rather than REST: the REST repository
        answer leaves delete_branch_on_merge out for a fine-grained
        token with read-only Administration, which is what the audit
        runs with, and GraphQL answers it. A null answer is still an
        error, not a fail, because it says nothing about the setting.
        """
        result = repo.github.answer(
            ['api', 'graphql',
             '-f', f'query={DELETE_BRANCH_ON_MERGE_QUERY}',
             '-f', f'owner={repo.org}', '-f', f'name={repo.name}',
             '--jq', '.data.repository.deleteBranchOnMerge'],
            'the delete branch on merge setting')
        setting = result.stdout.strip()

        if setting == 'true':
            return self.ok('Delete branch on merge is enabled')
        if setting == 'false':
            return self.fail('Delete branch on merge is not enabled')
        raise ToolFailure(
            f'Could not determine delete branch on merge setting '
            f'(API returned "{setting or "null"}"; the token may '
            f'lack read access to the repository\'s administration)')


class MergeQueueConfig(Check):
    id = 'merge-queue-config'
    spec = 'docs/audits/merge-queue-config.md'
    template = None
    issue_title = 'Merge queue reasonability'

    def run(self, repo):
        """Check any merge queue on the default branch is serialized."""
        branch, rules = default_branch_rules(repo)
        problems = evaluate_merge_queue_rules(rules)
        if problems is None:
            return self.skip(f'No merge queue on default branch "{branch}"')
        if problems:
            return self.fail('; '.join(problems))
        return self.ok(
            f'Merge queue on "{branch}" is serialized '
            f'(max_entries_to_build 1, min_entries_to_merge 1)')


class ReleaseMergeQueue(Check):
    id = 'release-merge-queue'
    spec = 'docs/audits/release-merge-queue.md'
    template = None
    issue_title = 'Release merge queue'

    WORKFLOW = 'release.yml'

    def applies(self, repo):
        """Only a repository that releases through release.yml needs a queue."""
        if repo.workflow(self.WORKFLOW) is None:
            return f'No .github/workflows/{self.WORKFLOW}, so nothing is released from the default branch'
        return None

    def run(self, repo):
        """Check the default branch of a releasing repository has a merge queue.

        The release's CI gate publishes only a commit CI passed on the
        default branch. A queue is what makes that commit one CI tested
        before it landed, rather than after. How the queue is
        configured is merge-queue-config's question, and whether it has
        run lately is deliberately not asked: see the specification.
        """
        branch, rules = default_branch_rules(repo)
        if not merge_queue_rules(rules):
            return self.fail(
                f'No merge queue on default branch "{branch}", but {self.WORKFLOW} releases from it: '
                'add a merge_queue rule to the branch\'s ruleset')
        return self.ok(f'Default branch "{branch}" has a merge queue')


def parse_json_answer(result, what):
    """The JSON object GitHub answered with, or ToolFailure."""
    try:
        answer = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        raise ToolFailure(f'Could not parse {what}: {e}') from e
    if not isinstance(answer, dict):
        raise ToolFailure(f'Could not parse {what}: expected an object')
    return answer


class ReleaseEnvironmentProtection(Check):
    id = 'release-environment-protection'
    spec = 'docs/audits/release-environment-protection.md'
    template = None
    issue_title = 'Release environment protection'

    WORKFLOW = 'release.yml'
    SETUP = 'RELEASE-SETUP.md'

    #: More deployment policies than this on one environment is a page
    #: that may have been cut, and an unread policy could be a branch.
    POLICY_PAGE = 100

    #: Tag patterns that match every tag, so restrict nothing.
    ANY_TAG = frozenset({'*', '**'})

    def applies(self, repo):
        """Only a repository that releases through release.yml has a gate to check."""
        if repo.workflow(self.WORKFLOW) is None:
            return f'No .github/workflows/{self.WORKFLOW}, so nothing is released through an environment'
        return None

    def run(self, repo):
        """Check every environment release.yml names waits for a reviewer and a tag.

        The environment is the only thing between a tag push and a
        published release, and nothing in the checkout shows whether it
        is configured: GitHub creates a referenced environment that
        does not exist, with no protection at all, the first time a job
        names it.
        """
        content = repo.workflow(self.WORKFLOW)
        environments = []
        seen = set()
        problems = []
        for job, body in workflow_job_blocks(content):
            name = job_environment(body)
            if name is None:
                continue
            if not name:
                problems.append(
                    f'the {job} job has an environment with no name, so it cannot be checked')
            elif '${{' in name:
                # Resolved at run time, so the audit cannot say which
                # environment the job deploys to. It could be one that
                # does not exist yet, which GitHub would create
                # unprotected, so it is reported rather than passed.
                problems.append(
                    f'the {job} job names its environment with an expression ({name}), so the audit '
                    'cannot confirm it is protected; name it literally')
            elif name.casefold() not in seen:
                # GitHub matches environment names without regard to
                # case, so release and Release are one environment.
                seen.add(name.casefold())
                environments.append(name)

        if not environments and not problems:
            return self.fail(
                f'{self.WORKFLOW} names no environment, so nothing in a release waits for a '
                f'reviewer; gate the publishing jobs behind one as {self.SETUP} describes')

        for name in environments:
            problems.extend(self.environment_problems(repo, name))

        if problems:
            return self.fail('; '.join(problems) + f' (see {self.SETUP})')
        listed = ', '.join(f'"{name}"' for name in environments)
        return self.ok(
            f'Every environment {self.WORKFLOW} names ({listed}) has a required reviewer and deploys '
            'only from tags')

    def environment_problems(self, repo, name):
        """The ways one environment falls short, as a list of strings."""
        path = f'repos/{repo.org}/{repo.name}/environments/{urllib.parse.quote(name, safe="")}'
        what = f'the {name} environment'
        try:
            result = repo.github.api(path)
        except subprocess.TimeoutExpired as e:
            raise ToolFailure(f'Could not query GitHub for {what}: timed out') from e
        except OSError as e:
            raise ToolFailure(f'Could not query GitHub for {what}: {e}') from e
        if result.returncode != 0:
            if http_status(result.stderr) == 404:
                return [f'the "{name}" environment does not exist, so GitHub would create it '
                        'unprotected the first time a release job ran']
            raise ToolFailure(f'Could not query GitHub for {what}: {describe_failure(result)}')
        environment = parse_json_answer(result, what)

        problems = []
        rules = environment.get('protection_rules') or []
        if not any(isinstance(rule, dict) and rule.get('type') == 'required_reviewers'
                   and rule.get('reviewers') for rule in rules):
            problems.append(f'the "{name}" environment has no required reviewer')

        policy = environment.get('deployment_branch_policy')
        if not isinstance(policy, dict):
            problems.append(f'the "{name}" environment can be deployed from any branch or tag')
            return problems
        if policy.get('custom_branch_policies') is not True:
            problems.append(
                f'the "{name}" environment is limited to protected branches rather than to tags')
            return problems

        what = f'the deployment policies of the {name} environment'
        result = repo.github.api_answer(
            f'{path}/deployment-branch-policies?per_page={self.POLICY_PAGE}', what)
        answer = parse_json_answer(result, what)
        policies = answer.get('branch_policies')
        if not isinstance(policies, list) or not all(isinstance(p, dict) for p in policies):
            raise ToolFailure(f'Could not parse {what}: expected a list of policies')
        if answer.get('total_count', len(policies)) != len(policies):
            raise ToolFailure(
                f'Could not read {what}: {answer.get("total_count")} policies, but '
                f'{len(policies)} on the page')
        if not policies:
            problems.append(
                f'the "{name}" environment allows custom deployment policies but has none, so no tag can release')
        branches = sorted(str(p.get('name')) for p in policies if p.get('type') != 'tag')
        if branches:
            problems.append(
                f'the "{name}" environment can be deployed from branches as well as tags '
                f'({", ".join(branches)})')
        everything = sorted(str(p.get('name')) for p in policies
                            if p.get('type') == 'tag' and p.get('name') in self.ANY_TAG)
        if everything:
            problems.append(
                f'the "{name}" environment deploys from any tag at all ({", ".join(everything)}), '
                'not only release tags')
        return problems


def http_status(stderr):
    """The HTTP status `gh` reported, or None if it did not.

    `gh api` writes "gh: Not Found (HTTP 404)" on failure. The status
    is the difference between a repository that is gone and one this
    token cannot see or ask about, and those want opposite fixes.
    """
    match = re.search(r'HTTP (\d{3})', stderr or '')
    return int(match.group(1)) if match else None


def describe_failure(result):
    """A short reason for a resolution that neither succeeded nor 404ed."""
    status = http_status(result.stderr)
    if status is not None:
        return f'HTTP {status}'
    lines = (result.stderr or '').strip().splitlines()
    return lines[0] if lines else 'no error reported'


#: The characters GitHub reads as a wildcard in a deployment branch
#: policy name. A name holding any of them matches more than the single
#: branch it spells, so a policy that admits only the default branch can
#: hold none of them.
GLOB_CHARACTERS = frozenset('*?[]')


class BypassActorIdentity(Check):
    id = 'bypass-actor-identity'
    spec = 'docs/audits/bypass-actor-identity.md'
    template = None
    issue_title = 'Bypass actor identity'

    #: The environment that holds the review-marks App's private key.
    #: Its deployment branch policy is the only thing that keeps a job
    #: on a pull-request ref from reading that key and minting a token
    #: that bypasses the default-branch ruleset.
    ENVIRONMENT = 'review-marks'

    #: More deployment policies than this on one environment is a page
    #: that may have been cut, and an unread policy could widen what the
    #: environment admits. Mirrors ReleaseEnvironmentProtection.
    POLICY_PAGE = 100

    #: More environments than this on one repository is a page that may
    #: have been cut, and review-marks could be the entry that fell off
    #: it -- which would read as absence. A cut page is an error instead.
    LISTING_PAGE = 100

    def run(self, repo):
        """Check the review-marks environment admits only the default branch.

        The key in this environment can mint a token that bypasses the
        default-branch ruleset, so the branch policy is what decides
        whether a pull-request job -- one that edits the workflow, say --
        can read it. The policy must admit exactly the default branch:
        one custom branch policy, named for the default branch, with no
        wildcard in the name. Anything looser lets another ref reach the
        key.

        The read token cannot see a ruleset's bypass actors or list a
        repository's secrets, so those are confirmed by a reviewer
        against the specification rather than measured here. What is
        measured is the environment, which this token can read.

        Not applicable only where there is nothing to protect: no
        pull-request ruleset on the default branch, and no review-marks
        environment. A missing answer, or a null where a value is
        required, is the audit failing to ask rather than a verdict, so
        it is a ToolFailure.

        That test is here rather than in applies(), which is where
        docs/consistency-audits.md asks for one, because the convention
        is about keeping the cheap question cheap and this question is
        not cheap: answering it needs the same environment and
        branch-rules reads the verdict needs, so an applies() would
        either make those calls a second time or cache them for a run()
        that may never ask.
        """
        branch = default_branch(repo)
        environment = self.read_environment(repo)
        if environment is not None:
            problems = self.policy_problems(repo, branch, environment)
            if problems:
                return self.fail('; '.join(problems))
            return self.ok(
                f'The "{self.ENVIRONMENT}" environment admits only the default '
                f'branch "{branch}"')

        # Only the environment-absent path needs to know whether the
        # default branch requires a pull request, so the rules are read
        # here rather than up front. A repository whose environment is
        # in order does not need them, and a GitHub hiccup on that
        # endpoint should not turn its verdict into an error.
        if any(isinstance(rule, dict) and rule.get('type') == 'pull_request'
               for rule in branch_rules(repo, branch)):
            return self.ok(
                f'No "{self.ENVIRONMENT}" environment, and the default '
                f'branch "{branch}" has a pull-request ruleset, so a '
                f'review-marks push that fell back to github.token would '
                f'be refused')
        return self.skip(
            f'No pull-request ruleset on the default branch "{branch}" '
            f'and no "{self.ENVIRONMENT}" environment')

    def read_environment(self, repo):
        """The review-marks environment object, or None if it is absent.

        GitHub answers 404 both for an environment that does not exist
        and for one the token may not read, and here the two mean
        opposite things: absence is evidence a verdict rests on, while
        invisibility would quietly report every repository in the fleet
        compliant at once, which is the failure this criterion exists to
        prevent. So a 404 is confirmed against the environment listing,
        which any token that can read the repository can fetch: a
        listing that answers without naming the environment is absence,
        and a listing that does not answer, or that names it, is the
        audit failing to ask.
        """
        path = f'repos/{repo.org}/{repo.name}/environments/{self.ENVIRONMENT}'
        what = f'the {self.ENVIRONMENT} environment'
        try:
            result = repo.github.api(path)
        except subprocess.TimeoutExpired as e:
            raise ToolFailure(f'Could not query GitHub for {what}: timed out') from e
        except OSError as e:
            raise ToolFailure(f'Could not query GitHub for {what}: {e}') from e
        if result.returncode != 0:
            if http_status(result.stderr) == 404:
                self.confirm_absence(repo)
                return None
            raise ToolFailure(f'Could not query GitHub for {what}: {describe_failure(result)}')
        return parse_json_answer(result, what)

    def confirm_absence(self, repo):
        """Raise unless the environment listing agrees the environment is gone.

        The listing is what tells a 404 that means "there is no such
        environment" from one that means "this token cannot see it".
        """
        what = f'the environments of {repo.org}/{repo.name}'
        result = repo.github.api_answer(
            f'repos/{repo.org}/{repo.name}/environments?per_page={self.LISTING_PAGE}', what)
        answer = parse_json_answer(result, what)
        environments = answer.get('environments')
        if not isinstance(environments, list) or not all(
                isinstance(e, dict) for e in environments):
            raise ToolFailure(f'Could not parse {what}: expected a list of environments')
        if answer.get('total_count', len(environments)) != len(environments):
            raise ToolFailure(
                f'Could not read {what}: {answer.get("total_count")} environments, but '
                f'{len(environments)} on the page')
        if any(e.get('name') == self.ENVIRONMENT for e in environments):
            raise ToolFailure(
                f'Could not read the "{self.ENVIRONMENT}" environment of {repo.org}/'
                f'{repo.name}: the listing names it but reading it answered 404, so the '
                f'audit cannot see what it admits')

    def policy_problems(self, repo, branch, environment):
        """The ways the environment's branch policy falls short, as strings."""
        env = self.ENVIRONMENT
        policy = environment.get('deployment_branch_policy')
        if not isinstance(policy, dict):
            return [f'the "{env}" environment can be deployed from any branch or tag']
        protected = policy.get('protected_branches')
        custom = policy.get('custom_branch_policies')
        if protected is not False or custom is not True:
            return [
                f'the "{env}" environment does not restrict deployments to one custom branch '
                f'policy: protected_branches is {protected!r}, custom_branch_policies is '
                f'{custom!r}, expected False and True']

        path = f'repos/{repo.org}/{repo.name}/environments/{env}'
        what = f'the deployment policies of the {env} environment'
        result = repo.github.api_answer(
            f'{path}/deployment-branch-policies?per_page={self.POLICY_PAGE}', what)
        answer = parse_json_answer(result, what)
        policies = answer.get('branch_policies')
        if not isinstance(policies, list) or not all(isinstance(p, dict) for p in policies):
            raise ToolFailure(f'Could not parse {what}: expected a list of policies')
        if answer.get('total_count', len(policies)) != len(policies):
            raise ToolFailure(
                f'Could not read {what}: {answer.get("total_count")} policies, but '
                f'{len(policies)} on the page')

        if len(policies) != 1:
            if not policies:
                return [f'the "{env}" environment allows custom branch policies but defines '
                        f'none, so no branch can deploy']
            names = ', '.join(sorted(str(p.get('name')) for p in policies))
            return [f'the "{env}" environment has {len(policies)} deployment policies ({names}), '
                    f'expected exactly one branch policy for the default branch "{branch}"']

        entry = policies[0]
        entry_type = entry.get('type')
        name = entry.get('name')
        # The docstring and the specification both promise that a null
        # where a value is required is an error rather than a verdict,
        # and coercing these with str() would spell a fail about a
        # policy named "None" instead.
        if not isinstance(name, str) or not name:
            raise ToolFailure(f'Could not read {what}: a deployment policy with no name')
        if not isinstance(entry_type, str) or not entry_type:
            raise ToolFailure(
                f'Could not read {what}: the deployment policy "{name}" has no type')
        if entry_type != 'branch':
            return [f'the "{env}" environment\'s only deployment policy is a {entry_type} policy '
                    f'named "{name}", not a branch policy for "{branch}"']
        if set(name) & GLOB_CHARACTERS:
            return [f'the "{env}" environment\'s branch policy "{name}" contains wildcard '
                    f'characters, so it can match more than the default branch "{branch}"']
        if name != branch:
            return [f'the "{env}" environment deploys from "{name}", not the default branch '
                    f'"{branch}"']
        return []


class MovingRefSourceProtection(Check):
    id = 'moving-ref-source-protection'
    spec = 'docs/audits/moving-ref-source-protection.md'
    template = None
    issue_title = 'Moving ref source protection'

    #: The repositories the rest of the fleet consumes at a moving
    #: ref, each mapped to the check-run names its own CI reports.
    #:
    #: Keyed `org/name`. An `actions` repository in somebody else's
    #: organisation is not this one, and matching on the bare name
    #: would measure it as though it were.
    #:
    #: `shakenfist/actions` serves the shared reusable workflows and
    #: composite actions at `@main`; `shakenfist/development` serves
    #: `scripts/review-tracking.py` to every adopted repository's
    #: `prune-reviews` job, cloned with no ref pin. Either way the
    #: served default branch runs inside the caller's job, in a
    #: repository that reviewed none of it.
    #:
    #: Contexts sit beside their repository, not in one constant, so a
    #: repository joining brings its own job names instead of
    #: inheriting another's into a finding filed against it.
    #:
    #: They are compared against the rule's own contexts, and a missing
    #: one is a finding: clearing two of four leaves every pull request
    #: still offering a merge, so nothing else would notice. Not
    #: compared is these names against the workflow's job names, which
    #: would need another repository's workflow read; that is why the
    #: finding tells an operator to confirm each context still names a
    #: job rather than asserting it. The one exception is
    #: `shakenfist/development`, whose workflows are in this tree:
    #: `scripts/tests/test_github_config_moving_ref.py` holds its
    #: contexts against the job names in them.
    #:
    #: This table holds every moving-ref source the fleet has. A
    #: repository that becomes one -- anything a job clones or calls at
    #: a branch rather than a sha -- belongs here: nothing else reports
    #: that its default branch is now somebody else's gate.
    MOVING_REF_REPOS = {
        'shakenfist/actions': ('Check paths', 'Lint', 'Unit tests',
                               'gitleaks'),
        'shakenfist/development': ('CI paths', 'Lint and test',
                                   'Audit smoke run', 'gitleaks'),
    }

    #: The two rules the default branch needs. A pull-request rule means
    #: nothing reaches the branch except through a pull request; a
    #: required-status-checks rule means that pull request waits for CI.
    #: Either on its own leaves a gate somebody can walk through: a pull
    #: request nobody looked at, or a push nobody opened one for.
    REQUIRED_RULES = ('pull_request', 'required_status_checks')

    #: The only rule source whose enforcement this check can read, and
    #: the spelling the effective-rules response uses for it. The field
    #: is `ruleset_source_type`, beside `ruleset_source` and
    #: `ruleset_id`, rather than `source_type`, which is what the
    #: ruleset object itself calls the same idea.
    REPOSITORY_SOURCE = 'Repository'

    #: GitHub's other sources. `Organization` has an endpoint this
    #: token is refused; `Enterprise` is not reachable at all. Both are
    #: raised rather than guessed at, and so is a rule that names no
    #: source, because the repository read it implies would be an
    #: assumption.
    ORGANISATION_SOURCE = 'Organization'

    def applies(self, repo):
        """Only a repository the fleet reads at a moving ref can be measured.

        The reason names the repository, because on every repository
        outside the table that reason is the whole of what the
        compliance page says about this criterion.
        """
        if self.slug(repo) not in self.MOVING_REF_REPOS:
            return (f'This criterion measures {", ".join(sorted(self.MOVING_REF_REPOS))}, the '
                    f'repositories the rest of the fleet reads at a moving ref, and '
                    f'{repo.org}/{repo.name} is not one of them, so no default branch is read '
                    f'here; the specification says what a repository joining that table brings '
                    f'with it')
        return None

    def slug(self, repo):
        """`org/name`, the key MOVING_REF_REPOS is written in."""
        return f'{repo.org}/{repo.name}'

    def run(self, repo):
        """Check a moving-ref source cannot be changed without a reviewed pull request.

        A caller that writes `uses: <org>/<repo>/...@main` runs whatever
        the default branch holds at the moment its job starts, so that
        branch is the review gate for every caller at once. Two rules
        make it one: a pull request to reach the branch, and status
        checks before the pull request can merge.

        The effective rules are read rather than the rulesets, because
        that endpoint is the only one that resolves organisation and
        repository rulesets together, and it already leaves out a
        ruleset that is disabled. What it does not say is whether a rule
        it reports blocks anything: a ruleset set to evaluate reports on
        every rule it holds and refuses nothing. So each ruleset that
        contributed one of the two rules is read back for its
        enforcement.

        Two things are the audit failing to ask rather than a verdict: a
        read that does not answer, and a rule sourced from an
        organisation ruleset, whose enforcement is only on an endpoint
        the audit's read token cannot reach.
        """
        branch, rules = default_branch_rules(repo)
        matched = {}
        for rule in rules:
            kind = rule.get('type')
            if kind in self.REQUIRED_RULES:
                matched.setdefault(kind, []).append(rule)

        missing = [kind for kind in self.REQUIRED_RULES if kind not in matched]
        if missing:
            return self.fail(
                f'The default branch "{branch}" of {repo.org}/{repo.name} is consumed at a '
                f'moving ref, but its rules carry no {" rule and no ".join(missing)} rule: '
                f'anything that lands there runs in every caller\'s job unreviewed')

        expected = set(self.MOVING_REF_REPOS[self.slug(repo)])
        contexts = sorted({context
                           for rule in matched['required_status_checks']
                           for context in self.rule_contexts(rule, branch)})

        problems = []
        if not contexts:
            problems.append(
                f'its required_status_checks rule requires no check at all, so a pull request '
                f'merges without CI having reported: restore {", ".join(sorted(expected))}, '
                f'confirming each still names a job in one of the repository\'s workflows')
        else:
            dropped = sorted(expected.difference(contexts))
            if dropped:
                problems.append(
                    f'its required_status_checks rule no longer requires '
                    f'{", ".join(dropped)}, so that much of the gate is gone while every pull '
                    f'request still offers a merge')

        for ruleset_id, kinds in self.contributing_rulesets(repo, branch, matched).items():
            enforcement = self.ruleset_enforcement(repo, ruleset_id)
            if enforcement != 'active':
                problems.append(
                    f'ruleset {ruleset_id}, which contributes the {" and ".join(kinds)} rule on '
                    f'"{branch}", has enforcement "{enforcement}" rather than "active", so its '
                    f'rules are reported on without refusing anything')

        if problems:
            return self.fail(
                f'The default branch "{branch}" of {repo.org}/{repo.name} is consumed at a '
                f'moving ref, but {"; ".join(problems)}')

        return self.ok(
            f'The default branch "{branch}" requires a pull request, and requires '
            f'{", ".join(contexts)} before one can merge')

    def rule_contexts(self, rule, branch):
        """The check-run names a required_status_checks rule requires.

        Each entry is `{"context": ..., "integration_id": ...}`, and the
        context is the whole of what GitHub matches a check run against.
        An empty list is a verdict, and a deliberate one: a rule whose
        contexts have been cleared satisfies "the rule is there" while
        requiring nothing.

        A payload this cannot read is not that verdict. Reading an
        unparseable shape as "no contexts" would file an issue telling
        an operator to restore checks that may well be in place, about a
        branch that may well be protected, so a value of the wrong type
        is the audit failing to ask.

        An absent key is read as the empty list, which is the one place
        this leans on a shape nobody measured: whether GitHub returns
        `{"required_status_checks": []}` for a rule whose contexts have
        been cleared, or omits the key. Were the key omitted and treated
        as unreadable, the criterion would report an error for exactly
        the configuration it exists to catch, and the verdict below
        would be unreachable outside the tests. The specification says
        so rather than leaving the choice to be rediscovered.
        """
        parameters = rule.get('parameters')
        if not isinstance(parameters, dict):
            raise ToolFailure(
                f'The required_status_checks rule on "{branch}" carries no readable '
                f'parameters object, so the checks it requires cannot be established')
        entries = parameters.get('required_status_checks', [])
        if not isinstance(entries, list):
            raise ToolFailure(
                f'The required_status_checks rule on "{branch}" carries a '
                f'required_status_checks value that is not a list, so the checks it requires '
                f'cannot be established')
        contexts = []
        for entry in entries:
            context = entry.get('context') if isinstance(entry, dict) else None
            if not isinstance(context, str) or not context:
                raise ToolFailure(
                    f'An entry in the required_status_checks rule on "{branch}" names no '
                    f'context, so the checks the rule requires cannot be established')
            contexts.append(context)
        return contexts

    def contributing_rulesets(self, repo, branch, matched):
        """{ruleset_id: [rule type, ...]} for the rules that were matched.

        Each rule names the ruleset it came from, and more than one
        ruleset can contribute to a branch, so the ids are collapsed and
        each is read once. An organisation-sourced ruleset cannot be
        read at all: its enforcement is only on the organisation
        endpoint, which the audit's read token is refused, so there is
        no answer to the question of whether its rule blocks or merely
        reports. That is raised rather than judged, as a rule naming no
        ruleset is: both leave the enforcement unknown.
        """
        contributing = {}
        for kind in self.REQUIRED_RULES:
            for rule in matched[kind]:
                ruleset_id = rule.get('ruleset_id')
                source = rule.get('ruleset_source_type')
                if source != self.REPOSITORY_SOURCE:
                    raise ToolFailure(
                        self.unreadable_source(repo, branch, kind, source, ruleset_id))
                if not isinstance(ruleset_id, int):
                    raise ToolFailure(
                        f'The {kind} rule on "{branch}" names no ruleset it came from, so the '
                        f'enforcement that decides whether it refuses anything cannot be read')
                contributing.setdefault(ruleset_id, []).append(kind)
        return contributing

    def unreadable_source(self, repo, branch, kind, source, ruleset_id):
        """Why a rule's enforcement cannot be read from this repository.

        Three cases, each saying what it saw rather than reporting a
        failed read of an endpoint that was never the right one.
        """
        if source == self.ORGANISATION_SOURCE:
            return (f'The {kind} rule on "{branch}" comes from organisation ruleset '
                    f'{ruleset_id}, whose enforcement can only be read from '
                    f'orgs/{repo.org}/rulesets/{ruleset_id}; the audit\'s read token is '
                    f'refused that endpoint, so whether the rule refuses a push or only '
                    f'reports on one cannot be established (see shakenfist/development '
                    f'issue 352)')
        if source is None:
            return (f'The {kind} rule on "{branch}" names no ruleset_source_type, so reading '
                    f'its enforcement from this repository\'s own rulesets would be an '
                    f'assumption rather than a measurement')
        return (f'The {kind} rule on "{branch}" comes from a "{source}" ruleset rather than '
                f'this repository\'s own, so its enforcement is not at '
                f'repos/{repo.org}/{repo.name}/rulesets/{ruleset_id} and cannot be read here')

    def ruleset_enforcement(self, repo, ruleset_id):
        """The enforcement of one of the repository's own rulesets."""
        what = f'ruleset {ruleset_id} of {repo.org}/{repo.name}'
        result = repo.github.api_answer(
            f'repos/{repo.org}/{repo.name}/rulesets/{ruleset_id}', what)
        answer = parse_json_answer(result, what)
        enforcement = answer.get('enforcement')
        if not isinstance(enforcement, str) or not enforcement:
            raise ToolFailure(f'Could not read {what}: it reports no enforcement')
        return enforcement


#: How many repositories to ask for. `gh repo list` returns 30 by
#: default, which silently loses eight of the organisation's 38 and
#: reports them as undecided; the check refuses a listing that reaches
#: this number rather than trusting a page that may have been cut.
ORG_LISTING_LIMIT = 1000


class ScopeCoverage(Check):
    id = 'scope-coverage'
    spec = 'docs/audits/scope-coverage.md'
    template = None
    issue_title = 'Audit scope against the organisation'

    #: The repository that states the scope, and so the only one where
    #: this criterion can be measured.
    SCOPE_REPO = 'development'

    def applies(self, repo):
        """Only the repository that holds the lists can be asked.

        Scope is stated in development: the matrix in
        .github/workflows/consistency-audit.yml and the two lists in
        docs/audits/README.md. Everywhere else there is nothing to
        read, and the API call would be paid for an answer that could
        not be compared to anything.
        """
        if repo.name != self.SCOPE_REPO:
            return (f'Audit scope is stated in the {self.SCOPE_REPO} '
                    f'repository, and is measured there')
        return None

    def run(self, repo):
        """Check the audit scope and the organisation still agree.

        Scope is written down three times and a test holds those three
        to each other, but until this existed nothing compared any of
        them to the organisation. A repository in none of them was not
        audited, not documented as excluded, and produced no finding
        anywhere: the only signal was a repository missing from a list
        nobody diffs.

        Two directions, and both are the same missing check. A
        repository in the organisation and in neither list is one
        nobody has decided about -- that it should be audited, or that
        it should not, are both fine, and having made neither decision
        is what this reports. A name in a list that no longer resolves
        is harmless in itself, but it is the same reconciliation
        failing the other way, and it is how a list comes to describe a
        fleet that has moved on.

        Archived repositories are not exempt. isArchived is the obvious
        filter and it is deliberately not used: every archived
        repository is already on the excluded list, so requiring a
        decision for all of them costs nothing, and a dormant
        repository that nobody has archived -- which is what the
        filter would have missed -- is exactly the case worth naming.
        """
        try:
            matrix = set(scope.matrix_repos(repo.path))
            excluded = set(scope.documented_excluded(repo.path))
        except scope.ScopeParseError as e:
            return self.fail(f'Could not read the audit scope: {e}')
        except OSError as e:
            return self.fail(f'Could not read the audit scope: {e}')

        # Everything from here to the classification is the listing
        # failing to answer -- an error, a malformed reply, a page that
        # may have been cut, an empty organisation -- and each is
        # raised rather than failed: none of them is a fact about the
        # scope, and a fail would file an issue on development for a
        # token problem.
        result = repo.github.answer(
            ['repo', 'list', repo.org, '--limit',
             str(ORG_LISTING_LIMIT), '--json', 'name,isPrivate'],
            f'the {repo.org} organisation listing', timeout=60)
        try:
            listing = json.loads(result.stdout)
        except json.JSONDecodeError as e:
            raise ToolFailure(
                f'Could not parse the {repo.org} organisation listing: '
                f'{e}') from e
        if not isinstance(listing, list) or not all(
                isinstance(entry, dict) and 'name' in entry
                for entry in listing):
            raise ToolFailure(
                f'Could not parse the {repo.org} organisation listing: '
                f'expected a list of repositories')

        # Counted before deduplication: a duplicate name would leave the
        # set one short of the limit, and a genuinely truncated listing
        # would sail through the guard it exists to trip.
        if len(listing) >= ORG_LISTING_LIMIT:
            raise ToolFailure(
                f'The {repo.org} listing returned {len(listing)} '
                f'repositories, which is the limit asked for: it may '
                f'have been truncated, and a truncated listing reports '
                f'repositories as undecided that are merely unlisted')

        if not listing:
            raise ToolFailure(
                f'The {repo.org} listing returned no repositories at '
                f'all, so nothing here can be reconciled: check the '
                f'token')

        organisation = {entry['name'] for entry in listing}
        # Whether the token can see private repositories at all. GitHub
        # answers 404 rather than 403 for a private repository a token
        # cannot see, so a blind token is indistinguishable from a
        # deletion one name at a time; this is the signal that
        # distinguishes them in bulk.
        sees_private = any(entry.get('isPrivate') for entry in listing)

        undecided = organisation - matrix - excluded
        unlisted = sorted((matrix | excluded) - organisation)

        # A name missing from the listing is not evidence the repository
        # is gone, and "gone" is the one conclusion whose suggested fix
        # -- delete the entry -- is destructive. So each one is asked
        # about directly, and a resolution that fails for any reason
        # other than a 404 is raised as GitHub not answering rather
        # than read as a deletion. gh_canonical_repo() falls back rather
        # than concluding anything from a failed call, for the same
        # reason.
        #
        # Where the listing saw no private repositories at all, a 404
        # carries no information: this token answers 404 for every
        # private repository in the organisation, exactly as it does
        # for a deleted one. Nothing is called gone in that state. The
        # finding names the token instead, which is the only edit that
        # can clear it -- a red row nobody can act on is one people
        # learn to skip.
        gone, renamed, moved, invisible, unresolvable = [], [], [], [], []
        # Both classification tests below are case-insensitive, and the
        # trailing '/' is load-bearing: without it 'shakenfist-extra/foo'
        # reads as a repository still in the organisation.
        prefix = f'{repo.org}/'.lower()
        for name in unlisted:
            # A failure on one name raises, and so costs the undecided
            # finding computed above for this run. That is the policy
            # rather than an oversight: an error leaves the open issue
            # as it is, so a finding already filed survives an outage,
            # while a fail made of unresolved names would file one on
            # development for GitHub being unreachable.
            what = f'the repository {repo.org}/{name}'
            try:
                result = repo.github.api(
                    f'repos/{repo.org}/{name}', jq='.full_name')
            except subprocess.TimeoutExpired as e:
                raise ToolFailure(
                    f'Could not query GitHub for {what}: timed out') from e
            except OSError as e:
                raise ToolFailure(
                    f'Could not query GitHub for {what}: {e}') from e
            if result.returncode != 0:
                status = http_status(result.stderr)
                if status != 404:
                    raise ToolFailure(
                        f'Could not query GitHub for {what}: '
                        f'{describe_failure(result)}')
                elif sees_private:
                    gone.append(name)
                else:
                    unresolvable.append(
                        (name, 'a 404 this token cannot distinguish from '
                               'a private repository it cannot see'))
                continue
            canonical = result.stdout.strip()
            if not canonical:
                # Exit zero and no answer. gh_canonical_repo() guards
                # the same case; without this the finding reads
                # "renamed to " and names no destination.
                raise ToolFailure(
                    f'Could not query GitHub for {what}: the API '
                    f'returned no name')
            if canonical.lower() == prefix + name.lower():
                invisible.append(name)
            elif canonical.lower().startswith(prefix):
                renamed.append((name, canonical))
            else:
                # Transferred out of the organisation rather than
                # renamed inside it, and the two need different advice.
                # What a rename says -- write the new name in the matrix
                # or the list -- is not expressible here: the audit
                # workflow clones {org}/${{ matrix.repo }}, so a foreign
                # owner cannot go in the matrix at all. The entry has to
                # be removed instead.
                moved.append((name, canonical))

        # Item of noise rather than a wrong answer: a repository renamed
        # from a name the scope still carries is also, under its new
        # name, in the organisation and in neither list. Both findings
        # ask for the same single edit, so the rename is the one that
        # says it.
        #
        # `renamed` holds only canonical names still in this
        # organisation, because the classification above sorts a
        # transfer out into `moved` instead. That distinction is what
        # keeps this line honest: a repository transferred out
        # redirects to its new owner indefinitely, and subtracting on
        # the basename alone silenced the genuine "decided nowhere"
        # finding for any repository still here that happened to share
        # that name -- restoring the third state this criterion exists
        # to remove.
        undecided -= {canonical.split('/')[-1] for _, canonical in renamed}

        problems = []
        missing = []
        if undecided:
            problems.append(
                f'{len(undecided)} repository(s) in the organisation are '
                f'in neither the audit matrix nor the excluded list')
            missing.extend(f'{name} (in the organisation, decided nowhere)'
                           for name in sorted(undecided))
        if gone:
            problems.append(
                f'{len(gone)} name(s) in the audit matrix or the '
                f'excluded list no longer exist')
            missing.extend(f'{name} (no such repository)' for name in gone)
        if renamed:
            problems.append(
                f'{len(renamed)} name(s) in the audit scope have been '
                f'renamed')
            missing.extend(f'{name} -> {canonical} (renamed)'
                           for name, canonical in renamed)
        if moved:
            problems.append(
                f'{len(moved)} name(s) in the audit scope have moved '
                f'out of the {repo.org} organisation')
            missing.extend(
                f'{name} -> {canonical} (moved out of {repo.org}: '
                f'remove the entry)' for name, canonical in moved)
        if invisible:
            # Not a scope finding at all: the lists are right and the
            # listing is short. Reported rather than passed over,
            # because a listing that cannot see part of the
            # organisation cannot answer the undecided question either.
            problems.append(
                f'{len(invisible)} repository(s) named by the audit '
                f'scope exist but are missing from the organisation '
                f'listing, which is therefore incomplete -- check the '
                f'token before trusting anything else here')
            missing.extend(f'{name} (exists, but not in the listing)'
                           for name in invisible)
        if unresolvable:
            # Only the blind token's 404 arrives here: every other
            # failure to resolve a name has raised. It stays a finding
            # because GitHub did answer, and the answer is about how
            # this repository's audit is configured.
            problems.append(
                f'{len(unresolvable)} name(s) in the audit scope could '
                f'not be resolved either way, and the listing returned '
                f'no private repositories at all, so this token cannot '
                f'answer the question: grant it private-repository read')
            missing.extend(f'{name} (unresolved: {reason})'
                           for name, reason in unresolvable)
        if problems:
            return self.fail('; '.join(problems), missing=missing)

        return self.ok(
            f'Every one of the {len(organisation)} repositories in '
            f'{repo.org} is either audited or documented as excluded, '
            f'and every name in the scope still resolves')
