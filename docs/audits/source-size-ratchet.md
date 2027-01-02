# Audit: Source size ratchet

## What we check

Every repository with tracked source files has **removed** the source
size ratchet: this criterion passes on its absence, and fails, naming
each piece it found, on its presence. It keeps the title it has always
filed under, which is the name of the thing it now asks you to delete.
That is deliberate -- the title is the key that finds an open issue
again, so keeping it rewrites the issues already open about the
ratchet rather than closing them and filing the same repositories a
second time -- and it is wrong-sounding until the fleet's removals are
done.

| What | Where |
|------|-------|
| The script | `tools/source-size-ratchet.py`, whatever its bytes |
| The length baseline | `tools/source-size-baseline` |
| The comment baseline | `tools/comment-block-baseline` |
| The hook | A `.pre-commit-config.yaml` hook whose `entry:` runs `tools/source-size-ratchet.py` |
| The invocation | A workflow line invoking `tools/source-size-ratchet.py`: `python` or `python3`, with or without `-I`, or `./`, in front of the path |

Presence is the whole question, and a name being occupied is the
answer: none of the three files is read to reach the verdict. A
dangling link, a directory, a link out of the checkout or a file over
the read cap at one of those paths is still something to delete, so
each is reported as present. That is this criterion's one departure
from the reading rules in [README.md](README.md), and it departs in
the direction that reports more rather than less.

The script's bytes are not compared with the template's either. A copy
that drifted from it and a copy identical to it are both a copy to
remove.

The hook is matched by its `entry:` value rather than by its id, so a
repository that renamed the hook is still found, and a comment naming
the tool is not a hook. Neither is the path in a `files:` or
`exclude:` pattern, or in a sibling key of a hook whose `entry:` runs
something else: that names the script without running it. The entry
may be a plain, quoted or block scalar, and may be the first key of
its hook's list item. The finding names the hook's id, which is how to
find the stanza to delete.

A workflow is a finding only where a line invokes the script. The path
in an `on.<event>.paths` filter, a paths-filter list or a `git diff
--name-only` grep triggers or selects something and runs nothing, so
it is not an invocation. Neither `pre-commit run --all-files` nor
`pre-commit run <id>` is a finding of its own: each reaches the ratchet
only through a hook the config still declares, which is the hook's
finding, and the first of them is how most of the fleet runs every
other hook it has. Delete the hook and those lanes go on running
everything else.

A repository whose index holds no file with a source extension the
script counted is reported as not applicable. Which extensions those
are -- C, C++, Go, Rust, Python, shell, CSS and the JavaScript and
TypeScript family -- is `SOURCE_EXTENSIONS` in the template's own
`source-size-ratchet.py`, and the criterion reads the list out of that
file rather than keeping one of its own, so the two cannot disagree
about what counts. A repository with leftovers but no such source is
therefore reported not applicable, and that verdict does not say it
carries none. Read it there rather than from a copy on this page:
a list restated in prose is how the note about which criteria reach
the network once fell two checks behind what the audit did.

## Why the ratchet is being removed

A baseline entry is nominally a ceiling and in practice the file's
current length, because a pull request that grows a listed file raises
the entry to exactly the new length and `--update` pulls any slack
back down. The baseline is one sorted line per file, so every
concurrent pull request that grows the same file edits the same line,
and git needs an unchanged line between two hunks to merge them. Over
the 30 days to 2026-12-08, 5% of non-merge commits on
shakenfist/shakenfist and 7% on this repository touched a baseline.

The conflict is the case that works: it stops a human and makes them
count again. The worse case is a clean merge. The baseline and the
file it measures merge independently, so they can come out of a merge
disagreeing with nothing to force a recount -- which is what happened
to `ryll/src/rdp.rs`, leaving `develop` failing its own ratchet from
that commit on. The failure then lands on whoever opens the next pull
request, against a branch that did not touch the file, where it reads
as their problem.

What replaces it measures absolute size against a list of accepted
files, each carrying a reason and no number, so there is nothing for a
merge to leave stale. The reasoning, the measurements and the
sequencing are in
[PLAN-size-audit.md](../plans/PLAN-size-audit.md); the ratchet's own
history, including the pilot that settled how it was enforced, is in
[PLAN-size-ratchet.md](../plans/PLAN-size-ratchet.md).

## What this does not check

`tools/source-size-exclude` and `tools/comment-block-exclude` are not
findings, and removing the ratchet does not remove them. Each is a
repository's own list of the generated and vendored trees it does not
own and does not want measured, which is a question that outlives the
tool that asked it, and the measurement that replaces the ratchet
reads them.

Nothing is measured here. This criterion does not count a line, a
comment block or a file: it asks only whether the tooling that used to
is still there.

A workflow line that is wholly a comment is not a finding. It runs
nothing, in the same way that a comment naming the script in
`.pre-commit-config.yaml` declares no hook.

Seven gaps in detection each read as a pass, so a green verdict does
not mean nothing is left: a copy of the script at a path other than
`tools/`; a hook whose `entry:` runs a wrapper script that calls the
ratchet; a workflow step that reaches it through a wrapper
(`bash tools/run-ratchet.sh`); an invocation from a composite action
under `.github/actions/` (only `.github/workflows/` is scanned); an
interpreter spelling the invocation pattern does not match; a hook
stanza with no `id:` key, which the scanner does not see as a hook
(pre-commit requires the key, so this is invalid config rather than a
realistic evasion); and a `.pre-commit-config.yaml` or workflow the
audit cannot read (a link out of the clone, a directory, a file over
2 MiB), which is read rather than probed and so yields no finding. The opposite error is
also possible: a trailing comment on a workflow line that names the
invocation (`make build  # python3 tools/source-size-ratchet.py`)
counts as an invocation, because only whole-line comments are skipped.

The template's `README.md` and the `source-file-size` and
`comment-proportion` shared blocks embedded in each `PUSH-AUDIT.md`
still describe adopting a ratchet that checks every commit. They are
corrected in a later phase of the plan; until then, follow this page.

## How to fix it

Delete, in one commit:

* `tools/source-size-ratchet.py`;
* `tools/source-size-baseline` and `tools/comment-block-baseline`;
* the hook stanza in `.pre-commit-config.yaml` whose `entry:` runs the
  script, together with the comment above it;
* the workflow step or job that invokes the script -- and, if it was a
  job of its own, every `needs:` entry naming it, in the same commit,
  or the jobs that depended on it reference a job that does not exist
  and no pull request in the repository starts;
* any workflow step or job that runs the hook by id
  (`pre-commit run source-size-ratchet`, under whatever id the config
  gave it). That is not a finding, but pre-commit fails on an id it
  cannot find, so it goes in the same commit as the hook stanza.

Keep `tools/source-size-exclude` and `tools/comment-block-exclude`;
the lists stay, but their header comments name the script and the
baseline deleted above, so reword those. Then fix whatever documents
the hook: a CI page, an `AGENTS.md` or
`ARCHITECTURE.md` paragraph, a merge or review template that names the
job. A repository that has deleted the hook and still tells a
contributor it runs has not finished.

## Template

No template. The thing this criterion once asked for is
[templates/source-size-ratchet/](https://github.com/shakenfist/development/tree/main/templates/source-size-ratchet),
which is on its way out with the ratchet; nothing is installed to pass
this criterion.

## Projects

Per-project compliance for this criterion is regenerated
on every run of the consistency audit: see
[the compliance page](compliance.md#source-size-ratchet).
