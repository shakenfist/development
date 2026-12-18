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
[`templates/shared-blocks/`](https://github.com/shakenfist/development/tree/main/templates/shared-blocks)
at v1. The shared-blocks README says where each one's wording came
from.

| Block | Covers |
|-------|--------|
| `merge-process-philosophy` | The principles for merging external pull requests |
| `merge-process-teachy-level` | The teaching posture the operator picks before review starts, and how it routes findings |
| `merge-process-state-file-setup` | Copying the review state template into the worktree at Step 0, and keeping it unstaged |
| `merge-process-wave0-tooling` | Why the deterministic Wave 0 tools run first, and that they come from the base branch |
| `merge-process-scanner-self-match` | Why a branch that edits the scanners' own documentation trips them, and what to do |
| `merge-process-injection-brief` | The brief for the prompt-injection review: the question asked and where to look |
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

## How drift is caught

Nothing compares these blocks today. When the `merge-process`
criterion lands (phase 3 of `PLAN-merge-process.md`), a copy's blocks
will be byte-compared against the canonical files in
`templates/shared-blocks/`: any difference inside a block, or a
block that is missing or at an old version, will be a finding.
Everything outside the blocks is the repository's own and will not
be compared.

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

Until then a copy can drift without anything noticing, and the
blocks are canonical wording that adopters may copy rather than a
convention anything holds. The blocks are listed with
`fork-safe-check` in the shared-blocks README under *Blocks not yet
required*, and move out of it when a criterion starts requiring
them.

## The heading skeleton

Whether a copy's `##` headings should be asserted, as well as its
blocks, is open. The copies do not share a skeleton to assert:
`shakenfist/ryll` has no `## Step 1: Operator's first-pass read` at
all, which the measurement judged accidental and left for the
adopters' sweep to fix, and `shakenfist/client-python-k3s` writes its
wave headings with `--` where the other two use an em dash. The
criterion that requires the blocks decides whether it also asserts a
skeleton. Until it does, nothing here does.
