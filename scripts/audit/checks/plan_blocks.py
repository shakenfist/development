"""The criterion that a live plan's shared blocks are current.

`plan-template` reads `PLAN-TEMPLATE.md` and `push-audit` reads
`PUSH-AUDIT.md`, and between them they were every file in a repository
whose shared blocks anything checked -- while most copies of a block
live in `docs/plans/PLAN-*.md`, which neither reads (#477).

For every plan `docs/plans/index.md` links whose status is not
terminal, every `<!-- shared-block: NAME vN -->` marker outside a
fenced code block names the version the canonical
`templates/shared-blocks/NAME.md` carries.

Versions only, never wording, and live plans only. Both carve-outs are
deliberate, and `docs/audits/plan-shared-blocks.md` argues them, along
with the four other shapes this declines to report and the survey that
found the blind spot. The short of each: `plan-closeout-sections`
ships placeholders a compliant plan is meant to replace, so comparing
bodies would report a plan for doing what the block asks; and binding
terminal plans would turn every version bump into a sweep across every
plan every repository has ever closed.

It is a module of its own, apart from `required_blocks.py`, because the
question differs: that one asks whether a document carries a fixed list
of blocks, and this one asks whether whatever a plan carries is current.
"""

import os

from audit.check import Check
from audit.plan_files import plan_file_paths, plan_index_target_path, plan_index_unreadable_detail
from audit.text.markdown import iter_lines_outside_fences
from audit.text.plan_index import (
    PLAN_INDEX_MAX_SHOWN, PLAN_INDEX_PATH, PLAN_TERMINAL_STATUSES,
    plan_index_entries,
)
from audit.text.shared_blocks import (
    SHARED_BLOCK_BEGIN_RE, copy_hint, load_canonical_block,
)


def block_markers(content):
    """Every shared-block begin marker: (line number, name, version).

    The version is an `int`, because that is what
    `extract_shared_blocks` makes of the same digits and what
    `load_canonical_block` therefore returns. Leaving it the regex's
    string would compare unequal against every canonical version and
    report every block in the fleet stale -- the extractor is the
    authority on what a version is, and
    `test_the_markers_agree_with_the_shared_block_extractor` pins
    these two readers to each other.

    This repeats the extractor's scan rather than calling it because
    the line number is the useful half of a finding here, and the
    extractor returns the block's text without its offset. The bound
    on the version's digits lives in SHARED_BLOCK_BEGIN_RE, so `int`
    is never handed more than it will convert.

    Every marker on a line, not the first: `extract_shared_blocks`
    scans the whole document with `finditer`, so a line carrying two
    begin markers is two blocks to it, and a reader here that stopped
    at the first would disagree with the authority it is pinned to --
    silently, because the one it dropped is the one no version gets
    compared for.

    A marker inside a fenced code block is sample text, not a copy of
    the block -- the reading every other structure reader here takes,
    and `docs/audits/plan-shared-blocks.md` says why. The scan
    therefore runs over the lines with fenced ones blanked;
    `iter_lines_outside_fences` preserves offsets rather than dropping
    lines, so the line numbers in a finding still point at the file.
    """
    markers = []
    for offset, line in iter_lines_outside_fences(content.splitlines()):
        for match in SHARED_BLOCK_BEGIN_RE.finditer(line):
            markers.append((offset + 1, match.group(1), int(match.group(2))))
    return markers


def stale_blocks(content, blocks_dir=None, canonical_blocks=None):
    """Every shared block in content whose version is not canonical.

    Returns a list of (line number, name, embedded version, canonical
    version), in document order, one entry per distinct complaint.

    `canonical_blocks` is a `{name: load_canonical_block(name)}` cache
    the caller keeps across plans. Built here instead, it is rebuilt
    per file, so a repository with N live plans carrying M distinct
    blocks reopens the canonical files N*M times for an answer that is
    fixed for the life of the check. The cache is still filled lazily,
    so a name no plan mentions is never looked up, and a missing entry
    is loaded rather than treated as absent -- passing a cache is an
    optimisation, never a statement about which blocks exist.

    A marker naming a block with no canonical file is not reported:
    that is `plan-template`'s and `push-audit`'s finding where it
    matters, and a plan naming a block this repository has never
    shipped is a different complaint from a stale one.

    A block left unclosed still has a version in its begin marker, so
    it is compared like any other. That it has no end marker is
    `plan-template`'s and `push-audit`'s finding where the file is one
    they read.
    """
    stale = []
    seen = {} if canonical_blocks is None else canonical_blocks
    reported = set()
    for lineno, name, version in block_markers(content):
        if name not in seen:
            seen[name] = load_canonical_block(name, blocks_dir=blocks_dir)
        canonical = seen[name]
        if canonical is None:
            continue
        if version != canonical[0] and (name, version) not in reported:
            reported.add((name, version))
            stale.append((lineno, name, version, canonical[0]))
    return stale


class PlanSharedBlocks(Check):
    id = 'plan-shared-blocks'
    spec = 'docs/audits/plan-shared-blocks.md'
    template = 'templates/shared-blocks/'
    issue_title = 'Shared blocks in plan files'

    def __init__(self, blocks_dir=None):
        """The canonical blocks to compare against.

        A parameter rather than a constant so the tests can point the
        check at a fixture directory. Constructor state because a
        Check is instantiated once and asked to run many times.
        """
        self.blocks_dir = blocks_dir

    def run(self, repo):
        """Check every live plan's shared blocks are at the current version.

        The index decides which plans are live, so a plan the index
        does not link is not read: an unindexed plan is `plan-index`'s
        finding, under its own title, and reading one here would
        report a file twice for one cause.

        A plan the index links but whose file is missing or unreadable
        is likewise left to `plan-index`. This criterion is about the
        version in a marker, and a file it cannot open has no marker
        to read; failing for it would make one broken link fail two
        criteria.
        """
        # plan_index_unreadable_detail rather than
        # unreadable_file_detail: the wrapper asks repo.exists('docs/
        # plans') first, so a docs/plans that is a link out of the
        # clone reads as absent here exactly as it does in plan-index,
        # which is the divergence the wrapper was written to prevent
        # -- otherwise one broken shape skips one criterion and files
        # an issue from the other.
        detail = plan_index_unreadable_detail(repo)
        if detail is not None:
            return self.fail(detail)

        content = repo.read(PLAN_INDEX_PATH)
        if content is None:
            return self.skip(f'No {PLAN_INDEX_PATH}')

        # No test that docs/plans is a directory, which plan-index
        # does make: it lists the directory before reading the index,
        # where this has already read the index. A repo.read() that
        # returned content is proof the directory is there and inside
        # the clone, so the test cannot fail -- and a skip that cannot
        # fire is worse than none, because it reads as a case somebody
        # considered.
        plans_dir = repo.join(os.path.dirname(PLAN_INDEX_PATH))
        paths = plan_file_paths(plans_dir)
        terminal = {status.lower() for status in PLAN_TERMINAL_STATUSES}

        live = 0
        unread = 0
        unstatused = 0
        problems = []
        findings = []
        stale_names = set()
        canonical_blocks = {}
        for name, target, status in plan_index_entries(content):
            if status is None:
                # Not the terminal carve-out below: a plan the index
                # never placed on either side of it. Counted rather
                # than dropped, for the reason `unread` is -- an index
                # that is a bullet list, or a table with no Status
                # column, links plans and records no status for any of
                # them, and that is a fleet shape plan_index_entries
                # describes rather than a malformed one.
                unstatused += 1
                continue
            if status.lower() in terminal:
                continue
            path = plan_index_target_path(repo, plans_dir, target, name, paths)
            if path is None:
                unread += 1
                continue
            relative = repo.relative(path)
            text = repo.read(relative)
            if text is None:
                unread += 1
                continue
            live += 1
            for lineno, block, version, canonical in stale_blocks(
                    text, blocks_dir=self.blocks_dir,
                    canonical_blocks=canonical_blocks):
                stale_names.add(block)
                problems.append(
                    f'{name} carries {block} v{version} '
                    f'(v{canonical} current)'
                )
                findings.append(
                    f'{relative}:{lineno}: {block} is v{version}, '
                    f'v{canonical} is current'
                )

        if not live:
            # `unread` and `unstatused` are counted separately from
            # `live` because `live` means "a plan whose markers were
            # read", and an index whose live plans are all missing --
            # or which records no status for any of them -- would
            # otherwise skip with "No plan in a live status", a
            # statement about the index that is not true, closing this
            # criterion's issue on the strength of it. Which plan is
            # unreadable or unstatused stays plan-index's and
            # plan-audit-phase's finding; that there were rows is this
            # criterion's to admit. Both clauses can appear: an index
            # can hold some of each, and naming only the first would
            # say the rest were judged.
            passed_over = []
            if unread:
                passed_over.append(
                    f'{unread} linked plan(s) could not be read')
            if unstatused:
                passed_over.append(
                    f'{unstatused} linked plan(s) record no status')
            if not passed_over:
                return self.skip('No plan in a live status')
            # "readable" only where something was unreadable: a plan
            # the index linked without a status was read fine.
            lead = ('No readable plan in a live status' if unread
                    else 'No plan in a live status')
            return self.skip(f'{lead} ({"; ".join(passed_over)})')
        if problems:
            # One hint per repository, not per stale copy: where the
            # stale blocks span more than one name, copy_hint's single
            # file would send a maintainer reading the issue to one of
            # the blocks the detail just listed and leave the rest to
            # be inferred. Behind on two or three blocks at once is
            # what this repository's own starting state looked like.
            # copy_hint's wording is lower case and unpunctuated
            # because its other callers embed it in a parenthesised
            # clause. Here it is a sentence of its own, beside a
            # multi-block branch that already reads as one, so it is
            # capitalised and stopped to match rather than landing in
            # an issue body as ". copy it verbatim from ...".
            if len(stale_names) == 1:
                hint = copy_hint(next(iter(stale_names)))
                hint = f'{hint[0].upper()}{hint[1:]}.'
            else:
                hint = (
                    'Copy each verbatim from '
                    f'{self.template} in the development repository.'
                )
            # '; ' and not plan_index_summarise's ', ' because each
            # problem here is a sentence about one plan rather than a
            # plan's name.
            shown = '; '.join(problems[:PLAN_INDEX_MAX_SHOWN])
            more = (
                '' if len(problems) <= PLAN_INDEX_MAX_SHOWN
                else f' (+{len(problems) - PLAN_INDEX_MAX_SHOWN} more)'
            )
            return self.fail(
                f'{shown}{more}. {hint}',
                findings=findings,
            )
        return self.ok(
            f'{live} live plan(s) carry current shared blocks'
        )
