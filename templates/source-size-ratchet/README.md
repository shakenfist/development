# Source size ratchet template

**Being removed under docs/plans/PLAN-size-audit.md; do not adopt.**

A file that is already too long rarely gets there in one pull request.
It grows a few dozen lines at a time, each landing reviewed on its own
merits, and none of them is the one that made it large: "this file was
already huge" is not a finding against the branch in front of the
reviewer. A review scoped to a diff cannot see growth that only shows
up across fifty diffs. This template closes that gap.

The evidence for it is the fleet's own. In the three weeks after the
`source-file-size` shared block started telling every push audit that
a file over 1,500 lines wants a stated reason to stay whole, every one
of the largest files kept growing -- `shakenfist/mariadb.py` by 437
lines over nine landings, ryll's `app.rs` by 295 over six, and two of
the largest test suites in shakenfist/development -- the repository
that wrote the block -- by 724 lines between them. Over the preceding months
`mariadb.py` grew on 73 of 74 landings at a median of 36 lines each,
and instar's `main.rs` grew on all 19 of its landings at a median of
235: one shape is slow and one is lumpy, and an advisory sentence
caught neither.

The ratchet makes growth a decision rather than a drift. Every file
over 1,500 lines is listed in a baseline with its current length. A
listed file may stay that long for ever; it may not grow far (5%, see
Headroom below), and no new file may cross the line, unless the pull
request that does it also edits the baseline -- a one-line diff a
reviewer cannot scroll past.

It is the enforcement half of the `source-file-size` shared block
(shakenfist/development's `templates/shared-blocks/source-file-size.md`),
which is the policy half: what a reviewer should ask of a long file,
and why splitting at a line number rather than a seam is worse than
not splitting at all. The same walk ratchets comment blocks against a
baseline of their own, as the enforcement half of the
`comment-proportion` shared block
(`templates/shared-blocks/comment-proportion.md`), which is the policy
half; see *Comment blocks* below.

## Files

| File | Destination | Description |
|------|-------------|-------------|
| `source-size-ratchet.py` | `tools/source-size-ratchet.py` | The check; stdlib Python 3, copied verbatim |
| `pre-commit-hook.yaml` | merged into `.pre-commit-config.yaml` | A `repo: local` hook stanza, `pass_filenames: false` |
| `ci-job.yaml` | pasted into a workflow's `jobs:` map | Optional: a fork-guarded CI job, for repositories whose CI runs hooks individually |
| -- | `tools/source-size-baseline` | Written by the adopting repository on adoption: one `<lines> <path>` per oversize file, sorted by path |
| -- | `tools/source-size-exclude` | Optional, written by the adopting repository: generated or vendored trees, one glob per line, each with a `#` comment saying why |
| -- | `tools/comment-block-baseline` | Written by the adopting repository to adopt the comment pass: one `<total> <longest> <path>` per file with an oversize comment block, sorted by path |
| -- | `tools/comment-block-exclude` | Optional, the comment pass's own exclude file, in the same format as `tools/source-size-exclude` |
| `README.md` | -- | This file |

The script copies with no per-project substitution, and should stay
byte-identical to this one: its threshold is a constant rather than a
flag for that reason, so that one review of the template is a review
of every copy. Change it here and re-sync, rather than editing a copy.

## What it counts

- **Tracked files only.** The list comes from `git ls-files`, so
  `target/`, `.cargo-cache/`, virtualenvs and anything else untracked
  are never seen, with no list to maintain. A tracked path that is not
  a regular file in the working tree -- deleted, a symlink, a
  submodule -- is skipped.
- **Source only:** `.py .rs .ts .tsx .mts .cts .js .jsx .mjs .cjs .go
  .sh .c .h .cc .cpp .cxx .hh .hpp .css`.
  Markdown, data, configuration and lock files are not counted, and
  neither is a file with no extension, such as a script known only by
  its shebang. A repository adopting another language widens the list
  in the template, for the whole fleet. The comment pass is
  extension-driven too, but from its own map: `#` for `.bash .cfg .py
  .sh .toml .yaml .yml`, and `//` for the C-family, JavaScript,
  TypeScript, Go and Rust extensions. `.css` has no line comment and
  is not in it. So the comment pass reads configuration the length
  pass does not, and a repository with no length-pass source can still
  have a comment baseline.
- **Not generated output.** A short built-in list that is never
  anybody's review unit: protoc's `*_pb2.py`, `*_pb2_grpc.py` and
  `*.pb.go`, and minified `*.min.js` and `*.min.css`. Then the
  repository's own exclusions, below.
- **Lines as `wc -l` counts them**, plus one for a non-empty file
  whose last line has no newline. Comments count: a count that
  ignored them would need a lexer per language, and it would reward
  deleting rationale to get under the line. Comment blocks are
  measured separately, below.

A file is oversize when it is longer than 1,500 lines -- the length
at which the shared block says a file wants a stated reason to stay
whole, so the baseline is exactly the list of files that owe one.

## Comment blocks

A comment block is a run of full-line comments with no code line
between them; blank lines neither end it nor count towards it. A line
is a comment line when, after its indent, it begins with its file's
marker -- `#`, or `//` but not a `///` or `//!` doc comment, though a
`////` ruler is a comment line -- and a first line beginning `#!` is a
shebang. A block over 15 lines is oversize, the figure
`comment-proportion` gives for a block that wants a reason.

A file's baseline entry is two numbers: the total length of its
oversize blocks and the length of its longest. Either rising past its
entry fails, so one block cannot grow by another paying for it.
Lengthening a block or adding one is the same hand edit as for a long
file, with the reason in the pull request description. A block the
policy would accept can still fail the hook if it outgrows its entry;
that asks for a reasoned entry, not a shorter comment.

The detector reads each file once, in the same chunked pass that
counts its lines, and matches bytes at the start of a line. It parses
nothing else, so its limits are fixed rather than fixable:

- A marker after code, in a string or in a URL never makes a comment
  line, and a line with a trailing comment is code.
- A line beginning with the marker inside a heredoc, a YAML block
  scalar or a multi-line string is counted though it is not a
  comment. In a workflow's `run: |` scalar those lines are shell
  comments, so that is right; a heredoc that writes a configuration
  file is the case that is wrong.
- `/* */` blocks, docstrings, doc comments and `;` comments in `.cfg`
  are not counted.

A false positive is stable: the baseline is written by the same
detector, so its entry already holds the block, and it surfaces only
when someone lengthens it. A change to the detector is not: one that
widens what counts as a comment line can join two blocks across a
line it used to read as code, so resyncing the script can fail a file
nobody touched. Raise its entry by hand in the resync's pull request.

An absent `tools/comment-block-baseline` means the repository has not
adopted the comment pass: the check notes how many oversize blocks it
found and passes. The `source-size-ratchet` consistency audit fails a
repository in that state, so adopting the script means writing this
file too. Once the file exists, even holding only its header,
it is enforced. `--report` lists every oversize block as
`<path>:<line> <length>`, longest first, reading neither baseline and
exiting 0, so it shows what adoption would record.

## Adopting it

1. Copy `source-size-ratchet.py` to `tools/source-size-ratchet.py`
   and keep it executable. Its shebang runs Python with `-I`
   (isolated mode), as the hook stanza does and as every command
   here does: without it, Python puts `tools/` first on its import
   path, and a module a pull request plants there -- a
   `tools/fnmatch.py`, say -- would run in place of the standard
   library's.
2. Merge `pre-commit-hook.yaml` into `.pre-commit-config.yaml`. It is
   indented to sit under `repos:` as it stands; if the file already
   has a `repo: local` entry, add the hook to that entry's `hooks:`
   instead. The comments in the stanza say why each setting is what
   it is. Then check how the adopting repository's CI runs its
   hooks. Where it runs `pre-commit run --all-files`, the hook gates
   merges and nothing more is needed. Where it runs hooks
   individually, the hook alone gates only commits by people who
   have hooks installed, not merges, and not a branch pushed with
   `--no-verify`: paste `ci-job.yaml` into the workflow's `jobs:`
   map, edit its `runs-on`, and re-pin its `actions/checkout` to
   whatever the repository pins. ryll is the worked example: it
   runs `skillsaw` through pre-commit and gives every other hook a
   CI job of its own, deliberately, so a failure is reported under
   one name and holds one runner, and the snippet is modelled on
   its `source-size-ratchet` job. A consistency audit that reads
   `.pre-commit-config.yaml` sees the hook and not the job, so a
   missing job is not something that file alone will tell you.

   The snippet is fork-guarded, because it runs a script from the
   checkout, which a fork can edit, and it deliberately does not
   restrict itself to changed paths, for the same reason the hook
   stanza is `always_run` -- with one exception, in a repository that
   has review tracking: see *Review-only pull requests* below.

   The guard has a consequence worth deciding rather than
   inheriting: ryll's enqueue and automated-reviewer gates count a
   skipped job as success, so on a fork pull request the job does
   not run and nothing reports a ratchet verdict, while the pull
   request can still enqueue. That is the right trade for a job
   that executes a script the fork controls: this fleet's CI runs
   on self-hosted runners, so running a fork's version of the
   script is arbitrary code execution on our own infrastructure.
   Dropping the guard to regain coverage is therefore not one of
   the options. An adopter who wants fork branches measured runs
   the ratchet from a trusted workflow against a pinned copy of the
   script instead.

   The condition carries no `merge_group` exclusion, deliberately:
   the check takes seconds, and on the queue it measures the tree
   that is about to land rather than the pull request's head. A
   repository that sorts its jobs into a pull request tier and a
   smaller merge tier -- ryll does, and its own copy of this job
   carries `github.event_name != 'merge_group'` for that reason --
   puts this job in whichever tier gates its merges rather than
   adding the exclusion here.
3. If the repository tracks generated or vendored files, run
   `python3 -I tools/source-size-ratchet.py --report` and write
   `tools/source-size-exclude` and `tools/comment-block-exclude` first
   (see below), so those files never enter a baseline.
4. Run `python3 -I tools/source-size-ratchet.py --init`. With no
   argument it writes both `tools/source-size-baseline` and
   `tools/comment-block-baseline` from the current tree, each with a
   header explaining what the file is. `--init length` or `--init
   comments` writes one and leaves the other as it is, to adopt the
   comment pass into a repository that already has the length one.
5. If the repository has review tracking deployed (a
   `.vscode/review-scope.toml`), add both baselines to its `exclude`
   list with a comment saying why: the tool rewrites the whole file on
   every `--update`, so no mark on it survives, and the hand edits it
   takes -- raising an entry, or adding a line for a file that has just
   crossed a threshold -- are one-line diffs reviewed in the pull
   request that makes them. Left in scope, a baseline sits in the
   review queue permanently stale. Where `include` lists file
   extensions, a baseline has none, so no pattern matches it and the
   review-scope-completeness audit reports it as an orphan instead. An
   exclude file is the opposite case: hand-written reasoning, which
   wants an `include` entry.
6. Commit all of it in one pull request. The baseline in that pull
   request is the list of files that already owe a reason; it is a
   starting point, not an endorsement, and nothing about adopting the
   ratchet asks anyone to split them.

`--init` is for adoption. Run it later and it silently accepts
whatever has grown since, which is the drift the tool exists to stop.

### Upgrading an existing adoption

Copy the script, and add `verbose: true` to the hook (see
`pre-commit-hook.yaml`) so the notes are shown. The weekly audit
compares only the script's bytes, so it reports an adopter that has not
re-copied it but not one that omits `verbose: true`. Editing the header
block of `tools/source-size-baseline` to match the new `HEADER` is cosmetic:
nothing checks it, and the next `--update` that tightens anything
writes it anyway. Do not use `--init length` to upgrade, because it
rewrites every entry from the current tree, which silently raises any
file that has grown.

## Review-only pull requests

Where the adopting repository has review tracking deployed (see
shakenfist/development's `docs/code-review-tracking.md`), the CI job
wants one gate beyond the fork guard: a review-only pull request --
`REVIEWS.md` and the `.vscode` weAudit files, nothing else -- should
not run it. Such a pull request cannot change the verdict. The ratchet
measures files by extension, and neither `.md` nor `.json` is in
`SOURCE_EXTENSIONS` or the comment-pass map, so the only thing running
it there can do is hand a review session a failure the review session
did not cause and cannot fix on its branch. That is not hypothetical:
[ryll#921](https://github.com/shakenfist/ryll/pull/921), five files of
review marks, went red on a 3-line overrun in `ryll/src/rdp.rs` that
had landed on `develop` the day before.

The gate is not the path-filter output the repository's build jobs
consume. That one skips `docs/**` as well, and a source file under
`docs/` does change the ratchet's verdict -- which is why the job
carries no path filter in the first place. It needs a second output
over the review paths alone:

```yaml
  needs: [check_paths]
  if: >-
    (github.event_name != 'pull_request'
     || github.event.pull_request.head.repo.full_name == github.repository)
    && !cancelled()
    && needs.check_paths.outputs.non_review_changed != 'false'
```

`check_paths` is what the worked example calls the filter job; rename
it to whatever the adopting repository calls its own. This repository's
is `ci_paths`, kept distinct from CodeQL's "Check paths" because a
required check matches by name.

Keep the parentheses. `&&` binds tighter than `||` in a GitHub
expression, so without them the condition parses as `not-a-pull-request
|| (same-repo && !cancelled() && gate)`. The fork guard still holds
either way -- on a fork pull request both sides are false -- but
`!cancelled()` and the review-state gate stop applying to `push` and
`merge_group`, which then run the job unconditionally. `!cancelled()`
is there because a failed `check_paths` would otherwise skip this job
silently, which a merge gate counting a skipped dependency as success
reads as green.

Step 8 of `docs/code-review-tracking.md` has the filter job that
produces the output, and the three classes of check -- code-shaped,
content scanner and whole-tree -- that decide which jobs get this gate
at all.

## Repository-local exclusions

`tools/source-size-exclude` is optional: one glob per line, whole-line
`#` comments and blank lines ignored. Each pattern is matched with
Python's `fnmatch` against the repository-relative path, so `*`
crosses `/`. A pattern that matches a leading directory of a path
excludes the whole tree beneath it, with or without a trailing `/`;
with a trailing `/` it only ever matches a directory.

Patterns are anchored at the repository root, unlike `.gitignore`:
`vendor/` matches `vendor/x.py`, not `sub/vendor/x.py`; write
`*/vendor/` or the full path for that. That is deliberate: every line
has to carry a reason, and a pattern that silently matched at any depth
would exclude trees nobody gave a reason for. Give every line a comment
saying why that tree is not reviewed here:

```
# Vendored from shakenfist/sfui, and reviewed there rather than
# here.
sfui/

# Written by build.rs on every build.
*_generated.rs
```

A pattern that matches no tracked source file is reported as a note,
because a line that excludes nothing reads exactly like one that
excluded a tree. It is not a failure.

The comment pass has its own file, `tools/comment-block-exclude`, in
this format and applied to that pass alone: its extensions are wider,
and sharing one file would change which patterns of the first count as
used. A generated tree therefore needs its pattern in both files, and
its extra extensions are where one hides, so run `--report` before
`--init comments` and look for generated paths in the listing.

Exclude what nobody reviews here -- generated and vendored code -- and
nothing else. A hand-written file that is merely long belongs in the
baseline, where its length is visible, not in the exclude file, where
it is not.

For the comment pass the exclude file also takes every byte-identical
copy of a file under shakenfist/development's `templates/`, this
script among them: its comments are measured by development's own
ratchet and can only be changed there, so an entry for one in each
adopter's baseline would fail every re-sync that lengthens a comment,
across the fleet at once. List each copy by path in
`tools/comment-block-exclude`. A copy edited away from its template is
the repository's own again, and belongs in the baseline.

## Headroom

An entry in `tools/source-size-baseline` is a floor with `HEADROOM_PERCENT`
-- 5% of the entry, truncated -- above it, not the file's length. A
file may grow up to that ceiling without any edit here; crossing it
fails as it always has. The comment baseline takes no headroom.

This is not about tolerating growth. It is about what an exact entry
costs. A number that every pull request touching the file must raise
is a merge conflict between any two such pull requests, and one no
reviewer can adjudicate, because both sides are right: each has
correctly recorded the length its own branch produces. Behind a serial
merge queue that is not an inconvenience but a wall. The queue builds
one entry at a time; when the pull request in front merges, the base
moves, the conflict appears, and the queue ejects whichever pull
request had reached the head. It is rebased, waits again -- in
shakenfist/shakenfist, between twenty-five minutes and an hour -- and
is ejected again by whatever merged in front of it next. One pull
request there lost three rounds that way in twelve hours, each time on
this file alone and on no other.

### Where 5% comes from

Measured in shakenfist/shakenfist, which carries the fleet's largest
baseline, over the thirty days to 2026-12-25:

| | |
| --- | --- |
| Entry raises | 174, across 36 files |
| Median raise | 24 lines |
| 90th percentile | 132 lines |
| Largest | 499 lines |
| Worst file | `shakenfist/mariadb.py`: 19 raises, 1,941 lines |

5% clears the median raise for every file a baseline can hold: the
threshold is 1,500 lines, so the smallest possible entry gets 75 lines
of headroom. For `mariadb.py` the band is 97 lines, about four median
raises, where each raise was an edit before. Two pull requests then
conflict only when both cross the same ceiling inside the same queue
window, which is rare where a raise was previously certain.

### What it costs

5% of a 36,000-line file is 1,800 lines that can grow without a pull
request saying so, and that is the honest price. Three things keep it
from being a blind spot. The check names every file that has grown
past its entry on every run, with the ceiling it fails above, so the
growth is visible in CI long before it fails, provided the hook is
`verbose: true` -- pre-commit hides a passing hook's output
otherwise. `--update` never spends the band: an entry a file has
already grown into is left alone, so the headroom is consumed once and
not silently renewed. A hand raise does re-open the band, though: the
ceiling becomes 105% of the new entry. And a file large enough for 5%
to be a lot of lines is already the ratchet's loudest complaint -- the
answer there is the split the baseline exists to ask for, not a
narrower band.

Narrowing it would restore the conflict it was widened to remove, and
that conflict was never a review of anything: both sides of it were
right, and the only work it generated was rebasing.

## Growing a baselined file

When a pull request takes an oversize file past its ceiling for a good
reason, it raises that file's entry in `tools/source-size-baseline` by
hand, to at least the new length, and says in the pull request
description why the file should grow rather than split. A new file
crossing the threshold is the same: add its line, sorted by path, and
say why -- a file with no entry gets no headroom. That is the whole
mechanism. The edit is the question asked in a place a reviewer
cannot miss; the reason lives in the description, not in the file,
because the tool rewrites the file's comments away.

The failure message names each file, its length, its entry and the
ceiling that entry's headroom gives it, and gives the two honest
fixes: shrink it, or raise the entry and explain.
Where there is no `tools/source-size-baseline` at all, the length
failure adds a third line naming the file it expected and pointing at
`--init`, so a repository that has copied the hook but not yet written
its baseline is told what is missing rather than only which of its
files are too long. Deleting the reasons in a file's comments to shrink
it is not one of the fixes; rewriting a block to the
`comment-proportion` rule, with its measurements moved to `docs/`
behind a pointer, is not deleting one. An entry in
`tools/comment-block-baseline` takes the same two fixes, raised by hand
to the new total or longest -- but an absent
`tools/comment-block-baseline` is not a failure at all. It is a note
saying comment blocks are not enforced here, pointing at
`--init comments`.

An adopter taking a function-length lint (clippy's
`too_many_lines`) at the same time should expect to raise entries in
the adopting pull request. The exemption reasons live next to the
functions they excuse, so they lengthen files that are already
baselined. In ryll, thirteen `#[expect]` reasons added 70 lines of
prose to six files in the baseline, and six entries were raised in
the pull request that adopted both. `--update` never raises an
entry, so this is a hand edit, explained in the pull request
description, which is where the baseline design puts the judgement.

## Shrinking

Shrinking needs nothing. An entry higher than its file, or for a file
that is gone, excluded or back under the threshold, is not a failure
-- the check notes it and passes, so that a shrink is never a two-step
dance. When you want the baseline tightened, run:

```bash
python3 -I tools/source-size-ratchet.py --update
```

It lowers entries that have shrunk and drops files that are gone,
excluded, or at or under the threshold. It never raises an entry and
never adds a file, because that hand edit is the reviewable decision,
and it never tightens an entry a file has grown into, because that
would spend the headroom and bring the conflict back.
If something has grown it still writes the tightened baseline, then
reports the growth and exits 1. When there is nothing to tighten it
leaves the file alone, comments included. It tightens
`tools/comment-block-baseline` the same way when that exists, and
never creates it.

Nothing here forces a split. A ratchet that pushed files under a
deadline would push them into splits at line numbers rather than
seams, which the shared block counts as worse than the long file.
Splitting is each repository's own planned work; the ratchet only
stops the numbers getting worse while it waits.

## Exit status

| Status | Meaning |
|--------|---------|
| 0 | Every oversize file and comment block is at or under its ceiling: its entry, plus 5% headroom for the length baseline |
| 1 | A file or its comment blocks grew past its ceiling, or crossed a threshold with no entry |
| 2 | The tool could not do its job: not a git repository, git failed, a malformed baseline line, which it names, or a baseline, exclude file or `tools/` that is a symlink or special file rather than a regular file or directory |

A tool failure is never reported as a size violation.

The tree it measures is pull request content, so the script treats it
as hostile. It refuses, rather than follows, a symlink or special file
where the baseline, the exclude file or `tools/` should be -- so a
committed `tools/source-size-baseline` pointing out of the tree can
neither be read nor written through -- and writes the baseline through
a temporary file renamed into place. It prints a path or pattern
escaped, with Python's `ascii()`, when it holds a control character or
an undecodable byte or begins with `::`, after any leading whitespace
(the runner trims it before looking for a command), so a file name cannot write
terminal escapes or workflow commands into a CI log. A tracked path
with a line break in it is counted, but if it is over the threshold it
is a tool failure, because the baseline cannot hold its name.
