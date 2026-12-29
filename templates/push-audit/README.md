# Push audit runbook skeletons

A starting point for a repository that has no `PUSH-AUDIT.md`, the
audit run before a branch is pushed and at the end of a plan. Copy one
skeleton, fill it in, and from then on the file is that repository's
own.

The standards inside it are shared blocks, and those are not yours to
edit. **If the audit says a block is missing, stale or has drifted, the
fix is in
[`templates/shared-blocks/`](https://github.com/shakenfist/development/tree/main/templates/shared-blocks)
and not here**: copy the block it names again.

## Files

| File | For | Shape |
|------|-----|-------|
| `wave/PUSH-AUDIT.md` | Code that needs several reviewers | Mechanical checks, then four sub-agents |
| `flat/PUSH-AUDIT.md` | Code one session can review | One session, section by section |
| `docs/PUSH-AUDIT.md` | A repository whose product is its pages | As flat, with no test review or build |
| `mechanical/python.md` | Python | Commands and greps to paste in |
| `mechanical/rust.md` | Rust | The same |
| `mechanical/docs.md` | Markdown, with the `docs` skeleton | The same |
| `mechanical/patches.md` | Patches for upstream projects | The same |
| `README.md` | -- | This file |

## Which one to pick

Take `docs` if what the repository publishes is markdown. The evidence
is that it has no package to build and no test suite: no
`pyproject.toml`, `Cargo.toml` or equivalent. Example programs and
maintenance scripts do not change that: *Examples and scripts* covers
them, and holds the shared blocks about code and tests.

Otherwise the question is whether one session can read a typical
change and still answer every section well. Look at:

```
git ls-files 'docs/plans/PLAN-*' | wc -l
git log -m --first-parent --merges -n 20 --shortstat --format=%s
```

- Take `wave` if the repository runs master plans, whose last phase
  audits several landings at once, or if its changes often cross
  components, or if its security review needs a reader who does
  nothing else.
- Take `flat` if it is one component and its changes are read whole.
- If it is still unclear, take `flat`. It holds the same blocks, so
  moving to `wave` later is a matter of moving sections.

Size alone does not decide it. The repositories that use the two
shapes today overlap in both lines of code and lines per merge.

## Filling it in

A placeholder is written `[[FILL IN: what to write here]]` and may
run over several lines. Replace all of it, both pairs of brackets
included. Where it says it may be deleted, delete it if you have
nothing to say. The one other placeholder is the branch name,
`<default-branch>`, spelled as the range block spells it.

1. Copy the skeleton to `PUSH-AUDIT.md` at the top of the repository.
2. Set the branch, leaving the blocks alone. For `develop`:

   ```
   sed -i '/^<!-- shared-block: /,/^<!-- shared-block-end/!s/<default-branch>/develop/g' PUSH-AUDIT.md
   ```

3. Write *What a defect here breaks* before the rest, from what the
   repository does. It is the section that most needs its own words,
   and the other answers follow from it.
4. Fill in the commands and greps of the mechanical checks. Start from
   the file in `mechanical/` for the language, then correct it against
   `tox.ini`, `.pre-commit-config.yaml`, the `Makefile` and the CI
   workflows, not against another runbook. Run each one. A
   `pre-commit` hook may already run the tests, or may run neither them
   nor the linter. A lint wrapper often reads only the files in the last
   commit.
5. Fill in the rest. Where a question cannot apply, replace it with
   the one this repository does need, or delete it. Never delete a
   shared block: every repository carries the same ones.
6. Say in `AGENTS.md` that `PUSH-AUDIT.md` exists and when to run it.

Keep the range as written in every command you add:
`"${AUDIT_RANGE:-origin/<default-branch>...HEAD}"`, in quotes, with
options before it and paths after `--`.

## Checking the result

This must print nothing in a finished runbook. It blanks the shared
blocks first, because the range block has a `<default-branch>` of its
own that stays:

```
sed '/^<!-- shared-block: /,/^<!-- shared-block-end/s/.*//' PUSH-AUDIT.md | grep -nE '\[\[FILL IN|<default-branch>'
```

Run it on the untouched skeleton as well, where it must find every
placeholder.

Then check the range, which is the first thing to look at in any
adopted copy, because a wrong one makes every other check pass over
nothing. On a branch with a commit of its own, the `--shortstat`
command must print that commit's totals. Try each grep on a line it
should match. Last, run the criterion from a clone of
shakenfist/development:

```
python3 scripts/audit-check.py --repo-path <checkout> --repo-name <name> | grep -A2 '"id": "push-audit"'
```

## How drift is caught

Inside the shared blocks, by comparison. The `push-audit` criterion
checks every block in each repository's own `PUSH-AUDIT.md`, and a
test here checks the same blocks in these skeletons, so a skeleton
cannot hand out an old one.

Outside the blocks, nothing compares a copy with its skeleton, and
that is deliberate. The structure, the commands and the questions
belong to the repository, so a difference there is the file doing its
job. This is the opposite of `templates/source-size-ratchet/`, whose
script is compared byte for byte. Do not add such a comparison here. A
change to a skeleton reaches new adopters only; wording that every
repository must follow belongs in a shared block.
