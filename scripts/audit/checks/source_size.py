"""The criteria about source size.

How large a unit of source may grow before somebody has to say why, at
two scales and by opposite means. `source-size-ratchet` passes a
repository that does not carry the file-level ratchet and fails one
that does, naming each piece there is left to delete. The
function-level lint, for the languages whose toolchain can measure a
function, asks whether any function is too long.

This is the family the Rust lint (beside `rust-unwrap-lint` in
`packaging.py`) and the pre-commit criterion (beside `pre-commit-config`)
have in common, so a reader looking for either finds it here.
"""

import ast
import functools
import os
import re

from audit.check import Check, ToolFailure
from audit.files import (
    check_file_contains, file_matches, require_tracked_paths,
    rust_root_manifest, toml_section_has_key,
)
from audit.repo import DEVELOPMENT_ROOT, read_within
from audit.text.pre_commit import item_value, scan_pre_commit_yaml
from audit.text.rust_source import (
    CHAR_LITERAL_RE, is_raw_string_start, skip_block_comment, skip_raw_string,
    skip_string,
)


#: The script, at the path an adopter copied it to, and the template
#: it came from. Neither is read to reach a verdict: a copy is a
#: finding whatever its bytes, and the template is read only for the
#: extension list applies() asks about.
RATCHET_TEMPLATE = 'templates/source-size-ratchet/source-size-ratchet.py'
RATCHET_COPY = 'tools/source-size-ratchet.py'

#: The two baselines the script read. Each is a finding of its own: a
#: baseline is a list of the files the script was told to pin, so
#: without the script it pins nothing and nothing reads it.
LENGTH_BASELINE = 'tools/source-size-baseline'
COMMENT_BASELINE = 'tools/comment-block-baseline'

#: A repository's own lists of what not to measure, which are not
#: findings and are deliberately left behind: they name the generated
#: and vendored trees it does not own, and the measurement that
#: replaces the ratchet reads them.
SOURCE_EXCLUDE = 'tools/source-size-exclude'
COMMENT_EXCLUDE = 'tools/comment-block-exclude'

PRE_COMMIT_CONFIG = '.pre-commit-config.yaml'

#: A workflow step invoking the script, as opposed to naming it. The
#: path is also what an `on.<event>.paths` filter, a paths-filter list
#: and a `git diff --name-only` grep say, and none of those runs it.
#: What runs it is an interpreter in front of it -- `python` or
#: `python3`, with `-I` if the template's own spelling is kept -- or a
#: `./` that executes the file directly.
RATCHET_INVOCATION_RE = re.compile(
    r'(?:\bpython3?\s+(?:-I\s+)?(?:\./)?|\./)'
    + re.escape(RATCHET_COPY) + r'(?![\w.-])')


#: The script named in a hook's `entry:`, ending where a path ends, so
#: that a `.bak` or `.disabled` sibling is not the script.
RATCHET_ENTRY_RE = re.compile(re.escape(RATCHET_COPY) + r'(?![\w.-])')


def ratchet_hook_ids(repo):
    """The ids of the hooks in the pre-commit config that run the ratchet.

    A hook runs it if its `entry:` names the script. `entry:` is a
    command and the only place a hook says what it runs: `files:`,
    `exclude:` and `args:` are regexes and arguments, which can name
    any path without running it. Read with the shared pre-commit
    scanner, which knows which keys belong to which hook, ignores
    comments and reads block and quoted scalars, so a sibling key is
    never mistaken for a continuation of the entry.

    The ids are returned rather than a yes or no because the id is how
    the finding names the stanza to delete, and the id is the
    repository's to choose. A hook whose `id:` is empty contributes an
    empty value, which counts without being named; an item with no
    `id:` key is not a hook to the scanner, so it does not count.
    """
    content = repo.read(PRE_COMMIT_CONFIG)
    if content is None:
        return []
    return [
        item_value(hook, 'id')
        for hook in scan_pre_commit_yaml(content).hooks()
        if RATCHET_ENTRY_RE.search(item_value(hook, 'entry') or '')
    ]


@functools.lru_cache(maxsize=None)
def source_extensions():
    """SOURCE_EXTENSIONS as the shipped ratchet spells it.

    The list of what the tool counts belongs to the tool, and a copy
    here would be a second list to keep in step -- a repository whose
    only source is in a language the template learned about later
    would be reported as having none.

    Read out of the template's text rather than imported, because the
    template's filename is hyphenated and so is not a module name. The
    assignment is found with `ast` and its value read as a literal:
    nothing in the file is executed. Importing it by path, exec'ing it
    or shelling out to it would each run a script the audit has no
    business running, inside the audit, for one tuple.

    A template the audit cannot read, or whose assignment is not where
    this expects it, is the audit's own checkout being wrong rather
    than a finding about anybody, so it raises.

    Cached, since applies() asks on every run and the template cannot
    change under a running audit. A raise is not cached: the next call
    reads the template again.
    """
    text = read_within(
        DEVELOPMENT_ROOT, os.path.join(DEVELOPMENT_ROOT, RATCHET_TEMPLATE))
    if text is None:
        raise ToolFailure(
            f'Could not read {RATCHET_TEMPLATE} in the audit\'s own checkout')
    try:
        tree = ast.parse(text, filename=RATCHET_TEMPLATE)
    except SyntaxError as e:
        raise ToolFailure(
            f'Could not parse {RATCHET_TEMPLATE} in the audit\'s own '
            f'checkout: {e}') from e
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name)
                   and target.id == 'SOURCE_EXTENSIONS'
                   for target in node.targets):
            continue
        try:
            return tuple(ast.literal_eval(node.value))
        except (ValueError, TypeError) as e:
            raise ToolFailure(
                f'SOURCE_EXTENSIONS in {RATCHET_TEMPLATE} is not a literal '
                f'this check can read: {e}') from e
    raise ToolFailure(
        f'{RATCHET_TEMPLATE} in the audit\'s own checkout declares no '
        f'SOURCE_EXTENSIONS')


class SourceSizeRatchet(Check):
    id = 'source-size-ratchet'
    spec = 'docs/audits/source-size-ratchet.md'
    template = None
    issue_title = 'Source size ratchet'

    def applies(self, repo):
        """Skip a repository with no tracked source to measure.

        The index rather than a tree walk, for the reason the tool
        itself used it: what is on disk includes build output, crate
        caches and virtualenvs, and the index is the one list of what
        the repository actually carries that needs no exclusions
        maintained.

        The generated shapes the tool never counted -- protoc output,
        minified bundles -- and the repository's own exclude file are
        deliberately not applied here. A repository whose every source
        file is generated still has a ratchet to remove, and the
        alternative is this criterion keeping a second copy of the
        tool's exclusion logic in order to declare itself
        inapplicable.
        """
        extensions = source_extensions()
        tracked = require_tracked_paths(
            repo.path, *(f'*{extension}' for extension in extensions))
        if not tracked:
            return 'No tracked source files for the ratchet to count'

        return None

    def run(self, repo):
        """Check the ratchet has been removed.

        Five things, each reported separately because each is its own
        deletion: the script, each of the two baselines, a pre-commit
        hook whose `entry:` runs the script, and a workflow line that
        invokes it.

        Presence is the whole question, so for the three file paths a
        name being occupied is the answer and nothing is read to reach
        it. The config and the workflows are read, and one that cannot
        be read yields no finding. A dangling link, a directory or a
        file over the read cap at one of the paths is still something
        to delete, which is why `lexists` asks rather than a read that
        would call each of them absent.
        It is also why the script's bytes are not compared: a copy
        that drifted from the template and a copy identical to it are
        both a copy to remove.

        The working tree rather than the index, so the findings say
        "present" rather than "tracked": a file git has stopped
        tracking is still on disk, and a hook still runs it.

        The hook is matched by its `entry:` rather than by its id, so
        that a repository which renamed the id still counts and a
        comment naming the tool does not -- nor a `files:` pattern,
        which can name the script without running it.

        A workflow is a finding only where a line invokes the script:
        an interpreter or `./` in front of the path. A `paths:` filter
        naming it triggers a workflow and runs nothing. Neither
        `pre-commit run --all-files` nor `pre-commit run <id>` is a
        finding: each reaches the ratchet only through a hook the
        config declares, which is the hook's own finding, and the
        first of them is how most of the fleet runs every other hook
        it has. The by-id form still breaks once the hook is gone, so
        the fix advice in the spec tells a repository to delete it too.
        The names are sorted because `repo.workflows()` is in
        filesystem order: unsorted, two invoking workflows would
        reorder between runs and rewrite the issue body for no
        reason.

        `tools/source-size-exclude` and `tools/comment-block-exclude`
        are not findings and stay where they are, for the reason given
        where they are named above.
        """
        problems = []

        for path in (RATCHET_COPY, LENGTH_BASELINE, COMMENT_BASELINE):
            if os.path.lexists(repo.join(path)):
                problems.append(f'{path} is present')

        hook_ids = ratchet_hook_ids(repo)
        if hook_ids:
            named = ', '.join(hook_id for hook_id in hook_ids if hook_id)
            problems.append(
                f'{PRE_COMMIT_CONFIG} declares a hook that runs '
                f'{RATCHET_COPY}' + (f' ({named})' if named else ''))

        invoking = sorted(
            workflow for workflow in (
                f'.github/workflows/{name}' for name in repo.workflows())
            if file_matches(repo, workflow, RATCHET_INVOCATION_RE)
        )
        if invoking:
            problems.append(
                f'{RATCHET_COPY} is invoked by {", ".join(invoking)}')

        if problems:
            return self.fail(
                f'{"; ".join(problems)}. Remove the ratchet: delete the '
                f'script and both baselines, drop the hook from '
                f'{PRE_COMMIT_CONFIG}, and delete the workflow step or job '
                f'that invokes it, and in the same commit any '
                f'`pre-commit run <id>` step for that hook and every '
                f'`needs:` entry naming a deleted job. '
                f'{SOURCE_EXCLUDE} and {COMMENT_EXCLUDE} stay where '
                f'they are')

        return self.ok(
            f'{RATCHET_COPY}, {LENGTH_BASELINE} and {COMMENT_BASELINE} are '
            f'absent, no {PRE_COMMIT_CONFIG} hook runs the script, and no '
            f'workflow invokes it')


#: Where a Cargo.toml turns on the lint. Accepts too_many_lines = "warn",
#: "deny", or the table form { level = "warn", priority = -1 }. The level
#: has to be the value itself, or the table's level key inside its braces:
#: a pattern taking the first quoted warn or deny anywhere on the line
#: reads `too_many_lines = "allow"  # was "deny"` as enabled.
TOO_MANY_LINES_LINT = (
    r'too_many_lines\s*=\s*'
    r'(?:"(?:warn|deny)"|\{[^}#]*\blevel\s*=\s*"(?:warn|deny)")')

#: A manifest that declares a workspace of its own: it is a workspace
#: root, and cargo excludes a nested one from the workspace above it.
#: The `[workspace]` header itself, and not `[workspace.dependencies]`
#: or `[workspace.lints]` alone: those tables only mean something in a
#: manifest that has the header, so one in a member is a copy-paste
#: from the root, and exempting the member on its strength would
#: exempt it from the lint.
OWN_WORKSPACE_RE = re.compile(r'(?m)^[ \t]*\[workspace\]')


def mask_string(body):
    """A string's content with every visible character as `x`."""
    return '"' + ''.join(c if c.isspace() else 'x' for c in body) + '"'


def mask_attribute(text, pos):
    """Masked text of the attribute whose `[` is at pos, and where it ends.

    Comments inside it are blanked and the content of each string is
    masked, so that a match on the result cannot be fooled by a reason
    that happens to mention a lint, and can still tell an empty reason
    from a stated one. An attribute that never closes -- the file ends
    first -- is not an attribute: the masked text is None, and the
    caller carries on from just after the `[`. Taking it to the end of
    the file instead would make one "attribute" of everything below
    it, and report a genuine allow further down against the line the
    broken one opened on. A file that does not parse is rustc's to
    complain about; this only has to not misreport it.
    """
    out = []
    depth = 0
    while pos < len(text):
        char = text[pos]
        if text.startswith('//', pos):
            newline = text.find('\n', pos)
            stop = len(text) if newline == -1 else newline
            out.append(' ' * (stop - pos))
            pos = stop
            continue
        if text.startswith('/*', pos):
            stop = skip_block_comment(text, pos)
            out.append(''.join(
                c if c == '\n' else ' ' for c in text[pos:stop]))
            pos = stop
            continue
        if char == '"':
            stop = skip_string(text, pos)
            out.append(mask_string(text[pos + 1:max(pos + 1, stop - 1)]))
            pos = stop
            continue
        if is_raw_string_start(text, pos):
            pos, body = skip_raw_string(text, pos)
            out.append(mask_string(body))
            continue
        literal = CHAR_LITERAL_RE.match(text, pos) if char == "'" else None
        if literal:
            out.append("'x'")
            pos = literal.end()
            continue
        out.append(char)
        pos += 1
        if char == '[':
            depth += 1
        elif char == ']':
            depth -= 1
            if depth == 0:
                return ''.join(out), pos
    return None, pos


def rust_attributes(text):
    """Every attribute in Rust source, as (offset, masked text).

    The offset is where the `#` is.

    Found by scanning rather than by matching lines, because attributes
    span them: rustfmt wraps a long `#[expect(..., reason = "...")]`
    onto several lines, and a line-oriented search finds none of the
    thirteen in the repository the criterion was piloted on. The scan
    understands comments, strings (raw ones included) and char
    literals, which is what it takes for a bracket inside one not to end
    an attribute. It does not understand macros, so an attribute inside
    a `macro_rules!` body is found like any other.
    """
    found = []
    pos = 0
    end = len(text)
    while pos < end:
        char = text[pos]
        if text.startswith('//', pos):
            newline = text.find('\n', pos)
            pos = end if newline == -1 else newline
        elif text.startswith('/*', pos):
            pos = skip_block_comment(text, pos)
        elif char == '"':
            pos = skip_string(text, pos)
        elif char == "'":
            literal = CHAR_LITERAL_RE.match(text, pos)
            pos = literal.end() if literal else pos + 1
        elif is_raw_string_start(text, pos):
            pos, _ = skip_raw_string(text, pos)
        elif char == '#':
            start = pos
            pos += 1
            if text.startswith('!', pos):
                pos += 1
            if text.startswith('[', pos):
                masked, end_of_attribute = mask_attribute(text, pos)
                if masked is None:
                    # Resume inside the unclosed attribute rather than
                    # after it, so a genuine one nested in it is found.
                    pos += 1
                else:
                    found.append((start, masked))
                    pos = end_of_attribute
        else:
            pos += 1
    return found


def length_allow_groups(masked):
    """The text of each `allow(...)` in an attribute that names the lint.

    The lint named anywhere in the attribute is not enough:
    `cfg_attr(test, expect(clippy::too_many_lines), allow(dead_code))`
    names it, and what it does to it is `expect`, which the compiler
    checks. So each `allow(` group is found and read to its closing
    parenthesis, and only the groups naming the lint are returned. The
    attribute is masked, so a parenthesis in a string or a comment is
    not there to be counted.

    The group, rather than the attribute, is also what a reason has to
    be found in: `reason = "..."` on a sibling `expect` explains the
    expect, not the allow.
    """
    groups = []
    for opening in re.finditer(r'\ballow\s*\(', masked):
        depth = 1
        pos = opening.end()
        while pos < len(masked) and depth:
            if masked[pos] == '(':
                depth += 1
            elif masked[pos] == ')':
                depth -= 1
            pos += 1
        group = masked[opening.end():pos]
        if re.search(r'\bclippy::too_many_lines\b', group):
            groups.append(group)
    return groups


def unexplained_length_allows(text):
    """Line numbers of each `allow(clippy::too_many_lines)` with no reason.

    A reason is `reason = "..."` with something in the string, inside
    the same `allow(...)` that names the lint, or a plain comment on the line immediately above the
    attribute's first line. A doc comment does not count: it describes
    the function to its callers, and nearly every function long enough
    to want an allow has one, so accepting it would accept them all.

    `expect` is not looked for. An `#[expect]` is itself checked by the
    compiler -- it warns once the function drops under the threshold and
    the attribute is stale -- which is why the spec asks for it in
    preference to `allow`; an `allow` goes stale silently.
    """
    if 'too_many_lines' not in text:
        return []
    lines = text.split('\n')
    flagged = []
    for offset, masked in rust_attributes(text):
        groups = length_allow_groups(masked)
        if not groups:
            continue
        # Every allow of the lint needs its own reason, or the comment
        # above, which explains the attribute as a whole.
        if all(re.search(r'\breason\s*=\s*"\s*x[x\s]*"', group)
               for group in groups):
            continue
        line = text.count('\n', 0, offset)
        above = lines[line - 1].strip() if line > 0 else ''
        # `///` and `//!` are doc comments, and a bare `//` says nothing.
        plain = re.match(r'//(?![/!])\s*\S', above)
        block = re.match(r'/\*(?![*!])', above) and above.endswith('*/')
        if plain or block:
            continue
        flagged.append(line + 1)
    return flagged


class RustFunctionLengthLint(Check):
    id = 'rust-function-length-lint'
    spec = 'docs/audits/rust-function-length-lint.md'
    template = None
    issue_title = 'Rust function length lint'

    def applies(self, repo):
        """Skip a repository that is not a Rust project.

        From the repository's properties, which read the filesystem
        rather than the index, so an empty directory is a skip as it is
        for `rust-unwrap-lint`.
        """
        if not repo.props['has_cargo_toml']:
            return 'No Cargo.toml (not a Rust project)'
        return None

    def run(self, repo):
        """Check Rust projects enable clippy's too_many_lines lint.

        The sibling of `rust-unwrap-lint`, with the same structure: the
        root Cargo.toml sets the lint to warn or deny, a clippy.toml
        beside it sets a threshold, and every other first-party crate
        manifest inherits the workspace lints or defines the lint
        itself.

        The threshold's value is not judged. Clippy's default of 100 is
        the wrong number for some codebases, and which number is right
        is a measurement of that codebase, which the spec describes how
        to make; what is required is that somebody chose.

        Two kinds of manifest are not asked. A fuzz harness crate, as
        for `rust-unwrap-lint`. And a manifest declaring a workspace of
        its own, which cargo excludes from the workspace above it:
        `[workspace.lints]` in the root cannot reach it, so requiring it
        to inherit would ask the impossible. That is the `[workspace]`
        header: a member with only `[workspace.dependencies]` has
        copied a table from the root, declares no workspace, and is
        asked like any other member.

        Finally every tracked Rust file is scanned for an
        `#[allow(clippy::too_many_lines)]` giving no reason.

        The helpers are imported from `audit.files`, where they live;
        they are not in `packaging.py`, so that module is not a
        dependency of this one.
        """
        root_manifest = rust_root_manifest(repo)
        root_dir = os.path.dirname(root_manifest)

        issues = []

        root_content = repo.read(root_manifest)
        if root_content is None:
            return self.unreadable(repo, root_manifest)
        if not (
            toml_section_has_key(
                root_content, 'workspace.lints.clippy', TOO_MANY_LINES_LINT)
            or toml_section_has_key(
                root_content, 'lints.clippy', TOO_MANY_LINES_LINT)
        ):
            issues.append(
                f'clippy too_many_lines lint not set to warn or deny '
                f'in {root_manifest}')

        clippy_toml = os.path.join(root_dir, 'clippy.toml')
        if not check_file_contains(
            repo, clippy_toml,
            r'(?m)^\s*too-many-lines-threshold\s*=\s*\d',
        ):
            issues.append(
                f'{clippy_toml} missing too-many-lines-threshold')

        for manifest in require_tracked_paths(repo.path, '*Cargo.toml'):
            if manifest == root_manifest:
                continue
            if 'fuzz' in manifest.split('/'):
                continue
            # Through Repo.read, so a manifest the index lists but the
            # checkout does not hold is skipped rather than raised on.
            content = repo.read(manifest)
            if content is None or '[package]' not in content:
                continue
            if OWN_WORKSPACE_RE.search(content):
                continue
            inherits = (
                toml_section_has_key(
                    content, 'lints', r'workspace\s*=\s*true')
                or re.search(
                    r'^\s*lints\.workspace\s*=\s*true', content,
                    re.MULTILINE)
            )
            defines = toml_section_has_key(
                content, 'lints.clippy', TOO_MANY_LINES_LINT)
            if not (inherits or defines):
                issues.append(
                    f'{manifest} neither inherits workspace lints '
                    f'([lints] workspace = true) nor defines '
                    f'too_many_lines itself')

        bare = []
        for path in require_tracked_paths(repo.path, '*.rs'):
            content = repo.read(path)
            if content is None:
                continue
            bare.extend(
                f'{path}:{line}'
                for line in unexplained_length_allows(content))
        if bare:
            shown = ', '.join(bare[:10])
            more = f' and {len(bare) - 10} more' if len(bare) > 10 else ''
            issues.append(
                f'#[allow(clippy::too_many_lines)] without a reason at '
                f'{shown}{more}; give it `reason = "..."` or a comment on '
                f'the line above, or use #[expect]')

        if issues:
            return self.fail('; '.join(issues))
        return self.ok(
            'clippy too_many_lines lint is enabled with a '
            'too-many-lines-threshold')
