"""How a repository merges work that came from outside it.

One criterion: a repository that has ever had a pull request opened from
a fork carries a `MERGE-TEMPLATE.md`, that document embeds the current
version of every shared block the merge process is written in, and the
tools its Wave 0 step names are in the repository and runnable.

The family is its own module because a contribution process is not a CI
workflow, a plan or a packaging convention, and because the criterion
reads two things nothing else here reads together: a repository's pull
request history, and the paths a document in that repository names.

Unlike every other template this repository ships, there is no
byte-identical `MERGE-TEMPLATE.md` to compare a copy against -- the
three copies differ throughout -- so the shared wording is carried in
blocks embedded in each adopter's own document and everything outside a
block is that repository's own. templates/merge-process/README.md says
why, and names the blocks.
"""

import os
import re

from audit.check import Check
from audit.checks.plans import unreadable_file_detail
from audit.text.markdown import (
    iter_fenced_blocks, iter_lines_outside_fences, iter_markdown_table_rows,
    markdown_heading,
)
from audit.text.shared_blocks import validate_shared_blocks


MERGE_TEMPLATE = 'MERGE-TEMPLATE.md'


#: The blocks a MERGE-TEMPLATE.md must carry, in the order
#: templates/merge-process/README.md's table lists them, with
#: fork-safe-check in front. That table describes twelve;
#: fork-safe-check is the fork-safety rubric, described in the
#: shared-blocks README instead, and is required here because the
#: merge process tells an operator to read it before approving CI.
MERGE_PROCESS_BLOCKS = (
    'fork-safe-check',
    'merge-process-philosophy',
    'merge-process-teachy-level',
    'merge-process-state-file-setup',
    'merge-process-wave0-tooling',
    'merge-process-scanner-self-match',
    'merge-process-injection-brief',
    'merge-process-injection-reporting',
    'merge-process-triage',
    'merge-process-followup-plan-sections',
    'merge-process-fork-ci-approval',
    'merge-process-state-file-moments',
    'merge-process-state-file-habits',
)


#: The block whose wording the Wave 0 step is built around, and so the
#: file a repository whose Wave 0 step has gone missing copies from.
WAVE0_BLOCK = 'merge-process-wave0-tooling'

#: What marks the Wave 0 step: a `##` heading naming it. The three
#: copies write the rest of that heading differently -- one of them
#: punctuates it with `--` where the others use an em dash -- so only
#: the two words are matched, and the level, which all three share.
WAVE0_HEADING = 'Wave 0'
WAVE0_HEADING_LEVEL = 2

#: The table of scanners the step introduces. Recognised by its column
#: names, which all three copies share, because the rows beneath them
#: are not the same tools and are not meant to be.
WAVE0_TABLE_COLUMNS = ['check', 'tool', 'looks for']
WAVE0_TABLE_DISPLAY = ['Check', 'Tool', 'Looks for']

#: The column of that table whose cells name tools and configuration
#: this repository is expected to carry.
WAVE0_TOOL_COLUMN = 'tool'


#: Shells whose first non-option argument is a script rather than a
#: subcommand, so a path there is invoked as a command.
SCRIPT_RUNNERS = ('bash', 'sh', 'python3')

#: Languages whose fenced blocks hold commands the operator runs. `console`
#: is left out: its lines carry prompts and sample output, not bare commands.
SHELL_LANGUAGES = ('sh', 'bash', 'shell')

#: `bash <(git show <ref>:<path>)`, the form the copies use to run a
#: scanner out of the base branch rather than the contributor's tree.
#: The ref is not part of the path, and only the path is looked for.
GIT_SHOW_SUBSTITUTION_RE = re.compile(
    r'^<\(\s*git\s+show\s+[^\s:]+:(?P<path>[^\s)]+)\s*\)$')

#: An inline code span, which is how the table writes every tool and
#: every path.
CODE_SPAN_RE = re.compile(r'`([^`\n]+)`')

#: One shell word, with a `<(...)` process substitution held together:
#: splitting on whitespace alone breaks `bash <(git show ref:path)`
#: into three words, none of which is a path.
SHELL_WORD_RE = re.compile(r'<\([^()]*\)|\S+')

#: A file extension, as against the last dotted field of a version
#: number: `.toml` and `.sh` name a file, `.0` does not.
FILE_EXTENSION_RE = re.compile(r'\.[A-Za-z][A-Za-z0-9]*$')

#: Characters that make a token something other than a plain path: a
#: glob, a placeholder, a substitution, a quoted string.
PATH_EXCLUDED_CHARACTERS = frozenset('<>$*?[]{}()|;&!"\'`')


class Wave0ParseError(Exception):
    """The Wave 0 step could not be read the way this criterion expects.

    Raised rather than returned so that a parse which overran, or which
    found no step at all, cannot be mistaken for a step naming no
    tools. The check turns it into a `fail()` naming the anchor and the
    file to copy it from: the malformed document belongs to the audited
    repository, so the finding is about that repository, and an `error`
    would let an adopter silence the criterion by breaking its own
    heading.
    """


def names_a_path(text):
    """Does a code span name a file in the repository?

    Conservative on purpose. Everything in a Wave 0 step is written in
    code spans -- tool names, shell fragments, variables, branch names,
    globs, a pinned version -- and only some of them are paths. A span
    qualifies when it holds no whitespace and none of the characters
    that make it a fragment rather than a name, does not end in `/`
    (which is how both copies refer to a whole directory's worth of
    hypothetical changes rather than to a file), and either holds a `/`
    or carries a file extension.
    """
    if not text or any(character.isspace() for character in text):
        return False
    if PATH_EXCLUDED_CHARACTERS & set(text):
        return False
    if text.endswith('/'):
        return False
    return '/' in text or bool(FILE_EXTENSION_RE.search(text))


def classify_command_token(token):
    """What a token in command position is: a path, a tool, or neither.

    Returns ('path', <repository-relative path>) for something the
    repository is expected to contain, ('tool', <token>) for a program
    the operator is expected to have, and ('unknown', <token>) for a
    token that is neither. A bare word with no separator is a program
    on the operator's PATH; a `git show <ref>:<path>` substitution is
    the path it extracts. Anything left is reported rather than passed
    over, because a token this cannot classify is a tool the criterion
    did not check.
    """
    substitution = GIT_SHOW_SUBSTITUTION_RE.match(token)
    if substitution:
        path = substitution.group('path')
        return ('path', path) if names_a_path(path) else ('unknown', token)
    if PATH_EXCLUDED_CHARACTERS & set(token):
        return ('unknown', token)
    if '/' not in token:
        return 'tool', token
    return 'path', token


def wave0_section(content):
    """The lines of the Wave 0 step, or Wave0ParseError.

    The step runs from its own heading to the next heading of the same
    level or higher, so the notes a copy hangs below it in `###`
    subsections are part of it: that is where one copy names the
    configuration its scanners are pinned to.
    """
    lines = content.splitlines()
    headings = [
        (offset, markdown_heading(line))
        for offset, line in iter_lines_outside_fences(lines)
        if markdown_heading(line)
    ]
    anchors = [
        offset for offset, (level, text) in headings
        if level == WAVE0_HEADING_LEVEL and WAVE0_HEADING in text
    ]
    if not anchors:
        raise Wave0ParseError(
            f'no "{"#" * WAVE0_HEADING_LEVEL} ... {WAVE0_HEADING} ..." '
            f'heading in {MERGE_TEMPLATE}, so nothing says which tools run '
            f'before a fork\'s code is trusted ({copy_the_wave0_block()})')
    if len(anchors) > 1:
        raise Wave0ParseError(
            f'{MERGE_TEMPLATE} has {len(anchors)} headings naming '
            f'"{WAVE0_HEADING}", so which one is the step cannot be read '
            f'({copy_the_wave0_block()})')

    start = anchors[0]
    following = [
        offset for offset, (level, _text) in headings
        if offset > start and level <= WAVE0_HEADING_LEVEL
    ]
    section = lines[start + 1:following[0] if following else len(lines)]

    if not any(
        is_header and header == WAVE0_TABLE_COLUMNS
        for _offset, _line, is_header, header, _cells
        in iter_markdown_table_rows(section)
    ):
        raise Wave0ParseError(
            f'the "{WAVE0_HEADING}" heading in {MERGE_TEMPLATE} no longer '
            f'introduces a '
            f'"| {" | ".join(WAVE0_TABLE_DISPLAY)} |" '
            f'table, so the step names no scanners to check '
            f'({copy_the_wave0_block()})')
    return section


def copy_the_wave0_block():
    """Where a maintainer finds the wording of the Wave 0 step."""
    return (
        f'the wording is templates/shared-blocks/{WAVE0_BLOCK}.md in the '
        f'development repository')


def wave0_commands(section):
    """(paths, tools, unclassified) from the step's fenced shell blocks.

    A path is invoked as a command when it is the command word of a
    line or the script argument of one of SCRIPT_RUNNERS. Nothing else
    in the line is read: an argument is data, and a branch name or a
    ref holding a `/` is not a file.
    """
    paths, tools, unknown = [], [], []
    for language, _start, body in iter_fenced_blocks('\n'.join(section)):
        tag = language.split()[0].lower() if language.split() else ''
        if tag not in SHELL_LANGUAGES:
            continue
        for line in body:
            tokens = SHELL_WORD_RE.findall(line.strip())
            if not tokens or tokens[0].startswith('#'):
                continue
            candidates = [tokens[0]]
            if tokens[0] in SCRIPT_RUNNERS:
                arguments = [t for t in tokens[1:] if not t.startswith('-')]
                candidates += arguments[:1]
            for token in candidates:
                kind, value = classify_command_token(token)
                found = {'path': paths, 'tool': tools, 'unknown': unknown}[kind]
                if value not in found:
                    found.append(value)
    return paths, tools, unknown


def wave0_data_paths(section):
    """The paths the step's table says its scanners are, and read.

    Read from the Tool column of the scanner table and from nowhere
    else. That column is the one that names what runs and the
    configuration it is pinned to, so a path there is a path this
    repository is expected to contain. The other two columns, and the
    prose around the table, are about the contributor's branch instead:
    all three copies discuss the fork's own scanner configuration, the
    files a reviewer should look out for being *added*, and scanner
    rule names that are not paths at all. Reading those would report a
    repository missing files it is right not to have.

    A path here is data the step reads rather than something it runs,
    so only its presence is asked about.
    """
    found = []
    for _offset, _line, is_header, header, cells in iter_markdown_table_rows(
            section):
        if is_header or header != WAVE0_TABLE_COLUMNS or cells is None:
            continue
        # Not named `column`: a bare `column = ` in a check module reads
        # as the class attribute this criterion deliberately declares
        # none of, and the audit's own greps look for exactly that.
        tool = header.index(WAVE0_TOOL_COLUMN)
        if tool >= len(cells):
            continue
        for span in CODE_SPAN_RE.findall(cells[tool]):
            text = span.strip()
            if names_a_path(text) and text not in found:
                found.append(text)
    return found


class MergeProcess(Check):
    id = 'merge-process'
    spec = 'docs/audits/merge-process.md'
    template = 'templates/merge-process/'
    issue_title = 'External contribution merge process'

    def __init__(self, blocks_dir=None):
        """The canonical blocks to compare against.

        A parameter rather than a constant so the tests can point the
        check at a fixture directory, and constructor state because a
        Check is instantiated once and asked to run many times.
        """
        self.blocks_dir = blocks_dir

    def run(self, repo):
        """Check the document that says how a fork's work gets merged.

        Applicability is provenance: a repository that has ever had a pull
        request opened whose head was somewhere other than itself has an
        external contribution process whether or not it has written one
        down, and one that never has cannot be failed for not having
        one. A pull request with no head repository at all counts as a
        fork's, because a branch of the base repository always has one;
        the shape is left behind by a contributor who deleted their fork.

        That test is here rather than in applies(), which is where
        docs/consistency-audits.md asks for one, because the convention
        is about keeping the cheap question cheap and this question is
        not cheap: nothing in the API filters pull requests by their
        head repository, so answering it walks the history a page at a
        time, and an applies() would either pay for that walk on a
        repository whose verdict never needs it or cache the answer for
        a run() that may never ask.

        An incomplete read is never the negative. A query that did not
        answer, and a walk that reached its page cap, both raise
        ToolFailure and report `error`: `not_applicable` would close
        this criterion's open issue in every repository it is wrong
        about.
        """
        origin = self.first_fork_pull_request(repo)
        if origin is None:
            return self.skip(
                'No pull request has ever come from a fork, so there is no '
                'external contribution process to measure')
        number, head = origin

        content = repo.read(MERGE_TEMPLATE)
        if content is None:
            detail = unreadable_file_detail(repo, MERGE_TEMPLATE)
            if detail:
                return self.fail(detail)
            return self.fail(
                f'no {MERGE_TEMPLATE}, and pull request #{number} came from '
                f'{head or "a fork that has since been deleted"}, so nothing '
                f'says how work from outside this repository is reviewed and '
                f'merged (see templates/merge-process/README.md in the '
                f'development repository)')

        problems = validate_shared_blocks(
            content,
            required=MERGE_PROCESS_BLOCKS,
            blocks_dir=self.blocks_dir,
        )
        try:
            section = wave0_section(content)
        except Wave0ParseError as e:
            problems.append(str(e))
        else:
            problems += self.wave0_problems(repo, section)

        if problems:
            return self.fail('; '.join(problems))
        return self.ok(
            f'{MERGE_TEMPLATE} carries the current shared blocks and its '
            f'Wave 0 step names tools this repository has')

    def first_fork_pull_request(self, repo):
        """The oldest pull request from a fork, as (number, head), or None.

        head is None where the fork has been deleted. Compared by full
        name and never by owner: a fork under this repository's own
        owner is still a fork, and comparing owners would read it as a
        branch of the base repository and report the whole criterion
        not applicable.
        """
        base = f'{repo.org}/{repo.name}'
        heads = repo.github.pull_request_head_repositories(
            repo.org, repo.name, f'the pull request history of {base}')
        for number, head in heads:
            if head != base:
                return number, head
        return None

    def wave0_problems(self, repo, section):
        """What the step names that this repository does not have.

        Existence is Repo.exists(), which refuses a path resolving out
        of the clone and has no size cap: a configuration file over the
        read cap is present, and reporting it missing would be a false
        finding about the repository. The executable bit is read only
        once existence has been established, and only for a path the
        step invokes, because a path it reads is data.
        """
        problems = []
        commands, _tools, unknown = wave0_commands(section)
        for token in unknown:
            problems.append(
                f'the Wave 0 step runs "{token}", which is neither a program '
                f'name nor a path in this repository, so the criterion '
                f'cannot check it')
        for path in commands:
            if not repo.exists(path):
                problems.append(
                    f'the Wave 0 step runs {path}, which is not in this '
                    f'repository')
                continue
            full = repo.join(path)
            if not os.path.isfile(full):
                problems.append(
                    f'the Wave 0 step runs {path}, which is not a regular '
                    f'file')
                continue
            if not os.stat(full).st_mode & 0o111:
                problems.append(
                    f'the Wave 0 step runs {path}, which is not executable')
        for path in wave0_data_paths(section):
            if path in commands:
                continue
            if not repo.exists(path):
                problems.append(
                    f'the Wave 0 step names {path}, which is not in this '
                    f'repository')
        return problems
