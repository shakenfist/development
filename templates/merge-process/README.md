# Merge process template

The process for merging a pull request from an external contributor,
which each repository keeps in its own `MERGE-TEMPLATE.md`. This
directory ships no file of its own. What it holds is the answer to a
question, and a list of the shared blocks that carry the wording the
copies have in common.

## There is no document to copy

There is no byte-identical `MERGE-TEMPLATE.md` here, and none could
be kept honest. Three repositories carry a copy, and they share most
of their text: 64 per cent of the paragraphs, list items and table
rows of each of the two smaller copies appear in all three, and 52
per cent of the largest. But the differences are interleaved
through that shared text instead of gathered anywhere a
per-repository customisation region could follow a boundary. And one
copy, `shakenfist/client-python-k3s`, is wrapped to a different
width throughout and writes `--` where the others write an em dash,
so almost every shared paragraph is broken at different points.

That is why the usual relationship between a template and its
copies is inverted. The canonical wording lives in shared blocks,
embedded in each repository's own `MERGE-TEMPLATE.md`, and
everything outside the blocks is that repository's own. A block is
a statement that a passage is shared on purpose, so what is not in
one is a deliberate local difference.

## The blocks

All twelve live in
[`templates/shared-blocks/`](https://github.com/shakenfist/development/tree/main/templates/shared-blocks).
The shared-blocks README gives each one's current version and where
its wording came from.

| Block | Covers |
|-------|--------|
| `merge-process-philosophy` | The principles for merging external pull requests |
| `merge-process-teachy-level` | The teaching posture the operator picks before review starts, and how it routes findings |
| `merge-process-state-file-setup` | Copying the review state template into the worktree at Step 0, and keeping it unstaged |
| `merge-process-wave0-tooling` | Why the deterministic Wave 0 tools run first, and that they come from the base branch |
| `merge-process-scanner-self-match` | Why a branch that edits the scanners' own documentation trips them, and what to do |
| `merge-process-injection-brief` | The brief for the prompt-injection review: where the range comes from, the question asked, and where to look |
| `merge-process-injection-reporting` | How that review reports, and the reviewer's own exposure to the diff |
| `merge-process-triage` | The classes findings are sorted into, and the action for each |
| `merge-process-followup-plan-sections` | The sections a follow-up plan carries |
| `merge-process-fork-ci-approval` | Reading the process before approving CI on a fork's pull request |
| `merge-process-state-file-moments` | When the review state file must be updated |
| `merge-process-state-file-habits` | The habits that keep it useful, and the resume section at its top |

Three of these cost more to embed than the table suggests:
`merge-process-injection-brief`, `merge-process-state-file-moments`
and `merge-process-state-file-habits` interrupt a bulleted list, so
an adopter gets an end marker, a begin marker and a header paragraph
mid-list. The shared-blocks README says why.

The criterion requires a thirteenth block with these:
`fork-safe-check`, the four-part test of whether a check is safe to
run unattended on a fork. It is not in the table because it is not
merge-process wording -- it is the fork-safety rubric, and the
shared-blocks README describes it -- but the process tells an
operator to read it before approving CI on a fork's pull request, so
a copy that leaves it out has adopted the step without the test the
step turns on.

## How drift is caught

The `merge-process` criterion checks that each of a copy's blocks matches
the canonical files in `templates/shared-blocks/` exactly, modulo
trailing whitespace and line endings: any difference
inside a block, or a block that is missing or at an old version, is
a finding. Everything outside the blocks is the repository's own and
is not compared.

The criterion applies where the repository has received a pull
request from a fork, because that is what says there is an external
contribution process to measure. A copy in a repository with no fork
history is compared by nothing -- the criterion is `not_applicable`
there, and the document is that repository's own until its first
outside contribution arrives. `docs/audits/merge-process.md` in the
development repository is the spec page, and says what each finding
names.

This is a third shape, not one of the two `docs/templates.md` ranks.
The strongest answer that page accepts is a criterion byte-comparing
the whole copy against the template, and the next is one comparing
everything outside a delimited customisation region. Neither can be
had here, because there is no document to compare against and the
differences are not gathered in a region. Inverting the second --
comparing inside delimited regions that hold the shared wording,
rather than outside one that holds the local wording -- is the
strongest guarantee this document's shape allows, and it is weaker:
it says nothing about text no block covers.

## The heading skeleton

A copy's `##` headings are not asserted; only its blocks are. The
copies do not share a skeleton to assert: `shakenfist/ryll` has no
`## Step 1: Operator's first-pass read` at all, which the measurement
judged accidental and left for the adopters' sweep to fix, and
`shakenfist/client-python-k3s` writes its wave headings with `--`
where the other two use an em dash. So any skeleton written today is
wrong for at least one copy on the day it lands, and what it would
report is typography and a missing back-port rather than anything
about the merge process -- which the blocks already carry. An
intersection of the three copies' headings escapes that only by
asserting so little that it is not worth a criterion. The sweep that
makes the copies agree is what would make a skeleton assertable;
whether one should then be asserted is left to
[the merge process plan](https://github.com/shakenfist/development/blob/main/docs/plans/PLAN-merge-process.md).
