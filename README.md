# Shaken Fist Development Documentation

This repository contains development documentation, guides, and learnings from
the Shaken Fist project.

## Documentation

- [Audit Specifications](https://github.com/shakenfist/development/blob/main/docs/audits/README.md) -- What we expect
  of every Shaken Fist project: one page per criterion, saying what
  is checked and why, plus which repositories are in scope, excluded,
  or audited for part of it
- [Consistency Audits](https://github.com/shakenfist/development/blob/main/docs/consistency-audits.md) -- How the weekly
  audit runs, files and closes issues, and how to add a criterion or
  bring a repository into scope
- [Automated PR Review with Claude Code](https://github.com/shakenfist/development/blob/main/docs/automated-pr-review.md) -- How we use
  Claude Code to automate code review
- [CI Review Automation](https://github.com/shakenfist/development/blob/main/docs/ci-review-automation.md) -- Workflow templates
  for bot-triggered reviews, retests and test fixing
- [Release Automation](https://github.com/shakenfist/development/blob/main/docs/release-automation.md) -- Automated PyPI releases
  with Sigstore signing and trusted publishers
- [Code Review Tracking](https://github.com/shakenfist/development/blob/main/docs/code-review-tracking.md) -- Whole-codebase
  human review: weAudit for in-editor tracking, signed commits for
  attestation, and [`scripts/review-tracking.py`](https://github.com/shakenfist/development/blob/main/scripts/review-tracking.py),
  run by hand from target repositories, which stamps reviews with blob
  SHAs, prunes them when their files change, and generates a per-repo
  REVIEWS.md that each target's `prune-reviews` workflow prunes against and imports from
- [Fork Pull Requests](https://github.com/shakenfist/development/blob/main/docs/ci.md) -- How a pull request
  from a fork is handled here: a maintainer approves before any lane
  runs, and what each lane then does with the branch's own code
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
  Bot-triggered workflows for PR review and retest, and the lane that
  publishes a staged review
- [`templates/test-drift-fix/`](https://github.com/shakenfist/development/tree/main/templates/test-drift-fix) --
  Automatic test fixing with Claude Code (for projects with large
  test suites)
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
  on, which is what a backticked stanza or a commit-message-only stanza in
  a merge queue repository amounts to; standalone it goes red without
  blocking, and merge queue repositories add the job to their existing
  enqueue gate instead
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
- [`templates/shared-blocks/`](https://github.com/shakenfist/development/tree/main/templates/shared-blocks) --
  Versioned blocks of canonical wording embedded verbatim across
  repositories, in each one's `PUSH-AUDIT.md` and
  `PLAN-TEMPLATE.md`
- [`templates/merge-process/`](https://github.com/shakenfist/development/tree/main/templates/merge-process) --
  Merging an external PR: shared blocks, no file to copy
- [`templates/source-size-ratchet/`](https://github.com/shakenfist/development/tree/main/templates/source-size-ratchet) --
  A pre-commit hook that fails when a source file over 1,500 lines
  grows, or a new one crosses the line, or a file's comment-block
  length grows, without a stated reason recorded in a checked-in
  baseline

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
and bot-triggered retests. Whether each audited project's review
automation is compliant is measured weekly rather than listed
here: see
[the compliance page](https://github.com/shakenfist/development/blob/main/docs/audits/compliance.md#ci-review-automation).

## About Shaken Fist

Shaken Fist is a deliberately minimal cloud orchestration system. For more
information, visit [shakenfist.com](https://shakenfist.com).

## License

Apache 2.0
