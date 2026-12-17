<!-- shared-block: fork-safe-check v1 -->
Fork-safe check (shared block; do not edit -- the canonical copy
lives in shakenfist/development at
`templates/shared-blocks/fork-safe-check.md`):

A check can run on a fork pull request with no approval at all only
when all four of these hold:

1. the tool and its entry point come from the base branch;
2. its configuration comes from the base branch;
3. it reads the branch as *data* and never imports or executes it;
4. it installs no dependency the branch chose.

Condition 3 splits tools that get lumped together. `flake8`
qualifies on it: pyflakes and pycodestyle parse an AST and never
import the module under test. It meets condition 2 only with the
base branch's configuration (`--isolated`, or `--config` naming the
base branch's copy), because flake8 discovers `setup.cfg`, `tox.ini`
and `.flake8` from the tree it runs in and `[flake8:local-plugins]`
executes code the branch supplies. `tox -e flake8` does not qualify,
because the branch's `tox.ini` chooses both the dependency set and
the command -- same tool, opposite verdict. `mypy` likewise qualifies
only with the base branch's configuration, because plugins named in
configuration execute. `stestr` and `pytest` never qualify at all,
whatever they are pointed at, because running a test suite
executes the branch.

"Comes from the base branch" is a statement about the bytes that are
read, not about a file of that name existing in whatever the job
checked out. A tool, an entry point or a configuration file the
branch can edit is the branch's, however it reaches the runner.

These four conditions are a rubric a person reads against a lane and
not a check a machine can run: existence is assertable and safety is
not, so no audit criterion can assert that a lane *satisfies* them,
only that the wording is present for a reader to apply.
<!-- shared-block-end -->
