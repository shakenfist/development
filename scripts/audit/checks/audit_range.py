"""The criterion about the shared script that picks a push audit's range.

A repository that carries a range resolver, under any of the names the
fleet has given one, carries the template's, and CI runs its tests.
"""

import os

from audit.check import Check, ToolFailure
from audit.files import file_mentions, require_tracked_paths
from audit.repo import DEVELOPMENT_ROOT, READ_MAX_BYTES, read_within


TEMPLATE_DIR = 'templates/audit-range'
RESOLVER = 'tools/audit/audit-range.sh'
RESOLVER_TESTS = 'tools/audit/test-audit-range.sh'

#: Resolvers the template replaces. They make the criterion apply, or the
#: repositories that most need the template would be not_applicable.
LEGACY_RESOLVERS = ('tools/audit/audit-scope.sh', 'tools/audit/plan-range.sh')


def copy_problem(repo, destination):
    """What is wrong with one installed copy, or None if it is the template."""
    template = f'{TEMPLATE_DIR}/{os.path.basename(destination)}'
    canonical = read_within(DEVELOPMENT_ROOT, os.path.join(DEVELOPMENT_ROOT, template), binary=True)
    if canonical is None:
        raise ToolFailure(f'Could not read {template} in the audit\'s own checkout')

    source = f'{template} in shakenfist/development'
    full = repo.join(destination)
    if not os.path.lexists(full):
        return f'{destination} is missing: copy it from {source}'
    copy = repo.read_blob(destination)
    # read_blob() follows a link that stays inside the checkout, whose blob
    # is the link's target path and not the script.
    if copy is None or os.path.islink(full):
        return (
            f'{destination} is not a regular file the audit will read (a link, a directory, a file that cannot be '
            f'opened, or one over {READ_MAX_BYTES // (1024 * 1024)} MiB): replace it with a copy of {source}')
    if copy != canonical:
        return f'{destination} differs from its template: replace it with an unmodified copy of {source}'
    return None


class AuditRangeTemplate(Check):
    id = 'audit-range-template'
    spec = 'docs/audits/audit-range-template.md'
    template = 'templates/audit-range/'
    issue_title = 'Audit range template'

    def applies(self, repo):
        """Skip a repository that tracks no range resolver.

        The template is offered and not required, so having no resolver is
        compliant.
        """
        if not require_tracked_paths(repo.path, RESOLVER, *LEGACY_RESOLVERS):
            return f'No range resolver is tracked ({", ".join((RESOLVER,) + LEGACY_RESOLVERS)})'
        return None

    def run(self, repo):
        """Check both scripts are the template's, alone, and tested by CI.

        A pre-commit hook does not count as CI running the tests: not
        every repository runs its hooks there.
        """
        problems = [copy_problem(repo, destination) for destination in (RESOLVER, RESOLVER_TESTS)]
        problems.extend(
            f'{legacy} is still present: move its callers to {RESOLVER} and delete it'
            for legacy in LEGACY_RESOLVERS if os.path.lexists(repo.join(legacy)))
        if not any(file_mentions(repo, f'.github/workflows/{workflow}', RESOLVER_TESTS)
                   for workflow in repo.workflows()):
            problems.append(f'no workflow names {RESOLVER_TESTS}: run it from a workflow step')

        problems = [problem for problem in problems if problem]
        if problems:
            return self.fail('; '.join(problems))
        return self.ok(f'{RESOLVER} and {RESOLVER_TESTS} match {TEMPLATE_DIR}/, and a workflow names the tests')
