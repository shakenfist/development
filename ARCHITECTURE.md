# Architecture

This repository is the coordination point for keeping all Shaken Fist
projects consistent. It contains no application code.

## Layout

- `scripts/` -- the automation that enforces the audits (see below).
- `templates/` -- canonical starting points (workflows, configs) for
  rolling infrastructure out to projects.
- `docs/` -- longer-form documentation of the automation systems
  (`docs/reading-guide.md` is the reading order for the repository), and
  `docs/audits/`: one hand-written specification file per audit
  criterion, plus `docs/audits/compliance.md`, the per-project
  compliance page regenerated weekly by the audit workflow (between the
  consistency-audit markers) and the only generated file there.
  `docs/audits/README.md` holds the index, and says which
  repositories are in scope, excluded, or audited for part of it.
- `tools/` -- the review tracking wrappers: `review-tracking.sh` for
  local use, and `ci-prune-reviews.sh`, this repository's deployed
  copy of `templates/review-tracking/`, which `prune-reviews.yml` runs
  on every push to the default branch and daily to prune and import
  review marks; plus `mermaid-lint.sh`, this repository's deployed
  copy of `templates/mermaid-lint/`, which is a wrapper that finds a
  `shakenfist/actions` clone and runs the checker from there, so that
  a by-hand run and the `mermaid-lint.yml` lane are the same code;
  plus `source-size-ratchet.py`, the deployed copy of
  `templates/source-size-ratchet/`, with its `source-size-baseline` of
  the files over the size threshold and `comment-block-baseline` of
  those with oversize comment blocks, run by the `source-size-ratchet`
  pre-commit hook; plus the fork lane tooling, which is not a
  template copy:
  - `fork-lane-survey.py` reads every repository the consistency audit
    measures in full and emits one record per workflow job: the ref it
    was read at, whether a fork's pull request reaches the job directly
    or through a local `workflow_call`, whether it is guarded, pinned to
    another event or checks out, and whether its runner is one of ours.
  - `fork-lane-verdicts.json` carries the exposure level and remedy
    recorded, with the reason, against each fork-reachable job on a
    runner of ours or on one the survey cannot resolve. A verdict whose
    citation a re-read falsifies is corrected in place; one a re-read
    merely deepens (adds detail without contradicting it) is left alone. `sources` records the read the whole
    repository was surveyed at, so a corrected reason may name a later
    head.
  - `fork-lane-snapshot.json` is the committed in-scope job set. The
    survey's `--check` re-reads the clones; `--check-snapshot` reads the
    snapshot instead, and is what the `fork-lane-reconciliation`
    pre-commit hook runs because the hook also runs in CI, with no
    sibling clone.
  - `survey-fork-guards-2026-12-16.json` is the superseded first
    sighting, kept as dated evidence; `docs/plans/PLAN-fork-guards.md`
    is the work it opened.

  The pull request automation's helpers used to live here too; they
  went with the retired comment addresser, and what the reviewer still
  needs ships inside `shakenfist/actions/review-pr-with-claude`.
- `.github/fork-posture.json` declares this repository's posture
  toward fork pull requests, which the `fork-guards` criterion reads;
  `.github/fork-exposure.json` is the per-job inventory the
  `fork-inventory` criterion reads. Both are described in
  `docs/ci.md`.
- `.github/workflows/consistency-audit.yml` -- the weekly audit workflow.
- `.github/workflows/renovate-fleet.yml` and `renovate-runner.json` --
  the central Renovate runner, which runs Renovate over every
  repository in the organisation from here, and its global
  configuration. The runner has no schedule of its own: the
  private-ci conductor dispatches it about hourly, so it stops if the
  conductor does. See [the Renovate audit
  spec](docs/audits/renovate.md#the-central-runner).
- `.github/workflows/ci.yml` -- this repository's own pull request
  checks: the pre-commit gate, a smoke run of the audit, and the
  automated reviewer gated on both.
- `.github/workflows/mermaid-lint.yml` -- renders every mermaid
  diagram on pull requests and pushes to main that touch markdown. It
  is a caller stub: the steps are the `mermaid-lint` composite action
  in `shakenfist/actions`, called at `@main`, and what stays here is
  the triggers, their path filters, the fork guard and the runner. It
  needs a docker daemon, so it runs on `debian-13-docker` rather than
  the `debian-13` image the gate jobs use, which is why it is a
  workflow of its own rather than a step in `ci.yml`.
- `.github/workflows/issue-link-check.yml` -- this repository's
  deployed copy of `templates/issue-link-check/`, checking that a pull
  request will close the issues it claims to fix. There is no merge
  queue here, so it reports rather than gates.
- `.github/workflows/check-responder-environment.yml` -- a manual probe of
  the `claude-code` runner pool (where the Claude Code review jobs run;
  "responder" is `llm-setup`'s term for them): it puts `$HOME/bin` on
  the PATH and runs `check-responder-environment`, whose assertions
  live in the operator's private `llm-setup` repository (on GitLab) and
  are installed by the runner's reconcile. It is
  dispatched by hand because it measures the runner, not a change here.
- `.github/workflows/` also carries the fleet-standard supporting
  workflows: the `pr-re-review.yml` bot trigger,
  `secret-scan.yml`, `codeql-analysis.yml` and
  `export-repo-config.yml`.

## The consistency audit pipeline

The weekly `consistency-audit.yml` workflow turns "are the projects
consistent" into a measurement, in four stages:

1. A matrix job per target repository clones it filtered of blobs, so
   that the history of its plan index is readable, and runs
   `scripts/audit-check.py`, uploading its `audit-result-<repo>.json`
   as the artifact `audit-<repo>`. Checks are file-based where
   possible; a few query the GitHub API through `gh`, and the
   git-hygiene checks shell out to `git` in the clone.
2. `scripts/audit-manage-issues.py` reads every artifact and files a
   `consistency`-labelled issue on each target repository for each
   failing check, closing issues for checks that now pass or no longer
   apply. Issue titles are the idempotency key.
3. `scripts/audit-update-docs.py` regenerates
   `docs/audits/compliance.md` from the same results, and a separate
   job then runs `scripts/commit-audit-docs.sh` to push it back to
   `main` as the `shakenfist-review-marks` App, the one automation
   identity a pull-request ruleset on `main` admits as a bypass, which
   `GITHUB_TOKEN` cannot be. Generating needs
   `AUDIT_TOKEN` and pushing needs the App's key, and the two jobs
   keep those apart. The tables are a rendering of the latest run,
   never hand-maintained.
4. On failure, a reporting job files or updates an `audit-failure`
   issue here -- because while the pipeline is down the tables keep
   showing the previous run's verdicts, so a broken audit looks like a
   healthy one.

Data flows one way: a clone produces JSON, JSON produces issues and
tables. Nothing reads the tables back, which is why they can be
regenerated wholesale.

`scripts/audit-check.py` is an entry point rather than an
implementation. The criteria live in the `scripts/audit/` package
beside it:

- `audit/check.py` -- the `Check` base class and the `pass` / `fail` /
  `not_applicable` vocabulary, plus the `error` the scheduler reports
  for a check that raised. A criterion declares its id,
  specification, template and issue title as class attributes, tests
  applicability in `applies()`, and measures in `run()`.
- `audit/repo.py` -- `Repo`, the checkout under audit: its path,
  identity and detected properties, with the workflow listing cached.
  Every read of the checkout goes through `read()`, which caches and
  refuses a link out of the clone, a directory or an oversize file,
  so a check cannot be pointed outside the repository it audits;
  `scripts/tests/test_containment.py` fails on any other way of
  opening a file. Also `REPO_OVERRIDES`, the properties that cannot
  be detected from a clone, which is also where a repository is
  narrowed to a subset of checks. Scope is otherwise all-or-nothing:
  in the matrix means every criterion applies.
- `audit/github.py` -- the seam in front of `gh`, with a fake for the
  tests and a recorder that captures and replays its responses.
- `audit/web.py` -- the seam in front of plain HTTP, with `HttpWeb`,
  `FakeWeb` and an `answer()` that is a 200 or a transient
  `ToolFailure`. No recorder yet.
- `audit/registry.py` -- `CHECKS`: what runs, in the sequence the
  results are reported in.
- `audit/scope.py` -- the one parse of the three places that state
  audit scope: the workflow matrix and the two lists in
  `docs/audits/README.md`. Read by the `scope-coverage` check and by
  the test that holds the three statements to each other.
- `audit/checks/` -- the criteria, grouped the way their specifications
  are.
- `audit/text/`, `audit/files.py` and `audit/plan_files.py` -- the
  parsing and file reading they share.

`scripts/audit_common.py` still holds the check-to-spec mapping and
the issue titles that `audit-manage-issues.py` and
`audit-update-docs.py` read, but they are views over the registry now
rather than tables kept in step by hand.

All the scripts are stdlib-only Python; the only external dependencies
are the `git` and `gh` CLIs on the self-hosted runners, plus a pinned
`skillsaw` for one check. The runners also need HTTPS egress to
mach33labs.com, which one criterion reads directly.

`docs/consistency-audits.md` documents all of this in working detail --
adding a criterion, bringing a repository into scope, and testing a
change before it reaches the fleet.

## Review tracking automation

This repository is also the home of the whole-codebase review
tracking system: conventions in `docs/code-review-tracking.md`,
design in `docs/plans/PLAN-code-review-tracking.md`, steady state
in that document's "Steady state" section and in
`docs/audits/review-coverage.md`. The automation is
`scripts/review-tracking.py` (stamp reviews with blob SHAs, prune
stale reviews when files change, regenerate the per-repo
`REVIEWS.md`, pick the next file to review, report effective
coverage against HEAD, list files the scope config silently omits,
import reviews of byte-identical files made here into
`.vscode/imports.weaudit-shas.json`),
run by hand in target repositories via a thin wrapper (for example
ryll's `tools/review-tracking.sh`) -- deliberately not from git
hooks. In steady state four subcommands also run from CI: adopting
repos prune stale marks and import reviews made here on every push
to their default branch and once a day, via a `prune-reviews`
workflow copied from `templates/review-tracking/`, and the weekly
consistency audit alerts (via a GitHub issue) when five or more
in-scope files need review (`review-coverage`) and when the scope
config leaves a tracked file out without saying so
(`review-scope-completeness`); see `docs/code-review-tracking.md`.
Tests are in `scripts/tests/test_review_tracking.py`, and for the CI
script in `scripts/tests/test_ci_prune_reviews.py`.

## Testing the automation

The test suites all live in `scripts/tests/` and run as `local`
pre-commit hooks, and `ci.yml` runs `pre-commit run --all-files` on
every pull request.
Until `ci.yml` existed the hooks were the only gate between an edit and
the scheduled run, and only in a clone where somebody had installed
them.

`ci.yml` also runs `audit-check.py` against this repository, which is
the part linting cannot do: the scheduled workflow's runtime
assumptions are only exercised by running it. A bare `pip install`
meeting PEP 668 stopped the fleet's audits for a day in August 2026
without any file in the repository being wrong.

The tests concentrate on invariants that span files, because those are
the failures a single file review does not catch, and because the audit
runs unattended: a 2026-08 run rewrote every table before discovering it
could not render one, and published none of them. Rendering now warns
and falls back rather than raising, and a test catches the omission
first. See `docs/consistency-audits.md`.
