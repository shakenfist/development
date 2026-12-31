# Wave 1 for a Python repository

Not a runbook. Copy the contents of the two blocks into the
placeholders in a skeleton's mechanical checks, then replace
`<default-branch>`. Check the commands against `tox.ini`,
`.pre-commit-config.yaml` and the CI workflows.

## Commands

```
pre-commit run --all-files

# The unit tests, under stestr. Name the environment: a bare tox
# runs only what envlist says, which may be flake8 alone
tox -epy3

# flake8 over every tracked file, and so the line length too. Run it
# after the tests, which build the environment
git ls-files -z -- '*.py' ':!*_pb2*' | xargs -0r tox exec -e py3 -- flake8 --max-line-length=120
```

`tox -eflake8` is not on the list. Where it runs `flake8wrap.sh -HEAD`
it reads only the files changed since `HEAD~1`, so it misses every
earlier commit on the branch. So does a `pre-commit` hook that calls
it.

Change the list where the repository differs:

- If a `pre-commit` hook runs the tests (`entry: tox -epy3`), leave out
  `tox -epy3`, and check the hook runs under `--all-files`.
- If `pre-commit` runs flake8 itself over every file (the `flake8` hook
  from `pycqa/flake8`), leave out the last command.
- Add any other test environment that CI runs on a pull request, and
  `python3 -m build` if CI builds the package there.

## Checks on the diff

```
# Stray debug output. A command line tool prints on purpose: rule on
# each hit
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.py' | \
    grep -nE '^\+([^+].*)?(\bprint\(|\bbreakpoint\(|\bi?pdb\.set_trace\()'

# New lint suppressions and audit markers
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- ':!*.md' | \
    grep -nE '^\+.*(# *noqa|# *type: *ignore|pragma: no cover|shellcheck disable=|audit-ok:)'

# Dependencies: read every line added where they are declared
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- \
    pyproject.toml setup.py setup.cfg tox.ini '*requirements*.txt' | grep -nE '^\+[^+]'

# Touched source files over 800 lines, measured whole
git diff --name-only -z --diff-filter=d \
    "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.py' '*.sh' | \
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
