# Shaken Fist Development Documentation

This repository contains development documentation, guides, and learnings from
the Shaken Fist project.

## Documentation

- [Reading Guide](https://github.com/shakenfist/development/blob/main/docs/reading-guide.md) -- An order to read
  the automation in, and what to look at in each file
- [Audit Specifications](https://github.com/shakenfist/development/blob/main/docs/audits/README.md) -- What we expect
  of every Shaken Fist project: one page per criterion,
  and which repositories are in scope, excluded,
  or audited for part of it
- [Consistency Audits](https://github.com/shakenfist/development/blob/main/docs/consistency-audits.md) -- How the weekly
  audit runs and how to add a criterion
- [Automated PR Review with Claude Code](https://github.com/shakenfist/development/blob/main/docs/automated-pr-review.md) -- How we use
  Claude Code to automate code review
- [CI Review Automation](https://github.com/shakenfist/development/blob/main/docs/ci-review-automation.md) -- Workflow templates
  for bot-triggered reviews
- [Release Automation](https://github.com/shakenfist/development/blob/main/docs/release-automation.md) -- Automated PyPI releases
  with Sigstore signing and trusted publishers
- [Code Review Tracking](https://github.com/shakenfist/development/blob/main/docs/code-review-tracking.md) -- Whole-codebase
  human review: weAudit, signed commits,
  and a by-hand script that stamps and prunes a per-repo REVIEWS.md
- [Fork Pull Requests](https://github.com/shakenfist/development/blob/main/docs/ci.md) -- How a pull request
  from a fork is handled: a maintainer
  approves before any lane runs
- [Measuring Renovate](https://github.com/shakenfist/development/blob/main/docs/renovate-measurement.md) -- How the pull
  requests, CI time, run cadence and security latency Renovate costs
  the fleet are counted over a window, and what bounds a later re-run
- [Working as a Swarm](https://github.com/shakenfist/development/blob/main/docs/swarm.md) -- How several Claude Code
  sessions coordinate on one tree: naming, rosters, ownership and
  what a peer cannot authorise
- [Plan Retirement](https://github.com/shakenfist/development/blob/main/docs/plan-retirement.md) -- How finished
  plans are retired after 90 days: reasoning moved into docs/ and
  future work filed as issues

## Consistency Audits

The [`docs/audits/`](https://github.com/shakenfist/development/tree/main/docs/audits) directory contains one file per audit
criterion, each independently checkable. See
[`docs/audits/README.md`](https://github.com/shakenfist/development/blob/main/docs/audits/README.md) for the full index, and
[`docs/consistency-audits.md`](https://github.com/shakenfist/development/blob/main/docs/consistency-audits.md) for how
the system works and how to add an audit item.

Audits run automatically via
[`.github/workflows/consistency-audit.yml`](https://github.com/shakenfist/development/blob/main/.github/workflows/consistency-audit.yml),
which clones each target repo weekly and checks it using
[`scripts/audit-check.py`](https://github.com/shakenfist/development/blob/main/scripts/audit-check.py). Results are
used by [`scripts/audit-manage-issues.py`](https://github.com/shakenfist/development/blob/main/scripts/audit-manage-issues.py)
to create and close GitHub issues on the target repos.

## Templates

Standardised configuration files for rolling out infrastructure
to Shaken Fist projects. Some of these are caller stubs that delegate
their work to `shakenfist/actions` rather than files to copy --
[`docs/templates.md`](https://github.com/shakenfist/development/blob/main/docs/templates.md)
says which, why, and how the convention is held:

- [`templates/release-automation/`](https://github.com/shakenfist/development/tree/main/templates/release-automation) --
  `release.yml` workflow and `RELEASE-SETUP.md` for PyPI releases
- [`templates/release-automation-rust/`](https://github.com/shakenfist/development/tree/main/templates/release-automation-rust) --
  `release.yml` workflow and release scripts for Rust projects
- [`templates/ci-review-automation/`](https://github.com/shakenfist/development/tree/main/templates/ci-review-automation) --
  Bot-triggered workflow for PR re-review, and the lane that publishes
  a staged review
- [`templates/issue-fix/`](https://github.com/shakenfist/development/tree/main/templates/issue-fix) --
  Idle bug fixer: triages open GitHub issues and has Claude Code
  propose a fix for the best candidate as a draft PR
- [`templates/renovate/`](https://github.com/shakenfist/development/tree/main/templates/renovate) --
  Renovate dependency updater workflow and configuration
- [`templates/export-repo-config/`](https://github.com/shakenfist/development/tree/main/templates/export-repo-config) --
  Daily repository configuration export and drift detection
- [`templates/codeql/`](https://github.com/shakenfist/development/tree/main/templates/codeql) --
  CodeQL code scanning for public repositories
- [`templates/pin-indirect-dependencies/`](https://github.com/shakenfist/development/tree/main/templates/pin-indirect-dependencies) --
  Daily workflow to reconcile pinned transitive Python dependencies,
  adding new pins and removing stale ones (applications only --
  libraries deliberately leave resolution to their consumers)
- [`templates/issue-link-check/`](https://github.com/shakenfist/development/tree/main/templates/issue-link-check) --
  Reports a pull request whose issue-closing stanza GitHub will not act
  on, such as a backticked one
- [`templates/mermaid-lint/`](https://github.com/shakenfist/development/tree/main/templates/mermaid-lint) --
  Renders every mermaid diagram in a repository's markdown on pull
  requests that touch markdown, so a diagram that does not parse fails
  CI rather than a documentation page
- [`templates/security-policy/`](https://github.com/shakenfist/development/tree/main/templates/security-policy) --
  The `SECURITY.md` every public repository carries: private reporting
  through GitHub, response times and coordinated disclosure
- [`templates/review-tracking/`](https://github.com/shakenfist/development/tree/main/templates/review-tracking) --
  The `prune-reviews` workflow, its script and the by-hand wrapper
  for repositories adopted into code review tracking
- [`templates/push-audit/`](https://github.com/shakenfist/development/tree/main/templates/push-audit) --
  Skeletons for a repository's first `PUSH-AUDIT.md`, and mechanical checks
  to paste into them
- [`templates/shared-blocks/`](https://github.com/shakenfist/development/tree/main/templates/shared-blocks) --
  Versioned blocks of canonical wording embedded verbatim across
  repositories, in each one's `PUSH-AUDIT.md` and
  `PLAN-TEMPLATE.md`
- [`templates/merge-process/`](https://github.com/shakenfist/development/tree/main/templates/merge-process) --
  Merging an external PR: shared blocks, no file to copy
- [`templates/source-size-ratchet/`](https://github.com/shakenfist/development/tree/main/templates/source-size-ratchet) --
  A pre-commit hook that failed a source file over 1,500 lines, or a
  long comment block, growing without a stated reason; being removed
  under [PLAN-size-audit.md](https://github.com/shakenfist/development/blob/main/docs/plans/PLAN-size-audit.md)
- [`templates/audit-range/`](https://github.com/shakenfist/development/tree/main/templates/audit-range) --
  The script that decides which commits a push audit reads, and its tests

## Claude Code Skills

This repository carries project-level Claude Code skills in
[`.claude/skills/`](https://github.com/shakenfist/development/tree/main/.claude/skills):

- **standards-alignment** -- the workflow for bringing a repository up
  to the consistency standards, one update per commit, and adding it
  to the weekly audit fleet
- **review-tracking-adoption** -- deploying the human code review
  tracking tooling to a repository and verifying the deployment,
  including that expensive CI skips review-only pull requests
- **diagram-conversion** -- converting ASCII-art diagrams to mermaid,
  and deciding which ones should stay as ASCII

## Shared GitHub Actions

The [shakenfist/actions](https://github.com/shakenfist/actions) repository
contains reusable GitHub Actions used across Shaken Fist projects:

- **pr-bot-trigger** - Handles `@shakenfist-bot` trigger comments on PRs
  (permission checks, reactions, messages)
- **review-pr-with-claude** - Runs automated code reviews using Claude Code

These actions reduce duplication and ensure consistent behavior across projects.

## Projects Using These Automations

Most Shaken Fist projects have Claude Code-powered automated review
and bot-triggered re-reviews. Whether each audited project's review
automation is compliant is measured weekly rather than listed
here: see
[the compliance page](https://github.com/shakenfist/development/blob/main/docs/audits/compliance.md#ci-review-automation).

## About Shaken Fist

Shaken Fist is a deliberately minimal cloud orchestration system. For more
information, visit [shakenfist.com](https://shakenfist.com).

## License

Apache 2.0
