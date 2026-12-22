# Metric naming: a contract, and a criterion that enforces it

## Prompt

Before responding to questions or discussion points in this
document, explore this repository thoroughly. Read the relevant
files and ground your answers in what they actually say. Do not
speculate about the repository when you could read it instead.
Flag any uncertainty explicitly rather than guessing.

There is no application code here. The artifacts are the audit
specifications in `docs/audits/`, the tooling in `scripts/` that
measures them, the templates in `templates/` that the rest of the
fleet copies, and the workflows that run all of it every week
against every Shaken Fist repository.

Consult `AGENTS.md` for the conventions and the invariants that
are not visible in the code, and `ARCHITECTURE.md` for the shape
of the system. `docs/consistency-audits.md` is the reference for
what a run does, how to add a criterion, how to bring a
repository into scope, and how to test a change before it reaches
the fleet -- read it before changing anything under `scripts/` or
`docs/audits/`. `docs/code-review-tracking.md` covers the review
tooling, and `PUSH-AUDIT.md` is the pre-push review runbook that
every plan's final phase runs.

Two things make planning here different from planning in a
repository that holds a product, and both should shape any plan
written from this template:

* **The blast radius is other people's repositories.** The weekly
  workflow files and closes GitHub issues fleet-wide. A change
  that is merely wrong does not produce a red build; it produces
  issues in ten repositories, or silently closes ones that should
  have stayed open. Always pass `--dry-run` when running
  `audit-manage-issues.py` by hand.
* **This repository is in its own audit matrix.** A standard we
  exempt ourselves from is a standard we stop noticing the cost
  of. A change to a criterion is a change we are measured against
  on the next run, so a plan should say how many repositories --
  including this one -- it newly fails.

**In this plan.** This plan is phases 1 and 4 of
[shakenfist/andris](https://github.com/shakenfist/andris)'s
`docs/plans/PLAN-telemetry.md`, both of which land here rather than
there, so they are planned as one piece of work in this repository.
Read that plan before this one; where the two disagree, this one is
later and says so explicitly.

The contract is not this repository's to decide alone. Development
hosts the vocabulary and measures conformance to it; andris and
kerbside decide what the names mean, because a rule written here
without them produces a criterion whose issue nobody can close, and
the fleet then carries it indefinitely.

Every count in Situation was taken from the two trees on 2026-12-23
and is the kind of claim that goes stale. Re-read before trusting one,
and in particular before repeating the correction Situation makes to
`PLAN-telemetry`: if a component acquires a Python exporter, the
argument against matching name literals fleet-wide weakens with it.

<!-- shared-block: plan-file-conventions v3 -->
Plan file conventions (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/plan-file-conventions.md`):

- All planning documents live in `docs/plans/`.
- A phase is planned in detail either in a file of its own or as a
  prose section of the master plan. Both are allowed, and a
  repository that prefers sections says so once, in a paragraph
  above the table in `docs/plans/index.md`, rather than in every
  plan. A phase file is named for its master plan, sits in the same
  directory as it, and appends `-phase-NN-descriptive` before the
  `.md` extension.
- Either way the master plan tracks every phase, in order, in one
  table under its Execution section. `Merged` is last, and the push
  audit is the last row, for the reasons given in
  `plan-push-audit-phase`. The `Plan` column names the phase file,
  so it is present with phase files and absent with sections --
  there is no file to name:

  | Phase | Plan | Status | Merged |
  |-------|------|--------|--------|
  | 1. Schema migration | PLAN-thing-phase-01-schema.md | Not started | |
  | 2. Public API | PLAN-thing-phase-02-api.md | Not started | |
  | 3. Push audit | - | Not started | |

  Or, where the phases are sections and there is no file to name:

  | Phase | Status | Merged |
  |-------|--------|--------|
  | 1. Schema migration | Not started | |
  | 2. Public API | Not started | |
  | 3. Push audit | Not started | |

  A plan that tracks its phases in prose alone, with no table,
  records each landing as the `Merged:` line in that phase's own
  section, which is the form `plan-push-audit-phase` describes.
  Where `plan-phase-landing` says `Merged` cell, that line is the
  cell.

- One commit per logical change, and at minimum one commit per
  phase. Unrelated changes are not batched into a single commit.
  Each commit is self-contained: it builds, passes tests, and has
  a message explaining what changed and why.
<!-- shared-block-end -->

**In this repository.** Plans here keep their phases as sections
inside the master plan rather than as separate phase files, and
the Execution table's `Plan` column is dropped accordingly;
`docs/plans/index.md` says so. The shared convention above is the
fleet default, and a plan large enough to want phase files should
use them rather than argue with the block.

## Situation

Thirty metrics exist in the whole fleet. Every one of them is Rust,
and they live in exactly two files, counted from the trees on
2026-12-23:

* `andris/andris/src/server/metrics.rs` -- eighteen, all `andris_*`,
  registered through four local helpers (`counter`,
  `seconds_counter`, `gauge`, `register`) and a labelled-vector
  helper over `IntCounterVec::new(Opts::new(name, help), &[label])`.
* `kerbside/rust/kerbside-proxy/src/metrics.rs` -- twelve, all
  `kerbside_proxy_*`, registered through `IntCounter::new`,
  `IntCounterVec::new(Opts::new(...))` and a local
  `int_counter_vec(...)`, into a process-wide `Registry` held in a
  `LazyLock`.

Two things that `PLAN-telemetry` assumed are false.

**Ryll has no metrics at all.** No `ryll_*` literal, no `prometheus`
dependency, nothing in its documentation. Its instrumentation is
cadence probes, the flight recorder and the control socket's `stats`,
none of which is a Prometheus exposition. Ryll is out of scope, and
the criterion has to report that rather than fail it.

**Kerbside's Python control plane has no metrics either.** A prefix
regex over its Python finds fifteen `kerbside_*` literals and every
one is a false positive: `kerbside_admin` is a JWT claim
(`kerbside/api.py:395`), and `kerbside_ready`, `kerbside_sources` and
the rest are Ansible variables. Zero true positives.

So `PLAN-telemetry`'s phase 4 is wrong where it says the criterion
must span Rust and Python and must therefore match name literals
against a grammar. There is no Python to span, and over that tree a
prefix regex is not merely weak but actively harmful. Correcting it
makes the check stronger than the plan promised, which is the rare
direction for a correction to run in.

Three concepts are measured twice under different names, and these
are the whole of the overlap:

* Bytes on the wire: `andris_channel_bytes_total{channel}` against
  `kerbside_proxy_bytes_relayed_total`.
* Live sessions: `andris_sessions_live` against
  `kerbside_proxy_active_connections`.
* Ack-window stalling. Kerbside has five `ack_window_*` metrics,
  labelled by channel, among them `stalled_seconds_total` and
  `stalls_total`. Andris measures `window_wait` and `budget_wait`
  separately, each as a count and a millisecond total, and that split
  is deliberate: it is how a reader tells which gate paced the link.
  Andris exports neither -- they reach a log line only.

One trap is already in the tree. `kerbside/rust/kerbside-proxy/`
`src/transcode/mod.rs:337` names `kerbside_proxy_bytes_relayed_total`
inside a doc comment, so a scanner that reads comments counts it as a
definition. The existing text helpers mask the wrong thing for this
job: `scripts/audit/text/python_source.py` offers
`mask_comments_and_strings` because the Python checks match code,
while this check matches string literals and so needs comments masked
and strings kept. There is no Rust masker in `scripts/audit/text/` at
all -- the directory holds markdown, patterns, pre-commit, Python
source, release jobs, shared blocks and workflows.

This repository has nothing about metrics today: no criterion in
`scripts/audit/registry.py`, no page in `docs/audits/`, no helper
anywhere under `scripts/`. Grep for `metric` across `scripts/audit/`
returns nothing.

Andris has already reasoned out one rule the contract would otherwise
have to invent. `andris/docs/running.md` records that no metric is
labelled by session, because a session id is random and a desktop sees
many, so a label of one would grow the series set without bound; and
that the endpoint names no secret -- no ticket, no clipboard text, no
pixels, not even a session id. The contract records that reasoning
rather than re-deriving it.

## Mission and problem statement

Give the fleet's Prometheus metric names a written contract, and a
criterion that measures conformance to it, so that a reader holding
andris's exposition beside kerbside's can tell which numbers are the
same number. The contract is the deliverable; the criterion exists to
stop it decaying into a page nobody reads.

It covers metric names and their labels: the prefix a component's
names sit under, the unit suffix a name carries, the label names and
their value sets, which concepts are named once rather than twice, and
that process cost uses the standard `process_*` namespace. It records,
rather than re-derives, andris's rule that session identity is never a
label.

It does not cover what is measured, where the exposition is served or
who is allowed to scrape it; those are each component's to decide.
It does not cover ryll, which has no metrics. It does not cover
client-side quality of experience, which nothing measures today and
which `PLAN-telemetry` leaves to the client. Whether it covers the
field names of the per-session record that `PLAN-telemetry`'s phase 2
adds is open question 3, and the default is no.

**Blast radius.** The criterion is `not_applicable` to every audited
repository that defines no metric, which on today's trees is all of
them but two. It applies to andris and kerbside, and it fails both on
the day it lands unless the renames land first -- open question 1.
This repository defines no metric and is not failed by its own
criterion, which is the uncomfortable case the template warns about:
a standard we are not measured against is one we stop noticing the
cost of. Phase 3 says so on the specification page rather than
leaving it to be discovered.

## Open questions

1. **Does the criterion land failing, or after the renames?**
   Landing it first files issues against repositories that have not
   yet agreed to the rule; landing it last leaves the contract
   unenforced for however long the renames take. *Default: land it
   failing.* That is what the fleet does, the audit's own issues are
   how a sweep gets driven, and `consistency-fix` is the tool that
   closes them. Phase 4 then exists to be driven rather than to be
   remembered.

2. **Is renaming a metric a breaking change we accept?** No consumer
   of either exposition has been found: no dashboard, no recording
   rule, no scrape config in any repository in the fleet. If that is
   right, this is the cheapest moment a rename will ever have.
   *Default: accept the break, state the grep that looked, and
   rename freely.* If a dashboard does exist somewhere, the contract
   needs a deprecation path and this plan is substantially bigger.

3. **Does the contract govern the structured session record's field
   names too?** `PLAN-telemetry`'s phase 2 adds a per-session record
   whose fields are the same vocabulary in a different namespace.
   *Default: no -- the contract governs the exposition only, and
   requires the record to draw its field names from the same stems
   without being audited for it.* Decide before andris's phase 2 is
   planned, not after: a record built against no rule is a second
   vocabulary, and the point of this plan is that there is one.

4. **Is a weekly fleet criterion proportionate to thirty metrics in
   two files?** Honestly, not yet. *Default: build it anyway*, on
   two grounds: it holds as ryll and later components gain exports,
   and the audit is where the fleet's conventions are already kept,
   so a convention kept anywhere else is one with no home. Phase 3
   makes that argument on the specification page explicitly rather
   than leaving it implied, because a criterion whose
   proportionality is never argued is one that gets deleted in a
   year by somebody who cannot see why it was added.

5. **Where is the contract canonical, and who requires the copy?**
   *Default: a shared block, `templates/shared-blocks/`*
   *`metric-naming.md`, embedded in each component's metrics
   documentation, with the `metric-naming` criterion itself
   requiring the block rather than extending `push-audit`'s or
   `plan-template`'s list.* A block is only kept fresh if some check
   requires it in a named file (`templates/shared-blocks/README.md`
   lists which check requires which block, file by file), and a
   criterion that already reads the component's metrics
   documentation is the natural place to ask. The host file has to
   be named per component: andris's is `docs/running.md`, which
   already carries the reasoning; kerbside's is not yet identified
   and phase 1 picks it. The alternative -- a page here that the
   components link to -- is less work and leaves each component's
   own operator documentation silent about the rule it is held to.

## Execution

Phases are sections of this file rather than separate phase files,
per the convention above. Phase 1 is a review point and produces
prose; phases 2 and 3 are the code; phase 4 lands in two other
repositories and is driven by the issues phase 3's first run files.

| Phase | Status | Merged |
|-------|--------|--------|
| 1. The naming contract | Not started | |
| 2. A Rust comment masker | Not started | |
| 3. The `metric-naming` criterion | Not started | |
| 4. Adoption in andris and kerbside | Not started | |
| 5. Push audit | Not started | |

### 1. The naming contract

Planned at high effort. This phase is argument, and it produces
documentation rather than code. No metric is renamed here: the
renames the contract implies are counted in phase 4's list.

**What it produces.**

* `templates/shared-blocks/metric-naming.md` at v1, the normative
  rule. The mechanical constraints on a block file are asserted by
  `CanonicalSharedBlocksTest` in
  `scripts/tests/test_plan_documents.py`: one block whose name
  matches the filename, prose wrapped at 70 columns with table rows
  exempt, ` -- ` rather than an em dash, and the do-not-edit notice
  naming its own path followed by a blank line. Nothing requires a
  block to have a consumer, so the block lands here and phase 3 is
  what requires it anywhere.
* A recorded decision, with its reasoning, for each of the three
  collisions, in this section.
* The host file in each component, named here and edited in phase 4:
  andris's `docs/running.md`, whose Prometheus metrics section
  already carries the table and the no-session-label reasoning, and
  kerbside's `docs/configuration.md`, whose logging and monitoring
  section lists every `kerbside_proxy_*` name in prose.
* The reserved-stem list. Phase 3's check asserts that a name is not
  a differently-spelled variant of a reserved stem, and reads this
  list to do it; left implicit here, phase 3 invents it.

Agreeing the contract with andris and kerbside has no third party in
it -- all three repositories are ours. It means a decision recorded
here and the matching rename accepted in those repositories, which is
phase 4 rather than a consultation.

**Ack-window stalling.** Kerbside follows spice-server's window from
the wire and cannot see which gate paced anything. Andris knows, and
splits `window_wait` from `budget_wait` because which gate paced the
link is the number's value. The contract declares them not the same
measurement and renames neither: kerbside keeps
`kerbside_proxy_ack_window_stalls_total{channel}` as a figure
observed from outside, andris exports its two waits under their own
stems, and the contract says in writing that a reader must not add
them. A contract has to be able to say that two things differ;
settling this one by alignment would be the point at which it became
a style guide.

**Live sessions.** A semantic collision rather than a naming one, and
the measurement is wrong in kerbside today.
`kerbside_proxy_active_connections` is incremented once per accepted
stream, in `handle_connection` (`rust/kerbside-proxy/src/`
`session.rs:166`), and SPICE opens a connection per channel, so a
four-channel client is one `andris_sessions_live` and about four of
these. Its help string says "Secure SPICE sessions currently being
relayed", which is not what it counts. The contract reserves
`sessions_live` for sessions, leaves a gauge of connections named for
connections, and the help-string fix goes in phase 4's list.

**Bytes on the wire.** `andris_channel_bytes_total{channel}` against
`kerbside_proxy_bytes_relayed_total{direction}`. Both are bytes on
the SPICE wire, and where either carries a channel label its values
are already the lowercase SPICE channel names, so the two trees
agree on that vocabulary without having been asked to. One stem,
`bytes_total`, with `channel` and `direction` as labels a component
adds where it has the dimension: andris writes in one direction,
kerbside relays in two.

**What else the block settles.** The per-component prefix and the
registry of prefixes; the unit suffixes (`_total`, `_seconds_total`,
`_bytes`, and no suffix on a gauge of a count); label names and
their value sets; that process cost uses the standard `process_*`
namespace, which andris violates twice today
(`andris_process_cpu_seconds_total` and
`andris_process_resident_memory_bytes`); and that session identity is
never a label in any component, which `andris/docs/running.md` has
already reasoned out and the contract records rather than
re-derives.

| Step | Effort | Model | Isolation | Brief for sub-agent |
|------|--------|-------|-----------|---------------------|
| 1a | high | opus | none | Write the ack-window and live-sessions reasoning of this section against the sources: `kerbside/docs/performance/ack-window.md`, `kerbside/rust/kerbside-proxy/src/metrics.rs:175-200` and `session.rs:166`, andris's `StatsSnapshot` waits in `andris/src/server/stats.rs`, and the "Three of the summary's figures are deliberately absent" paragraph in `andris/docs/running.md`. The decisions are taken; the step is to ground them or report that a source says otherwise |
| 1b | medium | sonnet | none | The reserved-stem list and the bytes decision: enumerate every stem the contract reserves, each with the component that defines it today, from the two metrics modules |
| 1c | medium | sonnet | none | Write `templates/shared-blocks/metric-naming.md`, mirroring `comment-proportion.md`'s shape, to the four mechanical constraints above and the decisions this section records |
| 1d | low | haiku | none | Add the block to the inventory in `templates/shared-blocks/README.md` as one no check requires yet, naming phase 3 as what will require it |

**Definition of done.** `pre-commit run --all-files` passes, which
is what runs `CanonicalSharedBlocksTest`. The block states what
phase 3 implements without phase 3 having to decide anything. Every
rename the contract implies is listed in phase 4 and counted: on
today's trees that is andris's two `process_*` metrics, kerbside's
help string, and whatever the bytes decision costs.

**The risk.** The way this phase fails is by producing a style
guide: a page that sounds normative, implies both components mean
the same thing by the same name, and is never held to a case where
they do not. Ack-window stalling is the case, which is why it is the
first step rather than the last.

### 2. A Rust comment masker

`scripts/audit/text/rust_source.py`, with tests in
`scripts/tests/test_rust_source.py` following
`test_python_source.py`'s shape. It masks `//`, `///`, `//!` and
`/* */` -- the block form nests in Rust, so the masker counts depth
rather than searching for the first `*/` -- and keeps string
literals, including raw strings (`r"..."`, `r#"..."#` with any
number of hashes) and byte strings. Masking preserves offsets, as
`python_source.mask_source` does, so a finding can still cite a line
number.

It is written and tested before the check that depends on it,
because it is the only real code risk in this plan, and its fixtures
include the shape already in the tree: a doc comment naming a metric
(`kerbside/rust/kerbside-proxy/src/transcode/mod.rs:337`), which a
scanner that reads comments counts as a definition.

### 3. The `metric-naming` criterion

A new family, `scripts/audit/checks/metrics.py`, and all six of a
criterion's files plus the three frozen tables in
`scripts/tests/test_metadata.py`. `ConsoleLogging`
(`scripts/audit/checks/packaging.py:1917`) is the model to copy, and
not only for structure: it distinguishes "no entry points declared"
from "declared, none found in this checkout" and skips with the
accurate one. The equivalent here is "no metrics module" against "a
metrics module that could not be read", and reporting the second as
the first is a clean bill of health for a file nobody opened.

Four decisions the phase plan takes:

* **How the metrics module is found.** By the index rather than by a
  declaration: `require_tracked_paths(repo.path, '*metrics.rs')`,
  which raises `ToolFailure` -- and so reports `error` -- where git
  cannot answer, rather than reporting a pass for a repository
  nobody listed. A repository with no match and no constructor use
  anywhere is `not_applicable`, which is how ryll is skipped rather
  than failed.
* **What a name is matched in.** String literals, in the metrics
  module, at the `prometheus` constructors: `IntCounter::new`,
  `IntCounterVec::new`, `IntGauge::new`, `Counter::new` and
  `Opts::new`, plus each repository's local wrappers (andris's
  `counter`, `seconds_counter`, `gauge`; kerbside's
  `int_counter_vec`). Not by a prefix regex over the tree, for the
  reason Situation gives.
* **What a definition outside the module costs.** A constructor
  called from any other tracked `*.rs` is a finding in its own
  right, because the whole check rests on the module being the one
  place names are defined. This is the check's weakest assumption
  and the one worth measuring directly.
* **Which text view each match reads.** Names are read from the
  masked-comments view the previous phase provides; the
  `audit-ok: metric-naming` exemption marker is read from the
  comments, so the two views are both needed and must not be
  confused. The Python checks make the same distinction in the
  opposite direction.

The specification page says what the criterion cannot assert. It can
assert that a name sits under the agreed prefix, carries a legal
unit suffix, matches the grammar, is defined in the metrics module,
and is not a differently-spelled variant of a reserved stem. It
cannot assert that two repositories mean the same thing by the same
name; only review can. A page implying coverage it lacks is worse
than no page.

The phase states, before it lands, how many repositories it newly
fails and which, and -- per open question 4 -- argues on the page
why a weekly fleet criterion is proportionate to two files.

### 4. Adoption in andris and kerbside

The renames, and the shared block's copy, land in those
repositories as their own pull requests, each recorded here as
`<repo> <sha> (#pr)` and audited against that repository's default
branch as part of the pull request that lands it, per
`plan-push-audit-phase`. The driver is the consistency issue the
first scheduled run after phase 3 files in each, closed through
`consistency-fix`, rather than a sweep somebody has to remember.

Andris's `docs/plans/PLAN-telemetry.md` is amended in the same work:
its phase 4 states the Rust-and-Python premise this plan disproves,
and a merged plan carrying a premise we have since measured as false
is how the next reader gets it wrong.

### 5. Push audit

`PUSH-AUDIT.md` over the accumulated diff of every phase, with
`AUDIT_RANGE` set from the `Merged` column, as the shared block
above requires. Phase 4's landings in andris and kerbside cite those
repositories' own audits rather than being re-audited here.

<!-- shared-block: plan-status-vocabulary v1 -->
Plan status vocabulary (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/plan-status-vocabulary.md`):

A status cell -- in the master plan's own Execution phase table, and
in the row `docs/plans/index.md` carries for the plan -- holds
exactly one of these terms and nothing else:

- `Proposed` -- written down as a concept, not yet scheduled.
- `Not started` -- scheduled, but no work has begun.
- `In progress` -- work has begun and has not finished.
- `Blocked` -- cannot proceed until something outside the plan
  changes. Say what, in the plan.
- `Complete` -- the work is done.
- `Abandoned` -- deliberately dropped without being done.
- `Superseded` -- replaced by another plan, which the plan names.

The term is the whole cell. No dates, no phase arithmetic, no
parenthetical qualifiers, no summary of what happened: a status is
read to decide whether a plan still wants attention, and prose in
that column has repeatedly grown until it could no longer be read
either by a person scanning the table or by tooling. Detail belongs
in the plan file, and a one-line summary belongs in the index's own
Intent column.

Matching is case-insensitive, so `In Progress` is accepted, but the
spelling above is the one to write.
<!-- shared-block-end -->

**In this repository.** The same term is written twice: once in
this plan's own phase table, and once in the row the plan carries
in `docs/plans/index.md`. The index row is the whole-plan status,
so it only reaches `Complete` once every phase has been
completed, abandoned or superseded. The `plan-index` criterion
reads that table, and this repository is inside its own audit
matrix, so a status that drifts out of the vocabulary fails our
own tooling before it fails anybody else's.

<!-- shared-block: plan-push-audit-phase v5 -->
Push audit phase (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/plan-push-audit-phase.md`):

- Every master plan ends with a phase that runs the repository's
  `PUSH-AUDIT.md` over the whole plan's work. It is the last row of
  the Execution table and it is not optional. The rule binds every
  plan that carries the phase, which is decidable from the plan file
  alone: a plan that is already `Complete`, `Abandoned` or
  `Superseded` and does not carry the phase is not reopened to
  acquire one, and a plan that has the phase runs it even if it
  reaches `Complete` before the phase does.
- That phase audits the accumulated diff of every phase in the plan
  against the default branch, not the diff of the last phase alone.
  Auditing one phase at a time would miss what the phases did to
  each other -- the duplicated helper that only exists once phases
  three and six have both landed, the doc page that phase two made
  wrong and phase five never revisited.
- Once the plan's phases have merged, a diff against the default
  branch is empty and would read as a clean audit. The range is not
  reliably derivable after the fact either: unrelated work lands on
  the default branch between phases, so anything anchored on "since
  the plan file appeared" is far too wide. It has to be recorded. As
  each phase lands, what put it on the default branch goes into the
  plan: the merge commit of its pull request, whose diff against its
  first parent is the whole of what landed, or -- where the phase
  landed directly -- every commit of the phase, or its `first..last`
  range. A single commit is only ever enough when it is a merge
  commit. `first..last` is the label, not the range to diff: `A..B`
  excludes `A`, so a direct landing is read as `<first>^..<last>`.
  Drop the caret and the first commit of the phase falls out of the
  diff silently, which is where a version bump or a column addition
  tends to live.
- Where the Execution phases are a table, that record is a `Merged`
  column, added last so that a row which omits it still reaches
  `Status`; where they are prose sections it is a `Merged:` line in
  the phase's own section. The `Status` column keeps its single
  vocabulary term and nothing else (see `plan-status-vocabulary`).
  A phase that landed in another repository records `<repo> <sha>
  (#pr)` and is audited against that repository's default branch, as
  part of the pull request that lands it; the plan's own push-audit
  phase cites that audit rather than re-running it.
- Phases that landed before the plan started recording them are
  reconstructed rather than left blank. Recover what you can from
  `gh pr list --state merged` and `git rev-list --first-parent`, and
  say in the plan that the range was reconstructed. Do not trust a
  path-filtered `git log` on its own: it lists the commits that
  touched a path without saying which arrived directly and which
  arrived inside a pull request, and recording a commit that came in
  under a merge audits one commit of that pull request rather than
  the pull request. A reconstructed record may be a summary table in
  the audit phase's own section rather than a column or a line in
  the Execution table, which keeps retrospective archaeology out of
  a table that tracks live status. Where a phase accreted over
  months of unrelated commits and no range is recoverable, say that
  instead and name the paths the audit read -- an audit that says
  what it could not scope is a result; one that silently audits
  nothing is not.
- Findings land as their own pull request against the default
  branch, and the plan is not complete until they are resolved or
  explicitly declined in writing. A finding that is declined says
  why, in the plan, where the next reader will find it.
- Where the audit finds nothing, record that in the plan in one
  sentence. It is a real result, and a run of them is the evidence
  for making the phase conditional rather than mandatory.
- A repository with no `PUSH-AUDIT.md` still carries the phase, and
  the phase says that the runbook does not exist yet and what was
  done instead. Silently omitting it is what let the audit go
  untriggered for as long as it did. What is done instead is at
  least the checklist below, applied to the recorded ranges: it is
  a floor, not a substitute for a runbook, and a plan adds the
  questions its own repository's blast radius raises. Each item
  gets a verdict, or a sentence saying why it does not apply.
  Do not borrow another repository's runbook instead: a runbook is
  written for one repository's blast radius.
  1. Every recorded landing takes one of the forms above: a merge
     commit with two parents, whose diff is read against its first
     parent; every commit of a direct landing, or its `first..last`
     range read as `<first>^..<last>`; a landing in another
     repository, whose own audit is cited; or a statement that no
     range is recoverable, naming the paths the audit read.
  2. Anything the diff added that runs unattended -- cron, a timer,
     a scheduled workflow, a self-update -- reports its own failure
     somewhere a human sees, or is named as not doing so.
  3. No secret or token entered any repository, and no private
     hostname or IP address entered a repository more public than
     the one it came from.
  4. Anything the diff removed or renamed has no consumer left,
     checked by grep across every repository that could consume it
     rather than by assumption, with the greps stated.
  5. Where the repository publishes something -- an image, a
     release, a package -- a broken change fails closed: one that
     publishes nothing is recoverable, one that publishes something
     wrong is not.
<!-- shared-block-end -->

**In this repository.** `PUSH-AUDIT.md` exists at the repository
root and is referenced from `AGENTS.md`, so the final phase runs
it rather than explaining its absence. Every diff command in it
takes its range from `AUDIT_RANGE`, written
`"${AUDIT_RANGE:-origin/main...HEAD}"` so that an unset variable
diffs `origin/main...HEAD` rather than the working tree, which on
a clean checkout is empty and passes every check over nothing.
Work that has already landed sets `AUDIT_RANGE` explicitly; the
runbook says what to set it to for each shape of landing, and
requires a `git fetch origin` first, because `origin/main` is
itself a cached ref.

<!-- shared-block: plan-phase-landing v2 -->
Phase landing (shared block; do not edit -- the canonical copy
lives in shakenfist/development at
`templates/shared-blocks/plan-phase-landing.md`):

A plan's status and a repository's review state both live in files
that every branch would otherwise rewrite. Left alone, that turns
each of them into a merge-conflict hot spot, and it spends a pull
request and a full CI run on a change that is entirely prose.
Three rules keep them out of the way.

- **A phase is closed out in the first commit of the next phase,
  not in a pull request of its own.** By the time the next phase
  branches, the previous one has merged, so its merge commit is
  known and its `Merged` cell can record the thing the push-audit
  phase actually needs. This is the only ordering that works: a
  phase cannot record its own merge commit, and a separate
  close-out pull request buys that record at the price of a round
  trip. The close-out sets the finished phase's `Status` and
  `Merged` cells and the plan's row in `docs/plans/index.md`, and
  it is committed before the next phase's own work, so that the
  branch never claims the plan is further along than the default
  branch is.

- **The last phase closes itself out.** The push-audit phase is
  the last row of every plan, so no next phase will carry its
  close-out. Where the audit raises findings, the plan is not
  complete until they are resolved or declined. The test for who
  carries the cell is whether a pull request lands *after* the
  audit phase's own: that one is the carrier, and it can record
  the audit phase's merge commit, which by then is known.

  Two orderings leave no carrier, and neither is worth a
  follow-up pull request opened for the sake of one cell. Where
  the audit finds nothing, nothing follows the audit phase. Where
  the audit raised findings but their pull requests landed while
  the audit phase was still in review, nothing follows it either
  -- and that is the common ordering rather than the exception,
  because an audit phase that runs more than one review round is
  most of them, and a finding is usually fixed as soon as it is
  found. In both the phase sets its own `Status`, and the plan's
  index row, to `Complete` in its own pull request and records no
  `Merged` cell; where the findings landed first it names their
  pull requests in the row instead, so what the audit produced is
  still reachable from the table. The push-audit row is the only
  row permitted to omit the cell. The column exists so that the
  push-audit phase can reconstruct what to audit; the audit phase
  is last, so nothing ever reads its own row.

- **`REVIEWS.md` is not pruned or regenerated in a pull request
  that changes code or documentation.** Editing a reviewed file
  stales its mark, and adding or removing an in-scope file moves
  the header count, but neither is the landing pull request's
  business. `prune` regenerates the file whether or not it dropped
  anything, so the `prune-reviews` workflow heals both on the next
  push to the default branch. Pruning from a branch is also wrong
  more often than it is right, though not for the reason it first
  appears: `prune` compares each stamp against `HEAD`, which on a
  branch is the branch tip, so it drops the marks for the files the
  pull request itself touched while keeping marks the default
  branch has already pruned. Committing that state merges a review
  file computed from a stale tree, and can resurrect marks
  `prune-reviews` has already removed. Accumulated staleness is
  reported by the `review-coverage` audit, which recomputes
  coverage against `HEAD` and raises an issue once the backlog is
  worth a review session.

  **A review session is the exception**, and it is not optional
  tidiness: `stamp` regenerates `REVIEWS.md` as well as writing the
  marks, and the rows, the sidecars and the marks are committed
  together (see `docs/code-review-tracking.md`). Where a repository
  requires a pull request to reach its default branch, that is how
  a review session lands, so "not in a pull request" is about the
  kind of change, not the mechanism.

These rules assume phases land one after another. Where two phase
branches are open at once, each closes out only the phase it
directly follows.
<!-- shared-block-end -->

**In this repository.** The plan index is `docs/plans/index.md`.
`review-tracking-tests` deliberately does not assert the `REVIEWS.md`
header count, so a phase that adds or removes an in-scope file needs
no regeneration commit; `prune-reviews` corrects the count on the
next push to main.

## Agent guidance

### Execution model

<!-- shared-block: subagent-execution-model v1 -->
Sub-agent execution model (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/subagent-execution-model.md`):

All implementation work is done by sub-agents, never in the
management session. The management session is reserved for
planning, review, and decision-making. This keeps the management
context lean and avoids drowning it in implementation diffs.

The workflow is:

1. **Plan** at high effort in the management session.
2. **Spawn a sub-agent** for each implementation step with the
   brief from the plan, at the recommended effort level and model.
3. **Review** the sub-agent's output in the management session.
   Check the actual files -- the sub-agent's summary describes
   what it intended, not necessarily what it did.
4. **Fix or retry** if the output is wrong. Diagnose whether the
   brief was insufficient (improve it) or the model was too light
   (upgrade it), then re-run.
5. **Commit** once the management session is satisfied.

This applies to all steps, including high-effort ones. If a
sub-agent cannot succeed even with a detailed brief and the right
model, that is a signal the brief needs improving, not that the
management session should do the implementation itself.

Use `isolation: "worktree"` for sub-agents when the change is
risky or experimental; the worktree is discarded if the output is
unsatisfactory. For safe, well-understood changes, sub-agents can
work directly in the main tree.
<!-- shared-block-end -->

### Planning effort

<!-- shared-block: plan-planning-effort v1 -->
Planning effort (shared block; do not edit -- the canonical copy
lives in shakenfist/development at
`templates/shared-blocks/plan-planning-effort.md`):

The master plan itself is always created at **high effort** -- it
requires broad codebase understanding, cross-referencing several
source files, and judgment calls about scope and sequencing.

Each phase plan states the recommended effort level for planning
that phase. Phases that turn on design decisions, cross-component
coordination, protocol changes, or subtle correctness questions
should be planned at high effort. Phases that are mechanical, or
that follow a pattern already established elsewhere in the
codebase, can be planned at medium effort.
<!-- shared-block-end -->

**In this repository.** High effort is anything that changes what
a criterion means, anything that touches the scheduler in
`audit-check.py`, and anything that reaches
`audit-manage-issues.py` -- those decide what the fleet is held
to and what lands in other people's issue trackers. Medium effort
covers adding a criterion that follows the shape of an existing
one, a documentation sweep, or a template change with a worked
example already in the tree.

### Step-level guidance

<!-- shared-block: subagent-step-guidance v1 -->
Sub-agent step guidance (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/subagent-step-guidance.md`):

Each phase plan includes a table like this:

| Step | Effort | Model | Isolation | Brief for sub-agent |
|------|--------|-------|-----------|---------------------|
| 1a | medium | sonnet | none | One-sentence summary of what to do and which files to touch |
| 1b | high | opus | worktree | Why this needs high effort: requires understanding X to do Y |

**Effort levels**, from cheapest to most thorough:

- **low** -- Purely mechanical changes: rename, reformat, add a
  log line, regenerate generated code. The brief is a complete
  instruction.
- **medium** -- The plan provides enough context to follow a clear
  brief. The sub-agent may read a few files, but the approach is
  already decided.
- **high** -- Requires reading several files, making judgment
  calls, or understanding non-obvious invariants. The sub-agent
  needs to think about edge cases.
- **xhigh** -- The setting for hard coding and agentic steps:
  long-horizon changes, or steps where the sub-agent must both
  research and implement.
- **max** -- Correctness matters more than cost. Expect
  diminishing returns and occasional overthinking; reserve it for
  steps where a wrong answer would be expensive to detect.

**Brief for sub-agent:** this is the key field. Write it as if
briefing a colleague who has never seen the codebase. Include what
to change, which files to touch, what patterns to follow, and any
non-obvious constraints.

A good brief front-loads the research the planner already did, so
the implementing agent does not repeat it. Instead of "add storage
functions for the new object", name the functions to add, the file
they belong in, the existing equivalent to mirror (with line
numbers), and any registration the change also needs.

The better the brief, the lower the effort level needed and the
lighter the model that can succeed.
<!-- shared-block-end -->

**In this repository.** A worked brief: instead of "add a check
that plans are indexed", write "add a `PlanIndex` class to
`scripts/audit/checks/plans.py` declaring the id `plan-index`, its
`spec` and its `issue_title` as class attributes and implementing
`run(repo)`, register the instance in `CHECKS` in
`scripts/audit/registry.py` beside the other plan checks, write
`docs/audits/plan-index.md` following the structure in
`docs/audits/README.md` and linking to `compliance.md#plan-index`,
add the file to `docs/audits/README.md`, add its lines to
`FROZEN_METADATA`, `FROZEN_ISSUE_TITLES` and
`FROZEN_CHECK_ORDER` in `scripts/tests/test_metadata.py`, and
add tests to `scripts/tests/test_plans.py` covering pass, fail and
not-applicable." A brief that names five of the criterion's six
files is the characteristic defect here, and the frozen tables are
the one most often left out.

A check that does not apply reports
`not_applicable` with a reason rather than being omitted, because
an omitted check renders as `unknown`.

### Model choice

<!-- shared-block: subagent-model-roster v1 -->
Sub-agent model roster (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/subagent-model-roster.md`):

The planner recommends which model is best suited to each step.
This is a judgment call, not a rigid rule -- the right model
depends on what the step requires, not on whether it is "planning"
or "implementation". The models available to sub-agents are:

- **fable** -- The most capable model available, for the hardest
  reasoning and the longest-horizon work: multi-step changes a
  single sub-agent must carry end to end, or steps whose
  correctness depends on holding a whole subsystem in mind at
  once. It costs materially more than opus, so reserve it for
  steps that have already defeated opus or are expected to.
- **opus** -- The default for steps needing deep reasoning,
  architectural understanding, subtle correctness judgment
  (locking, state machines, migrations), or intricate
  implementation that would be costly to debug if it were wrong.
- **sonnet** -- A good default for well-briefed implementation
  work. Faster and cheaper than opus, and effective when the plan
  front-loads the research and the brief leaves no broad judgment
  calls to make.
- **haiku** -- Suitable for purely mechanical tasks:
  search-and-replace, regenerating generated code, adding log
  lines, running commands. The brief must be a near-complete
  instruction.

Model choice interacts with effort level and brief quality. A
detailed brief compensates for a lighter model -- sonnet at medium
effort with a thorough brief often matches opus at medium effort
with a vague brief. The planner's job is to write briefs good
enough that the recommended model can succeed.

The model also determines the context window: fable, opus and
sonnet have 1M tokens, haiku has 200K. A step that must hold many
files in context at once may need one of the larger-context models
for that reason alone, even when the reasoning itself is
straightforward.

**When in doubt, skew to the more capable model.** Saving money
only matters if the outcome is still acceptable. A failed or
low-quality implementation wastes more time -- and therefore more
money -- than the heavier model would have cost. Recommend a
lighter model only when you are confident the brief is detailed
enough for it to succeed.
<!-- shared-block-end -->

**In this repository.** The project-specific checks referred to
above are:

- [ ] `pre-commit run --all-files` passes. It runs actionlint,
      shellcheck, flake8, skillsaw and all five test suites, and
      `ci.yml` runs the same command on every pull request.
- [ ] `python3 scripts/audit-check.py --repo-path . --repo-name
      development` still reports what it reported before the
      change, or the plan says why the verdict moved.
- [ ] If the change touches issue filing, it was exercised with
      `--dry-run` only.

### Management session review checklist

<!-- shared-block: plan-review-checklist v1 -->
Management session review checklist (shared block; do not edit --
the canonical copy lives in shakenfist/development at
`templates/shared-blocks/plan-review-checklist.md`):

After a sub-agent completes, the management session verifies:

- [ ] The files that were supposed to change actually changed --
      read them, do not trust the summary.
- [ ] No unrelated files were modified.
- [ ] The changes match the intent of the brief: not merely
      syntactically correct, but semantically right.
- [ ] The project's own pre-merge checks pass, including any
      generated code that has to be regenerated and committed
      (see the project-specific checks below).
- [ ] The commit message follows project conventions, including
      the `Co-Authored-By` line recording model, context window,
      and effort level.
<!-- shared-block-end -->

## Administration and logistics

### Success criteria

We will know when this plan has been successfully implemented
because the following statements will be true:

* A reader holding andris's exposition beside kerbside's can tell
  from the contract which numbers are the same number, and where two
  names cover concepts that are not the same the contract says so
  rather than leaving the reader to assume.
* Each of the three collisions -- bytes on the wire, live sessions,
  ack-window stalling -- has a decision recorded in this plan, with
  its reasoning.
* The contract is embedded in each component's metrics
  documentation as a shared block, and its freshness is audited
  rather than trusted.
* The criterion reports `not_applicable`, not `fail`, for ryll and
  for every other audited repository that defines no metric, and no
  run has filed an issue against one.
* No name is matched by a prefix regex over a tree that defines no
  metrics: the fifteen `kerbside_*` false positives in kerbside's
  Python are not reported, and a test asserts it.
* A metric named in a doc comment is not counted as a definition,
  asserted with the shape at
  `kerbside/rust/kerbside-proxy/src/transcode/mod.rs:337` as a
  fixture rather than with a synthetic one.
* The criterion reports `error`, not a pass, where git cannot list
  the index, and distinguishes a repository with no metrics module
  from one whose metrics module could not be read.
* Andris's `PLAN-telemetry.md` no longer states the Rust-and-Python
  premise that this plan measured as false.
* `pre-commit run --all-files` passes.
* `scripts/audit-check.py` run against this repository reports no
  new failures, or the plan states which verdicts moved and why.
* Any new or changed criterion has all six of its files in step,
  in the order *Adding a criterion* in
  `docs/consistency-audits.md` lists them -- that page is the one
  list, and this is a restatement of it: the `Check` subclass in
  `scripts/audit/checks/<family>.py`, its registration in `CHECKS`
  in `scripts/audit/registry.py`, its tests in
  `scripts/tests/test_<family>.py`, the specification
  `docs/audits/<check-id>.md`, its row in
  `docs/audits/README.md`, and its frozen lines in
  `FROZEN_METADATA`, `FROZEN_ISSUE_TITLES` and
  `FROZEN_CHECK_ORDER` in `scripts/tests/test_metadata.py` --
  plus a `FROZEN_COLUMN_NAMES` line where a spec page carries
  more than one check. `AUDIT_METADATA`, `ISSUE_TITLES` and
  `COLUMN_NAMES` are derived from the registry rather than tables
  anybody edits;
  the issue title is the fleet-wide idempotency key, so renaming
  one orphans every open issue for that check across the fleet.
* No `consistency-audit` marker block has been added to a
  criterion specification by hand, and the compliance tables in
  `docs/audits/compliance.md` have not been hand-edited.
* Any entry added to `REPO_OVERRIDES` carries a stated reason.
* Anything under `templates/` is judged as the code it will
  become in ten other repositories: placeholders consistent, no
  reference to paths that only exist here, and the README beside
  it saying what to substitute.
* Python is wrapped at 120 characters, single quotes for strings
  and double quotes for docstrings, and no script has grown a
  dependency outside the standard library.
* Documentation in `docs/` describes any user-visible change.
  `AGENTS.md` changes only if a convention changed;
  `ARCHITECTURE.md` only if the shape of the system changed;
  `README.md` only if the pitch, the install story or the
  documentation links changed.

### Documentation index maintenance

When creating a new master plan from this template, add one row to
the table in `docs/plans/index.md`: the date the plan was written,
a link to it, a one-line intent, and its status from the
vocabulary above. Rows run oldest first. One row per master plan,
never one per phase -- the phases are tracked in the plan's own
Execution table, and duplicating them in the index is how the two
drift apart.

There is no phase-arithmetic column and no `order.yml` here; both
belong to repositories whose documentation is published through a
generated navigation. The `plan-index` criterion checks the
columns this index actually has.

The index row carries the whole-plan status, so it only reaches
`Complete` once every phase has been completed, abandoned or
superseded. Update it as the plan progresses, not only at the end.

Once a plan has been finished for 90 days it is retired as
`docs/plan-retirement.md` describes: its reasoning is moved into
docs/ and its *Future work* is filed as issues. Write both so they
survive being read by someone who was not here.

<!-- shared-block: plan-closeout-sections v1 -->
Plan close-out sections (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/plan-closeout-sections.md`):

### Future work

We should list obvious extensions, known issues, unrelated bugs we
encountered, and anything else we should one day do but have
chosen to defer to here, so that we do not forget them.

...

### Bugs fixed during this work

This section should list any bugs we encounter during development
that we fixed. You should also scan the project's issue tracker,
where one exists, for directly related issues that we should
either resolve as part of this master plan or at least be aware of
while planning it.

...

### Back brief

Before executing any step of this plan, please back brief the
operator as to your understanding of the plan and how the work you
intend to do aligns with that plan.
<!-- shared-block-end -->
