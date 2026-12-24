# CI Review Automation Templates

These templates set up the bot-triggered workflows for Shaken Fist
projects, and the lane that publishes a staged review.
`pr-re-review.yml` and `pr-retest.yml` copy directly into
`.github/workflows/` with no modifications: everything they need lives
in the shared actions, so there are no helper scripts to copy alongside
them and nothing to edit per project. `pr-review-publish.yml` is the
exception: one line must name the project's own CI workflow, so its
copies are **not** byte-identical across projects (see "Publishing the
automated review" below).

The comment addresser used to ship from here as a third workflow and
three helper scripts. It is retired -- see "The comment addresser is
retired" below.

For automatic test fixing (suited to projects with large test
suites), see the separate
[`templates/test-drift-fix/`](../test-drift-fix/) templates.

## Files

| File | Destination | Description |
|------|-------------|-------------|
| `pr-re-review.yml` | `.github/workflows/pr-re-review.yml` | Manual re-review trigger |
| `pr-retest.yml` | `.github/workflows/pr-retest.yml` | Manual test re-run (dispatches the `RETEST_WORKFLOW` repository variable, default `functional-tests.yml`; see below) |
| `pr-review-publish.yml` | `.github/workflows/pr-review-publish.yml`, then edit the CI workflow's name by hand | Posts the review a CI run staged, from a `workflow_run` trigger (see below) |

## Choosing what a retest dispatches

`pr-retest.yml` dispatches the workflow named by the `RETEST_WORKFLOW`
repository variable, or `functional-tests.yml` when the variable is
unset. That default is the fleet's `standards-alignment` convention
and what this template always dispatched, so most repositories
(kerbside among them) need nothing. A repository whose test workflow
has another name sets the variable instead of editing the file, so
the copy stays byte-identical to the template:

```bash
gh variable set RETEST_WORKFLOW --repo shakenfist/<repo> --body ci.yml
```

The `ci.yml` repositories -- actions, development, hunkydory, ryll,
library-utilities and visual-digest-rust -- set it to `ci.yml`, and
divergulent to `unit-tests.yml`. Set the variable before the pull
request that syncs this template in merges: an unset variable
dispatches `functional-tests.yml`, which does not exist there, and
the bot answers the next "please retest" with a failure comment.
Whatever the variable names must carry a `workflow_dispatch:`
trigger.

A retest dispatch is not a re-run of a pull request's own checks.
In kerbside, dispatching `functional-tests.yml` runs its merge tier
with the dispatch defaults rather than the smoke lanes that gate a
pull request, and a dispatched run never attaches to the pull
request's check rollup. Whether the bot should re-run the pull
request's gating lanes instead is recorded as future work in
[the review import plan](https://github.com/shakenfist/development/blob/main/docs/plans/PLAN-review-import.md);
the variable only chooses which workflow is dispatched.

## Publishing the automated review

`pr-review-publish.yml` posts the review that a pull request's CI run
staged as a `pr-review-bundle` artifact. It exists because that run
cannot post: on a public repository a `pull_request` run whose head is
a fork holds a read-only token whatever it is granted. The stub is
raised by the repository against its own default branch, so its token
can write, and it calls the reusable
`shakenfist/actions/.github/workflows/pr-review-publish.yml@main`.
The trigger has to be a file in each adopter because `workflow_run`
fires only from a workflow on the repository's own default branch.

**The one edit.** `workflows:` under `workflow_run` must name the
project's own CI workflow, written literally as its `name:` is. A
`workflow_run` trigger does not accept an expression or a variable
there, so unlike `RETEST_WORKFLOW` this cannot be moved out of the
file. Nothing byte-compares a copy: no audit criterion measures this
file yet, and nothing else holds its copies in step. A copy may also
carry a comment written for its own repository -- naming the CI
workflow it points at, or the local documentation -- so expect the
`workflows:` line and its comment to differ, and nothing else. Its
Files row is written so that `template-resync` lists it as a manual
step (a Destination cell that is not a single code span is never
copied or compared), so resync this file by hand, keeping the
`workflows:` line.
That relies on `template-resync` (private, in llm-setup) honouring the
row; its earlier behaviour was to overwrite the line, so check its fix
has shipped before trusting it.

**What it trusts.** The bundle comes from a run whose workflow
definition a fork controls, so nothing in it is trusted. The stub
checks nothing out and runs no step of its own; the checks live in
`shakenfist/actions`' `tools/publish-pr-review.sh`. The bundle names
the pull request to post to, and is refused unless that pull
request's commits include the commit the bundle says it reviewed and,
when `event_head_sha` is passed, that commit matches the run's head.
The manifest paths are resolved and compared rather than followed, and
the bundle is read as data, never executed.

Those checks were run against the live API for the first time on
2026-12-24, publishing a hand-staged bundle in shakenfist/shakenfist:
the callee downloaded a `pr-review-bundle` from another run under
`actions: read`, refused a bundle whose head was not a commit of the
pull request it named, and posted one whose head was. Marker-based
suppression of a repeated comment was not covered, and neither was a
real fork's read-only token, which remains measured only from the run
that first showed the token cannot post.

Leave the rest alone, in particular:

* **No `branches:` filter.** A fork's head branch is named whatever
  the contributor chose, so a filter silently drops the pull requests
  the lane is for. The job's `if:` gates on
  `github.event.workflow_run.event == 'pull_request'` instead.
* **The four `permissions:` scopes, on the job.** A called workflow
  cannot hold more than its caller, so granting less fails the call
  with an error that names the wrong file. `issues: write` stays
  because `gh pr comment` posts through the issues API, and because
  the publish callee files an issue per actionable item (the automatic
  reviewer does not, which is why its calling job needs no
  `issues: write`). They sit on the job, under a top-level
  `permissions: {}`. The `workflow-permissions` criterion asks only
  for some top-level `permissions:` block; `{}` is this template's
  choice, so that a second job added later starts with no scope.
* **`format()` around `run_id`.** The callee declares the input a
  string and `github.event.workflow_run.id` is a number, so the
  expression is wrapped rather than passed through. Whether an
  unwrapped copy fails the call with a type error or is coerced was not
  tested; the wrapper keeps it correct either way.
* **The job's `concurrency` group**, keyed by the run id, with
  `cancel-in-progress: false`. Two publishes of one run would race,
  and cancelling one mid-post can leave a review unposted with nothing
  to retry it. The group is named `publish-caller-<run id>` and must
  stay distinct from the callee's own `pr-review-publish-<run id>`: a
  caller job holds its group for the whole call, so a shared string
  queues the callee behind the job waiting for it. At most one publish
  waits per group: a later request takes the pending slot and the one
  already waiting is cancelled. That costs nothing, because every publish of a run id posts the same
  bundle and a pending job has posted nothing. The callee's group is set
  in `.github/workflows/pr-review-publish.yml` in shakenfist/actions.

Both triggers need the file on the default branch first. Once it is
there, `workflow_dispatch` exercises the publish path without waiting
for a CI run to complete, using the id of a run that staged a bundle.
A dispatch has no `workflow_run` payload, so the head comparison is
skipped:

```bash
gh workflow run pr-review-publish.yml --repo shakenfist/<repo> -f run_id=<run id>
```

A dispatch cannot tell you whether `workflows:` is right: it bypasses
the `workflow_run` filter entirely, so it runs whatever that line says.
What tests the line is the next pull request's CI run completing -- a
run of the named workflow must actually have happened, so check the
Actions tab shows it before reading the publisher's absence as a fault
(a path-filtered workflow does not run on every pull request). Then the
publisher either appears there or it does not, and a repository's own
pull request will do, because the job gates on the triggering run's
event being `pull_request` and not on its head being a fork. Such a run
stages no bundle, so the publisher reaches the callee and reports that
there is nothing to publish; that is the pass.

The two together localise a fault: if a dispatch posts and the automatic
path never fires, the line is wrong. The dispatch half needs a run that
staged a bundle, which only a labelled fork pull request produces; until
one exists, the automatic-path check stands alone.

## Syncing deployed copies

Everything in this directory runs ahead of the deployments. The
2026-08-21 round of fixes came out of the automated review of
shakenfist/actions#22, which was the first time these files were read
adversarially rather than copied, and it found defects in the templates
themselves rather than in that deployment. **Assume every deployment
is running pre-fix copies of `pr-re-review.yml` and `pr-retest.yml`
unless you have checked that one.** development's own
`.github/workflows/pr-re-review.yml` is the exception, kept in step
with the template because the README points at this repository as the
worked example, and so is its `pr-retest.yml`, which dispatches
`ci.yml` through the `RETEST_WORKFLOW` repository variable.
Being out of date here is about these files, not about which reviewer
a project uses: every repository that has an automatic review at all
now gets it from the reusable `pr-auto-review.yml`, and that is a
separate matter from the bot triggers being out of date.

### Workflow fixes (2026-08-21)

* **`pr-re-review.yml` is rewritten.** It used to run the permission
  check, the reaction and the refusal reply on a `claude-code` runner --
  holding a scarce runner for every comment containing the phrase,
  including comments from people with no write access. It now splits
  trigger from review, matching the other two files.
* **`pr-re-review.yml` uses `pr-bot-trigger`.** It open-coded the same
  three steps in about thirty lines of inline shell, and the copy had
  drifted: `+1` instead of `rocket`, a differently worded refusal, and
  no trigger-phrase check of its own so it could not tell "phrase not
  matched" from "not authorized". **Treat this one as a security
  update**: `pr-bot-trigger` gained a fork-pull-request guard, and the
  inline copy does not have it. See below.
* **`pr-re-review.yml` checks out the pull request's merge ref.** It had
  no `ref:`, so for an `issue_comment` event it checked out the default
  branch -- and `review-pr-with-claude.sh` reads `AGENTS.md`,
  `ARCHITECTURE.md` and `README.md` from the working directory. A
  re-review therefore judged a change against the conventions as they
  were *before* it. The diff comes from the API and is unaffected, which
  makes the symptom subtle: a real review, calibrated wrongly.
* **`pr-re-review.yml` has a concurrency group.** Two requests in quick
  succession ran concurrently and posted two reviews.
* **Both ignore comments authored by a bot.** The success and
  no-changes comments embed `${summary}`, which is model-generated text.
  A per-item rationale that quotes a trigger phrase re-fires the
  workflow, and `contains()` does not care that it is inside a quote.
* `actions/upload-artifact` moved from `@v6` to `@v7`.

### Hardening from CodeQL (2026-08-22)

Enabling CodeQL on the development repository put an Actions scanner in
front of these files for the first time, and it raised
`actions/untrusted-checkout/high` against the workflows that check out
a pull request: "checkout of untrusted code in a privileged workflow
with later potential execution". Every repository running these
workflows already carries the same open alert.

The finding is right about the shape and cannot see the mitigation: the
fork guard lives in `pr-bot-trigger`, a composite action in another
repository, so from the scanner's position the checkout is unguarded.
Two changes came out of triaging it, and both are worth having on their
own merits:

* **`persist-credentials: false` on `pr-re-review.yml`'s checkout.**
  This was a real gap rather than a scanner artefact.
  The retired `pr-address-comments.yml` had always set it; this file
  did not, so the default left a write-scoped token in the
  `.git/config` of a working tree holding the pull request's own code
  -- the tree Claude Code is then pointed at with
  `--dangerously-skip-permissions`.
  `review-pr-with-claude` authenticates `gh` from `GH_TOKEN` and never
  pushes, so nothing needed the credential helper.
* **`pr-re-review.yml` now checks `same_repo` explicitly** in the job `if:`,
  alongside `authorized`. It is redundant -- `pr-bot-trigger` folds the
  fork check into `authorized` -- and that is the point: the guard is
  the one restriction in this file worth stating twice, so a
  regression in the shared action cannot quietly widen what runs, and
  the restriction is visible without leaving the file.

The residual risk the alert points at is real and accepted: refusing
forks reduces the exposure to accounts with push access, which under
branch protection is not the same set as accounts that can merge. The
reviewer still runs a write-capable agent over content those accounts
control, including the `AGENTS.md` it reads for context. Closing that
properly means sandboxing the reviewer or dropping its token to
read-only, which is a larger piece of work than this section.

### Review feedback from a deployment (2026-09-07)

Both came out of the automated review of shakenfist/shakenfist#4107,
the deployment adopting the 2026-08-21 rewrite. Neither is behaviour
that rewrite introduced; they are things it did not fix. Both are in
these files rather than in that deployment, which is why they land
here.

* **`pr-re-review.yml` resolves the merge ref instead of naming it.**
  The finding was that `refs/pull/N/merge` is absent on a conflicted
  pull request, so naming it fails the checkout with a bare "couldn't
  find remote ref" *after* the rocket reaction has been posted -- an
  acknowledgement followed by silence. Checking that against
  shakenfist/shakenfist found the premise mostly wrong and a worse
  problem underneath it. Every open pull request in that repository
  had a merge ref, including the one GitHub reported as `CONFLICTING`:
  the ref survives a conflict, it is simply not guaranteed to. What it
  is not guaranteed to be is *current*. GitHub recomputes the merge
  commit asynchronously after a push, and #4107 was serving a ref one
  push behind its head -- so a re-review would have produced a real,
  careful review of superseded code. That is the same class of bug as
  reviewing the default branch, which is what checking out a merge ref
  was introduced to fix, arriving again through a different door and
  just as quietly.

  The step now reads the head sha, confirms the published merge
  commit's second parent is that head (a merge commit's parents are
  base then head), retries briefly to let a recomputation catch up,
  and only then falls back to `refs/pull/N/head` -- saying on the pull
  request which ref it reviewed. A review of the right code without
  its base is worth having; a review of the wrong code is not.

  Two details worth keeping if this is ever rewritten. `gh api` writes
  the error body to *stdout* on a 404 and signals the failure only in
  its exit status, so a draft of this step which tested the output for
  emptiness read "Not Found" as a sha and logged "merge ref is behind"
  for a ref that did not exist. And the retry sleeps run on the scarce
  `claude-code` runner, which is why there are six of them at five
  seconds and not more.
* **`pr-retest.yml` has a concurrency group.** `pr-re-review.yml`
  gained one in the rewrite and this file did not, so two "please
  retest" comments dispatched the test suite twice. The dispatched
  workflow's own groups limit the damage, but they cancel runs which
  have already started work; not starting them is cheaper.

  The group sits on a `retest` job gated on `authorized`, not on
  `trigger-retest`. That job runs for any non-bot comment carrying the
  phrase and decides authorisation *inside itself*, so a group there
  would let anyone who can comment cancel an authorised run in flight
  -- leaving a dispatched test suite whose only trace on the pull
  request is a refusal. `pr-re-review.yml` already had this shape, for
  this reason; the dispatch and the confirmation moved into the second
  job to match it.

The review of the change above added four things to it, all of the
same kind: the step now says what it actually found rather than what
was most quotable.

* **The fallback comment names the case it hit.** The first draft said
  the branch probably conflicts with its base -- the least likely of
  the three ways into that comment, and the one the measurement above
  disproved. On a pull request that merges cleanly it sends the reader
  looking for a conflict which is not there. The resolve step now
  publishes a `reason` of `absent`, `stale` or `unreadable` and the
  comment is worded from it. The body is assembled with a heredoc,
  because a multi-line `--body` argument keeps its newlines and GitHub
  renders those as line breaks.
* **The checkout is confirmed against what was validated.** The
  resolve step validates a *sha* and hands `actions/checkout` a ref
  *name*. Between the two a push can move the head and GitHub can
  republish the ref, so a step after the checkout asserts
  `HEAD^2` is the validated head and fails loudly if it is not. The
  window is small, but reviewing a commit nobody checked is the exact
  bug the resolve step exists to close.
* **The head sha is shape-checked before it is compared.** `--jq` on
  an absent field prints the literal `null`, at both ends of the
  comparison: a single-parent commit yields `null` for
  `.parents[1].sha`, and two absent values agreeing is not a match.
  The same reasoning as the stdout-on-404 note, applied to the other
  operand.
* **`Disable git hooks` immediately follows the checkout.** It had
  drifted one step down when the fallback comment was inserted above
  it. Nothing was exposed -- `gh pr comment` runs no git -- but layer
  4 of the security model in `docs/ci-review-automation.md` is
  described as holding by construction, and a later step added in that
  position might not be as inert.

`MergeRefResolutionTest` in `scripts/tests/test_registry.py` holds all
of this: that the two `pr-re-review.yml` copies stay byte-identical,
that the resolve step is present and its output is what the checkout
consumes, and that both `pr-retest.yml` copies carry the group on the
gated job. It is the same treatment `GitHooksDisabledTest` gives
`core.hooksPath`, and for the same reason -- a template edit which
dropped the step would silently restore reviews of superseded code in
every repository that copied it afterwards.

Two suggestions from that review were not taken. Resolving the ref on
the `static` runner in `trigger-re-review` would free the retry budget
from runner scarcity, but it widens the gap between validating a sha
and checking it out, which is the window the assertion above exists to
close; and a fallback after ~25 seconds is a correct review that
announces its own limits, not a failure. And the fallback comment is
posted fresh on each request rather than edited in place, so the
notice sits next to the review it describes.

### Review feedback from two deployments (2026-09-25)

Raised by the automated reviews of shakenfist/agent-python#141 and
shakenfist/visual-digest-rust#25, both of which adopted these files
verbatim, and filed here as shakenfist/development#172 and #174 because
fixing them in one consumer would only have created drift.

* **The checkout is confirmed on the fallback path too.** The confirm
  step ran only when the merge ref was used. The head fallback checks
  out `refs/pull/N/head`, which is just as much a name as the merge
  ref and has the same race, so a push in that window was reviewed
  with no warning. The step now always runs: it compares `HEAD^2` with
  the validated head on the merge path and `HEAD` itself on the head
  path, and fails the same way on either.
* **The trigger job asserts that `pr-bot-trigger` reported its
  outputs.** Both files require `same_repo` as well as `authorized`. If
  `pr-bot-trigger` ever renamed or dropped either output, that
  expression would read empty and the work would silently never run,
  after the rocket reaction had been posted. The guard was fail-closed
  either way; the failure is now visible as a red trigger job. The
  check is unconditional and reads `triggered` and `authorized` as well
  as `same-repo`, because a check gated on `authorized` would skip
  itself exactly when `authorized` went missing.
* **`pr-retest.yml` repeats the fork guard.** It checked only
  `authorized`, although its job dispatches a workflow against the pull
  request's ref with a write-scoped token. It now exports and requires
  `same_repo`, for the reason given above for `pr-re-review.yml`.

`MergeRefResolutionTest` holds all three, on this repository's copies
and on the templates. The fork gate and the confirm step are also part
of the `ci-review-automation` criterion, so a repository whose copy
predates them gets an issue asking it to resync, rather than keeping
the defect with nothing to say so. The output assertion is not
measured: it changes how a failure is reported, not whether the gate
holds.

### A failed dispatch fails the run (2026-09-30)

Raised by the automated review of shakenfist/kerbside#496 and filed
here as shakenfist/development#192. When `gh workflow run` failed,
`pr-retest.yml` posted "Unable to trigger functional tests" on the pull
request and then exited 0, so Actions showed a green run for a request
that did nothing. The confirmation step now exits 1 after posting that
comment: the comment still comes first, so the requester gets the
explanation, and maintainers scanning Actions see the failure. Like the
output assertion above, this is not measured by the criterion.

### A failure after the reaction is said on the pull request (2026-10-01)

Raised in the round-three review of shakenfist/development#180 and
filed as #187. By the time either workflow can fail, the requester has
had the rocket reaction, and the only place a failure was explained
was the run log -- including the confirm step's "comment again to
review the new head", the one failure with a known remedy. Each job
now ends with an `if: failure()` step that posts a comment:

* **Both trigger jobs** say the request will not run when the output
  assertion fails. Gated on that step's outcome, so a failure inside
  `pr-bot-trigger`, which may not have acknowledged anything, is left
  to the action.
* **The re-review job** says no review was posted, naming the moved
  head when the confirm step failed and pointing at the run log
  otherwise. Gated on the reviewer having been skipped, because
  `review-pr-with-claude` reports its own failures.

The bodies are fixed text, so nothing from the triggering comment
reaches them. `MergeRefResolutionTest` holds the notices as the last
step of each job and checks that the step ids their gates read exist.
Like the output assertion, this changes how a failure is reported
rather than whether a gate holds, so the criterion does not measure
it.

### Only a moved head is blamed on a moved head (2026-10-03)

Raised by the automated review of shakenfist/visual-digest-rust#30 and
filed here as #206. The re-review notice named the moved head whenever
the confirm step failed, but that step also fails when the checkout is
not a merge commit, has no `HEAD`, or the resolve step reported
`merged` as neither `true` nor `false`. Those are defects in the
workflow, and "comment again to review the new head" sent the
requester round the same failure. The confirm step now writes
`cause=moved` to its outputs on the head comparison alone, and the
notice keys on that rather than on the step's outcome; every other
failure points at the run log. `MergeRefResolutionTest` holds both
halves. Like the notice itself, this is not measured by the criterion.

### The resolve and confirm logic lives in shakenfist/actions (2026-10-17)

Found by the consistency audits v2 push audit. About 115 lines of
`pr-re-review.yml` were the shell that resolves the merge ref and
confirms the checkout, and nothing ran them: every test of them read
their text. They also broke the fleet's limit of about five lines of
inline shell per step, and they could not simply move to `tools/`,
because the copies in other repositories do not check out
shakenfist/actions. Both steps now call
`shakenfist/actions/pr-review-ref@main`, once with `mode: resolve`
before the checkout and once with `mode: confirm` after it. The
action runs `tools/pr-review-ref.sh` from its own ref, and that
repository's `tests/test_pr_review_ref.py` runs it against a stub `gh`
and real git repositories: a current merge ref, a stale one retried
until it catches up, one that never does, an absent or unreadable one,
the head and merge paths of the confirm step, and a head that moved.
The behaviour is unchanged, with two additions: a confirm step handed
no validated sha fails as a defect rather than blaming a moved head,
and a pull request number that is not a number is refused before it
reaches an API path.

The `ci-review-automation` criterion accepts both shapes, the call to
the action and the inline shell, so a copy that predates this is not
filed against: it works, and re-syncing it is a convenience rather
than a fix. `MergeRefResolutionTest` now pins the wiring instead of the
shell: that each step calls the action in the right mode, that the
checkout takes the resolved ref, and that the confirm step is
unconditional and follows the hooks step.

The same audit found that the trigger's bot-comment guard,
`github.event.comment.user.type != 'Bot'`, does not exclude
`shakenfist-bot`. That account is a User-type admin collaborator, so a
comment it posts through a token -- review text quoting the phrase,
say -- passes both the type test and `pr-bot-trigger`'s permission
check. The trigger job now also requires
`github.event.comment.user.login != 'shakenfist-bot'`.
`ReviewWorkflowGuardTest` in shakenfist/actions pins it on that
repository's copy, and `MergeRefResolutionTest` on the two here.

### pr-bot-trigger vouches for its own outputs (2026-10-19)

Filed as shakenfist/actions#126 from the automated review of
shakenfist/visual-digest-rust#30. Both trigger jobs carried a near
identical step that re-read `pr-bot-trigger`'s `triggered`, `authorized`
and `same-repo` outputs, failed when one was neither `true` nor `false`,
and a second step that then said so on the pull request -- the output
assertion and notice described above. The property they checked belongs
to the action, and a copy in every adopter's workflow is the drift
this file's header warns about.

`pr-bot-trigger` now runs that check itself and exports the verdict as
`confirmed`: `true` only when the request was triggered, authorized,
from this repository and has a `pr-ref`; `false` when it was not a
request or was refused; and otherwise the action fails and posts the
notice itself. Both trigger jobs are now that one step, export
`confirmed` in place of `authorized`, and the work jobs gate on
`confirmed` and `same_repo`. The fork guard is still stated twice, for
the reason below. `MergeRefResolutionTest` holds the wiring, and the
action's own tests in shakenfist/actions run its check over the truth
table and hold it to the outputs callers receive.

The criterion measures neither shape, so a copy that still carries the
old steps is not filed against: they are redundant beside the action's
check rather than wrong, and re-syncing is a convenience.

### The publisher stub is hardened (2026-12-24)

`pr-review-publish.yml` gained three things, backported from the copy
deployed in shakenfist/shakenfist. A copy without the scope move or
the concurrency group still works, so nothing will tell you: the four
scopes sit on the job under a top-level `permissions: {}` (an older copy
has them at the top level), and the job has a non-cancelling
`publish-caller-<run id>` concurrency group. `run_id` is also wrapped in
`format()`; an unwrapped copy may fail the call with a type error rather
than work silently, which was not tested. Diff your copy against the
template.

### The fork guard

`pr-bot-trigger`'s `pr-ref` output is `.head.ref`: the branch name in the
*head* repository, carrying nothing to say which repository that is.
Callers hand it to `actions/checkout` and to
`git push origin HEAD:refs/heads/<ref>` against **their own**
repository. Fork pull requests are commonly opened from the fork's
default branch, so `.head.ref` is literally `main` -- and then the
checkout succeeds against the target repository's `main`, the bot
commits to it, and the push lands unreviewed commits there. No malice
is required; a maintainer typing the trigger phrase on a fork pull
request is enough.

That is fixed in `shakenfist/actions/pr-bot-trigger`, folded into the
existing `authorized` output, so **every deployment inherits it at
`@main` with no change on their side** -- provided the workflow actually
uses the action. `pr-retest.yml` does. The old inline
`pr-re-review.yml` does not, which is why replacing it is the one item
here that cannot wait for a convenient moment.

## Setting up the automatic review

The automatic review is not a file in this directory. Its body lives
once, as a reusable workflow in the actions repository at
`shakenfist/actions/.github/workflows/pr-auto-review.yml`, because the
gate "review only after the tests pass" has to be expressed in terms
of each project's own test jobs. Projects add a small calling job to
whichever workflow runs their tests. That is `functional-tests.yml` in
most projects, but the name varies by project, so read the `needs:`
list below as "this project's test jobs" rather than as literal job
names:

```yaml
  automated_reviewer:
    name: "Automated reviewer"
    needs: [sanity_checks, smoke_collection]
    permissions:
      contents: read
      pull-requests: write
    uses: shakenfist/actions/.github/workflows/pr-auto-review.yml@main
```

To also review labelled fork pull requests, see
[Fork pull requests need a maintainer's label](#fork-pull-requests-need-a-maintainers-label)
for the complete opt-in job.

Replace the `needs:` list with the project's own test jobs -- that
list is the CI-passed gate, since a job skipped because a dependency
failed never starts the reusable workflow. It is also the only part
which differs between projects; everything else (runner, timeout,
fork restriction, bot-commit check, concurrency) is centralised.

Three details specific to reusable workflows:

* The `permissions:` block goes on the **calling** job. A
  cross-repository reusable workflow cannot grant itself more token
  scope than its caller has, so omitting this leaves the reviewer
  unable to post. It does not need `issues: write`: the reviewer files
  no issues, and it posts its review and its explanatory comments
  through the pull request, which `pull-requests: write` covers. A
  caller still granting `issues: write` is unaffected, since the
  reusable workflow narrows what it is given. The two developer
  workflows in this directory keep it, because `pr-bot-trigger`
  reacts to the triggering comment, and that is an Issues write.
* The calling job cannot set `runs-on:` or `timeout-minutes:`; both
  are defined inside the reusable workflow.
* Do **not** add `secrets: inherit`. Nothing in the reviewer chain
  reads a secret -- `pr-auto-review.yml` and `review-pr-with-claude`
  both authenticate with `github.token`, which comes from the
  `permissions:` block above -- so inheriting buys nothing while
  handing every secret your repository holds, publishing tokens
  included, to a workflow which lives in another repository. An
  earlier version of this template carried the line, and nine
  repositories copied it before it was corrected. The
  `ci-review-automation` audit now checks for it, so a repository
  which reintroduces the line -- or which was deployed from the old
  template and has not been cleaned up yet -- is told rather than
  discovered. Which repositories those are is the
  `ci-review-automation` section of the
  [compliance page](https://github.com/shakenfist/development/blob/main/docs/audits/compliance.md#ci-review-automation),
  which regenerates on every audit run; it is not restated here,
  because a count written into a file nobody edits goes stale
  silently.

This is the same calling pattern as
`shakenfist/actions/.github/workflows/smoke-cluster.yml`, which
several projects already call from their CI workflows -- though that
one does read secrets, so its callers inherit and should keep doing
so. The two are not interchangeable on this point.

### Migrating from the in-CI reviewer job

Projects which predate this arrangement have a full `automated_reviewer`
job, and a `check-bot-commit` job it depends on, written out inside
whichever workflow runs their tests. To migrate:

1. Replace the `automated_reviewer` job body with the calling job
   above, keeping the existing `needs:` list.
2. Delete the `check-bot-commit` job, unless another job uses its
   `is_bot` output. The reusable workflow does that check itself, over
   the API, which saves a job and a runner.
3. Keep the CI workflow's top-level `permissions` block.

### How a review is gated

Three independent gates, in order:

1. **CI passed** -- the calling job's `needs:` list. On a fork, jobs
   a fork guard skips count as passed only if the calling job gates
   on `needs.<job>.result` rather than on a bare `needs:` -- see
   "Read the `needs:` results, not the skip" below. Accept `skipped`
   only for a job whose skip can only be the fork guard: a job with
   `needs:` of its own also reports `skipped` when a dependency
   failed.
2. **Last commit is not the bot's** -- prevents a bot commit
   triggering a review which triggers another bot commit.
3. **The bot has not already reviewed this PR** -- this one lives
   inside `review-pr-with-claude` itself, which skips when it finds an
   existing `shakenfist-bot` review unless its `force` input is set.
   The automatic review deliberately does not set `force`, and
   `pr-re-review.yml` does. So a human commenting
   `@shakenfist-bot please re-review` is the only way to get a second
   review on a PR -- except on a fork's pull request, where nobody in
   the loop may use that comment, and the review is scoped to the head
   instead (below).

### Fork pull requests need a maintainer's label

The reusable workflow requires the PR to come from a branch in the
same repository, *or* from a fork whose pull request a maintainer has
labelled `external-review-ok`. The reviewer runs Claude Code with
read-only tools, confined to the checkout and without the job's token
in its environment (shakenfist/actions#168), but the job around it
holds `pull-requests: write`, runs on a shared, long-lived runner
pool, and feeds the reviewer the PR diff, which is untrusted input --
so reviewing a fork needs somebody to have read the change first, and
the label is that record: look for text addressed to the reviewer
anywhere in the diff, and for changes to AGENTS.md, ARCHITECTURE.md or
README.md (the `merge-process-injection-brief` block asks the same
question). Only write or triage access can apply one; a
project that grants triage to outside collaborators has a weaker gate
than this page promises and should account for that first.

The callee side is shakenfist/actions#328; do not opt in before it has
merged, since an unknown `with:` input fails the calling job.

A project opts in by passing `allow_external: true` as a `with:` key on
the calling job; without it the restriction is absolute, as it was.
Before doing so:

* **Create the label.** `external-review-ok` is not a default GitHub
  label. Create it with that exact name (the reusable workflow matches
  it exactly) and a description such as "A maintainer has read this
  change; the automated reviewer may run". If it does not exist the
  reviewer silently never runs.
* **Require approval for all external contributors.** Set approval for
  fork pull request workflows to require approval for all external
  contributors (Settings, Actions, General, or
  `fork-pr-contributor-approval` set to `all_external_contributors` in
  the API). The default asks only first-time contributors, and the
  label persists across pushes, so on the default a returning
  contributor's later heads are reviewed with nobody having read them.
  No job can read the setting, so a maintainer confirms it before
  passing `allow_external: true`.
* **Remove the label when you stop reading.** The label is a standing
  grant that outlives every push, so remove it when you stop reading
  a contributor's pushes, and when the pull request goes quiet.
* **Declare the exposure.** The reviewer job becomes fork-reachable on
  a shared self-hosted pool, so it needs a `.github/fork-exposure.json`
  entry under a posture in `.github/fork-posture.json` that admits it,
  before the next audit run.

Two more things to get right:

* **Read the `needs:` results, not the skip.** A job whose dependency
  was skipped is skipped itself, and the fork guards most projects
  carry mean at least one dependency skips on a fork pull request. A
  bare `needs:` therefore skips the reviewer before the reusable
  workflow is reached, whatever the label says -- and it looks like
  the reviewer simply not running. Gate on results instead:

  ```yaml
  automated_reviewer:
    name: "Automated reviewer"
    needs: [sanity_checks, smoke_collection]
    # !cancelled() rather than always(): a cancelled run (a newer head
    # superseding this one) should not draw a review. Every job
    # smoke_collection itself depends on must be required to succeed
    # here: its own dependency failing also reports it as skipped.
    if: >-
      !cancelled() && needs.sanity_checks.result == 'success'
      && (needs.smoke_collection.result == 'success'
          || (github.event_name == 'pull_request'
              && github.event.pull_request.head.repo.full_name != github.repository
              && needs.smoke_collection.result == 'skipped'))
    permissions:
      contents: read
      pull-requests: write
    uses: shakenfist/actions/.github/workflows/pr-auto-review.yml@main
    with:
      allow_external: true
  ```

  The fork clause is pinned to `pull_request` because the payload
  field is empty on other events (`merge_group`, `push`), and an empty
  string also differs from the repository name.

  On a fork the jobs a fork guard skips are accepted as skipped, so
  the review attests only that the jobs which ran passed -- it is not
  evidence that the project's main tests ran. Accept `skipped` only
  for a job whose skip can only be the fork guard. A job with `needs:`
  of its own is also `skipped` when a dependency failed, so require
  those dependencies to have succeeded, as `sanity_checks` is above.

  If every needed job carries a fork guard, no dependency reports
  `success` on a fork and the snippet never admits one -- the opt-in
  silently does nothing. Accepting `skipped` for all of them instead
  would void the CI-passed gate, since a dependency-failure skip looks
  the same. Make at least one cheap gate job (lint, sanity checks)
  fork-reachable on an approved run and require its success, as this
  repository's `ci.yml` gates do, or state in the project's CI
  documentation that a fork review carries no CI evidence at all.

* **The review is per head there, not per pull request.** The
  workflow passes `review-scope: head` for a fork, so every new head
  draws a review. Without it the loop stops after one: the
  contributor pushes fixes and nothing looks at them, because asking
  for a re-review takes write access. Each push from a fork needs a
  maintainer's approval before any workflow runs once approval is
  required for all external contributors (above), and that approval
  is what bounds the loop. There is no way to ask for a *fresh*
  review of the current head: `pr-re-review.yml` refuses forks, and
  the automatic lane will not review a head twice.

The label is read from the API rather than from
`github.event.pull_request.labels`, which holds the labels from when
the run was created -- before the maintainer read the change and
labelled it. A gate on the payload refuses every pull request this
exists to admit, and starts working only on the next push.

The same-repository restriction, and the label check which relaxes it,
live in the reusable workflow rather than in each caller, so neither
can be lost when a project edits its CI workflow. What the reviewer is
told differs too: on a fork the project's `AGENTS.md`,
`ARCHITECTURE.md` and `README.md` are quoted into the prompt from the
base branch rather than read out of the tree, because on somebody
else's branch those files are theirs to write. See
[`docs/ci-review-automation.md`](https://github.com/shakenfist/development/blob/main/docs/ci-review-automation.md).

The `ci-review-automation` criterion does not measure any of this. It
is per-project by design, the label is a human's decision rather than
a file, and the one mechanical trap -- the `needs:` results above --
applies only to a project which has opted in. A repository is
therefore not failed for leaving it off. Verifying the gate is the
adopting project's responsibility and the audit will not do it; a
recorded dry run on a labelled fork pull request is the minimum. The
recording is a line in the "Fork pull requests" section of the
project's `docs/ci.md`, beside its posture statement, linking the
pull request where the labelled fork review was seen to post, with the
date and the head it reviewed.

## Prerequisites

These workflows require:

- Self-hosted runners with `claude-code` and `static` labels
- Claude Code CLI installed and authenticated on `claude-code` runners
- `gh` CLI available on all runners
- The shared actions from
  [shakenfist/actions](https://github.com/shakenfist/actions):
  - `pr-bot-trigger` -- handles bot command parsing and authorisation
  - `review-pr-with-claude` -- runs automated code reviews
  - `.github/workflows/pr-auto-review.yml` -- the reusable workflow
    wrapping `review-pr-with-claude` for the automatic review
  - `.github/workflows/pr-review-publish.yml` -- the reusable workflow
    that posts a staged review, called by the `pr-review-publish.yml`
    stub

## Bot commands

Once deployed, repository collaborators with write access can
comment on PRs with:

| Command | Description |
|---------|-------------|
| `@shakenfist-bot please retest` | Re-run functional tests |
| `@shakenfist-bot please re-review` | Request a fresh automated review |

For the `@shakenfist-bot please attempt to fix` command, see the
separate [`templates/test-drift-fix/`](../test-drift-fix/) templates.

## The comment addresser is retired

`pr-address-comments.yml` answered `@shakenfist-bot please address
comments` by handing each item of a review to Claude Code and pushing a
commit per item. It shipped from this directory along with
`address-comments-with-claude.sh`, `render-review.py` and
`review-schema.json`. All four were removed in August 2026.

It was retired because it went unused. Review items are worked through
interactively with the reviewer instead, and a bot authoring commits
from a review no human had read is the part that stopped anyone
reaching for it. That is a preference about how review works, not a
defect in the implementation, so there is nothing here to fix and
nothing to migrate to.

What it leaves behind is worth removing rather than ignoring. The
workflow triggers on `issue_comment`, so it holds `contents: write`
against the pull request branch for a feature nobody wants, and it is
the last thing in a project that calls `render-review.py` -- so the
script and its schema become dead weight that the next project copies.
The `ci-review-automation` audit now fails a repository carrying any of
the four files, and they should be removed in a single commit: deleting
the workflow but keeping the scripts leaves behind exactly the copy
that gets propagated.

`render-review.py` in the shared action ends a review with one line
naming the reviewer, so no review invites a command nothing answers.
This describes the callee at `shakenfist/actions@main`; nothing in
this repository pins it.

The reviewer is otherwise unaffected. It reaches `render-review.py`
through `shakenfist/actions/review-pr-with-claude@main`, which carries
its own copy of the script and its own schema.

## Projects using these templates

Which repositories have `pr-re-review.yml` and `pr-retest.yml`, and
what is wrong with the ones that do, is the `ci-review-automation`
section of the
[compliance page](https://github.com/shakenfist/development/blob/main/docs/audits/compliance.md#ci-review-automation),
which regenerates on every audit run. It is not restated here, for
the same reason the `secrets: inherit` paragraph above gives: a
roster written into a file nobody edits goes stale silently. It did,
twice, before this sentence replaced it.

What follows is only what that section cannot tell you.

The in-CI `automated_reviewer` job the migration section above
describes no longer exists anywhere; that section is kept for
repositories which have not adopted any of this yet. development
called the reusable workflow from the start rather than migrating to
it, so its `ci.yml` is the worked example of the calling job described
above -- including the `needs:` list doing duty as the CI-passed gate,
and the absence of an event guard for the `workflow_dispatch` trigger.

The automatic review is confirmed by a reviewer rather than measured,
so the table does not distinguish a repository with the bot triggers
and no automatic review from one with both. kerbside-patches is that
case: `@shakenfist-bot please re-review` works there, but nothing
reviews automatically.
