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

A block that carries a placeholder keeps it, because the embedded
copy is byte-compared: filling one in is what makes the criterion
fail. `audit-range-rule`'s `origin/<default-branch>` is the case
today, and it tells an adopter to spell their default branch out.
That is done in the commands and briefs around the block, never
inside it; this repository's own `PUSH-AUDIT.md` is the worked
example.

Prose in a block wraps at 70 columns or fewer, because the block is
pasted into documents this repository does not control and a long
line is a diff nobody can read. A markdown table row is exempt: GFM
gives it no continuation, so it is as wide as its cells. A test in
the documents suite enforces both halves of that.

## How the audit uses these

`scripts/audit-check.py` (the `push-audit`, `plan-template` and
`merge-process` checks) verify that an embedded block:

- exists where it is required -- `readme-discipline`,
  `llm-doc-discipline`, `diagram-discipline`,
  `comment-proportion`, `source-file-size`,
  `plan-references-in-code`, `plan-phase-references`,
  `log-context`, `path-traversal-review`,
  `python-version-discipline`, `functional-test-coverage`,
  `reading-guide-discipline`, `test-tooling-separation`,
  `evidence-controls`, `embedded-languages` and
  `audit-range-rule` in `PUSH-AUDIT.md`;
  `plan-file-conventions`, `plan-status-vocabulary`,
  `subagent-execution-model`, `plan-planning-effort`,
  `subagent-step-guidance`, `subagent-model-roster`,
  `plan-review-checklist`, `plan-closeout-sections`,
  `plan-push-audit-phase` and `plan-phase-landing` in
  `PLAN-TEMPLATE.md`;
  `fork-safe-check`, `merge-process-philosophy`,
  `merge-process-teachy-level`, `merge-process-state-file-setup`,
  `merge-process-wave0-tooling`,
  `merge-process-scanner-self-match`,
  `merge-process-injection-brief`,
  `merge-process-injection-reporting`, `merge-process-triage`,
  `merge-process-followup-plan-sections`,
  `merge-process-fork-ci-approval`,
  `merge-process-state-file-moments` and
  `merge-process-state-file-habits` in `MERGE-TEMPLATE.md`;
- carries the current version number;
- matches the canonical wording exactly (modulo trailing
  whitespace);
- appears once; and
- closes with its own end marker before the next block begins.
  Blocks do not nest: a block with another inside it is reported as
  having no end marker.

Each problem names the block it is about and, where the fix is a
copy, the file here to copy it from.

`metric-naming` is in this directory, and no criterion requires it
in any file yet. The criterion that will require it, in each
component's own metrics documentation, is a planned `metric-naming`
consistency check. Until then it is the first case "Updating a block"
step 2 describes: edit it in place rather than bumping the version,
because no copy exists to go stale.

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
could no longer grow without a reviewed baseline edit. v3 let it grow
to 5% past its entry, because an exact entry is a merge conflict no
reviewer can adjudicate (see `docs/audits/push-audit.md`).

`plan-references-in-code` v2 extended the rule to bare plan labels
(`D13`), for the reasons `docs/audits/push-audit.md` gives.

`merge-process-injection-brief` v2 took the literal
`git diff develop...HEAD` out of the brief and sends the reviewer to
the range the operator resolved, after `audit-range-rule` forbade
diffing against a local branch. v1 spelled the command out on the
grounds that a command a reader runs is not a rule, and that a
placeholder inside a pasted command is a worse trap than a branch
name right for every current adopter. That rule retired both
halves: the name was right for no adopter, and handing every
reviewer a resolved range is neither a placeholder nor a branch.

`subagent-step-guidance` v2 added the rule that a verification step
names the files it tests and does not use a file the run itself
rewrites as a whole-file did-anything-change witness, after a brief
whose check read a file the run stamps passed whether or not the work
happened.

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
2. Bump the version number in its begin marker, unless one of two
   cases holds, in which case edit it in place and let the first
   bump come when a criterion requires it:
   * the block is in no requirement list and no document embeds
     it, so there is no copy to go stale; or
   * it has not yet reached main, so every copy is in the same
     branch and is edited with it, and nothing outside can go stale.
3. If the block is in `PUSH_AUDIT_BLOCKS`, copy it again into this
   repository's `PUSH-AUDIT.md` and every
   `templates/push-audit/*/PUSH-AUDIT.md`. No criterion reads the
   skeletons, so `EmbeddedSharedBlocksTest` in
   `scripts/tests/test_plan_documents.py` is what fails on a stale copy.
4. Commit. The next consistency-audit run marks every
   repository carrying the old version non-compliant and files
   issues automatically -- no per-repository chasing needed.

Never edit an embedded copy directly; fix the canonical file and
re-copy it.

A canonical block edited *without* a version bump is misattributed
rather than missed: `validate_shared_blocks` compares versions and
wording in an if/elif, so equal versions fall through to the text
comparison and every repository carrying the old wording is told its
copy has drifted, accused of a local edit it never made when the fix
is to pull the canonical file. `ff92357` is the worked example, and
[shakenfist/development#615](https://github.com/shakenfist/development/issues/615)
tracks it.

## Requiring a block in a document

Adding a name to `PUSH_AUDIT_BLOCKS` or `PLAN_TEMPLATE_BLOCKS` in
`scripts/audit/checks/required_blocks.py` is what makes a block compulsory, and
it is the line of such a change with the widest consequence: every
repository not already embedding the block fails the criterion on the
next scheduled run. Guards in `scripts/tests/test_push_audit.py` and
`scripts/tests/test_plan_template.py` hold the rest of the change in
step with it -- the canonical file has to exist, the criterion's
specification page and this README have to name the block, and the
test fixture has to carry it.

The two lists are not symmetrical in that last one. `PlanTemplateTest`
builds its fixture by looping over `PLAN_TEMPLATE_BLOCKS`, so a name
added there needs no fixture change; `PushAuditTest` spells each block
out as a named attribute, so a name added to `PUSH_AUDIT_BLOCKS` fails
`test_the_fixture_covers_every_required_block` until the attribute is
written. That failure is the guard working, and the fixture is what
changes, never the assertion: a block the fixture omits is a block
none of that class's cases exercise.

Enforcement does not bump the version. It changes who is measured, not
what they are measured against, and a bump marks every repository
already carrying the current wording non-compliant over text nobody
has rewritten.

The order inside the branch matters, because this repository is in its
own audit matrix: the canonical file and this repository's own
embedded copy land before the list entry does. Named first, the block
is a requirement `development` does not yet meet, and the branch fails
its own criterion between two of its own commits.

Nothing sweeps the fleet afterwards, unless a plan says it does. The
enforcing change ships the requirement and the scheduled run files one
issue per repository, each closed by a verbatim copy and naming the
file to copy it from; the `standards-alignment` skill covers the fix.
Opening pull requests from the enforcing branch instead would put that
branch's own push audit in the position of auditing nine repositories'
diffs. A plan may sweep rather than wait where the repositories
are already non-compliant on the next run. Each landing must be
audited in its own pull request with the receiving repository's own
`PUSH-AUDIT.md`, against the fetched default branch
(`origin/<default-branch>`), before it merges; where the runbook
carries an `AUDIT_RANGE` variable, set it to that range.

The enforcing branch's own push audit then cites those verdicts
instead of auditing a dozen other repositories' diffs. The checklist
in `plan-push-audit-phase` is not the instrument where the repository
has a runbook: it is written for one that has none, and applies only
where the sweep is itself creating the runbook.

## Blocks required in MERGE-TEMPLATE.md

Two sets of blocks are required in `MERGE-TEMPLATE.md`, the runbook
for merging an external contributor's pull request:
`fork-safe-check`, and the twelve blocks whose names begin
`merge-process-`. The `merge-process` criterion requires all
thirteen of any repository that has ever taken a pull request from a
fork, and `docs/audits/merge-process.md` says what it compares and
who it applies to. Each block is described below, with where its
wording came from and which spelling it took where its sources
disagreed.

A copy of one of these blocks in a plan rather than in that runbook
has only its version checked: `plan-shared-blocks` reads the plans
`docs/plans/index.md` links that are not terminal, ignores markers
inside fences, and never compares the body (see
`docs/audits/plan-shared-blocks.md`).

### `fork-safe-check`

`fork-safe-check` is canonical wording for the four-part test of
whether a check is safe to run unattended on a fork: the tool and
its entry point, and its configuration, come from the base branch;
it reads the branch as data and never imports or executes it; and
it installs no dependency the branch chose.

It has two sources, both pinned. The four conditions and the "base
branch" spelling come from the step 1b brief in phase 1's step plan
in `docs/plans/PLAN-fork-guards.md` (the passage opening "(a) the
tool and its entry point come from the base branch"; line 969 in
this repository on `main` at `82d2220`), and so does the closing
sentence separating a tool's existence from its safety (the passage
opening "Byte-identity carries only half"; lines 1278-1289 there).
The lead-in, the `flake8` / `tox -e flake8` / `mypy` prose and the
`stestr` / `pytest` sentence come from `MERGE-TEMPLATE.md` in
shakenfist/shakenfist, section "What a fork-safe lane may and may
not do" (landed by #5311 as merge commit `baaa74206f`, content at
`5235c88323`; lines 798-822). The `flake8` configuration caveat
(`--isolated` or `--config`, and why) is in neither source: it is
wording this phase wrote, as is the rule below.

Where the copies differ the block takes the portable form. They
differ in three places: conditions 1 and 2 say "come from
`develop`" in `MERGE-TEMPLATE.md` and "come from the base branch"
in `PLAN-fork-guards.md`, and condition 3 is emphasised (*data*)
only in `MERGE-TEMPLATE.md`. The block takes "the base branch", on
the rule *prefer the portable spelling where both copies state a
condition* (new: the phase that wrote this block added it), and the
emphasised *data*. The `MERGE-TEMPLATE.md` sentences about
`skillsaw` and Wave 0 are one repository's and are left out. The
block is deliberately trigger-agnostic: `pull_request` versus
`pull_request_target` is workflow-shaped material that belongs to
the embedding document (`PLAN-merge-process.md`, *Decisions* 3).

`fork-safe-check` is still `v1`.

### The `merge-process-` blocks

These twelve are passages that shakenfist/ryll,
shakenfist/client-python-k3s and shakenfist/shakenfist all carry in
their own `MERGE-TEMPLATE.md`, the runbook for merging an external
contributor's pull request. They are extracted because all three
state the same thing about the process rather than about one
repository's circumstances, and a maintainer who improved one copy
would want the other two changed with it.

| Block | What it carries |
|---|---|
| `merge-process-philosophy` | The six guiding principles, from the lead-in to "update it whenever the situation changes". |
| `merge-process-teachy-level` | The three teaching postures and the instruction to ask once, at the start. |
| `merge-process-state-file-setup` | Copying `REVIEW-STATE-TEMPLATE.md` into the worktree and what goes in it first. |
| `merge-process-wave0-tooling` | Why the deterministic scanners run first, and what makes them unmanipulable. |
| `merge-process-scanner-self-match` | That a branch editing the scanners' own documentation matches their patterns, and what to do about it. |
| `merge-process-injection-brief` | Where the range comes from, the prompt-injection sub-agent's question, and the first three places to look. |
| `merge-process-injection-reporting` | How that sub-agent reports, and that it is itself exposed while reading. |
| `merge-process-triage` | The four finding classes, the bias toward follow-up, and who classifies. |
| `merge-process-followup-plan-sections` | The six sections of the follow-up plan file. |
| `merge-process-fork-ci-approval` | That approving CI on a fork needs Wave 0 and Wave 1 clear first. |
| `merge-process-state-file-moments` | The first four moments the state file must be updated. |
| `merge-process-state-file-habits` | The last two moments, the "How to resume" section, and the low-ceremony rule. |

The wording is shakenfist/shakenfist's, read from `develop` at
`7cb1e31f` (blob `658006c6`) on 2026-12-18. Ryll's copy, read from
`origin/develop` at `1fc362e1` (blob `0140d2ec`), is byte-identical
wherever both carry a passage; client-python-k3s's, at `523dbcc5`
(blob `04798c6c`), is wrapped wider throughout.

One systematic change was made to that wording: every em dash became
` -- `, because no canonical block in this directory uses an em dash
and a block that did would be the only one. That is why
client-python-k3s's punctuation already matches these blocks, while
ryll's and shakenfist's is what has to change: 25 dashes across the
passages a block covers.

All three copies write `develop` where they name a branch, and all
three repositories use it, so the rule above -- *prefer the portable
spelling where both copies state a condition* -- did not decide
these: it is for where the copies disagree. They are split on what
the sentence is doing instead.

The Wave 0 block states a rule, and it takes "the base branch". It
is the same rule `fork-safe-check` states in its conditions 1 and 2,
which that block deliberately words that way and a test pins against
the spelling `develop`; two blocks in this directory stating one
rule two ways would be the defect, and the branch these blocks are
canonical in is `main`. So all three copies change that phrase on
adoption, which is why no adopter column shows it as free.

The prompt-injection brief names no range at all: it takes the one
the operator hands the reviewer, which is neither a placeholder nor
a branch name, so adopting it does not turn on what a repository
calls its default branch. It does presuppose that the embedding
runbook resolves the range and passes it, or a patch file made from
it, to the prompt-injection sub-agent, as `audit-range-rule`'s
fourth bullet requires; a copy whose dispatch step does not leaves
the reviewer nothing it is permitted to read, and cannot adopt v2
unchanged.

Where one copy had added material *inside* a shared sentence or
list item, the block takes the wording the other two share and the
addition becomes prose around the block. One of those is a
judgement rather than a count: `merge-process-state-file-setup`
leaves out client-python-k3s's closing sentence that "`.gitignore`
carries it so that a `git add -A` cannot take it by accident". It is
true of that repository and of shakenfist, and false of ryll, whose
`.gitignore` has no such entry -- so it is a claim about one
repository's files rather than about the process.

Three kinds of shared passage were deliberately left out.

- **Headings, single lines and two- or three-line passages.** The
  document title, `## Step 1: Operator's first-pass read`, `### What
  CI adds, and why it is not a substitute`, `### Known
  alternatives`, the `wave0-scan.sh` invocation, the "Throughout,
  `REVIEW-STATE.md` is updated" sentence, Wave 1's and Wave 2's goal
  sentences, Step 6's "This step is **mandatory** and happens
  **before merge**" sentence and "Also update:" lead-in, the 1b and
  1c reporting fragments, Step 8's CodeQL item
  and "Each scanner was chosen, and is invoked, so that the
  contributor cannot pick what runs or what passes." A block costs
  a three-line header and a blank line, so carrying three lines of
  text in one buys a reader more noise than canon; a renamed
  heading is drift a criterion can see without a block; and the
  last of these would split a paragraph whose remainder names each
  repository's own scanners.
- **Passages a marker cannot wrap.** The process-overview mermaid
  diagram and the Wave 0 check table. The markers are HTML
  comments: inside a fence they are content, and inside a GFM table
  they end it. The seven sub-agent setting tables are left out for a
  different reason -- they agree byte for byte, which is the
  strongest agreement in the document, but each sits under its own
  heading between two repository-specific briefs, so carrying them
  means seven six-line blocks, and a model, effort or isolation
  value is the sort of thing one repository may legitimately tune.
  The management session checklist is left out because every copy
  interleaves its own items with the shared ones, leaving no
  contiguous shared run. The unclear-new-files bullet of the
  injection brief's "Look at:" list is shared, but it follows the
  bullet each copy wrote for itself, so no contiguous block reaches
  it.
- **Passages nobody can yet judge.** Which skill Step 8's
  CI-babysitting item means, the "stop and escalate to the operator"
  sentence that only two copies carry, the diagram node that tracks
  a step title the copies disagree on, and the fetch-and-checkout
  procedure where one copy checks nothing out until the scanners
  have cleared. Each is a decision for the repositories to make
  before there is canonical wording to extract.

Two of the twelve split a bulleted list, because the bullet that
one copy wrote for itself sits in the middle of bullets all three
share: `merge-process-injection-brief` stops before it, and
`merge-process-state-file-moments` and `-habits` sit either side of
it. An embedding document should expect a marker at column 0
between two items to end one list and start another. A copy with
nothing to insert between the two state-file blocks still gains an
end marker, a begin marker and a header paragraph mid-list, so the
adopter column understates those two. The alternative was no block
for either passage.

These blocks presuppose their embedding document: a
`MERGE-TEMPLATE.md` with a process overview and a
`tools/wave0-scan.sh`. "This file" in
`merge-process-scanner-self-match` and "Throughout" in
`merge-process-state-file-setup` mean that document, so a repository
without those cannot adopt them unchanged. They also presuppose its
step numbering: `merge-process-philosophy` cites "(see Step 0)",
`merge-process-state-file-setup` says "Also at Step 0",
`merge-process-teachy-level` routes findings "in Step 5" and cites
"(see Step 0)", and `merge-process-state-file-moments` names Step 0
and the triage decision in Step 5. A runbook that numbers or orders
its steps differently cannot adopt them unchanged either. Finally,
`merge-process-philosophy`, `merge-process-state-file-setup` and
`merge-process-triage` presuppose a `REVIEW-STATE-TEMPLATE.md` at
the repository root and a `docs/plans/` directory, and
`merge-process-philosophy` also names `REVIEW-STATE.md`.
`merge-process-fork-ci-approval` is two lines, which the omission
rule above would leave out; it is a block because its content is a
gate on a privileged act, not prose, and a copy that drifts is one
that stops saying so. "This" in it means the fork section the block
is embedded in, not the block.

All are `v1` except `merge-process-injection-brief`, at `v2`.
