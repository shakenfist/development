"""The criterion that a live plan's shared blocks are current.

`plan-template` reads `PLAN-TEMPLATE.md` and `push-audit` reads
`PUSH-AUDIT.md`, and between them they are every file in a repository
whose shared blocks anything checked -- while most copies of a block
live in `docs/plans/PLAN-*.md`, which neither reads. Seven of this
repository's thirteen copies of `plan-push-audit-phase` were a version
behind when that was noticed, and the one that mattered was a plan
whose next phase was being planned from it: v4 added a five-item floor
for a repository with no `PUSH-AUDIT.md`, and a planner reading v3 did
not know the floor existed (#477).

It is a module of its own, not part of `plans`, because
`scripts/audit/checks/plans.py` sits on its source-size-ratchet
baseline and this criterion's tests would have to go somewhere else
from the criterion itself.

Versions only, never wording. `plan_blocks` compares the version in
each marker against the canonical file's and stops there, where
`validate_shared_blocks` also compares the body. That is not a
shortcut: `plan-closeout-sections` ships `...` placeholders under
*Future work* and *Bugs fixed during this work* that each plan is
meant to replace with its own content, and the block's end marker sits
after them, so a plan that has filled them in *must* differ from the
canonical wording. Eight of this repository's plans do. Comparing
bodies here would report every one of them, for the thing the block
asks them to do, and a criterion that fails for compliance is worse
than no criterion. `PLAN-TEMPLATE.md` escapes this only because it is
the one file that still carries the placeholders, which is why
`plan-template` can afford the stricter comparison and this cannot.

Live plans only. A plan in a terminal status -- `Complete`,
`Abandoned` or `Superseded` -- is not reported, which is the same
carve-out `plan-audit-phase` makes and for the same reason: nobody is
going to plan a phase from a finished plan, so a stale block in one
misleads no one, while binding them would make every future version
bump a sweep over every plan every repository has ever closed. The
cost of that is not the sweep, it is that the sweep is prose, and
`plan-phase-landing` exists to keep prose out of pull requests.
"""

import os

from audit.check import Check
from audit.checks.plans import (
    PLAN_INDEX_PATH, PLAN_TERMINAL_STATUSES, plan_file_paths,
    plan_index_entries, plan_index_target_path, unreadable_file_detail,
)
from audit.text.shared_blocks import (
    SHARED_BLOCK_BEGIN_RE, copy_hint, load_canonical_block,
)


#: How many stale copies are named before the detail is summarised.
#: The same bound the plan criteria use, for the same reason: an issue
#: title is an idempotency key and its body is read by a person.
MAX_SHOWN = 5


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
    """
    markers = []
    for match in SHARED_BLOCK_BEGIN_RE.finditer(content):
        lineno = content.count('\n', 0, match.start()) + 1
        markers.append((lineno, match.group(1), int(match.group(2))))
    return markers


def stale_blocks(content, blocks_dir=None):
    """Every shared block in content whose version is not canonical.

    Returns a list of (line number, name, embedded version, canonical
    version), in document order, one entry per distinct complaint.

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
    seen = {}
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
        content = repo.read(PLAN_INDEX_PATH)
        if content is None:
            detail = unreadable_file_detail(repo, PLAN_INDEX_PATH)
            if detail:
                return self.fail(detail)
            return self.skip(f'No {PLAN_INDEX_PATH}')

        plans_dir = repo.join(os.path.dirname(PLAN_INDEX_PATH))
        if not os.path.isdir(plans_dir):
            return self.skip(f'No {os.path.dirname(PLAN_INDEX_PATH)}/')
        paths = plan_file_paths(plans_dir)
        terminal = {status.lower() for status in PLAN_TERMINAL_STATUSES}

        live = 0
        problems = []
        findings = []
        first_block = None
        for name, target, status in plan_index_entries(content):
            if status is None or status.lower() in terminal:
                continue
            path = plan_index_target_path(repo, plans_dir, target, name, paths)
            if path is None:
                continue
            relative = repo.relative(path)
            text = repo.read(relative)
            if text is None:
                continue
            live += 1
            for lineno, block, version, canonical in stale_blocks(
                    text, blocks_dir=self.blocks_dir):
                if first_block is None:
                    first_block = block
                problems.append(
                    f'{name} carries {block} v{version} '
                    f'(v{canonical} current)'
                )
                findings.append(
                    f'{relative}:{lineno}: {block} is v{version}, '
                    f'v{canonical} is current'
                )

        if not live:
            return self.skip('No plan in a live status')
        if problems:
            shown = '; '.join(problems[:MAX_SHOWN])
            more = (
                '' if len(problems) <= MAX_SHOWN
                else f' (+{len(problems) - MAX_SHOWN} more)'
            )
            return self.fail(
                f'{shown}{more}. {copy_hint(first_block)}',
                findings=findings,
            )
        return self.ok(
            f'{live} live plan(s) carry current shared blocks'
        )
