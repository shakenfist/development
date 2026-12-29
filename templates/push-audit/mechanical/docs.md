# Wave 1 for a documentation repository

Not a runbook. Copy the contents of the two blocks into the
placeholders in the `docs` skeleton's mechanical checks, then replace
`<default-branch>`. Check the commands against
`.pre-commit-config.yaml` and the CI workflows.

## Commands

```
# The markdown linter and the other hooks
pre-commit run --all-files

# Renders every mermaid diagram. Needs docker and a clone of
# shakenfist/actions
tools/mermaid-lint.sh
```

Leave out the second where there is no such script. There is no test
suite and nothing to build.

## Checks on the diff

```
# Prose over 80 columns, where AGENTS.md sets that width and the
# linter does not. Tables and long links are fine
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.md' ':!PUSH-AUDIT.md' | \
    grep -nE '^\+[^+].{80,}'

# New lint suppressions and audit markers
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- ':!PUSH-AUDIT.md' | \
    grep -nE '^\+.*(markdownlint-(disable|configure)|# *noqa|shellcheck disable=|audit-ok:)'

# What the examples install or pull in
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- ':!*.md' | \
    grep -nE '^\+([^+].*)?(\b(pip|apt|apt-get|dnf) install\b|\bimage:|\bFROM )'

# Touched example and script files over 800 lines, measured whole
git diff --name-only -z --diff-filter=d \
    "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.c' '*.h' '*.s' '*.py' '*.sh' | \
    xargs -0r wc -l | sort -rn | awk '$1 > 800 && $2 != "total"'
```

There is no grep for stray debug output, because examples print on
purpose.

There is no grep for plan references in code. The pages are markdown,
which that grep excludes. The `plan-phase-references` audit reads the
pages, and `plan-history-in-source` reads the examples.
