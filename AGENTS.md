# Guidance for AI agents

This repository holds Shaken Fist development documentation, consistency
audit specifications, and the automation that enforces them. There is no
application code here.

## Working on the consistency audits

`docs/consistency-audits.md` is the reference: what a run does,
how to add a criterion, how to bring a repository into scope, and how
to test a change before it reaches the fleet. Read it before changing
anything under `scripts/` or `docs/audits/`.

The parts worth knowing before you start:

- A criterion spans six files: its `Check` subclass, its
  registration, its tests, its spec, a line in the spec index and its
  frozen lines in `scripts/tests/test_metadata.py`. The list, with
  the test that catches each omission, is *Adding a criterion* in
  `docs/consistency-audits.md`. The metadata tables are views over
  the registry; only the frozen copies are edited by hand.
- The compliance tables live in `docs/audits/compliance.md` between
  the `consistency-audit` markers, and are regenerated and pushed by
  the weekly workflow. Never edit them by hand, and never add a table
  or a marker to a criterion spec: the specs are hand-written so they
  can hold a human review mark.
- Issue titles are the idempotency key for filing and closing, so a
  check's `issue_title` is an interface. Renaming one orphans every
  open issue for that check fleet-wide;
  `scripts/tests/test_metadata.py` freezes all of them for that
  reason.
- A check that does not apply must report `not_applicable` with a
  reason rather than being omitted; an omitted check renders as
  `unknown`.
- A check whose own tooling fails (an API error, a failed
  `git ls-files` or clone, a timeout) raises, so it reports `error`:
  never `fail`, which files an issue for our outage, and never
  `not_applicable`, which closes one. See *What each status means*
  in `docs/consistency-audits.md`.
- Always pass `--dry-run` to `audit-manage-issues.py` when running it
  by hand. Without it, it files and closes real issues fleet-wide.

Repo-specific exceptions live in `REPO_OVERRIDES` in
`scripts/audit/repo.py`.

## Testing changes

This repo lints *and tests* itself with pre-commit, holding to the same
actionlint/shellcheck/flake8 standard the audits require of audited
projects -- and, since it is in the audit matrix, is measured against
every other standard here too. One command covers everything, and
`ci.yml` runs the same command on every pull request -- run it before
committing:

```
pre-commit run --all-files
```

The hooks are configured in `.pre-commit-config.yaml`. Python is
wrapped at 120 characters, configured in `.flake8`; self-hosted runner
labels are declared in `.github/actionlint.yaml`. Nothing under
`scripts/` is type annotated and new code here does not start:
`PUSH-AUDIT.md` says why, in *2a. Code quality*.

`git commit` only runs the hooks in a clone where they are installed,
which is per clone and not carried in the repository:

```
pre-commit install
```

Worth doing rather than relying on remembering: CI will catch it on
the pull request, but the local run is faster and quieter.

The individual test suites, and how to exercise a check against a real
repository, are in `docs/consistency-audits.md`. So is the
`CheckTestCase` convention a check's own test follows -- see
*Testing a change* there.

The `source-size-ratchet` hook fails a commit that grows a file
listed in `tools/source-size-baseline` past its entry plus 5%
headroom, or adds a new file over 1,500 lines, or grows a file's
oversize comment blocks past its entry in
`tools/comment-block-baseline`. A file with no entry gets no
headroom, and neither does the comment baseline. Raising an entry is a hand edit with
the reason in the pull request description; see
`templates/source-size-ratchet/README.md`.

The `fork-lane-reconciliation` hook runs on every commit and fails
when `tools/fork-lane-verdicts.json` and `tools/fork-lane-snapshot.json`
disagree about which fork-reachable jobs exist, so it can fail a commit
that touches neither. It reads those two files and the live scope -- the
audit matrix less the repositories `REPO_OVERRIDES` gives an
`only_checks` list -- and nothing else, so a change to the matrix's
repository list or to an `only_checks` override fails it, because the hook compares
the snapshot's repository set with that scope. A fleet workflow moving
does not fail it: that makes the snapshot stale, and nothing notices
until somebody runs `--check` against a prepared clone set, which
`docs/plans/PLAN-fork-guards.md` records under Future work as open.
Refresh the snapshot with
`tools/fork-lane-survey.py --clones DIRECTORY --write-snapshot`, which
needs a clone of every repository in scope (a single `--repo-path` is
refused), so land a scope change and the refresh together, and add or
remove the matching verdicts. The live-clone form,
`--check`, is by hand only and wants one detached default-branch
checkout per repository (`--clones DIRECTORY`); see
`docs/plans/PLAN-fork-guards.md`. A verdict a re-read contradicts is
corrected in place and one it merely deepens is left alone; see
`ARCHITECTURE.md`.

A job a fork's pull request can reach on a self-hosted runner needs an
entry in `.github/fork-exposure.json`, under the posture
`.github/fork-posture.json` declares and `docs/ci.md` states. Adding a
job without an entry passes `pre-commit` and fails the next audit run.

`pre-commit` does not look at diagrams. Mermaid fails at render time,
so a broken diagram commits cleanly and breaks a page instead: run
`tools/mermaid-lint.sh` after editing one. It needs docker, which is
why it is not a hook and why `mermaid-lint.yml` runs on a
docker-capable runner rather than `static`. That file is a wrapper: it
finds a `shakenfist/actions` clone -- beside this one, at
`~/src/shakenfist/actions`, or wherever `SHAKENFIST_ACTIONS` points --
and runs the checker from there, which is the same code
`mermaid-lint.yml` runs through
`shakenfist/actions/mermaid-lint@main`. Without a clone it says what
it searched for rather than failing quietly. Diagrams of structure or
flow are mermaid rather than ASCII here, enforced by the
`diagram-format` audit;
`templates/shared-blocks/diagram-discipline.md` says which drawn
blocks are deliberately *not* diagrams.

`PUSH-AUDIT.md` is a runbook followed in place before pushing:
`pre-commit`, the diff-level greps, then four judgment sub-agents over
code quality, tests, documentation and security. Its briefs are
written for this repository's blast radius -- a defect here breaks
twenty other repositories quietly rather than breaking a service. It
is the last phase of every master plan, which the `plan-audit-phase`
criterion holds in place -- see `docs/audits/plan-audit-phase.md` for
what that check reads and what it deliberately does not.

`REVIEWS.md` is owned by the `prune-reviews` workflow. In a pull
request that changes code or documentation, do not run `prune` or
`regen`, and do not commit the file: both the staleness caused by
editing a reviewed file and the header count moved by a file entering
or leaving `.vscode/review-scope.toml` are corrected on the next push
to main, because `prune` regenerates the file whether or not it pruned
anything. `review-tracking-tests` deliberately does not assert the
header count, so nothing here fails. Pruning from a branch is also
wrong more often than it is right, and not for the obvious reason:
`prune` compares each stamp against `HEAD`, which on a branch is the
branch tip, so it drops the marks for the files the pull request itself
touched and keeps the ones main has already pruned.

A review session is the exception. `stamp` regenerates `REVIEWS.md`
as well as writing the marks, and the rows, sidecars and marks are
committed together -- see `docs/code-review-tracking.md`. Where a
repository requires a pull request to reach its default branch, that
is how its review sessions land. See the `plan-phase-landing` shared
block in `PLAN-TEMPLATE.md`.

A pruned file needs a human to read it again and re-mark it in
weAudit. Do not re-stamp -- the mark attests that a person read that
exact content, so there is no version of this an agent can finish
alone. Accumulated staleness is the `review-coverage` audit's job to
report, not a pull request's.

`review-tracking.py` is run by hand in target repositories (via a thin
wrapper like ryll's `tools/review-tracking.sh`), deliberately not from
git hooks. Four subcommands also run from CI in steady state: `prune`
then `import` from an adopting repo's `prune-reviews` workflow on
pushes to its default branch and once a day, and `status` and
`scope-orphans` from the consistency audit's `review-coverage` and
`review-scope-completeness` checks. `import` marks files reviewed
whose bytes were reviewed here, recording them in
`.vscode/imports.weaudit-shas.json` -- see `docs/code-review-tracking.md`.

## Working on review tracking

`ARCHITECTURE.md` describes the shape of the review tracking system
and where its pieces live; the conventions it enforces are in
`docs/code-review-tracking.md`. When implementing later phases of
`docs/plans/PLAN-code-review-tracking.md`, read the plan's
analysis section first -- several design constraints
(sidecar rather than fields in weAudit's JSON, no stamping from CI)
exist for non-obvious verified reasons, and the plan's "Back brief"
section applies. Note the original "prune locally rather than from
CI" constraint was about developer clones and git hooks; CI pruning
of a repo's own default branch is the steady-state design, not a
violation of it.

Deploying the tooling to a repository (and verifying a deployment,
including that expensive CI skips review-only PRs) is covered by the
`review-tracking-adoption` skill in `.claude/skills/` -- the CI-skip
check is deliberately skill-based rather than part of
`audit-check.py`, because sorting a repository's checks into the three
classes (build CI, content scanner, whole-tree ratchet or contract
lint) differs per project and takes judgment.

## Conventions

- Working alongside other sessions: `docs/swarm.md`.
- Moving or renaming a module under `scripts/` means updating its entry in
  `docs/reading-guide.md`.
- Python: single quotes, no external dependencies in the audit scripts
  (stdlib plus the `git` and `gh` CLIs only).
- A template meant to be identical everywhere is a caller stub of
  `shakenfist/actions`, not a file to copy; anything else says in its
  README how drift in its copies is caught. The stub calls a reusable
  workflow at job level, never a composite action at step level: a
  composite action cannot set the job keys, so calling one directly
  leaves them in every copy. `docs/templates.md` has the convention
  (`mermaid-lint` is the one exemption until it is re-wrapped), and
  `CONVERTED_TEMPLATES` and `PENDING_WRAP` in
  `scripts/tests/test_templates.py` are what hold it.
- A new `PUSH-AUDIT.md` starts from a skeleton in `templates/push-audit/`.
- Some of the prose here is parsed. `audit/scope.py` reads the
  in-scope and excluded lists out of `docs/audits/README.md` by
  splitting it on literal phrases, and raises `ScopeParseError` unless
  those phrases still delimit a list of repository names -- so reword
  freely and let its two consumers, `AuditScopeIsStatedOnceTest` and
  the `scope-coverage` check, say when a phrase mattered. Likewise
  `UnmeasuredCriteriaTest` finds the paragraph of
  `docs/consistency-audits.md` naming the criteria with no check by
  its `UNMEASURED_ANCHOR` phrase, "at the time of writing", and fails
  unless exactly one paragraph carries it. Any new parse of a
  document by phrase gets the same treatment: a named constant and a
  guard, not a bare `split()`.
- This repository is audited by its own consistency audits. Two checks
  are N/A for stated reasons in `REPO_OVERRIDES` (its Python is never
  packaged, and it keeps `main` because it publishes no releases); see
  the excluded projects section of `docs/audits/README.md`.
