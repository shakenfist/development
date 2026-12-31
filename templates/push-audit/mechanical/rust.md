# Wave 1 for a Rust repository

Not a runbook. Copy the contents of the two blocks into the
placeholders in a skeleton's mechanical checks, then replace
`<default-branch>`. Check the commands against
`.pre-commit-config.yaml`, the `Makefile` and the CI workflows.

## Commands

```
# Includes rustfmt and clippy over the workspace, in the build image
pre-commit run --all-files

# cargo test, in the build image
make test
```

Nothing Rust runs on the host, so never add a bare `cargo` command.
Change the list where the repository differs:

- If no `pre-commit` hook runs rustfmt and clippy, add `make lint`.
- Add what CI builds or tests that `make test` does not, such as a
  `--no-default-features` build for a `no_std` library, run through the
  build image as CI runs it.
- Add `make deny` where there is a `deny.toml`.

## Checks on the diff

```
# Lines over 100 characters. rustfmt leaves long comments and
# strings alone
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.rs' | grep -nE '^\+[^+].{100,}'

# Stray debug output. A command line tool prints on purpose: rule on
# each hit
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.rs' | \
    grep -nE '^\+([^+].*)?(\bdbg!|\be?print(ln)?!)'

# New lint suppressions and audit markers
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- ':!*.md' | \
    grep -nE '^\+.*(#!?\[(allow|expect)\(|#!?\[cfg_attr\(.*(allow|expect)\(|rustfmt::skip|shellcheck disable=|audit-ok:)'

# Dependencies: lines added to a manifest, and crates new to the lock
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*Cargo.toml' | grep -nE '^\+[^+]'
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*Cargo.lock' | grep -nE '^\+name = '

# Touched source files over 800 lines, measured whole
git diff --name-only -z --diff-filter=d \
    "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.rs' '*.py' '*.sh' | \
    xargs -0r wc -l | sort -rn | awk '$1 > 800 && $2 != "total"'

# Plan phase, step or decision numbers, and plan file names, in code
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- ':!*.md' ':(exclude,glob)docs/**/plans/**' | \
    grep -niE '^\+([^+].*)?(\bphases?\s+[0-9]+[a-z]*\b|\bphase-[0-9]+\b|\bdecisions?\s+[0-9]+\b|\bsteps?\s+[0-9]+[a-z]+\b|\bsteps?-[0-9]+[a-z]+\b|PLAN-[A-Za-z0-9._-]+\.md)'

# A bare plan label. It is a command of its own because the grep above
# folds case, where `d8`, `d1` and `d10` are hex bytes and ordinary
# identifiers.
# A capitalised hex byte or a disk cluster name hits it too, so a
# hit is a candidate the person pushing judges.
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- ':!*.md' ':(exclude,glob)docs/**/plans/**' | \
    grep -nE '^\+([^+].*)?\bD[0-9]{1,2}\b'
```
