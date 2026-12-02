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
