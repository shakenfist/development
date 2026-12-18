<!-- shared-block: merge-process-triage v1 -->
Triage (shared block; do not edit -- the canonical copy lives in
shakenfist/development at
`templates/shared-blocks/merge-process-triage.md`):

Management session collects findings and classifies each
into one of:

| Class | Meaning | Action |
|-------|---------|--------|
| **Blocking** | Must be fixed before merge: actively exploitable, data-corrupting, or breaks CI | Fix on the contributor's branch (smallest possible patch) or ask contributor (teachy mode) |
| **Follow-up** | Real issue but not merge-blocking | Add to `docs/plans/PLAN-prNN-followup.md`, land as our own PR after theirs |
| **Teach** | Issue we think the contributor could fix themselves | Post as PR comment (only in teachy: light/full) |
| **Ignore** | False positive or stylistic preference not worth tracking | No action |

Bias hard toward follow-up over blocking. The goal is to
land the PR with minimal modification. The bar for
"blocking" is: *if we merge this as-is, we ship something
meaningfully broken or unsafe.*

For each finding, the assistant should propose a
classification and the operator confirms or adjusts.
<!-- shared-block-end -->
