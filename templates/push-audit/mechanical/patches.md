# Wave 1 for a repository of patches for upstream projects

Not a runbook. Copy the contents of the two blocks into the
placeholders in a skeleton's mechanical checks, then replace
`<default-branch>`. Delete the skeleton's own *Unfinished work* grep:
it reads the context lines of a patch as additions. Check the commands
against `.pre-commit-config.yaml` and the CI workflows.

## Commands

```
# The linters, the checks on patch files and the unit tests
pre-commit run --all-files
```

Then, for each series the range touches, check that it applies and
passes the upstream's tests, the way the repository documents it (an
apply script, or `git am` onto the recorded base). Run any pre-push
linter it ships against the applied tree.

## Checks on the diff

A diff of a patch file has two columns of markers. The greps on patches
have git mark added lines with `>`, so that `>+` is a line the patch
adds, `>-` one it removes and `> ` its context. A line of a commit
message starts `>` and then text, or four spaces and text in a patch
saved from `git log` or `git show`. A message line that starts `-` or
is indented further looks like patch content, so read the messages too.

```
# Unfinished work in the repository's own files
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- ':!*.md' ':!*.patch' ':!*.patch-message' | \
    grep -nE '^\+.*\b(TODO|FIXME|HACK|XXX)\b'

# Unfinished work that a patch would add upstream
git diff --output-indicator-new='>' "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- \
    '*.patch' '*.patch-message' ':(exclude,glob)docs/**/plans/**' | \
    grep -nE '^>( {4}([^ ].*)?|[^ @-].*)?\b(TODO|FIXME|HACK|XXX)\b'

# Plan phase, step or decision numbers, and plan file names, in the
# repository's own code
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- \
    ':!*.md' ':!*.patch' ':!*.patch-message' ':(exclude,glob)docs/**/plans/**' | \
    grep -niE '^\+([^+].*)?(\bphases?\s+[0-9]+[a-z]*\b|\bphase-[0-9]+\b|\bdecisions?\s+[0-9]+\b|\bsteps?\s+[0-9]+[a-z]+\b|\bsteps?-[0-9]+[a-z]+\b|PLAN-[A-Za-z0-9._-]+\.md)'

# The same, in what a patch would send upstream, where our plans mean
# nothing
git diff --output-indicator-new='>' "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- \
    '*.patch' '*.patch-message' ':(exclude,glob)docs/**/plans/**' | \
    grep -niE '^>( {4}([^ ].*)?|[^ @-].*)?(\bphases?\s+[0-9]+[a-z]*\b|\bphase-[0-9]+\b|\bdecisions?\s+[0-9]+\b|\bsteps?\s+[0-9]+[a-z]+\b|\bsteps?-[0-9]+[a-z]+\b|PLAN-[A-Za-z0-9._-]+\.md)'

# A bare plan label in the repository's own code. It is a command of
# its own because the greps above fold case, where `d8`, `d1` and `d10`
# are hex bytes and ordinary identifiers.
# A capitalised hex byte or a disk cluster name hits it too, so a
# hit is a candidate the person pushing judges.
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- \
    ':!*.md' ':!*.patch' ':!*.patch-message' ':(exclude,glob)docs/**/plans/**' | \
    grep -nE '^\+([^+].*)?\bD[0-9]{1,2}\b'

# The same, in what a patch would send upstream
git diff --output-indicator-new='>' "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- \
    '*.patch' '*.patch-message' ':(exclude,glob)docs/**/plans/**' | \
    grep -nE '^>( {4}([^ ].*)?|[^ @-].*)?\bD[0-9]{1,2}\b'

# Debug output and lint suppressions that a patch adds
git diff --output-indicator-new='>' "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.patch' | \
    grep -nE '^>\+.*(\bprint[fk]?\(|\bbreakpoint\(|pdb\.set_trace|# *noqa|# *type: *ignore|# *nosec|audit-ok:)'

# Credit in a commit message. Check each against the upstream's policy
# on AI assistance
git diff --output-indicator-new='>' "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- \
    '*.patch' '*.patch-message' | grep -niE '^>( {4})?(co-authored-by|assisted-by|generated-by):'

# A sign-off in a staged series. Where a human adds it just before
# sending, its absence is what stops the patch being mailed by accident
git diff --output-indicator-new='>' "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- 'upstream/*.patch' | \
    grep -nE '^>Signed-off-by:'

# A change to whether a series is carried, submitted or already sent
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*config.yaml' series.yaml | \
    grep -nE '^[-+] *(disposition|submitted|status):'

# Dependencies: patches in the range that change where upstream
# declares them, then the hooks' own
git diff --name-only -z --diff-filter=d "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.patch' | \
    xargs -0r grep -HE '^\+\+\+ b/(.*/)?([^/]*requirements[^/]*\.txt|pyproject\.toml|setup\.cfg|bindep\.txt|Cargo\.toml)'
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- .pre-commit-config.yaml | \
    grep -nE '^\+.*additional_dependencies'

# Lines over 120 characters in the repository's own Python. A patch
# follows its upstream's limit, which the upstream's linter checks
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.py' | grep -nE '^\+[^+].{120,}'

# Touched source files of the repository's own over 800 lines
git diff --name-only -z --diff-filter=d \
    "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.py' '*.sh' | \
    xargs -0r wc -l | sort -rn | awk '$1 > 800 && $2 != "total"'
```

The repository's own tools have no debug-output grep, because they
report by printing.
