# Export Repository Configuration Template

This template sets up daily export of GitHub repository configuration
(settings, rulesets, branch protection) to version control. When
configuration changes are detected, a PR is created for review.

## Files

| File | Destination | Description |
|------|-------------|-------------|
| `export-repo-config.yml` | `.github/workflows/export-repo-config.yml` | Daily export workflow |

## How it works

The workflow delegates to the shared reusable workflow in
[shakenfist/actions](https://github.com/shakenfist/actions). It
runs daily at 00:30 UTC and can be triggered manually.

When repository configuration has changed since the last export,
the shared workflow creates a PR with the updated settings for
review.

shakenfist/actions carries a file at the same relative path,
[`.github/workflows/export-repo-config.yml`](https://github.com/shakenfist/actions/blob/main/.github/workflows/export-repo-config.yml).
That is the reusable workflow itself -- the `uses:` target above --
not a copy of this caller template, and it is not expected to be
byte-identical to it. A fleet-wide comparison of this template's
copies should treat that repository's file as out of scope rather
than as a stale or drifted copy.

## Customisation

This workflow is project-agnostic and is copied directly with no
modifications. The `export-repo-config` audit criterion compares the
copy with this template byte for byte, so a change here has to be
re-synced to every adopter.

## Prerequisites

- The shared workflow in `shakenfist/actions`
- The caller workflow must set `permissions: contents: write`
  and `pull-requests: write` so the default token can push
  branches and create PRs
- No `secrets: inherit` on the calling job. The shared workflow
  reads no secrets, so inheriting would only hand every secret the
  repository holds to a workflow in another repository. The
  template passed it until September 2026; delete the line from an
  older copy. The `export-repo-config` audit criterion reports it.

## Projects using this template

| Project | Status |
|---------|--------|
| [shakenfist](https://github.com/shakenfist/shakenfist) | Live (full implementation) |
| [imago](https://github.com/shakenfist/imago) | Live |
| [occystrap](https://github.com/shakenfist/occystrap) | Live |
| [agent-python](https://github.com/shakenfist/agent-python) | Added |
