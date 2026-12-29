"""Reading files out of a checkout.

The primitives the criteria are built from. The ones that read take
a `Repo` and read through `Repo.read`, which is the one guarded open of
an audited repository's files: nothing outside the clone, nothing that
is not a regular file, nothing over the size cap. tracked_paths() asks
git rather than the filesystem, so it takes the path.

The patterns a criterion matches those files with live here too, once
more than one family asks about the same thing: two families ask
whether a workflow invokes pre-commit, and they need to agree on how
one is spelled. PRE_COMMIT_RUN_RE is llm-context-lint-ci's and
PRE_COMMIT_RUN_ALL_RE, the narrower one, is source-size-ratchet's;
file_matches() is the helper both use. The CI_REVIEW_* names and
automated_reviewer_workflows() are asked about by ci_review_automation.py
and ci_lane_filters.py, and COMPOSITE_ACTION_MANIFESTS by action_pinning.py
and ci_review_automation.py. A constant imported from one criterion's
check module into another's points the dependency the wrong way.
"""

import functools
import glob
import os
import re
import subprocess

from audit.check import ToolFailure
from audit.repo import DEVELOPMENT_ROOT, READ_MAX_BYTES, read_within
from audit.text.workflows import calls_with_inherited_secrets


#: Directories a tree walk skips: build output, vendored trees and
#: virtualenvs. Whatever a criterion is looking for, a copy inside one
#: of these belongs to a dependency rather than to the repository being
#: audited -- `target` is the realistic case, and the rest are defence
#: in depth against the same mistake reached by another route.
#:
#: `.cargo-cache` is the crate cache the fleet's containerised Rust
#: builds bind-mount into the checkout (ryll, kerbside,
#: visual-digest-rust). It is gitignored, so a fresh CI clone never has
#: one, but a developer clone does, and it holds git checkouts of other
#: repositories -- a kerbside clone carried a whole ryll tree, retired
#: workflows included. Matched exactly: instar tracks `.cargo/`
#: directories holding its own cargo configuration.
#:
#: Shared because two criteria walk for different things and want the
#: same answer about what is not ours. They had a copy each, identical
#: and commented as such, which is the arrangement that drifts the
#: first time somebody adds `.mypy_cache` to one of them.
WALK_SKIP = frozenset({
    '.cargo-cache', '.git', '.tox', '.venv', 'build', 'dist',
    'node_modules', 'target', 'third_party', 'vendor', 'venv',
})


def check_file_contains(repo, path, pattern):
    """Does a repository file contain a match for a regex?"""
    content = repo.read(path)
    return content is not None and bool(re.search(pattern, content))


def unreadable_file_detail(repo, name):
    """Why a file that is there cannot be read, or None if it can or is absent.

    Repo.read() returns None for an absent file and for one it will
    not read -- over the read cap, a link out of the clone, not a
    regular file -- and a criterion that takes None to mean "absent"
    reports not_applicable, which closes the open issue about it. The
    file is there; an audit that cannot read it has found a problem
    to name, not a reason to stand down.
    """
    if repo.isfile(name) or not os.path.lexists(repo.join(name)):
        return None
    return (
        f'{name} could not be read (it may be over the '
        f'{READ_MAX_BYTES // (1024 * 1024)} MB read limit, a link out '
        f'of the repository, or not a regular file)'
    )


def file_mentions(repo, path, needle):
    """Does a repository file name something, outside of its comments?

    Full-line comments do not count. A config or workflow routinely
    mentions a tool in a header comment explaining that something else
    runs it, and matching those would report a project as compliant
    for describing the thing it does not do.
    """
    content = repo.read(path)
    if content is None:
        return False
    for line in content.split('\n'):
        if line.lstrip().startswith('#'):
            continue
        if needle in line:
            return True
    return False


#: A workflow invoking pre-commit's `run` subcommand at all, whether
#: over the whole config or naming one hook. A criterion asking
#: whether its own tool reaches CI is answered by this as well as by
#: a workflow naming the tool: requiring the name as well would report a
#: repository as non-compliant for a wiring that does run it -- and
#: would fail the reference invocation in this repository's own
#: consistency-audit.yml, which installs skillsaw from PyPI and so
#: never names the upstream repository either.
#:
#: This is llm-context-lint-ci's pattern, asked about skillsaw.
#: source-size-ratchet asks a different question and uses
#: PRE_COMMIT_RUN_ALL_RE below. The two live together because both
#: are about how an invocation of pre-commit is spelled, and a
#: spelling one of them learned (the quoted venv path, the module
#: form) is one the other needs as well.
#:
#: The command is matched however it is spelled: bare, as a quoted
#: path into a venv ("${RUNNER_TEMP}/venv/bin/pre-commit" run, which
#: is how this repository's own ci.yml calls it, so the closing quote
#: sits between the command and its subcommand), or as the module
#: (python -m pre_commit run). Only the run subcommand counts:
#: installing pre-commit, or running "pre-commit install", runs no
#: hook.
PRE_COMMIT_RUN_RE = re.compile(r'pre[-_]commit[\'"]?\s+run\b')


#: The same invocation, narrowed to one that runs the *whole* config.
#:
#: This is source-size-ratchet's pattern. The contrast with
#: PRE_COMMIT_RUN_RE above is the subtle part, and it is a difference
#: in the question being asked rather than in strictness for its own
#: sake. A criterion asking whether a particular tool runs
#: in CI at all is answered by `pre-commit run skillsaw --all-files`:
#: that is the tool running. A criterion asking whether CI runs *its
#: own* hook is not, because a repository that runs each hook as its own
#: job reaches only the hooks it names -- and would otherwise pass on
#: the strength of somebody else's job.
#:
#: So the token after `run` has to be a flag rather than a hook id:
#: `pre-commit run --all-files` matches and `pre-commit run skillsaw`
#: does not. A trailing backslash counts as well, since the flags are
#: then on the next line and these patterns are matched a line at a
#: time. A bare `pre-commit run` is not matched: with nothing staged,
#: which is a fresh CI clone, it runs no hook over no file.
#:
#: Everything PRE_COMMIT_RUN_RE tolerates about how the command is
#: spelled is tolerated here: a quoted path into a venv, the module
#: form, and the `pre_commit` underscore spelling.
#:
#: The known false positive is a flag that takes a value followed by
#: a hook id, `pre-commit run --hook-stage push <hook>`, which this
#: accepts. Reading past the first token would mean knowing which
#: flags take values, and no workflow in the fleet is written that
#: way; the narrow pattern exists to stop the common shape, a job
#: that lints one other thing, not to resist a determined reading.
PRE_COMMIT_RUN_ALL_RE = re.compile(
    r'pre[-_]commit[\'"]?\s+run\s*(?:-|\\\s*$)')


def file_matches(repo, path, pattern):
    """Does a repository file match a regex, outside of its comments?

    The comment handling matches file_mentions: a header comment
    describing what something else does must not count as doing it.
    """
    content = repo.read(path)
    if content is None:
        return False
    for line in content.split('\n'):
        if line.lstrip().startswith('#'):
            continue
        if pattern.search(line):
            return True
    return False


# What marks a directory as a composite action. Both spellings, because
# Actions accepts both.
COMPOSITE_ACTION_MANIFESTS = ('action.yml', 'action.yaml')


# The four things CiReviewAutomation (audit/checks/ci_review_automation.py)
# can name in a finding beyond a missing file. A maintainer following an
# audit issue has to land on a spec page that states the thing they are
# being measured against, and a rewrite of that page dropped the shared
# action while the check went on filing it -- so the names live here and
# CiReviewAutomationSpecTest asserts the page carries every one.
#
# pr-retest.yml is retired: neither its absence nor a copy still waiting
# to be deleted is a finding. A copy which has lost its fork gate is; see
# CI_REVIEW_FORK_GATED_WORKFLOWS in audit/checks/ci_review_automation.py.
CI_REVIEW_DEVELOPER_WORKFLOWS = ('pr-re-review.yml',)


CI_REVIEW_SHARED_ACTION = 'review-pr-with-claude@main'


CI_REVIEW_REUSABLE_WORKFLOW = (
    'shakenfist/actions/.github/workflows/pr-auto-review.yml@main')


CI_REVIEW_TRIGGER_ACTION = 'shakenfist/actions/pr-bot-trigger@main'


def automated_reviewer_workflows(repo):
    """The workflows which review pull requests through the shared action.

    Either reference counts: the reusable pr-auto-review.yml reaches
    review-pr-with-claude itself, so a caller of it never names the
    action, while a hand-written reviewer job names the action directly.

    The developer workflow is not a candidate. pr-re-review.yml names
    the action because a maintainer can ask it for another review, so
    while it counted, every repository carrying it passed this
    requirement whatever its automatic reviewer was -- or with no
    automatic reviewer at all (shakenfist/development#233).

    A reference in a full-line comment does not count, so a
    commented-out reviewer job is not a reviewer.

    Returns the matching workflow file names, sorted.
    """
    return sorted(
        wf for wf in repo.workflows()
        if wf not in CI_REVIEW_DEVELOPER_WORKFLOWS
        and any(
            file_mentions(repo, f'.github/workflows/{wf}', needle)
            for needle in (CI_REVIEW_SHARED_ACTION,
                           CI_REVIEW_REUSABLE_WORKFLOW)))


# Scanners SecretScanningCi (audit/checks/ci_workflows.py) accepts, by the
# name they are invoked under. gitleaks is the reference implementation; the
# others are equivalent enough that requiring a specific one would be churn
# for no gain. ci_lane_filters.py extends it for its own question.
SECRET_SCANNERS = ('gitleaks', 'trufflehog', 'detect-secrets')


def toml_section_has_key(content, section, key_pattern):
    """Check a TOML section contains a key matching a regex.

    We do a simple line-based scan rather than full TOML parsing to
    avoid a dependency. A section is a line consisting of the exact
    header (e.g. '[lints]'); the section ends at the next header.
    """
    in_section = False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith('['):
            in_section = (stripped == f'[{section}]')
            continue
        if in_section and re.match(key_pattern, stripped):
            return True
    return False


def workflows_inheriting_secrets_into(repo, reusable):
    """The workflow files with a job passing "secrets: inherit" to reusable.

    Returned sorted, so a finding naming them is stable from run to run.
    """
    return sorted(
        wf for wf in repo.workflows()
        if calls_with_inherited_secrets(repo.workflow(wf), reusable))


def workflow_has_permissions(repo, workflow_file):
    """Check if a workflow file has a top-level permissions block.

    We do a simple line-based check rather than full YAML parsing to
    avoid a PyYAML dependency. A top-level permissions block is a line
    starting with 'permissions:' (no leading whitespace).
    """
    content = repo.workflow(workflow_file)
    return content is not None and any(
        line.startswith('permissions:') for line in content.split('\n'))


def iter_docs_markdown_files(repo):
    """Yield repo-relative paths of every .md file under docs/.

    Unlike iter_doc_content_files, plan documents are in scope. Plans
    are synchronised to the documentation site along with the rest of
    docs/, so a link that breaks there breaks for a reader whether or
    not anyone still maintains the file.

    A repository's doc_content_excludes prefixes are skipped for the
    usual reason: they are imported copies of another repository's
    documentation, audited at their source.

    Only paths repo.read() will return are yielded; see
    iter_doc_content_files().
    """
    excludes = [
        e.strip('/') + '/'
        for e in repo.props.get('doc_content_excludes', [])
    ]
    for dirpath, dirnames, filenames in os.walk(repo.join('docs')):
        rel_dir = repo.relative(dirpath).replace(os.sep, '/')
        dirnames[:] = sorted(
            d for d in dirnames
            if not any(f'{rel_dir}/{d}/'.startswith(e) for e in excludes)
        )
        for filename in sorted(filenames):
            rel = f'{rel_dir}/{filename}'
            if filename.endswith('.md') and repo.isfile(rel):
                yield rel


def iter_doc_content_files(repo):
    """Yield repo-relative paths of documentation content to audit.

    The scope is the top-level README.md, AGENTS.md and
    ARCHITECTURE.md plus every .md file under docs/, minus any file
    under a plans/ directory at any depth (plan documents
    legitimately discuss their own phases) and minus the repository's
    doc_content_excludes prefixes (imported copies of other
    repositories' documentation, audited at their source).

    AGENTS.md and ARCHITECTURE.md are in scope for the same reason
    README.md is: they describe the current state of the software to
    a reader who was not present for its construction, so
    `wired up in phase 6` is noise there too.

    Only paths repo.read() will return are yielded. A walk lists a
    dangling link, a link out of the clone and an oversize file like
    any other name, and every caller reads what it is handed, so a
    name it cannot read is not documentation content to audit. A
    `docs` that is itself a link out of the clone is covered by the
    same test: os.walk follows its root, and every file below it then
    resolves outside the checkout.
    """
    for name in ('README.md', 'AGENTS.md', 'ARCHITECTURE.md'):
        if repo.isfile(name):
            yield name

    excludes = [
        e.strip('/') + '/'
        for e in repo.props.get('doc_content_excludes', [])
    ]
    for dirpath, dirnames, filenames in os.walk(repo.join('docs')):
        rel_dir = repo.relative(dirpath).replace(os.sep, '/')
        dirnames[:] = sorted(
            d for d in dirnames
            if d != 'plans'
            and not any(
                f'{rel_dir}/{d}/'.startswith(e) for e in excludes
            )
        )
        for filename in sorted(filenames):
            rel = f'{rel_dir}/{filename}'
            if filename.endswith('.md') and repo.isfile(rel):
                yield rel


def rust_root_manifest(repo):
    """The root Cargo.toml of a Rust repository, root or under src/.

    The selection the `has_cargo_toml` property makes, so that a
    criterion gating on that property reads the manifest the property
    saw. The property is
    `present('Cargo.toml') or present('src', 'Cargo.toml')`, so the
    question here is which name is *occupied*, not which one reads:
    selecting by `Repo.isfile()` -- "is there a file read() returns"
    -- answered `src/Cargo.toml` for a repository whose root
    `Cargo.toml` is a directory, and the unreadable verdict then
    named a path that was not there at all.

    `Repo.exists()` rather than `os.path.lexists`, because the
    property resolves and follows symlinks too: a dangling root
    `Cargo.toml`, or one pointing out of the checkout, is absent to
    both, and such a repository is asked about `src/Cargo.toml` or
    skips at the first gate exactly as it did before.

    Shared by the two criteria which read the manifest -- rust-lint's
    unwrap_used rule and source-size-ratchet's too_many_lines rule --
    because two copies of a selection are how one of them stops
    agreeing with the property both gate on.
    """
    if repo.exists('Cargo.toml'):
        return 'Cargo.toml'
    return 'src/Cargo.toml'


#: What a criterion raises when tracked_paths() returns None, through
#: require_tracked_paths(). One wording, because the four callers used
#: to carry four.
LS_FILES_FAILED = (
    'Could not list the tracked files: git ls-files failed, or the '
    'audited directory is not the root of a checkout'
)


def tracked_paths(repo_path, *pathspec):
    """Every path in the repository's index, or None if git cannot say.

    `pathspec`, when given, narrows the listing the way it narrows
    `git ls-files -- <pathspec>`: `tracked_paths(path, '*.py')`.

    Every criterion that asks the index what it holds goes through
    here. Four of them used to split `git ls-files` output on lines
    and so met the quoting below the hard way -- one raised, two
    silently under-reported and one rendered an unusable path into an
    issue (shakenfist/development#168) -- and the three that looked at
    the exit status gave three different answers to a failed listing.

    `-z` rather than a line split, and the reason is not only NUL
    safety. `git ls-files` C-quotes any path holding a non-ASCII byte
    unless core.quotePath is off, so a tracked `docs/uber/CLAUDE.md`
    with an umlaut arrives as `"docs/\303\274ber/CLAUDE.md"` -- whose
    basename ends in a quote character and matches nothing. That is a
    silent false negative in exactly the check whose whole job is
    finding a file by its name. `-z` suppresses the quoting, and
    review-tracking.py reached the same flag by the same route.

    Decoding errors are replaced rather than raised, for the reason
    Repo.read gives: an audited repository can contain anything, and a
    check that crashes on one path reports nothing about any of the
    other criteria. A replaced byte can only fall in a directory
    component -- the basenames we match are ASCII -- so it costs the
    match nothing.

    None means git could not answer: the binary is missing, the call
    timed out, the index is unreadable, or the directory is not the
    root of a checkout. That is separated from "the index is empty"
    because the two mean opposite things to a criterion whose finding
    is a file being *present*, and collapsing them would report a
    clean pass for a repository nobody looked at.

    Which is why the work tree root is confirmed rather than inferred
    from a successful listing. `git -C <dir> ls-files` exits 0 for any
    directory *inside* a checkout, listing whatever the enclosing
    index holds below it -- typically nothing -- so a tree copied into
    a subdirectory of an unrelated repository would have reported a
    confident pass. rev-parse is how review-tracking.py asks the same
    question, and test_docs_content.py records the same fail-open
    concern for the mermaid lane.
    """
    def git(*args):
        try:
            return subprocess.run(
                ['git', '-C', repo_path] + list(args),
                capture_output=True, text=True, errors='replace', timeout=60,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            return None

    toplevel = git('rev-parse', '--show-toplevel')
    if toplevel is None or toplevel.returncode != 0:
        return None
    if (os.path.realpath(toplevel.stdout.strip())
            != os.path.realpath(repo_path)):
        return None

    result = git('ls-files', '-z', '--', *pathspec)
    if result is None or result.returncode != 0:
        return None

    return [path for path in result.stdout.split('\0') if path]


def require_tracked_paths(repo_path, *pathspec):
    """tracked_paths(), with a listing git could not give raised.

    A criterion that cannot list the index has learned nothing about
    the repository, so it has no verdict: ToolFailure makes it `error`
    (docs/consistency-audits.md, "What each status means"). A fail, a
    not_applicable or a silent "nothing tracked" would each be a claim
    about the repository resting on a broken git.
    """
    tracked = tracked_paths(repo_path, *pathspec)
    if tracked is None:
        raise ToolFailure(LS_FILES_FAILED)
    return tracked


@functools.cache
def template_python_blobs():
    """The exact bytes of every Python file under this repository's templates/.

    A template's Python is copied byte for byte into every repository
    that adopts the template, whatever that repository is written in:
    tools/source-size-ratchet.py is carried by TypeScript, Go and
    documentation repositories alike. Such a copy is the fleet's tooling
    rather than the repository's own code, so a criterion asking whether
    a repository is a Python project sets it aside.

    Only an exact copy matches. One that has drifted is counted as the
    repository's own Python, and the template's own criterion reports
    the drift. The templates are read from the filesystem rather than
    the index, because the audit does not need its own checkout to be a
    git clone to compare a copy with one.
    """
    pattern = os.path.join(DEVELOPMENT_ROOT, 'templates', '**', '*.py')
    blobs = set()
    for full in sorted(glob.glob(pattern, recursive=True)):
        blob = read_within(DEVELOPMENT_ROOT, full, binary=True)
        if blob is None:
            raise ToolFailure(
                f'Could not read {os.path.relpath(full, DEVELOPMENT_ROOT)} in the audit\'s own checkout')
        blobs.add(blob)
    return frozenset(blobs)


def outside_marked_section(data, start, end):
    """The lines of a template copy outside its one per-repository section, or None.

    For comparing a copy with its template everywhere but the section
    each repository fills in. The marker lines themselves are kept: a
    copy that rewords one has lost the marker the next comparison looks
    for. None where the markers are not there once each, in order.
    """
    lines = data.splitlines(keepends=True)
    starts = [index for index, line in enumerate(lines) if start in line]
    ends = [index for index, line in enumerate(lines) if end in line]
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        return None
    return lines[:starts[0] + 1] + lines[ends[0]:]
