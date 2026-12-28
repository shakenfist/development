"""Fixtures for the suites that test the CI review automation."""

from tests.base import repo_text


def template_workflow(wf):
    """The canonical copy of a ci-review-automation workflow.

    The fixture for a compliant deployment. A stub would pass only the
    requirements it was written for, and the next one added to the
    criterion would turn every test built on it into a failure about
    something else; the template is what adopters copy, so it is also
    what the criterion has to accept.
    """
    return repo_text('templates', 'ci-review-automation', wf)


# The automatic reviewer a compliant deployment adds to its own CI, as
# templates/ci-review-automation/README.md gives it. It is not a
# template file -- the needs: list differs per project -- so the
# fixtures carry this copy. Without it a repository holding only
# pr-re-review.yml is one with no automatic reviewer, which the
# criterion fails.
REVIEWER_WORKFLOW = (
    'jobs:\n'
    '  automated_reviewer:\n'
    '    name: "Automated reviewer"\n'
    '    needs: [sanity_checks]\n'
    '    permissions:\n'
    '      contents: read\n'
    '      pull-requests: write\n'
    '    uses: shakenfist/actions/.github/workflows/pr-auto-review.yml@main\n'
)
