"""The criterion that mermaid diagrams are linted in CI.

A repository that carries a mermaid diagram has to run the shared lint
action over its documentation, because mermaid fails at render time
rather than at commit time. This module holds the one criterion in that
family, the names it needs to decide whether a repository has a diagram
at all, and the fence pattern both the audit and the checker draw their
line around.

It is a module of its own, not part of docs_content, so that the
criterion and its tests can change without growing a file that is
already large.
"""

import os
import re

from audit.check import Check, ToolFailure
from audit.files import require_tracked_paths
from audit.repo import DEVELOPMENT_ROOT, read_within
from audit.text.workflows import (
    step_action, step_uses, strip_yaml_comments, workflow_job_blocks,
    workflow_step_blocks)


# The shared composite action an adopting repository calls, and the one
# ref the fleet calls it at. Named rather than pattern-matched, because
# what makes this measurable is that every project runs the same
# checker: a caller stub is the one shape a presence check can measure
# completely, where "carries a copy of a script" measured nine
# repositories carrying four versions of it.
MERMAID_LINT_ACTION = 'shakenfist/actions/mermaid-lint'
MERMAID_LINT_ACTION_REF = f'{MERMAID_LINT_ACTION}@main'

# The repository the action lives in, and the relative `uses:` that
# reaches it from inside that repository. Split out of the path above
# rather than written again, so the three cannot drift apart.
ACTION_ORG, ACTION_REPO, ACTION_DIR = MERMAID_LINT_ACTION.split('/')
MERMAID_LINT_ACTION_LOCAL = f'./{ACTION_DIR}'


# What an unconverted repository still has. Not required any more, and
# named only so that a repository running its own copy is told what to
# do rather than told that nothing lints its diagrams. The file keeps
# that path in every adopter -- it becomes a wrapper that finds a
# shakenfist/actions clone and execs the real checker, which is what
# keeps the by-hand command in AGENTS.md true -- so its presence says
# nothing either way. Its presence in a *workflow* does.
MERMAID_LINT_SCRIPT = 'tools/mermaid-lint.sh'

# The template every adopter's wrapper is a copy of. Not required, but
# compared where it is there: the wrapper is project-agnostic -- it
# finds a clone and execs the checker, and nothing in it is a
# per-repository choice -- so a copy that differs is drift rather than
# adaptation, and what it drifts away from is the command AGENTS.md
# tells a developer to run.
MERMAID_LINT_SCRIPT_TEMPLATE = 'templates/mermaid-lint/mermaid-lint.sh'


# Backticks, with no space before the language. Deliberately narrower
# than markdown allows, because mmdc recognises only this form: a
# ~~~mermaid block renders nothing and exits zero, so treating one as
# a diagram to lint would call a repository covered for a diagram its
# linter never sees.
#
# The checker draws the same line and then acts on it more strongly:
# it selects this form to lint and refuses the two forms GitHub
# renders but mmdc does not -- a tilde fence, and a language
# separated from the backticks by a space. So the two agree about
# what a diagram is and disagree about what to do with the rest --
# N/A here, exit 1 there. The checker also tracks fence state, so a
# fence nested inside a longer one is an example rather than a
# diagram; this regex is a line match and does not, which at worst
# asks for a linter that then finds nothing to lint.
#
# This pattern is duplicated in shakenfist/actions, in the test that
# compares the checker's stateful scan against it, because that
# repository cannot import this one. Nothing compares the two copies:
# a change here is a change there as well, or the audit and the
# checker stop agreeing about what a diagram is.
# docs/audits/mermaid-lint-ci.md is the spec.
MERMAID_FENCE_RE = re.compile(r'^\s*```mermaid\b')


def repo_has_mermaid(repo):
    """Does any tracked markdown file here carry a mermaid diagram?

    Reads the whole index rather than the documentation scope: the
    linter renders every tracked markdown file, so a diagram in a plan
    or a template counts for whether the linter is needed even though
    it is out of scope for diagram-format. The index rather than a
    walk for the same reason the checker gives -- a vendored or
    ignored tree is excluded for free, and the answer is about the
    files the linter will actually be handed. A listing git cannot
    give is a ToolFailure, so the check reports `error` rather than
    calling the repository diagram-free.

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


def hosts_the_action(repo):
    """Is this the repository the shared action lives in?

    That repository cannot meet the requirement the way an adopter
    does, and must not. A `uses: shakenfist/actions/mermaid-lint@main`
    step there would run `main`'s checker against the pull request
    that changes the checker, so the one lane in the fleet that tests
    the container half of it before it reaches everybody else would be
    testing the version it already shipped. It calls
    `./mermaid-lint` instead, which resolves the action and the script
    it wraps at the pull request's own version.

    So the two spellings mean opposite things either side of this line.
    In an adopter a relative call is a vendored copy of the action --
    one checker per repository, which is the state this criterion
    exists to end. In the action's home it is the only call that tests
    anything. Hence a check on identity rather than on the shape of
    the `uses:`: nothing about the step itself can tell the two apart.

    Identity is the org and name the audit was given, not a path or a
    remote. A fork or a local clone under another name is therefore
    judged as an adopter, which is the safe direction: it is told to
    call the action at @main, and doing so is correct for anybody who
    is not shipping the checker.
    """
    return (repo.org, repo.name) == (ACTION_ORG, ACTION_REPO)


def mermaid_lint_callers(repo):
    """The workflows here that call the shared action, and how.

    Returns two lists of workflow names: those with a step calling the
    action at `@main`, and those calling it at some other ref. The
    second is separated out so that a pin to a tag or a sha is told
    what is wrong with it rather than reported as no lint at all --
    the fleet calls everything in shakenfist/actions at `@main`, and a
    repository pinned elsewhere silently stops taking fixes to the
    checker.

    Read as steps rather than by a text match, so that the action
    named in a comment, in a usage example in a different workflow's
    header, or under `paths:` is not mistaken for a step that runs it.
    """
    at_main = []
    pinned_elsewhere = []
    local = []
    host = hosts_the_action(repo)
    for name in sorted(repo.workflows()):
        content = repo.workflow(name)
        if content is None:
            continue
        for _, body in workflow_job_blocks(content):
            for step in workflow_step_blocks(body):
                action = step_action(step)
                if host and action == MERMAID_LINT_ACTION_LOCAL:
                    if name not in local:
                        local.append(name)
                    continue
                if action != MERMAID_LINT_ACTION:
                    continue
                # Named once however many steps call it: the message
                # below lists workflows for somebody to go and edit,
                # and a name repeated reads as two files.
                found = (at_main if step_uses(step) == MERMAID_LINT_ACTION_REF
                         else pinned_elsewhere)
                if name not in found:
                    found.append(name)
    return at_main, pinned_elsewhere, local


def runs_its_own_copy(repo):
    """The workflows here that still run a local copy of the checker.

    The shape every adopter had before the checker moved into
    shakenfist/actions: a step running `./tools/mermaid-lint.sh` out of
    the repository's own checkout. It is not a second way to pass --
    the point of the conversion is that there is one checker rather
    than one per repository -- but it is the difference between "no
    lint here" and "the lint here is a stale copy of the fleet's", and
    the second deserves its own instruction.

    Read as steps, for the same reason the caller detection above is:
    the path this names is also a `paths:` filter entry in the caller
    stub, so a workflow that keeps the filter entry after its step has
    gone would otherwise be told to replace a step it no longer has.
    That is precisely the half-converted shape this criterion exists
    to catch, so getting its remedy wrong is worse here than
    elsewhere. Trailing comments go too: a step mentioning the old
    path in a comment about having stopped running it is not a run of
    it.
    """
    if hosts_the_action(repo):
        # Not a stale copy here: this is the only copy, and the
        # repository's own lane runs it twice on purpose -- once
        # through the action, and once by name on a fixture that is
        # broken deliberately, because a green render proves the
        # renderer rendered and not that it would have said so had it
        # not. Both sentences behind the finding below ("its copy is a
        # version of the checker that takes no fixes", "two checkers on
        # one pull request can disagree") are false where there is one
        # checker and it is this one.
        return []

    names = []
    for name in sorted(repo.workflows()):
        content = repo.workflow(name)
        if content is None:
            continue
        for _, body in workflow_job_blocks(content):
            for step in workflow_step_blocks(body):
                if MERMAID_LINT_SCRIPT not in strip_yaml_comments(
                        step, trailing=True):
                    continue
                if name not in names:
                    names.append(name)
    return names


def wrapper_drifted(repo):
    """Does a wrapper this repository carries differ from the template?

    False where it carries none. The file stays unrequired -- a
    repository without one has a developer with no by-hand command,
    not a lane that lints nothing -- so absence is not drift, and a
    comparison that treated it as drift would report the same
    repositories the old presence check did.

    False in the action's own repository, where that path holds the
    checker itself rather than a wrapper around it. Comparing there
    would tell the one repository that ships the checker to overwrite
    it with the stub that looks for it, which is the same shape of
    mistake export-repo-config's exemption avoids, so the exemption is
    on identity for the same reason hosts_the_action() gives.

    "Carries none" means no file read() will return, so a symlink out
    of the clone, a directory or an oversize file is absence rather
    than drift: the containment rule decides what a check may read,
    and a wrapper the audit cannot read is not a second version of
    the command it can quote.

    The template is read from the audit's own checkout, so a run
    against a stale clone of this repository compares with that
    clone's template. An unreadable template is a ToolFailure rather
    than a verdict: read as "no template" every adopter would pass,
    which is the direction that certifies drift.
    """
    if hosts_the_action(repo):
        return False
    if not repo.isfile(MERMAID_LINT_SCRIPT):
        return False
    canonical = read_within(
        DEVELOPMENT_ROOT,
        os.path.join(DEVELOPMENT_ROOT, MERMAID_LINT_SCRIPT_TEMPLATE),
        binary=True)
    if canonical is None:
        raise ToolFailure(
            f'Could not read {MERMAID_LINT_SCRIPT_TEMPLATE} in the '
            f'audit\'s own checkout')
    return repo.read_blob(MERMAID_LINT_SCRIPT) != canonical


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

        What is required is a CI workflow calling
        shakenfist/actions/mermaid-lint@main. That is the whole of it:
        the container pin, the fence rules, the exclusion handling and
        the exit-status handling live in that action, so there is
        nothing left for a repository to carry a copy of. A repository
        still running its own `tools/mermaid-lint.sh` from a workflow
        is told to replace that step, because its copy is a version of
        the checker that takes no fixes.

        With one exception, which is the repository the action lives
        in: there the required call is the relative one, and the @main
        call would be wrong. See hosts_the_action() for why, and why
        the exception is on the repository's identity rather than on
        anything readable in the step.

        The file at `tools/mermaid-lint.sh` is deliberately *not*
        required. Every adopter keeps one -- a wrapper that finds a
        shakenfist/actions clone and execs the real checker, which is
        how a developer runs the lint by hand -- but it is not what CI
        runs, and requiring it would make a missing wrapper look like a
        missing lint.

        A wrapper that *is* there is compared with the template byte
        for byte, which is not the same requirement: nothing in it is a
        per-repository choice, so a copy that differs is a second
        version of the by-hand command rather than an adaptation. It is
        checked only where the lane itself passes, because everywhere
        else the remedy is already to copy the template, which brings
        the wrapper with it.

        Calling the action and *also* still running a local copy fails
        rather than passing on the strength of the caller. It is the
        residue a half-finished conversion leaves, it burns a virtual
        machine on a checker that takes no fixes, and two checkers on
        one pull request can disagree -- which is the state this
        criterion exists to end rather than one it should certify.
        """
        if not repo_has_mermaid(repo):
            return self.skip('No mermaid diagrams to lint')

        at_main, pinned_elsewhere, local = mermaid_lint_callers(repo)
        stale = runs_its_own_copy(repo)

        if at_main and stale:
            return self.fail(
                f'mermaid diagrams are linted twice: '
                f'{MERMAID_LINT_ACTION_REF} is called, and a local copy '
                f'of {MERMAID_LINT_SCRIPT} still runs from '
                f'{", ".join(stale)}, so a stale checker can disagree '
                f'with the shared one on the same pull request: delete '
                f'that step')

        if at_main:
            if wrapper_drifted(repo):
                return self.fail(
                    f'mermaid diagrams are rendered by CI, but '
                    f'{MERMAID_LINT_SCRIPT} differs from '
                    f'{MERMAID_LINT_SCRIPT_TEMPLATE} in '
                    f'shakenfist/development, so the command for '
                    f'linting one by hand is a second version of it: '
                    f'copy that file byte for byte')
            return self.ok('mermaid diagrams are rendered by CI')

        if pinned_elsewhere:
            return self.fail(
                f'mermaid diagrams are linted by '
                f'{MERMAID_LINT_ACTION} at a ref other than @main, in '
                f'{", ".join(pinned_elsewhere)}, so the lane does not '
                f'take fixes to the checker: call it at @main (copy '
                f'templates/mermaid-lint/ from the development '
                f'repository)')

        if stale:
            return self.fail(
                f'mermaid diagrams are linted by a local copy of '
                f'{MERMAID_LINT_SCRIPT}, in {", ".join(stale)}, rather '
                f'than by the shared checker: replace that step with '
                f'"uses: {MERMAID_LINT_ACTION_REF}" (copy '
                f'templates/mermaid-lint/ from the development '
                f'repository)')

        # Last of the accepting branches rather than first, so that
        # the exemption in runs_its_own_copy() is what makes this
        # reachable for the action's own repository. Ahead of them it
        # short-circuited that exemption into dead code, which a
        # mutant deleting the exemption survived.
        if local:
            return self.ok(
                f'mermaid diagrams are rendered by CI, by '
                f'{MERMAID_LINT_ACTION_LOCAL} in '
                f'{", ".join(local)} -- this is the repository the '
                f'action lives in, so a relative call is what tests '
                f'the pull request\'s own checker')

        return self.fail(
            f'mermaid diagrams are not linted: no CI workflow calls '
            f'{MERMAID_LINT_ACTION_REF} (copy '
            f'templates/mermaid-lint/ from the development repository)')
