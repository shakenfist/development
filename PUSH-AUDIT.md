Thanks for your work on this. I appreciate it. Some final
checks before I push.

## How to use this runbook

This repository is not a service. It is the automation that
audits twenty other repositories, the specifications that
automation implements, and the workflow templates the fleet
copies. A defect here does not break a running system; it
breaks other repositories quietly, or files a hundred wrong
issues on the next scheduled run. The briefs below are
written for that blast radius rather than for a product.

The audit splits into two waves:

**Wave 1 -- mechanical.** Lint and the test suites, then
the grep-level checks on the diff. Always run wave 1 first;
wave 2 is only worth spending on if wave 1 passes.

**Wave 2 -- judgment.** Four independent sub-agents that read
code and apply judgment. They can be spawned in parallel.

The management session reviews all findings, fixes any issues,
and confirms the push.

<!-- shared-block: audit-range-rule v1 -->
Audit range (shared block; do not edit -- the canonical copy lives
in shakenfist/development at
`templates/shared-blocks/audit-range-rule.md`):

- Fetch first. The default range runs from the remote-tracking
  default branch to `HEAD`, with three dots. Never diff against a
  local branch: a stale one silently adds other people's work to the
  audit.
- Write each command's range as
  `"${AUDIT_RANGE:-origin/<default-branch>...HEAD}"`, with this
  repository's default branch spelled out. A bare `$AUDIT_RANGE`
  that is unset leaves `git diff` comparing the working tree with
  the index, which is empty on a clean checkout, so every check
  passes over nothing.
- Work that has already landed is outside the default range. Audit
  it from its recorded landings: `<sha>^1..<sha>` for a merge
  commit, `<first>^..<last>` for commits that landed directly. Read
  several landings one at a time and pool the findings, or read the
  union of their diffs. Never use one span from the first landing to
  the last: it also holds unrelated work.
- A sub-agent's shell inherits nothing. Give every reviewer the
  resolved range, or a patch file made from it, including when
  another document sends a reviewer to a brief in this file.
- Every review reports the insertions and deletions it read. An
  empty diff, or totals that do not match the range, means the work
  was not audited, not that it passed.
<!-- shared-block-end -->

Every diff command below is already written that way, against
`origin/main`. A plan whose phases landed as several merges runs
each command once per merge. The `Merged` column records a
direct landing as `first..last`, which is a label and not the
range to diff: `A..B` excludes `A`, so without the caret the
first commit of the phase silently falls out of the diff, which
is where a version bump or a column addition tends to live.

A SHA measured on a branch is re-checked with
`git merge-base --is-ancestor <sha> origin/main` before it is
written into a plan or into this file. A rebase replaces every
commit it moves, so a SHA recorded from the branch resolves in
the clone that measured it and nowhere else, and the reader who
follows it later finds nothing. This has happened once, to the
commit that gave this runbook its range rule.

The wave 2 briefs below carry the expansion too, and in a
sub-agent's shell it expands to the default. So the management
session substitutes the concrete range into each brief before
handing it over. A report whose totals do not match the range is
re-run rather than triaged: it is the one check on this that does
not depend on the agent noticing its own mistake.

Where this runbook itself disagrees with the tree, repair the
passages that bear on the change under audit, here, before
wave 1 runs -- and report the rest rather than fixing it. An
audit phase's job is to find findings and not to mend the tool
it is holding, but a brief stating a rule the code no longer
has spends a sub-agent's whole budget checking it and comes
back with a confident report about files the change could not
have touched. The test is whether the stale passage is one of
the ones that review this change; anything else is a finding
like any other. Where a plan or a step already owns the fix,
report it and name the owner instead of repairing it: two
sweeps editing the same passage in the same week is how one of
them silently loses, so ownership decides that case rather
than the test above. Nothing inside a
`<!-- shared-block: -->` region is repaired this way --
editing one without a version bump stales every embedding
repository's copy silently, and bumping it files issues
across the fleet.

## Wave 1: Mechanical checks

```
pre-commit run --all-files
```

That one command is the whole of lint and test here:
actionlint over `.github/workflows/` and over the shipped
templates, shellcheck over `scripts/`, `tools/` and the template
scripts, flake8, skillsaw, and the Python tests -- every suite
under `scripts/tests/` by discovery, plus the review tracking
suite, which runs on every commit. `ci.yml` runs the same
command on every pull request, so a clean local run is what
makes the CI run boring.

Then the grep-level checks on the diff:

```
# origin/main is a cached ref: without this a stale clone widens
# the audit silently, even under the range rule above
git fetch origin

# Lines over 120 characters in new Python
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- '*.py' | grep -nE '^\+[^+].{120,}'

# Touched source files long enough for `source-file-size` in 2a to
# be worth raising -- 800 lines to ask the question, 1500 past which
# a file may not grow past its entry plus 5% without a reviewed edit
# to the repository's baseline. Judging them is wave 2's job; this
# only produces the number, so that the judgement is made about a
# named file rather than left to whether anyone happened to notice.
# wc measures each
# touched file whole, not the branch's hunks, because the block has
# 2a read the files a diff touches: a small addition to a long file
# is how slow growth gets past a review of the diff alone.
# The extension list is this repository's: Python and shell are all
# it ships. --diff-filter=d keeps a deleted path out of wc's argv,
# and the awk drops wc's own total line -- xargs splits a long list
# over several wc runs, each printing one. -z/-0 rather than a bare
# pipe because a path with a space in it would otherwise be split,
# and git C-quotes anything non-ASCII under core.quotePath
git diff --name-only -z --diff-filter=d \
    "${AUDIT_RANGE:-origin/main...HEAD}" -- '*.py' '*.sh' | \
    xargs -0r wc -l | sort -rn | awk '$1 > 800 && $2 != "total"'

# New third-party imports -- the audit scripts are stdlib plus
# the git and gh CLIs only, which is why they run on a bare runner.
# Scoped at '*.py' rather than 'scripts/*.py' because a Python file
# added anywhere else should be checked too. The two select the same
# 56 files today only because every tracked .py happens to live under
# scripts/ -- not because the narrower spelling narrows anything
# useful: git's fnmatch lets '*' cross a '/' unless the pathspec
# carries ':(glob)' magic, so 'scripts/*.py' already reaches the whole
# subtree rather than its top level (':(glob)scripts/*.py' returns 13)
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- '*.py' | grep -nE '^\+import |^\+from '

# Hand-edited compliance data. compliance.md is regenerated and
# pushed by the weekly workflow, so an edit to it is reverted on the
# next run and confuses whoever reads it until then
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- 'docs/audits/compliance.md' | grep -nE '^\+'

# A generated block, or a status table, appearing in a criterion
# spec. The specs are hand-written and in scope for human review; one
# carrying a line every run rewrites can never hold a review mark
# again, which is the regression the compliance page exists to prevent
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- 'docs/audits/*.md' ':!docs/audits/compliance.md' | \
    grep -nE '^\+.*consistency-audit:(begin|end)|^\+\| .* \| (compliant|non-compliant|N/A) \|'

# Changes to the issue-title interface. FROZEN_ISSUE_TITLES is
# the idempotency key for filing and closing: renaming an entry
# orphans every open issue for that check, fleet-wide. The frozen
# list is the reliable trigger, because a rename cannot merge
# without updating it; the second line finds the declaration that
# made the change, which the frozen snapshot cannot point at
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- 'scripts/tests/test_metadata.py' | \
    grep -nE '^[-+].*FROZEN_ISSUE_TITLES|^-\s+'\''[a-z-]+'\'':'
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- 'scripts/audit/checks/*.py' | \
    grep -nE '^[-+].*issue_title'

# A retired issue title. Every run closes each open issue carrying
# one, fleet-wide, so an entry that is still a live title, or is
# misspelled, closes the wrong issues or none at all. The whole file
# is diffed as context so that awk can print only the changed lines
# between the declaration and its closing parenthesis
git diff -U100000 "${AUDIT_RANGE:-origin/main...HEAD}" -- 'scripts/audit_common.py' | \
    awk '/^[-+ ]RETIRED_ISSUE_TITLES = /{f=1} f && /^[-+]/{print NR": "$0} f && /\)$/{f=0}'

# A shared block edited without its version bumped. Editing the
# wording without the bump means every embedding repository keeps
# the old text and the audit never notices
git diff "${AUDIT_RANGE:-origin/main...HEAD}" --name-only -- 'templates/shared-blocks/*.md'
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- 'templates/shared-blocks/*.md' | \
    grep -nE '^\+<!-- shared-block: '

# TODO / FIXME / HACK / XXX, and new suppressions
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- '*.py' | \
    grep -nE '^\+.*\b(TODO|FIXME|HACK|XXX)\b'
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- '*.py' | \
    grep -nE '^\+.*(# noqa|# type: ignore)'

# Plan references added to code, which the `plan-references-in-code`
# block below makes a finding. Markdown and plans directories, where
# plans cite themselves, are excluded; the plans exclusion needs
# `glob` magic, without which `docs/**/plans/**` matches nothing under
# docs/plans/ (PushAuditPlanReferenceGrepTest). A hit is a candidate
# for the reviewer, not a verdict.
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- ':!*.md' ':(exclude,glob)docs/**/plans/**' | \
    grep -niE '^\+([^+].*)?(\bphases?\s+[0-9]+[a-z]*\b|\bphase-[0-9]+\b|\bdecisions?\s+[0-9]+\b|\bsteps?\s+[0-9]+[a-z]+\b|\bsteps?-[0-9]+[a-z]+\b|PLAN-[A-Za-z0-9._-]+\.md)'

# A bare plan label, which the same block forbids. It is a command of
# its own because the grep above folds case, where `d8`, `d1` and
# `d10` are hex bytes and ordinary identifiers. A capitalised hex byte
# or a data-cluster name hits it too, so a hit here is a candidate for
# the reviewer in the same way. This repository's own grep fixtures
# (the grep tests under scripts/tests/) are a hit whenever a change
# touches their fixture lines: pass over them.
git diff "${AUDIT_RANGE:-origin/main...HEAD}" -- ':!*.md' ':(exclude,glob)docs/**/plans/**' | \
    grep -nE '^\+([^+].*)?\bD[0-9]{1,2}\b'

# Documentation touched at all (warns if none)
git diff "${AUDIT_RANGE:-origin/main...HEAD}" --name-only -- 'docs/*' '*.md'
```

Exit condition: wave 1 passes when `pre-commit` is clean and
each grep has either no hits or hits the management session has
looked at and accepted. The greps report; they do not block.

Two of them over-fire by design, and neither is worth
tightening: the import grep hits an expanded first-party import
(`from audit.text.markdown import ...`) as readily as a new
dependency, and the suppression grep hits a pre-existing
`# noqa` riding along on a line rewritten for an unrelated
reason. A blunt grep costs the reviewer one glance; one taught
to tell a first-party import from a third-party, or a new
suppression from a moved one, is harder to read and easier to
make silently wrong. The verdict column is where the judgement
goes.

If the diff touches `templates/shared-blocks/`, confirm the
version bump is deliberate before going further. Bumping a block
marks every repository carrying the old version non-compliant on
the next scheduled run and files issues automatically -- that is
the mechanism working, but it should be a decision rather than a
side effect.

`REVIEWS.md` needs no change in a pull request that changes code
or documentation. A change that adds or removes a file matched by
`.vscode/review-scope.toml` moves the header count, and a change
that edits a file carrying a review mark stales that mark, but the
`prune-reviews` workflow corrects both on the next push to main --
so do not prune, regenerate or commit the file here. Say instead
which marks the change stales. Never re-stamp -- the mark attests
that a person read that exact content. A review session is the
exception: `stamp` regenerates the file, and the rows, sidecars and
marks are committed together, as `docs/code-review-tracking.md`
describes.

## Wave 2: Deeper review

Only run wave 2 after wave 1 passes.

The judgment agents are scoped to a diff on purpose, and running
them over the whole tree is not wanted. Their briefs are written
against what a change did, their findings carry no identity that
would let a second run tell a new finding from one already
triaged, and the whole-codebase niche is deliberately occupied by
human file-by-file review, which is attested and tracked
(`docs/code-review-tracking.md`).

### 2a. Code quality

| Setting | Value |
|---------|-------|
| Model | sonnet |
| Effort | medium |

**Brief for sub-agent:**

The mechanical sweep has already extracted TODO/FIXME comments,
new suppressions, and third-party imports. Take that report as
input, and triage each: blocking or advisory, and why. It also
listed the touched source files over 800 lines: read each of
those whole, not only its hunks, and judge it against
`source-file-size` below.

Then the judgment-level review of
`git diff "${AUDIT_RANGE:-origin/main...HEAD}"`:

- **The six-file rule.** A consistency criterion spans six
  files, listed once under *Adding a criterion* in
  `docs/consistency-audits.md`: the `Check` subclass, its
  registration in `CHECKS`, its test module, its spec, its
  line in the `docs/audits/README.md` index, and its frozen
  lines in `scripts/tests/test_metadata.py`. Read that list
  rather than this summary. The issue title (the check's
  `issue_title` attribute, frozen there) is the fleet-wide
  idempotency key: renaming it orphans every open issue for
  that check across the fleet. A new or renamed check that
  updates five of the six is the characteristic defect here.
  The tests catch most of it; say which file the diff missed.
- **`not_applicable` discipline.** A check that cannot apply to a
  repository must return `not_applicable` with a reason. Omitting
  it renders as `unknown`, which reads as a broken audit rather
  than an inapplicable one.
- **Blast radius of a changed check.** Does a modified check
  change its verdict for repositories the diff is not about? A
  stricter regex or a new required file marks the fleet
  non-compliant on the next run. If that is intended, the plan
  or PR should say how many repositories it will newly fail; if
  it is not, it is a bug.
- **Repo overrides.** New entries in `REPO_OVERRIDES` need a
  stated reason. An override is a decision that a rule does not
  apply, and an unexplained one is indistinguishable from
  silencing a real finding.
- **Templates are shipped code.** Anything under `templates/` is
  copied into other repositories. Judge it as their code, not as
  ours: placeholders consistent, no reference to paths that only
  exist here, and the README beside it saying what to substitute.
- **Prose that is parsed.** Some documentation is read by tests
  (`AuditScopeIsStatedOnceTest` splits `docs/audits/README.md` on
  literal phrases). A new parse of a document by phrase must use
  a named constant and an assertion, not a bare `split()`.
- **Duplicated logic.** The criteria in `scripts/audit/checks/`
  resemble each other by design: each reads a checkout and returns a
  verdict, and the resemblance is the point. Flag duplication only
  where a helper already exists in `audit/files.py` or `audit/text/`
  and was not used, or where a criterion builds a result dict by hand
  instead of calling `self.ok()`, `self.fail()` or `self.skip()`.
- **Details strings are published.** A criterion's `details` renders
  into `docs/audits/compliance.md` and into the body of every issue
  filed for it fleet-wide. A reworded one is a fleet-wide diff that no
  test fails on, so treat any change to one as intentional or as a
  bug, never as tidying. `tools/audit-snapshot.sh --diff` against a
  baseline is how to tell.

<!-- shared-block: comment-proportion v2 -->
Comment proportion (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/comment-proportion.md`):

- A comment or docstring earns its length by saying what the code
  cannot: the contract, the units, the failure modes, the reason a
  surprising choice is correct. Restating the code in prose is not
  documentation.
- A comment describes the code as it is now. What a block replaced,
  what was removed and which fix came when belong in the commit
  message, not the comment.
- The one exception is a previous mistake that must not be made
  again and that the implementation does not make obvious. It is
  written as the lesson ("do not X: Y happens"), not as the story
  of learning it.
- Measurements, figures, comparisons of alternatives and prose
  about user-visible behaviour go stale in a comment: they belong
  in `docs/`, the comment keeping the conclusion and a pointer.
- When the code a comment describes changes, rewrite the comment to
  fit. A paragraph appended to an existing comment is a finding.
- Treat as candidates any added comment or docstring that is longer
  than the code it documents, and any comment block over roughly
  fifteen lines attached to a body under ten. These are candidates,
  not verdicts -- a subtle algorithm, a public API contract, or a
  hard-won bug explanation can justify the length. In configuration
  (a workflow, an action, an Ansible task) the commented code is
  often one line, so the test is whether each sentence is still a
  constraint on that line.
- Where the length is not justified the finding is advisory, and
  the fix is to cut the restatement rather than delete the comment:
  keep the why, drop the line-by-line narration of the what.
- Where a repository's `source-size-ratchet` baselines comment
  blocks, it ratchets their length alone, so a block the length
  rule accepts can still fail the hook. That asks for a baseline
  entry with a reason in the pull request, not a shorter comment.
<!-- shared-block-end -->

<!-- shared-block: source-file-size v3 -->
Source file size (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/source-file-size.md`):

- Where a repository tracks whole-file human review, a file's cost
  is its length times how often it is touched: every change
  discards the review of the whole file, and the next session
  re-reads all of it. That, rather than taste, is why length is
  worth raising in review at all.
- Treat a source file over roughly 800 lines as a candidate to
  split, and one over roughly 1,500 as wanting a stated reason to
  stay whole. These hold whether or not a repository tracks review
  per file: tracking is what makes the cost repeat and become
  measurable, not what makes a long file expensive to read.
- There is no cap, and no file is ever forced to split: a file
  already over 1,500 lines may stay exactly that long. What it may
  not do is grow more than 5% past its baseline entry, and no file
  may cross 1,500, without a reviewed edit to the repository's
  baseline of oversize files -- the ratchet in
  shakenfist/development's `templates/source-size-ratchet/`
  checks that on every commit.
  Raising an entry is allowed: it is the stated reason, asked for
  where a reviewer cannot scroll past it. Where a repository has
  not adopted the ratchet, the push auditor applies the same rule
  by hand.
- The push auditor reads the files the diff touches, not only the
  diff. A branch that grows a file already over 800 lines is a
  finding to raise even when its own addition is small, because
  per-diff review is how slow growth gets past: every step looks
  reasonable on its own. Under 1,500 the finding opens a question
  rather than recording a defect. A raised baseline entry is
  reviewed as the decision it is, and its reason belongs in the
  pull request description.
- Generated files, vendored trees and protocol or data tables are
  exempt: they are not read the way source is, and a tool that
  counts them -- the ratchet included -- is measuring the wrong
  thing, so they belong in its exclusion list, not its baseline.
- Split along a seam that already exists -- one module's public
  entry point, one check, one subcommand, one endpoint -- so that
  a later change touches one of the pieces rather than all of
  them. A file split at a line number rather than at a seam is
  worse than the long file it replaced.
- Length is never reduced by deleting the comments and docstrings
  that explain why the code is the way it is. Those are what make
  a long file reviewable, and trading them for a line count makes
  the review worse while making the number better. A diff that
  shrinks a baselined file by deleting rationale comments or
  docstrings is a finding, not a win: the ratchet counts lines and
  cannot tell the difference, so the reviewer has to. Cut
  duplicated scaffolding first; see `comment-proportion` for what
  earns its length.
<!-- shared-block-end -->

<!-- shared-block: plan-references-in-code v2 -->
Plan references in code (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/plan-references-in-code.md`):

- Code, comments, docstrings, test names, fixture descriptions and
  configuration describe the software as it is now. Which plan,
  phase, step or decision produced a line is history, and the plan
  and the commit log already keep it. Do not write "added in phase
  5", "per decision 3", "pending step 5f" or "the phase-4 leaks
  pass": a reader of the code has not read the plan, and the
  number tells them nothing.
- A bare plan label is the same defect as the spelled-out citation:
  `D13`, `P7` (where a phase plan renumbers its decisions to avoid
  colliding with its master plan's), `F5` and `N1` (a survey's
  findings and its census). The citing file usually does not name its
  plan on the same line, so the pointer does not resolve even with
  every plan still in the tree. Retirement erases the referent
  silently: plan retirement rewrites `PLAN-*.md` pointers because
  they are machine-visible, but nothing machine-visible points at a
  bare `D5`.
- Where a comment cites a plan to explain why the code is the way
  it is, the explanation belongs in the comment. Write the reason
  -- the constraint, the measurement, the failure it prevents --
  and drop the citation. A pointer standing in for the reasoning
  costs every reader a detour, and rots when the plan is archived
  or renumbered.
- A plan link is acceptable only for work that is not built yet: a
  deliberate gap or refusal whose lifting is planned, where
  "deferred; see `PLAN-foo.md`" tells the reader the gap is known.
  The link comes out when the work lands. Prefer an issue link
  where one exists, and write a plan in another repository as an
  absolute URL; the `plan-source-references` audit checks that
  these links resolve.
- Plan documents and commit messages may cite phases and decisions
  freely; recording that history is their job.
- "Phase" in its ordinary sense -- a two-phase commit, a compiler's
  link phase -- is not a plan reference.
- A plan reference a diff adds to code is a finding to fix before
  pushing. References on lines the diff does not touch are backlog,
  not findings against the change.
<!-- shared-block-end -->

<!-- shared-block: log-context v1 -->
Log context (shared block; do not edit -- the canonical copy
lives in shakenfist/development at
`templates/shared-blocks/log-context.md`):

- A warning or error about a request, connection or object says
  which one it was, and who asked, using what is in scope at that
  point. "Token is invalid, denying connection" with no client
  address is a finding: nobody can act on it.
- Attach the context once, where the request arrives, and log
  through that logger from then on, adding to it as more becomes
  known. Fields repeated at each call are the ones a new call
  forgets.
- Use the logger's structured fields rather than message text
  where it has them, and the names other components already use
  for the same thing, so that one query follows a request across
  all of them.
- Choose fields by name. Never log a whole request or object: it
  may carry a token, ticket or password.
- A message with no requester or object behind it, such as one
  about startup or configuration, needs none of this.
<!-- shared-block-end -->

<!-- shared-block: embedded-languages v1 -->
Embedded languages (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/embedded-languages.md`):

- A program in one language does not live inside a file of another:
  no Python in a shell heredoc or a `python3 -c` string, no shell
  script in a Python string. Linters, type checkers and reviewers
  read a file as the language its name says, so nothing checks the
  embedded program, and the container's quoting rules become traps
  inside it.
- The fix is to do the job in the container's own language, or to
  move the program to a file of its own that takes arguments. Length
  is not a defence: a short program is a short file.
- These are not findings:
  - Shell in a workflow `run:` step, a Makefile recipe or a
    Dockerfile, where the format requires it. More than about five
    lines is a candidate to move into a script, not a finding that
    needs a marker.
  - A short filter in awk, sed or jq, a regular expression or a
    database query: languages made to be written inside another.
  - Inline assembly through a language's own facility for it.
  - Text that is data where it sits: a fixture fed to the tool under
    test, or a template for a file being generated. A program the
    container writes out only in order to run it is not data.
- Anything else needs an exception at the site, in a comment reading
  `audit-ok: embedded-languages -- <reason>`. The reason says why a
  separate file cannot work, such as a script that must reach a host
  as one self-contained file. An embedded program with no marker, or
  a marker whose reason is only brevity or convenience, is a finding.
<!-- shared-block-end -->

<!-- shared-block: python-version-discipline v1 -->
Python version and typing (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/python-version-discipline.md`):

- No syntax or standard library API newer than the floor in
  `requires-python`. Structural pattern matching, `X | Y` unions in
  annotations evaluated at runtime, `tomllib`, and
  `datetime.UTC` each raise on an interpreter the package still
  claims to support, and none of them fail in CI when CI runs only
  the newest version. This is the finding to look for first: it is
  a real break on a real user's machine, not a style point.
- New and modified code carries type hints, and mypy is expected to
  be clean over it. A project part way through a staged rollout is
  held to the new code, not to the whole tree.
- Prefer the walrus operator and f-strings where they make the code
  read better, subject to the floor above.
- Raising the floor in `requires-python` is a supported-platforms
  decision, not a convenience: it drops users. If it is genuinely
  right, the platforms table, `requires-python` and
  `constraints.python` in `renovate.json` all move together.
<!-- shared-block-end -->

**The typing half of that block has a standing exception here, and a
diff is not the place to start closing it.** No function under
`scripts/` carries a parameter or return annotation -- 5,123 of them,
none annotated -- and no `mypy` runs in `pre-commit` or in CI. A
change that annotates the functions it happens to touch leaves the
package annotated enough to look checked and not enough to be, which
is worse than either end, so annotating is a change of its own and is
tracked as
[#613](https://github.com/shakenfist/development/issues/613). Raise it
against a diff only where that diff adds a module large enough to be
annotated whole.

Report findings as a bullet list. For each, state the file, line,
and whether it is blocking or advisory.

### 2b. Test review

| Setting | Value |
|---------|-------|
| Model | sonnet |
| Effort | medium |

**Brief for sub-agent:**

Review `git diff "${AUDIT_RANGE:-origin/main...HEAD}"` for test
coverage. The audit suites are `scripts/tests/`,
`test_audit_seams.py`, `test_audit_snapshot.py`,
`test_audit_update_docs.py`, `test_review_tracking.py` and
`test_check_audit_smoke.py`, all stdlib `unittest`, all run by
`pre-commit`. Other suites under `scripts/` cover the workflow
templates in the same style.
`test_audit_snapshot.py` is the one to extend when a check grows
a network call: it re-derives the advisory list from the package
source, and a stale list makes the snapshot diff lie.

- Does every new or modified check function have cases for each
  status it can return -- `pass`, `fail`, and `not_applicable`?
  A check with no `not_applicable` case is the usual gap.
- Does a new check have a case proving it *fails* the thing it
  is meant to catch? A test that only asserts the happy path
  passes when the check is a no-op.
- Are the cross-file sync tests still meaningful after the
  change, or did the diff add a file the sync test does not know
  to look at?
- Does anything new parse prose out of a document without a test
  asserting the phrase it splits on still exists?
- Tests here build fixture repositories in `tempfile`
  directories. Does any new test reach outside its fixture --
  reading the real repository, calling `git` or `gh`, hitting the
  network? Those pass locally and fail on a bare runner.
- Are there assertions on exact rendered strings where the
  behaviour under test is the status? Those break on wording
  changes and teach people to update tests without reading them.

<!-- shared-block: functional-test-coverage v1 -->
Functional test coverage (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/functional-test-coverage.md`):

- The standard is "do we run the code to do the real thing, and
  does it work as intended". Every subcommand exposed on the command
  line, and every endpoint exposed by an API, should have a test
  that exercises it for real rather than against a mock of itself.
- For a change that adds or alters user-visible behaviour, the
  question to answer is which functional test would have failed
  before it and passes after. If there is none, that is the finding,
  and it is a finding about this change rather than a note for
  later.
- Unit tests are held to no coverage percentage, but a branch that
  is reachable from outside the process and has no test is worth
  naming. Error paths and argument validation are where this bites:
  they are the code most often written once and never run again.
- Mocking the system under test proves nothing. Mock the boundary --
  the network, the clock, the hypervisor -- and let the code being
  tested actually run.
- Where a gap is real but out of scope for the change in hand, say
  so plainly and record it, rather than silently widening the
  change or silently leaving it unsaid.
<!-- shared-block-end -->

<!-- shared-block: test-tooling-separation v1 -->
Test and tooling separation (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/test-tooling-separation.md`):

- For each test the change adds or moves, ask what it guards: does
  an operator or user run it, or does only this repository? Tests of
  our own scripts, CI workflows, functional suite helpers, lint
  configuration and documentation checks are of the second kind.
- In a Python package those live in a `tools/` directory beneath the
  package's `tests/`, so that a reader can tell which tests cover
  production code. One among the product tests is a finding.
- What a test guards decides it, not what it imports. A tooling test
  may import product code, and the `test-tooling-separation` audit
  cannot see that it is misplaced, so look for that case.
- Shipped templates, example configuration and deployment roles are
  product. So is a test holding product code and its documentation
  together.
- No product test imports from the tooling tests. A helper both need
  sits above the two.
- This does not apply to a repository whose product is its tooling,
  or to tests which sit outside a Python package.
<!-- shared-block-end -->

<!-- shared-block: evidence-controls v1 -->
Evidence discipline (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/evidence-controls.md`). This applies both to
the change under review and to the findings you report about it:

- A negative result asserted without a positive control is a
  finding. "Not found" and "the query never ran" are
  indistinguishable from the result alone, so a change that reports
  nothing found must also show something being found through the
  same code path. For a pattern-based check, show the pattern
  matching a line you know is present; a judgment review satisfies
  this by naming the files it read.
- A claim says what was compared, not what kind of check was run.
  "Matches HEAD plus the one staged file" is the claim; "verified
  against HEAD" implies more than was done, and the gap between the
  two is where overclaiming lives.
- Where a document asserts a count drawn from a file, the
  reconciliation is an explicit step and the command that did it is
  recorded. A figure and its evidence in separate files drift
  silently, and a reader cannot repeat a check nobody wrote down.
- A checksum proves the bytes are the ones stored. It cannot prove
  the right bytes were stored, so treat integrity and correctness
  as separate questions with separate evidence.
- Coordinating with other agents or sessions follows `docs/swarm.md`
  in shakenfist/development.
<!-- shared-block-end -->

Report findings as a bullet list grouped by file.

### 2c. Documentation review

| Setting | Value |
|---------|-------|
| Model | sonnet |
| Effort | medium |

**Brief for sub-agent:**

Check that documentation matches the current code state. Read
`git diff "${AUDIT_RANGE:-origin/main...HEAD}"` and verify:

<!-- shared-block: readme-discipline v2 -->
README discipline (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/readme-discipline.md`):

- New user-visible features are documented in `docs/` (and
  `ARCHITECTURE.md` / `AGENTS.md` where appropriate), not by
  adding bullets to `README.md`.
- `README.md` is a pitch: what the project is, who it is for,
  minimal installation instructions, a small number of usage
  examples, and curated absolute links into `docs/`. It only
  changes when the pitch, the install story, or the
  documentation links change.
- README growth is itself a finding: if the diff adds README
  content that belongs in `docs/`, flag it as blocking and
  move it.
- A short section near the end that says where to arrange
  paid support, commercial development or sponsorship is part
  of the pitch, not growth. Keep it to a few lines and link to
  the page that holds the details, rather than copying them.
<!-- shared-block-end -->

<!-- shared-block: llm-doc-discipline v1 -->
AGENTS.md and ARCHITECTURE.md discipline (shared block; do not
edit -- the canonical copy lives in shakenfist/development at
`templates/shared-blocks/llm-doc-discipline.md`):

- `AGENTS.md` is a working guide: the conventions, invariants and
  gotchas an agent cannot infer by reading the code, plus curated
  links into `docs/`. It is loaded into every session, so every
  line costs context on every task.
- `ARCHITECTURE.md` is a map: the component inventory, how data
  moves between components, and why the shape is the way it is.
  A deep dive on one subsystem belongs in `docs/`, where humans
  benefit from it too.
- One canonical home per fact. If `docs/` covers it, link to it
  instead of restating it -- and the same rule applies between
  `AGENTS.md` and `ARCHITECTURE.md`.
- Neither file is a reference manual, a runbook, or a changelog.
  CLI flags, configuration keys, wire protocols, step-by-step
  procedures and plan history go to `docs/`.
- Growth in either file is itself a finding: if the diff adds
  content that belongs in `docs/`, flag it as blocking and move
  it.
<!-- shared-block-end -->

<!-- shared-block: diagram-discipline v1 -->
Diagram discipline (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/diagram-discipline.md`):

- A diagram of *structure or flow* -- components and the arrows
  between them, an ordered exchange of messages, a state machine
  -- is written as a fenced `mermaid` block, not drawn in ASCII.
  GitHub renders those natively and the mkdocs sites render them
  through `pymdownx.superfences`, so the same source is a picture
  in both places.
- Not every box of characters is a diagram. These stay as plain
  code fences, because mermaid cannot express them and would lose
  what they show: directory and file trees; memory maps, address
  space layouts and register or bit-field diagrams, where column
  alignment carries the meaning; wire-format and on-disk byte
  layouts; captured terminal output; and tables. The test is
  whether the picture is nodes and edges. Something that is a
  table with lines drawn on it is a table.
- Pick the diagram type that matches the claim: `flowchart` for
  components and data flow, `sequenceDiagram` for an ordered
  exchange between parties, `stateDiagram-v2` for a state
  machine, `erDiagram` for data relationships. A sequence drawn
  as a flowchart has thrown away the ordering it existed to show.
- A new ASCII box-and-arrow diagram in the diff is a finding.
  Converting one the diff already touches is in scope; converting
  every other diagram in the file is not, because a sweep is its
  own change and its own review.
<!-- shared-block-end -->

<!-- shared-block: reading-guide-discipline v1 -->
Reading guide discipline (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/reading-guide-discipline.md`):

- Where the project carries a reading guide,
  `docs/reading-guide.md` is an order to read its code in and
  what to look at in each file: the invariants a file keeps,
  where a mistake would be subtle, and what to read beside it.
  The top-level `README.md` links it, so somebody who was never
  told finds it anyway. The `reading-guide` consistency
  criterion decides which projects need one; this is what review
  asks of it once it is there.
- A diff that adds, moves, splits or renames a file the guide
  names leaves the guide wrong, and a guide describing code that
  is not there is worse than none. Fixing it belongs in the same
  branch; leaving it is a finding.
- The guide names code by symbol rather than by line number, and
  states the conventions that hold everywhere once, at the
  front, rather than a file at a time.
- **If the guide has to explain something that makes no sense,
  the finding is in the code and not in the guide.** A seam that
  has to be apologised for, a flow the reader is walked around
  rather than through, a file whose contents can only be
  explained by how it came to be: write the explanation down,
  and then raise the refactor it is asking for. A reading guide
  is the cheapest structural review a project gets -- nothing
  else makes somebody state, in order and in prose, what each
  part of the system is for -- and a design that cannot survive
  being stated that way has already told you something.
- That refactor is a finding, not a blocker on the branch under
  review. Say how large it looks and where it should land --
  here, or as a plan of its own -- and leave the decision with
  the operator.
<!-- shared-block-end -->

- In this project, the structure that reaches `ARCHITECTURE.md`
  is the shape of the audit pipeline and the review-tracking
  system -- new scripts, new workflows, new data files and how
  they flow. The conventions that reach `AGENTS.md` are the
  invariants an agent cannot infer: the six-file rule, generated
  files that must not be hand-edited, a check's `issue_title` as
  an interface, `--dry-run`. Neither is the place for a
  criterion's details; those go in `docs/audits/<name>.md`.
- A new or changed criterion is documented in its spec file, and
  the spec says both what is checked and *why*, including what
  was rejected. The specs are read by people fixing a
  non-compliant repository, so "how to fix it" is not optional.
- `docs/consistency-audits.md` is the reference for how the audit
  runs. A change to the run itself -- scheduling, scope,
  issue handling, how to test a change -- belongs there.
- Generated content is not edited by hand: the compliance tables
  between the `consistency-audit` markers in
  `docs/audits/compliance.md`, and `REVIEWS.md`. Everything else
  under `docs/audits/` is hand-written and reviewed, so a generated
  block appearing in one of those files is a defect, not an edit.

<!-- shared-block: plan-phase-references v1 -->
Plan phase references (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/plan-phase-references.md`):

- Documentation outside plans directories describes the current
  state of the software, not the history of how it was built. Do
  not write "implemented in phase 5" or "since phase 3 of the
  two-tier CI plan": a reader wants to know whether a feature
  exists, not which phase of which plan delivered it.
- If a documented behaviour is implemented, describe it plainly.
  If it is planned but not yet implemented, link to the master
  plan in `docs/plans/` instead of citing a phase number.
- Reserve the word "phase" for plan documents. A procedural
  document describing a live multi-stage process (a release
  runbook, say) should call its stages "steps" or "stages", so
  that a phase reference in `docs/` is always a plan smell.
- The consistency audit greps `README.md` and `docs/` (excluding
  plans directories) for "phase <number>". Append
  `<!-- audit-ok: phase-reference -->` to a line only when the
  reference is genuinely not about an implementation plan.
<!-- shared-block-end -->

- Plan files in `docs/plans/` are up to date -- the Execution
  table reflects reality, deferred items are recorded rather than
  dropped, and the row in `docs/plans/index.md` matches. In this
  repository plans keep their phases as sections inside the
  master plan rather than as separate phase files.

Report findings as a bullet list. "No documentation gaps found"
is a valid answer.

### 2d. Security review

| Setting | Value |
|---------|-------|
| Model | opus |
| Effort | high |

**Brief for sub-agent:**

Security review of
`git diff "${AUDIT_RANGE:-origin/main...HEAD}"`. Read the
actual code, not just the diff summary.

The threat model here is unusual and worth stating: this
repository has no users and holds no data. What it has is write
access to twenty-one repositories, a `GITHUB_TOKEN` in workflows
triggered by comments from outside, and templates that other
projects run verbatim. The interesting vulnerabilities are ones
that reach out of this repository.

- **Privileged workflow triggers.** `pr-re-review.yml` runs on
  `issue_comment`, which executes with the
  base repository's permissions. Verify authorisation is enforced
  before anything else runs, that scripts are checked out from
  the base branch and never from the PR, that
  `persist-credentials: false` holds, that `core.hooksPath` is
  neutered, and that pre-commit is not run in the privileged
  context. Any new step that runs PR-controlled content is a
  critical finding.
- **Injection into shell and into prompts.** PR titles, branch
  names, comment bodies and issue titles are attacker-controlled.
  Are any interpolated into a shell command, a `gh` invocation,
  or an LLM prompt without being passed as data? The existing
  reviewer substitutes via Python for exactly this reason.
- **Token scope and leakage.** Does any new workflow widen
  `permissions:`? Is a token echoed, written to a file, passed to
  a script as an argument (visible in `ps`), or exposed to a
  step that runs untrusted content? Is `gh auth setup-git` scoped
  to the push rather than the whole job?
- **Templates ship to the fleet.** A template with a weak trigger
  or a broad `permissions:` block propagates that weakness into
  every repository that adopts it. Review anything under
  `templates/` as though it were being merged into all of them,
  because it is.
- **The issue-filing path.** `audit-manage-issues.py` creates,
  updates and closes issues fleet-wide, keyed on title. Could a
  change cause it to close issues it did not open, file
  duplicates at scale, or write attacker-controlled text into an
  issue body? A bug here is a fleet-wide mess, not a local one.
- **Self-hosted runners.** Jobs run on self-hosted runners
  declared in `.github/actionlint.yaml`. Does any new job run
  untrusted code there, or leave state behind between runs?
- **Secret scanning.** Does the diff add anything that looks like
  a credential, or weaken `secret-scan.yml`?

<!-- shared-block: path-traversal-review v1 -->
Path construction from outside data (shared block; do not edit --
the canonical copy lives in shakenfist/development at
`templates/shared-blocks/path-traversal-review.md`):

- Treat as a candidate any filesystem path built from a value the
  process did not choose: a request parameter, an image name, tag or
  digest, a layer path, an archive member name, a filename out of a
  configuration file or a database row.
- The question is not whether the value looks dangerous but whether
  the resulting path is *proved* to stay inside its intended base
  directory. Resolve the joined path with `os.path.realpath()` and
  verify it still starts with the base; a check on the untrusted
  component alone is defeated by symlinks and by encodings the
  check did not anticipate.
- Prefer a helper that cannot be forgotten at a call site --
  `safe_path_join()` in occystrap, or the framework's own
  (`send_from_directory` in Flask) -- over an inline guard repeated
  at each join.
- Archive extraction is the case most often missed: a member name
  inside a tarball or zip is attacker-controlled in exactly the same
  way as a request parameter.
- Where a bare join is correct because every component is
  process-chosen, say so in a comment rather than leaving the
  reader to re-derive it.
<!-- shared-block-end -->

Report findings with severity (critical / high / medium / low /
informational). For each, state the file, line, the vulnerability
class, and a recommended fix.

## Management session checklist

After all agents complete:

- [ ] Wave 1 passed (`pre-commit run --all-files` clean, greps
      reviewed).
- [ ] Wave 2 findings reviewed.
- [ ] Any blocking findings from 2a/2b/2c fixed and re-verified.
- [ ] Security findings assessed -- critical and high must be
      fixed before push.
- [ ] Any shared-block version bump was deliberate, and the
      fleet-wide consequence is understood.
- [ ] Generated files are generated, not hand-edited:
      `docs/audits/compliance.md` and `REVIEWS.md`, and no
      criterion spec has grown a generated block.
- [ ] Stale review marks named in the pull request body, not
      pruned.
- [ ] Commit history is clean -- no fixups that should be
      squashed, no accidental files, no WIP messages.
- [ ] Branch is up to date with `main`.
- [ ] Ready to push.
