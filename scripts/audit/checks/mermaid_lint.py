"""The criterion that mermaid diagrams are linted in CI.

A repository that carries a mermaid diagram has to run the shared lint
wrapper over its documentation, because mermaid fails at render time
rather than at commit time. This module holds the one criterion in that
family, the names it needs to decide whether a repository has a diagram
at all, and the fence pattern both the audit and the wrapper script
draw their line around.

It is a module of its own, not part of docs_content, so that the
criterion and its tests can change without growing a file that is
already large.
"""

import re

from audit.check import Check
from audit.files import file_mentions, require_tracked_paths


# The wrapper an adopting repository copies from
# templates/mermaid-lint/. Named rather than pattern-matched, because
# what makes this measurable is that every project runs the same
# script.
MERMAID_LINT_SCRIPT = 'tools/mermaid-lint.sh'


# Backticks, with no space before the language. Deliberately narrower
# than markdown allows, because mmdc recognises only this form: a
# ~~~mermaid block renders nothing and exits zero, so treating one as
# a diagram to lint would call a repository covered for a diagram its
# linter never sees.
#
# tools/mermaid-lint.sh draws the same line and then acts on it more
# strongly: it selects this form to lint and refuses the two forms
# GitHub renders but mmdc does not -- a tilde fence, and a language
# separated from the backticks by a space. So the two agree about
# what a diagram is and disagree about what to do with the rest --
# N/A here, exit 1 there. The script also tracks fence state, so a
# fence nested inside a longer one is an example rather than a
# diagram; this regex is a line match and does not, which at worst
# asks for a linter that then finds nothing to lint.
# docs/audits/mermaid-lint-ci.md is the spec.
MERMAID_FENCE_RE = re.compile(r'^\s*```mermaid\b')


def repo_has_mermaid(repo):
    """Does any tracked markdown file here carry a mermaid diagram?

    Reads the whole index rather than the documentation scope: the
    linter renders every tracked markdown file, so a diagram in a plan
    or a template counts for whether the linter is needed even though
    it is out of scope for diagram-format. The index rather than a
    walk for the same reason tools/mermaid-lint.sh gives -- a
    vendored or ignored tree is excluded for free, and the answer is
    about the files the linter will actually be handed. A listing git
    cannot give is a ToolFailure, so the check reports `error` rather
    than calling the repository diagram-free.

    Each path is read through `Repo.read`, so one that is not a file
    inside the checkout reads as None. A committed `*.md` symlink whose
    target does not exist used to raise here, and before the scheduler
    contained exceptions that took every criterion for the repository
    down with it (shakenfist/development#152). It is skipped rather
    than reported: it holds no diagram, and a symlink that does resolve
    inside the checkout is read through its target anyway.
    """
    for rel in require_tracked_paths(repo.path, '*.md'):
        content = repo.read(rel)
        if content is None:
            continue
        for line in content.split('\n'):
            if MERMAID_FENCE_RE.match(line):
                return True
    return False


class MermaidLintCi(Check):
    id = 'mermaid-lint-ci'
    spec = 'docs/audits/mermaid-lint-ci.md'
    template = 'templates/mermaid-lint/'
    issue_title = 'Mermaid diagrams linted in CI'

    def run(self, repo):
        """Check repositories with mermaid diagrams lint them in CI.

        Mermaid fails at render time rather than at commit time. A syntax
        error commits cleanly, passes every linter the fleet runs, and
        then shows an error box on GitHub and nothing at all on the
        mkdocs sites, so nothing catches it until a person looks at the
        page. That is the gap this closes, and it is why the check applies
        to repositories that *have* diagrams rather than to all of them.

        Both halves are required. The script alone is a thing nobody runs,
        and a workflow step alone would mean each project inventing its
        own invocation of a container -- the whole point of shipping the
        wrapper is that the docker arguments, the entrypoint override and
        the exit-status handling are written once.
        """
        if not repo_has_mermaid(repo):
            return self.skip('No mermaid diagrams to lint')

        missing = []
        if not repo.exists(MERMAID_LINT_SCRIPT):
            missing.append(MERMAID_LINT_SCRIPT)

        if not any(
            file_mentions(
                repo, f'.github/workflows/{workflow}', MERMAID_LINT_SCRIPT)
            for workflow in repo.workflows()
        ):
            missing.append('a CI workflow that runs it')

        if missing:
            return self.fail(
                f'mermaid diagrams are not linted: missing '
                f'{" and ".join(missing)} (copy '
                f'templates/mermaid-lint/ from the development '
                f'repository)')
        return self.ok('mermaid diagrams are rendered by CI')
