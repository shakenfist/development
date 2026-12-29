# Audit range template

A push audit that reads the wrong commits usually reads none, and an
audit of nothing looks exactly like a clean one. `git diff` prints
nothing for a branch that has already merged, and also when it is
pointed at a ref that is not there and nobody reads its status. A
local default branch that is out of date fails the other way, by
quietly adding other people's work.

`audit-range.sh` is the part of an audit script that decides which
commits are being audited. It either names them or fails, and its
functions either read all of them or fail. What to look for in them
stays with each repository.

It is offered and not required. A runbook whose checks are commands
to paste needs only the `AUDIT_RANGE` variable (see *Scripts and
inline commands*), and gains nothing from a script.

## Files

| Template | Copies to | Purpose |
| --- | --- | --- |
| `audit-range.sh` | `tools/audit/audit-range.sh` | The resolver. Sourced by the audit scripts, or run to turn merges into a range |
| `test-audit-range.sh` | `tools/audit/test-audit-range.sh` | Its tests |
| `README.md` | -- | This file |

Both scripts copy with no per-project substitution and have to stay
byte-identical to these, so that a review of the template is a review
of every copy. They name no default branch for that reason. Change
them here and re-sync, rather than editing a copy. The
[`audit-range-template`](https://github.com/shakenfist/development/blob/main/docs/audits/audit-range-template.md)
audit catches drift: it compares both copies with these byte for byte,
and fails where an older resolver is still there or no workflow names
the tests.

## Adopting it

1. Copy both scripts to `tools/audit/`, and keep them executable.
   They need bash 4.4 and git, and `timeout` from coreutils.
2. Source the resolver from each audit script and resolve before the
   first check, so that a mistyped range costs seconds and not a
   build. Test only for failure, and exit with a status of the
   script's own:

   ```bash
   cd "$(git rev-parse --show-toplevel)" || exit 5
   # shellcheck source=tools/audit/audit-range.sh
   . tools/audit/audit-range.sh
   audit_range_resolve || exit 6
   ```

3. Print the summary last, and fail if it does. This is what stops a
   run whose build and tests passed from reporting success over a
   branch with nothing on it:

   ```bash
   audit_range_summary || exit 6
   ```

4. Run `tools/audit/test-audit-range.sh` from a CI workflow step. It
   builds its own repositories and takes a few seconds, with no
   network and no history of the checkout it runs in, so a shallow
   checkout is enough. It is safe as a git hook too, but a hook alone
   does not run in CI everywhere.
5. Where the repository baselines comment blocks, list both paths in
   `tools/comment-block-exclude`, as `templates/source-size-ratchet/`
   in shakenfist/development asks for every byte-identical copy.

## Choosing the range

`AUDIT_RANGE` is the only input.

| `AUDIT_RANGE` | What is audited |
| --- | --- |
| Unset or empty | The branch: `origin/<default>...HEAD`, where the default branch is whatever `origin` says it is |
| `A..B` | From `A` to `B`, where `A` is an ancestor of `B` |
| `A...B` | From the merge base of the two to `B` |
| Several of those, separated by whitespace | Each one, together, and nothing that lies between them |

Work that has landed is outside the default range, because the
default branch already has it. Name its landings instead. For a merge
commit that is `<sha>^1..<sha>`, and for commits that landed without
one it is `<first>^..<last>`. Merges can be derived, which also checks
that each one is a merge, did land and is in order:

```bash
AUDIT_RANGE="$(tools/audit/audit-range.sh <merge-sha> ...)" || exit 1
export AUDIT_RANGE
```

Keep those as two lines. `export` on the first would hide the script's
exit status, and an empty value would mean the default range. In case
they are joined anyway, a derivation that fails prints
`derivation-failed`, which the next resolve refuses.

**Give landings in the order they landed**, oldest first. Content is
read as of the last one, so an earlier commit in that place would show
files from before the change. Out-of-order members are refused.
`git log --format=%H` prints newest first; add `--reverse`.

**Uncommitted changes are never audited.** Content is read from the
last commit in the range and not from the working tree, whatever is
checked out. The resolver warns when there are changes, or files that
were never added, and the summary repeats it. Commit first.

**Fetch first.** The resolver never writes to the clone it runs in, so
it does not fetch. The default range is as fresh as the last
`git fetch origin`. A local branch is never used in its place, so a
merge that has not been pushed has not landed.

**`git remote set-head origin -a`** is worth running once in a clone
that has no `refs/remotes/origin/HEAD`, which is common in CI. Without
that ref the resolver has to ask the remote for its default branch on
every run. It is left to you because it writes to the clone. Run it
again if the remote's default branch is ever renamed.

**`A..B` needs `A` to be an ancestor of `B`**, and is refused if it is
not. Reversed ends, or two dots from a branch that has since moved on,
would show what others added as deletions, and a check for what was
added would find nothing. For a branch, use three dots.

## Functions

`audit_range_resolve` sets two variables:

- `AUDIT_RANGE_MEMBERS`, an array with one `<base-sha>..<head-sha>`
  for each range, `A...B` having been reduced to its merge base. It is
  empty if the default range is. `${member%%..*}` and `${member#*..}`
  are the ends.
- `AUDIT_RANGE_HEAD`, the commit that content is read at. With no
  members it is `HEAD`, so a check of the whole tree still works.

It prints its warnings on stderr and nothing on stdout. Call it in the
shell that needs the answer: in a `$(...)`, or a pipeline, both
variables are lost.

| Function | Prints |
| --- | --- |
| `audit_range_files [pathspec...]` | The paths the members changed, NUL-separated, without any that are gone at `AUDIT_RANGE_HEAD` |
| `audit_range_show <path>` | That file at `AUDIT_RANGE_HEAD`. For a path that is not there it prints nothing and fails |
| `audit_range_diff <args>` | `git diff <args>` of each member in turn |
| `audit_range_member_diff <member> <args>` | The same for one member, for a caller that writes something between them |
| `audit_range_summary` | What was audited, and every warning again. Fails if there were no members |

Pathspecs for the two diffs go after a `--`, as they do for `git
diff`. Some questions have no function because git answers them:

```bash
# Files added, or every path touched, deleted ones included.
audit_range_diff --diff-filter=A --name-only -z
audit_range_diff --name-only -z | sort -zu
# Every file in a directory, whether or not the range changed it.
git ls-tree -r -z --name-only "$AUDIT_RANGE_HEAD" -- src
```

A reader prints all of its answer or none of it, and fails with a
message if there is something it could not read, or if no range has
been resolved. Its status still has to be looked at, and a process
substitution hides one, so wait for it:

```bash
mapfile -d '' -t files < <(audit_range_files '*.py')
wait "$!" || exit 6
for file in "${files[@]}"; do
    audit_range_show "$file" | grep -n 'TODO' | sed "s|^|$file:|"
done
```

Each diff has the settings that change git's output pinned to git's
defaults, so a user's `diff.noPrefix` or `color.diff` does not stop a
check matching. Options passed to the function still apply. The
exceptions are the settings of a diff driver that the repository's own
`.gitattributes` names, such as `diff.<driver>.xfuncname`. Do not pass
`--quiet` or `--exit-code`, which make a difference look like a
failure.

## Exit statuses

| Status | Meaning | What to do |
| --- | --- | --- |
| 0 | The range resolved. It may be an empty default, with a warning | |
| 65 | Bad range: `AUDIT_RANGE`, or the merges given to a direct run | The message names the range at fault and what to write |
| 69 | No default: the default branch could not be found or compared | Run the command in the message, or set `AUDIT_RANGE` |

`audit_range_resolve` returns these and a direct run exits with them.
A reader that fails returns some other non-zero status. An audit
script should not pass any of them on: it numbers its own.

**An empty default range warns, and an empty explicit one is fatal.**
Somebody who runs the audit on a branch that has already merged still
wants the checks that cover the whole tree, and the summary tells them
that no commit was read. Somebody who names a range is asking for that
range to be audited, so finding nothing in it is a mistake in the
range. That includes one landing of several that changed nothing,
which should be left out, with a note in the audit's record that it
was read and was empty.

**Not finding the default branch is fatal too.** A shallow clone has
too little history to say what is on the branch, and carrying on would
report a pass over nothing.

## Scripts and inline commands

A command written out in a runbook takes one range, in quotes, with
the repository's default branch spelled in it:

```bash
git diff "${AUDIT_RANGE:-origin/<default-branch>...HEAD}" -- '*.py'
```

`git diff` takes one range, so with several landings that command is
run once for each. A script that uses this resolver takes the whole
list at once. The two agree about what is audited: every landing, and
nothing between them. Do not leave a list in `AUDIT_RANGE` and paste
an inline command, which git will refuse.
