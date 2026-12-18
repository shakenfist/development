<!-- shared-block: merge-process-philosophy v1 -->
Merge philosophy (shared block; do not edit -- the canonical copy
lives in shakenfist/development at
`templates/shared-blocks/merge-process-philosophy.md`):

The guiding principles for merging external PRs:

1. **No evidence of malice.** External contributors have so
   far always been acting in good faith. We therefore assume
   good faith, but verify rigorously -- friendly contributors
   can still ship bugs, missed conventions, or unintended
   security issues. And we still guard against the case where
   that assumption is wrong.
2. **Land close to as-proposed.** Our changes to the
   contributor's branch before merge should be as small as
   possible -- urgent fixes only. Everything else becomes our
   own follow-up PR.
3. **Write the follow-up plan *before* merging.** The plan PR
   is drafted and committed to our own branch *before* the
   external PR is merged. If we merge first and defer the
   plan, we lose track.
4. **Defense in depth against prompt injection.** The
   operator reads the diff first and checks for obvious
   issues. The assistant then reads independently. Neither
   pass is sufficient alone -- a clever injection can slip
   past a human skim, and the assistant reading the diff is
   itself exposed to injection attempts. We use deterministic
   tooling as a third layer since those tools cannot be
   manipulated by the content they scan.
5. **Teach when practical, but don't block on it.** Where a
   contributor shows willingness to iterate, prefer posting
   findings as PR comments and giving them a round. Where
   history shows they don't iterate, land and follow up.
   This is a per-PR operator call (see Step 0).
6. **Preserve state across pauses.** External-PR reviews
   often involve waiting -- for CI, for the contributor to
   respond, for our own bandwidth. Each review maintains a
   local-only `REVIEW-STATE.md` in its worktree (copied
   from `REVIEW-STATE-TEMPLATE.md`) so that returning to
   the work after a pause does not require reconstructing
   findings, branch layout, or next actions from scratch.
   The state file is never committed; it is for our future
   selves only. A state file that is not kept up to date
   becomes misleading archaeology -- worse than no file at
   all -- so update it whenever the situation changes.
<!-- shared-block-end -->
