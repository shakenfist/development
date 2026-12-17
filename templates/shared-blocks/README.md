# Shared blocks

A shared block is a paragraph of canonical wording that is embedded
verbatim in files across many repositories -- for example the README
discipline instructions inside each repository's `PUSH-AUDIT.md`.
Shared prose drifts: each repository mutates its copy slightly, and
improvements to the wording never propagate. Shared blocks fix that
with the same begin/end-marker discipline the consistency-audit
compliance page already uses, plus a version number.

## Format

Each file in this directory holds one canonical block, markers
included:

```markdown
<!-- shared-block: <name> v<N> -->
...canonical wording...
<!-- shared-block-end -->
```

The `<name>` must match the filename (`<name>.md`), and `<N>` is at
most six digits. Repositories embed the whole block -- markers and
all -- verbatim.

## How the audit uses these

`scripts/audit-check.py` (the `push-audit` and `plan-template`
checks) verify that an embedded block:

- exists where it is required -- `readme-discipline`,
  `llm-doc-discipline`, `diagram-discipline`,
  `comment-proportion`, `source-file-size`,
  `plan-references-in-code`, `plan-phase-references`,
  `path-traversal-review`,
  `python-version-discipline` and `functional-test-coverage` in
  `PUSH-AUDIT.md`;
  `plan-file-conventions`, `plan-status-vocabulary`,
  `subagent-execution-model`, `plan-planning-effort`,
  `subagent-step-guidance`, `subagent-model-roster`,
  `plan-review-checklist`, `plan-closeout-sections`,
  `plan-push-audit-phase` and `plan-phase-landing` in
  `PLAN-TEMPLATE.md`;
- carries the current version number;
- matches the canonical wording exactly (modulo trailing
  whitespace);
- appears once; and
- closes with its own end marker before the next block begins.
  Blocks do not nest: a block with another inside it is reported as
  having no end marker.

Each problem names the block it is about and, where the fix is a
copy, the file here to copy it from.

`plan-phase-landing` has been enforced since 2026-09-20, the day
after it was written, rather than left advisory for repositories to
pick up. An advisory rule is adopted by the repositories that were
already going to adopt it, and this one is aimed at a systemic
problem -- merge conflicts in `REVIEWS.md` and plan files, and
round-trip pull requests spent on prose -- so the repositories it
exists for are the ones that would decline it. `source-file-size`
was enforced the same day and for the same reason. The cost was one
morning of issues: eight of the ten repositories carrying a
`PLAN-TEMPLATE.md` newly failed `plan-template`, and seven of the
eleven carrying a `PUSH-AUDIT.md` newly failed `push-audit`. Each
issue is closed by a verbatim copy of the block and names the file
to copy it from; `docs/audits/compliance.md` is regenerated weekly
and is the current figure. `plan-references-in-code` followed on
2026-09-24 on the same terms. `source-file-size` v2 later applied
the same reasoning to the guidance itself: a file over 1,500 lines
may no longer grow without a reviewed baseline edit (see
`docs/audits/push-audit.md`).

Read `plan-phase-landing` together with `plan-push-audit-phase`: the
first lets the push-audit phase record no `Merged` cell, which is the
one exception to the second's account of that column. The exception
is conditional, and the condition is easy to get wrong in a summary
like this one -- v1 of this paragraph said it held only where the
audit found nothing, which is the narrower of the two orderings it
covers. The test is whether a pull request lands *after* the audit
phase's own: that one is the carrier. It holds where none does,
either because the audit found nothing, or because the findings pull
requests landed while the audit phase was still in review -- and the
second is the common ordering rather than the exception.
`docs/audits/plan-template.md` states it in full.

## Updating a block

1. Edit the canonical file here.
2. Bump the version number in its begin marker.
3. Commit. The next consistency-audit run marks every
   repository carrying the old version non-compliant and files
   issues automatically -- no per-repository chasing needed.

Never edit an embedded copy directly; fix the canonical file and
re-copy it.

## Blocks not yet required

`fork-safe-check` is canonical wording for the four-part test of
whether a check is safe to run unattended on a fork: the tool and
its entry point, and its configuration, come from the base branch;
it reads the branch as data and never imports or executes it; and
it installs no dependency the branch chose. It has two sources,
both pinned. The four conditions and the "base branch" spelling
come from the step 1b brief in phase 1's step plan in
`docs/plans/PLAN-fork-guards.md` (the passage opening "(a) the
tool and its entry point come from the base branch"; line 969 in
this repository on `main` at `82d2220`), and so does the closing
sentence separating a tool's existence from its safety (the
passage opening "Byte-identity carries only half"; lines
1278-1289 there). The lead-in, the `flake8` /
`tox -e flake8` / `mypy` prose and the `stestr` / `pytest`
sentence come from `MERGE-TEMPLATE.md` in shakenfist/shakenfist,
section "What a fork-safe lane may and may not do" (landed by
#5311 as merge commit `baaa74206f`, content at `5235c88323`;
lines 798-822). The two copies differ in two words: conditions 1
and 2 say "come from `develop`" in `MERGE-TEMPLATE.md` and "come
from the base branch" in `PLAN-fork-guards.md`. The block takes
"the base branch", on the rule *prefer the portable spelling
where both copies state a condition*. That rule is new: the phase
that wrote this block added it rather than applying an existing
one. Conditions 3 and 4 are identical in both copies except that
`MERGE-TEMPLATE.md` emphasises *data* in condition 3 and
`PLAN-fork-guards.md` does not; the block takes the emphasised
form. The
`MERGE-TEMPLATE.md` sentences about `skillsaw` and Wave 0 are
one repository's and are left out. The block is deliberately
trigger-agnostic: `pull_request` versus `pull_request_target` is
workflow-shaped material that belongs to the embedding document
(`PLAN-merge-process.md`, *Decisions* 3).

No criterion requires this block yet, so unlike every block
above it appears in no requirement list and no document has to
embed it. A plan that embeds it anyway has its *version* checked:
`plan-shared-blocks` compares the version in every marker a live
plan carries against the canonical file, without consulting a
requirement list. The body is never compared (see
`docs/audits/plan-shared-blocks.md`), so until the `merge-process`
criterion lands nothing reports drifted wording in an embedded
copy. The block becomes required when that criterion lands (phase
3 of `PLAN-merge-process.md`), and that change deletes this
section.
