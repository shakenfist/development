# Issue Fix Templates

This template sets up a Claude Code-powered "idle bug fixer": a
manually dispatched workflow that triages recent open GitHub
issues, picks the one that is most important *and* achievable, and
has Claude Code propose a fix as a draft pull request. The commit
is tagged with `Fixes #NNNN` so the issue closes automatically if
the PR merges.

The intended trigger is an external conductor that dispatches the
workflow when spare CI capacity is available (for example, when the
sfcbr cluster is idle), but a human can also dispatch it directly,
optionally naming a specific issue.

## Files

| File | Destination | Description |
|------|-------------|-------------|
| `issue-fix.yml` | `.github/workflows/issue-fix.yml` | Triage and fix workflow |
| `claude-model-fallback.sh` | `tools/claude-model-fallback.sh` | Model fallback wrapper (needs `chmod +x`) |
| `extract-model-block.sh` | `tools/extract-model-block.sh` | Marker block extraction (needs `chmod +x`) |
| `neutralise-pr-body.sh` | `tools/neutralise-pr-body.sh` | Defuses mentions and closing keywords (needs `chmod +x`) |
| `measure-change-size.sh` | `tools/measure-change-size.sh` | Counts the lines the size budget applies to (needs `chmod +x`) |

## How it works

1. The **triage job** lists the most recent open issues with no
   linked PR and no `automated-fix-attempted` label, filters them to
   issues authored by users with write access, and asks a cheap
   model (Haiku) to select one -- or none. "Nothing suitable" is a
   successful no-op run.
2. The **fix job** applies the `automated-fix-attempted` label and
   posts a comment linking to the run, then asks Claude Code to fix
   the issue, verifies the test suite passes, and publishes a draft
   PR labelled `automated-fix` with the maintainer as reviewer (and
   `automated-fix-large` as well when it is over its size budget).

## Design decisions

- **The fixer reads the project's plans before it writes code.** In
  a project which plans work in advance, a one-off fix can easily
  cut across a partially implemented plan: either ignoring the
  pattern the plan's landed phases established, or hand-rolling a
  workaround for a defect class an outstanding phase is designed to
  fix properly. Both have to be unpicked before the plan can
  proceed, which makes them worse than no fix at all. Triage
  therefore skims the plan index and deprioritises issues an
  unlanded plan already owns, and the fix job reads the relevant
  plan files in full before diagnosis, declining with `NO_FIX` when
  the fix belongs to a plan rather than to it. Note that the plans
  are *read from the checkout at run time* rather than summarised
  into the prompt: plans change constantly, and a summary baked
  into a workflow file would be describing a state of the world
  that no longer holds. Delete both sections in a project which
  does not plan this way.
- **The attempt label is applied at the start of the attempt**, not
  the end, so crashes and timeouts still mark the issue as
  attempted and the workflow never grinds on the same issue every
  idle cycle. Removing the label re-arms the issue for another
  attempt.
- **Size is decided before the work, not after it.** Triage is
  told to prefer issues it estimates at under 100 changed lines, and
  the fix job has the model print an `ESTIMATE:` line after
  diagnosis and before touching a file, declining with `NO_FIX` if it
  is over `max_diff_lines` (default 400). Those are the only points
  at which declining saves anything. Once the model starts writing it
  is told to finish, and a finished fix which passes the tests is
  always proposed: over the budget it gets the `automated-fix-large`
  label and a warning at the top of the description giving the
  counted size, the budget and the estimate. Only a change over
  `max_diff_lines_ceiling` (default 2000) -- a runaway rewrite rather
  than a fix which grew -- is held back, pushed as a branch with a
  comment on the issue.

  This replaced a hard cap at 400 lines measured after the fact,
  which pushed over-budget fixes to a branch instead. In practice
  that paid the whole cost of a fix and then hid it: the branch got
  no CI and no automated review, and the fixes it held back were the
  larger, riskier ones that most needed both. Of the first four it
  held back in shakenfist, two were documentation or test scripts
  the measurement should not have counted, and the two that were
  real code each had a defect review found.
- **What counts toward the budget.** Lines in files matching
  `TEST_PATH_PATTERN` or `DOC_PATH_PATTERN` are not counted, and
  nor are files marked `linguist-generated` (or
  `linguist-generated=true`) in the base branch's `.gitattributes`.
  A repository with generated code (protobuf stubs, say) should mark
  it there -- which also collapses those files in GitHub's diff
  view. The attributes are read from the base commit, so a fix
  cannot mark its own code generated. This needs git 2.41 or later
  on the runner; older git counts generated files and says so in
  the log. Documentation is excluded because a fix should document
  what it changes and retiring a plan is mostly deleted prose:
  counting either measured the writing rather than the risk. The
  ceiling inherits these exclusions, so it does not bound a change
  which is all documentation or all tests; the run log prints the
  full diffstat beside the count, and the PR description's diffstat
  is what shows a reviewer the real size.
- **Only issues authored by users with write access are eligible**,
  and only issue comments from such users are fed to the model.
  Issue text is untrusted input to an agent with push access;
  restricting authorship closes the injection channel via the issue
  body, and comment filtering closes it via the thread. Dispatching
  with an explicit `issue_number` bypasses the author check --
  doing so asserts a human has read and trusts the issue text.
- **The fix attempt falls back between models when credit runs
  out.** Pinning a single model means the fixer stops working
  entirely once that model's subscription allowance is exhausted.
  The claude CLI's own `--fallback-model` flag does not cover this:
  it handles overloaded or unavailable models, not an exhausted
  allowance, which arrives as an HTTP 429 carried in the
  `--output-format json` payload as `api_error_status`.
  `claude-model-fallback.sh` detects that and moves to the next
  model in the `models` input. A refused request is free -- no
  tokens, `total_cost_usd` of 0 -- so the wrapper attempts the real
  job rather than paying for a pre-flight probe on every run where
  the preferred model is in fact available. Triage stays pinned to
  Haiku, which is cheap enough not to need this.
- **The prompt reaches the model on stdin, not as an argument.**
  Linux caps a single argument at 128KiB, and an argument over it
  does not truncate: the exec fails and no model runs, which the
  workflow would read as a model with nothing to say. An issue with
  a long body and comment thread can reach that. The workflow passes
  `--prompt-file`, and the wrapper reopens the file for each model it
  tries, because a single stream would be drained by the first and
  the fallback would answer an empty prompt.
  `scripts/tests/test_issue_fix_model_fallback.py` pins both.
- **The model writes the PR description, not the workflow.** A
  body assembled by the workflow can only ever be a diffstat and a
  boilerplate paragraph, which throws away everything the model
  learned while fixing the issue -- what the root cause turned out
  to be, which half of the issue it deliberately left alone, which
  judgement calls a reviewer might make differently. The prompt
  therefore asks for a `PR_DESCRIPTION_START`/`END` block alongside
  the commit summary, and the workflow appends only the mechanical
  parts (`Fixes #NNNN`, diffstat, verification note, run link).
  Both blocks are best-effort: a missing description falls back to
  the commit message body, and a missing commit message to the old
  boilerplate, because the code changes are worth publishing even
  when the prose is lost.
- **The marker extraction is a script, not inline shell, and is
  pinned by a test.** `extract-model-block.sh` takes the text
  between the last `START` marker and the first `END` which follows
  it, buffered and emitted only once that `END` is seen, so every
  awkward shape fails safe rather than into the published output: a
  second block is ignored, a repeated `START` restarts rather than
  embedding a marker line in the prose, an `END` before any `START`
  is not a close, and a block truncated by the end of the run
  yields nothing rather than the remainder of the transcript. A
  marker matches only a line which is nothing but the marker, so
  prose may name the tokens -- a description of this template has
  to be able to. A code fence is stripped only when one wraps the
  whole block, which catches a model copying the fenced
  illustration from the prompt without eating fenced code a
  description legitimately contains.

  Both blocks go through it. The commit summary path was left on a
  `sed` address range for a while longer than the description path,
  which was worse rather than better: an unterminated summary ran
  to end of file and swallowed the description into the commit
  message, and its first line into the PR title.

  `scripts/tests/test_issue_fix_extraction.py` pins all of that, and
  checks the workflow still calls the script for both blocks. None
  of these shapes are syntax errors, so actionlint and shellcheck
  pass over an extraction which quietly publishes marker lines or a
  slab of transcript as the PR body. The first version of this code
  used a `sed` address range and did exactly that; the second
  embedded awk in the workflow, which had to be lifted back out
  with a regular expression to be testable at all.
- **The size is measured by a script, pinned by a test, and
  fails closed.** `measure-change-size.sh` counts lines changed
  between the base commit and the index, less tests, documentation
  and generated files. Inline, it was `git diff | awk` without `pipefail`, so a
  `git` which failed -- an unsupported option, a bad pathspec --
  left `awk` to print 0 and published the fix however large it was.
  It measures from the commit the workflow records before the model
  runs, not from HEAD, and reads `.gitattributes` from there too:
  the prompt tells the model not to commit, but a commit would move
  HEAD onto the work being measured. The extraction scripts are read
  from that recorded commit for the same reason.
  The path pattern reaches `awk` through the environment rather than
  `-v`, whose escape processing turned `\.md$` into `.md$`, and a
  pattern which matches the empty string is refused, since it
  matches every path and would count any fix as zero.
  `scripts/tests/test_issue_fix_measurement.py` builds throwaway
  repositories to pin each rule, including both spellings of the
  attribute, which git's `attr:` pathspec magic treats as different
  states.
- **The description is passed to `gh` with `--body-file`.** It is
  model output, so interpolating it into a shell string -- an
  unquoted heredoc in particular -- would execute any `$(...)` or
  backticks it contained.
- **The description is neutralised before it is published.** Two
  things GitHub finds in a PR body it acts on rather than renders:
  an `@mention` notifies a real person the instant `gh pr create`
  runs -- before any human has looked at the draft, and a
  notification cannot be taken back -- and an issue-closing keyword
  closes an unrelated issue when the PR merges. The prompt forbids
  both, and the prompt is not enough: a side effect which fires
  automatically and is irreversible should not rest on the model
  having complied. `neutralise-pr-body.sh` drops the `@` and
  separates the keyword from its reference, and leaves fenced code
  alone, since GitHub does not linkify inside a fence and a
  description quoting a decorator or an email address is a normal
  description. That last half is the part with tests worth reading:
  mangling a description to defuse a hazard which is not there is
  its own defect.
- **The prompt tells the model that ending its turn ends the run.**
  The model may take as many turns as it likes -- `max_turns` is
  200 -- but under `claude -p` there is nobody to reply and nothing
  to re-invoke it, so the turn which ends without a tool call is
  the last one, and any work it meant to come back to is lost.
  This is not hypothetical: a run backgrounded the test suite,
  ended its turn intending to check on it, and committed a correct
  fix under a placeholder commit message with an empty PR
  description. The "How this run works" section of the prompt
  exists to say run the test suite in the foreground and wait.
- **Output is always a draft PR** (or an issue comment). The
  workflow has no path to merging code; a human reviews and merges
  every proposed fix.
- **The draft PR does not start CI by itself.** GitHub deliberately
  does not run workflows on pull requests created with the default
  workflow token (this prevents recursive triggering). The human
  reviewer needs to nudge the PR -- push to it, or close and reopen
  it -- to run the full CI suite. Switching to a PAT or GitHub App
  token would remove this friction if it becomes annoying.

## Conductor integration

The fix runs on the `claude-code` static runner, so it does not
consume test cluster capacity itself -- the cluster cost is the
functional CI on the resulting PR. A conductor should therefore
gate on output backlog, not runner availability:

```bash
# Only dispatch when no automated fix PR is already in flight:
if [ "$(gh pr list --repo OWNER/REPO --label automated-fix \
    --state open --json number --jq length)" -eq 0 ]; then
  gh workflow run issue-fix.yml --repo OWNER/REPO
fi
```

Completion can be watched with
`gh run list --workflow=issue-fix.yml`.

The Shaken Fist deployment of this trigger lives in the private-ci
conductor (`conductor/bugfixer.py`): it dispatches when the sfcbr
cluster has been continuously idle for five minutes, rate limited
to one dispatch an hour and five per trailing day (durable across
conductor restarts), and skips dispatch while an `automated-fix`
PR is open or a fixer run is already in flight.

## Customisation required

Search for `{{PLACEHOLDER}}` markers and comments explaining what
to replace:

- **`{{ENVIRONMENT}}`** -- optional project environment (proxies
  etc.)
- **`{{TEST_PATH_PATTERN}}`** -- regular expression matching test
  paths, excluded from the size budget. Include test scripts kept
  outside the test tree, such as a functional suite shipped with a
  deployment.
- **`{{DOC_PATH_PATTERN}}`** -- regular expression matching
  documentation, also excluded from the size budget. The default,
  `^docs/|\.md$`, suits most repositories. Either pattern may be
  left empty to exclude nothing of that kind; the workflow joins only
  the ones which are set.
- **`{{INSTALL_DEPENDENCIES}}`** -- project dependency installation
- **`{{PROJECT_CONTEXT}}`** -- project description for the Claude
  prompt
- **`{{PLANS_LOCATION}}` / `{{PLANS_INDEX}}`** -- the directory
  holding the project's plan documents and its index file (for
  Shaken Fist, `docs/plans/` and `docs/plans/index.md`). Both
  appear in the triage prompt and the fix prompt. If the project
  has no plans, delete the "Not already owned by a plan" triage
  criterion and the "Before you start: check the design intent"
  section instead of substituting them.
- **`{{TEST_COMMAND}}`** -- the test runner, in two places: the
  Claude prompt and the verify step
- **`{{MAINTAINER}}`** -- GitHub username for PR assignee/reviewer
- **`{{MAINTAINER_NAME}}` / `{{MAINTAINER_EMAIL}}`** -- for the
  commit `Signed-off-by`

## Prerequisites

- Self-hosted runners with the `claude-code` label
- Claude Code CLI installed and authenticated on `claude-code`
  runners
- `jq` on the `claude-code` runners, used by
  `claude-model-fallback.sh` to read the claude CLI's JSON output
- The dispatching user (or conductor token) needs write access

## Upgrading an existing deployment

The `model` input was replaced by `models` (a comma-separated
preference list). GitHub rejects a `workflow_dispatch` carrying an
input the workflow does not declare, so any dispatcher that names
the old input fails outright rather than degrading -- check yours
before deploying, and update both in the same window.

The Shaken Fist conductor described above is unaffected: it
dispatches with no inputs at all, so the workflow's own defaults
apply and the rename is invisible to it. A conductor which pins the
model explicitly, or a human running `gh workflow run ... -f
model=...`, needs to switch to `-f models=...`.

The size budget change (an `ESTIMATE` before any code, over-budget
fixes published with the `automated-fix-large` label, and only a
change over `max_diff_lines_ceiling` held back) needs, when
redeploying:

- the new `DOC_PATH_PATTERN` env entry substituted for the
  project's documentation layout (or left empty to keep counting
  documentation);
- a fresh copy of `tools/measure-change-size.sh`. The old copy still
  runs, but passes the pattern through `awk -v`, so under gawk the
  default `\.md$` also leaves out any file whose name ends in `md`;
- a decision about the ceiling. `max_diff_lines` no longer stops
  publication, so a deployment which relied on it as a hard cap
  should set `max_diff_lines_ceiling` (which must be at least the
  budget) to the limit it wants.

Nothing else is needed. Both inputs have defaults, so a dispatcher
which names neither is unaffected; the workflow creates the
`automated-fix-large` label on its first run; and the large label
is applied in addition to `automated-fix`, so a conductor which
gates on that label sees no difference.

The prompt-file change needs a fresh copy of
`tools/claude-model-fallback.sh` deployed with, or before, the new
workflow. An old wrapper does not know `--prompt-file` and passes it
on to the claude CLI, which rejects it, so the fix attempt runs no
model at all.

## Projects using these templates

| Project | Status |
|---------|--------|
| [shakenfist](https://github.com/shakenfist/shakenfist) | Live (original) |
