# Mermaid lint template

Mermaid diagrams fail at render time, not at commit time. A syntax
error commits cleanly, passes every linter in the fleet, and then
shows an error box on GitHub and nothing at all on the mkdocs sites.
Nothing else in CI reads a diagram. This template closes that gap.

It is the enforcement half of the `diagram-discipline` shared block
(`templates/shared-blocks/diagram-discipline.md`), which is the policy
half: diagrams of structure and flow are written as mermaid rather
than drawn in ASCII. Converting them is covered by the
`diagram-conversion` skill in `.claude/skills/`.

## Files

| File | Destination | Description |
|------|-------------|-------------|
| `mermaid-lint.yml` | `.github/workflows/mermaid-lint.yml` | Caller stub: calls `shakenfist/actions/mermaid-lint@main` on markdown-touching pull requests. This is the retired step-level shape, kept until it is re-wrapped in a reusable workflow; see `docs/templates.md` |
| `mermaid-lint.sh` | `tools/mermaid-lint.sh` | Wrapper for running the lint by hand: finds a `shakenfist/actions` clone and runs the checker from it |
| -- | `tools/mermaid-lint-exclude` | Optional, written by the adopting repository: trees to leave alone, one path per line |

Both copy directly, with no per-project substitution. Neither holds the
checker: it is `tools/mermaid-lint.sh` in `shakenfist/actions`, run in
CI by the `mermaid-lint` composite action and by hand through the
wrapper, so a local pass and a green lane mean the same thing. A
project that already has a CI gate job may prefer to put the action's
step into a job that gate covers rather than take the workflow -- see
"Required status checks" below.

**Why a shared action rather than a copied script.** Nine repositories
carried four distinct versions of the 650-line checker, and the
criterion that measured them could only ask whether the file was
present. A caller stub is the one shape a presence check measures
completely. What a repository legitimately chooses -- when the lane
runs, on what runner, and which of its own trees to leave alone --
stays here, in the workflow's triggers and in
`tools/mermaid-lint-exclude`.

## Why a container

`mmdc` renders through puppeteer, so it needs a browser. Running it
from the upstream container keeps chromium off the runners. It kept a
node toolchain off them too, until the fleet took `nodejs` and `npm`
as base packages; node is on the runners deliberately now, so only
the chromium half of that still holds.

A DOM-free checker is still ruled out. mermaid's own `parse()` under
plain node throws `DOMPurify.addHook is not a function` for
`flowchart` and `stateDiagram-v2` -- the two most common types in this
fleet -- so it reports false failures on exactly the diagrams that
matter. That is about needing a DOM at all rather than about which
node supplies one, so nothing in the fleet's node version touches it.

What is no longer settled is the lighter path of supplying one: a
parse-only checker with jsdom, no rendering and no browser. That was
excluded because jsdom pulls in an undici newer than the runners'
node, and the static runners now carry node 20. Nobody has tried it
since and nobody has measured it, so it is untested rather than ruled
out. The decision does not change today: the container stays. This is
a note that a question reopened, not a proposal to replace anything.

The cost is smaller than it looks: the image is cached after its first
pull, and rendering is about 1.4 seconds per file amortised inside a
single container. ryll's seven diagram-bearing files lint in ten
seconds; ryll and kerbside together, sixteen files, in twenty-two.
Nearly all of the real cost is the virtual machine, which is why the
workflow carries a path filter.

The container runs with `--network none`. Rendering a diagram is a
local operation, and this is third-party code driving a browser over
repository content on a runner with a docker daemon, so the egress it
does not need is egress it does not get. Chromium and `mmdc` speak
over loopback, which a `none` network still provides. What the flag
costs is a diagram that reaches out for a remote font or icon pack:
that now fails loudly rather than rendering one way here and another
way on a runner with a different egress path, which is the trade this
fleet prefers. The image is still pulled normally -- the daemon
fetches it before the container starts -- so the digest pin is
unaffected.

## The runner label

`[self-hosted, vm, debian-13-docker, s]`, not `static`. Static runners
have no docker daemon; `debian-13-docker` is the fleet image that
ships `docker.io`. The label must also be listed in
`.github/actionlint.yaml` under `self-hosted-runner: labels:`, or
actionlint fails on the workflow.

The workflow sets no proxy environment, unlike the fleet's
pip-installing lanes. It does not need to: the daemon pulls the image
itself, so the proxy has to be configured daemon-side in the runner
image rather than in the job, and the container it starts runs with
`--network none` and fetches nothing. Measured on shakenfist's
`debian-12-docker` image, cold: the 543MB pull succeeds with no `env:`
block. A fleet whose docker-capable image does not carry that
configuration needs it there, not here -- an `http_proxy` in the job
would not reach the daemon doing the pull.

## Fork pull requests

The job refuses pull requests from forks, with a
`head.repo.full_name` guard. The reason is where the code runs. The
container is sandboxed by `--network none` and a read-only mount, but
the checker itself is bash on the runner host.

A fork can no longer edit that checker -- it comes from
`shakenfist/actions` at `@main` rather than from the pull request's
checkout, which is one of the things the conversion bought. The guard
stays because a fork can still edit this workflow, and editing it is
enough to start the lane. Push and dispatch runs are unaffected: they
only ever run the repository's own code.

This is defence in depth rather than the boundary. The `vm` runner is
discarded after the job, and the guard lives in a workflow file the
pull request can edit, so it stops a fork that changes the lane, not
one that also deletes the guard. That case is GitHub's approval
for fork pull request workflows, which it enforces server-side, but
only as far as the repository sets it. The default asks for approval
from first-time contributors alone. A repository that runs this lane
should set it to require approval for all external contributors
(Settings, Actions, General, or `fork-pr-contributor-approval` set to
`all_external_contributors` in the API).

The guard refuses a fork's pull request whatever it touches, so a
fork that breaks a diagram shows `Mermaid lint` as skipped, not
failed. The push run lints the tree again after the merge, which puts
that failure on the default branch rather than on a later author.
Before merging a fork's pull request that changes diagrams, run
`tools/mermaid-lint.sh` on its branch by hand.

The checkout also sets `persist-credentials: false`. Nothing in the
job pushes or calls the API, and the checkout is mounted into a
third-party container, so `GITHUB_TOKEN` has no reason to be in its
`.git/config`.

## Required status checks

The workflow is path-filtered, so it does not run on a pull request
that touches no markdown. A path-filtered workflow that a branch
ruleset requires never reports on those pull requests, and blocks
them forever. Two ways out, both fine:

- **Leave it advisory.** It runs when markdown changes, which is when
  it can find anything, and a red X on the pull request is enough.
- **Fold it into the repository's existing gate.** Put the action's
  step in a job the gate already covers, guarded by the repository's
  `check_paths` output, and let the gate's "success or skipped" jq do
  the rest. ryll's `ci.yml` is the worked example of that pattern.
  This is outside the stub-shape rule in `docs/templates.md`, which
  governs what a shared template ships, not a repository's own gate.

Read the second one's cost before taking it. A composite action runs
inside the host job, with that job's token, environment and checkout,
and a gate job usually has more of each than this lane needs -- a
credentialed checkout and wider `permissions:` among them. The shipped
workflow is deliberately narrow (`contents: read`,
`persist-credentials: false`, a fork guard, nothing else in the job),
so folding the step into a gate job hands `shakenfist/actions` at
`@main` whatever that job carries. That is a real change rather than a
theoretical one: before the conversion the step ran a script from the
repository's own reviewed checkout. So give the host job
`contents: read` and a `persist-credentials: false` checkout, or no
more than the lane needs, and keep the diagram lint out of a job that
holds a deployment credential. What makes `@main` acceptable at all is
that `shakenfist/actions` requires a pull request and CI on its default
branch, which the `moving-ref-source-protection` audit measures.

As counted on 2026-11-30, no repository carrying this lane required
its job as a status check: read across the fleet's effective branch
rules, every required context was either an aggregate gate job name or
belonged to another workflow. Nothing re-measures that, so treat it as
the reading it was rather than a standing fact. The conversion is safe
regardless, because it changes neither this workflow's `name:` nor its
job id, so no status-check context moved; the warning above is about
what a repository might do next rather than anything it has to undo.

Do not simply add `merge_group:` to the trigger list: `paths` is not
supported on that event, so every merge would spin a virtual machine
to lint diagrams that the pull request already linted.

`push` *is* on the trigger list, filtered to `main` and `develop`.
Left advisory the lane blocks nothing, so a commit that reaches the
default branch without a pull request -- an admin push, a bot commit
-- would otherwise never be linted, and would surface later as a
failure on somebody else's markdown change. Both branch names ship
because the fleet's default branch is `develop` in some repositories
and `main` in others; whichever a repository does not have simply
never matches, so the file stays byte-identical either way.

Left advisory, the job can still fail a pull request while sitting in
its own workflow file, where another workflow's `needs:` list cannot
reach it. A repository that writes down which jobs gate a pull request
should name this one as a deliberate exception; the workflow header
says so too.

## The worked example

The development repository runs this on itself: `tools/mermaid-lint.sh`
and `.github/workflows/mermaid-lint.yml` there are byte-identical
copies of the two files in this directory, so drift between the
template and a real deployment shows up as a diff rather than as a
surprise. `MermaidLintDeploymentTest` in
`scripts/tests/test_mermaid_lint.py` asserts it, and also that the
workflow is a caller stub -- no `run:` steps, and the action at
`@main` -- so the conversion cannot come undone one repository at a
time starting with that one. shellcheck lints the wrapper in this
directory in place, so identity is not about lint coverage: an
identical copy can inherit this repository's review of the template
through review tracking's `import`, and a copy that drifted means the
file shipped to the fleet is not the file run here. Sync from here
rather than editing either copy in place.

The fleet's copies are checked too: the `mermaid-lint-ci` audit
criterion byte-compares an adopter's `tools/mermaid-lint.sh` against
this template wherever that repository's lane passes. A repository
with no wrapper is not drifted, and `shakenfist/actions` is exempt
because that path holds the checker there.

## Using it by hand

```bash
tools/mermaid-lint.sh            # every tracked markdown file
tools/mermaid-lint.sh docs/x.md  # just this one
```

That is the same command it has always been, and it is in every
adopter's `AGENTS.md` -- but `tools/mermaid-lint.sh` is now a wrapper
rather than the checker. It looks for `tools/mermaid-lint.sh` in a
`shakenfist/actions` clone, in this order:

1. `${SHAKENFIST_ACTIONS}`, if that variable is set;
2. `../actions`, beside the repository;
3. `~/src/shakenfist/actions`, when `HOME` is set -- an unset or empty
   `HOME` contributes no candidate rather than searching
   `/src/shakenfist/actions`.

It tests for the file rather than for its executable bit, so a clone
in the right place with the bit dropped -- a zip export, a copy across
filesystems, a restrictive umask -- is told to `chmod +x` rather than
sent to look for a clone it has already made. With no clone found it
exits 1 and prints the paths it looked at, which is the message
worth having: "cannot find it" without saying where it looked sends
somebody to re-read the instructions they have already followed. The wrapper assumes bash 4.4 or later (macOS's `/bin/bash` 3.2 can
abort on the empty `"$@"` under `set -u`). This
is the same discovery shape `tools/review-tracking.sh` already uses to
find a `shakenfist/development` clone.

It does not `cd` to the repository root first, which is where it
diverges from that script. The checker takes its own root from
`git rev-parse --show-toplevel` and resolves a named file against the
directory it was invoked from, so the per-file form works from
anywhere in the tree; a `cd` in the wrapper would quietly resolve such
a path against the root instead -- a different file, or a "no such
file" for one that is right there.

A path that does not resolve is an error rather than an empty run.
That matters because the per-file form is exactly the invocation a
typo reaches, and a linter that exits zero on a file it never read is
the failure this lane exists to prevent.

For the same reason, check the exit status directly. Piping the script
into `tail` or `grep` reports the filter's status, not the script's,
and turns every failure green -- a mistake worth naming because it is
exactly how this was first mis-measured.

`mmdc` reads exactly one form: three backticks, then `mermaid`, then
nothing. GitHub renders a wider family, and every fence in the gap
between the two is refused rather than skipped. There are four ways
to land there:

| Fence | Fault |
|-------|-------|
| `~~~mermaid` | a tilde fence |
| ```` ``` mermaid ```` | a space before the language |
| ```` ````mermaid ```` | more than three backticks |
| ```` ```mermaid title=x ```` | anything after the language |

A broken diagram in any of them would otherwise ship through the exact
gap this closes. The first two used to report "nothing to lint" and
exit zero; the last two were worse, because the file *was* selected,
sent to the renderer, found to contain no chart, and reported `ok`
inside the "Linting N file(s)" count -- a diagram nobody rendered,
wearing the shape of one that rendered cleanly. The script now names
the file, the line and what to change, and exits 1.

Trailing whitespace after the language is not a fault: `mmdc` reads
```` ```mermaid ```` followed by spaces perfectly well, so the info
string is trimmed at both ends before it is compared.

A fence with more than one fault is told the target form outright
rather than the first of several corrections. Being told only to
remove the space leaves the author of a `~~~ mermaid` fence with a
tilde fence, and the next run refuses that -- the round trip every
remedy here is shaped to avoid.

One more refusal is about the name rather than the content: a tracked
path containing a newline. Everything past the scan is line oriented,
including the loop inside the container, which is POSIX `sh` and has
no `read -d` to switch. Such a path was silently truncated into a name
that renders nothing, so it is named and the run made red instead.
Other awkward names are handled rather than refused -- the listing is
NUL delimited and so is the scan's own output, so a path holding a
space, a quote, a backslash or a non-ASCII byte is linted normally.

A refusal does not end the run. If the repository also holds a
diagram that does not parse, both are reported together, because the
expensive part of this lane is the virtual machine and a second round
trip to deliver the second half of the same answer is the cost worth
avoiding.

Three places where a status could be dropped are handled the same
way, because this lane's characteristic failure is exiting zero
having looked at nothing. `git ls-files` writes to a file with its
status checked rather than into a process substitution, which does
not trip `set -e`; the `awk` scan does the same; and `mmdc` is run
with stdin closed, because the loop feeding it is reading the file
list and a renderer that read stdin would swallow the rest of it and
report success having rendered one file. The pinned image does not
read stdin -- measured -- but the next one is not ours to choose.

Writing about that rule is safe. The scan tracks fence state rather
than matching bare lines, so a fence shown *inside* a longer fence is
an example rather than a diagram -- which is what the page explaining
the rule inevitably contains. Wrap the counter-example in a longer
fence of the other character and the lane stays green:

`````markdown
````markdown
~~~mermaid
flowchart TB
  a --> b
~~~
````
`````

The rules are CommonMark's: a fence opens on three or more backticks
or tildes and closes on the same character, at least as long, with no
info string, and only the fences that open at the top level are
classified. Note that `mmdc` itself has no such notion -- it renders
every mermaid fence it finds, nested or not -- so this decides which
files are worth starting a container for and which are refused, not
what gets rendered once a file is selected.

Prose quoting a fence is safe too, and for a rule of its own:
CommonMark says the info string of a backtick fence may not contain a
backtick, so a line that *starts* with an inline code span -- the
usual way to begin a sentence about a fence -- is prose rather than a
fence. That rule is load-bearing rather than pedantic. Without it such
a line opens a fence that nothing closes, and every diagram below it
in the file is read as fence content and never linted, behind a
"nothing to lint" and an exit 0. This README shipped a live instance
of exactly that line before the rule was implemented.

Nesting is the only way to quote a fence in a block. Indenting one by
four spaces does not work: the scan does not model indented code blocks,
so an indented `~~~mermaid` is still refused, and an indented
```` ```mermaid ```` is still linted. That is deliberate rather than
an oversight. Four spaces before a fence is far more often a diagram
inside a list item than a diagram being quoted, and treating the
indent as a code block would silently stop linting those -- failing
open on real content to spare a rarer false positive. Wrap the
example in a longer fence instead.

A fence inside a blockquote is the one shape that is neither linted
nor refused. The scan does not look past a leading `>`, so such a
fence is skipped -- and unlike the indent case this one does fail
open, because GitHub renders it while `mmdc` reports "No mermaid
charts found" for the same file. It is left that way deliberately.
The audit's regex does not see a blockquoted fence either, so the two
halves agree and no repository is told it is covered for a diagram
nothing renders; and refusing one would mean deciding what a fence
nested inside a blockquoted fence is, which is a new rule with a new
blind spot of its own. Put a diagram at the top level rather than in
a blockquote.

The workflow's path filter names the workflow itself and
`tools/mermaid-lint-exclude` alongside `**.md`, so a pull request that
edits the lane or an exclusion and no markdown still runs it.
`!REVIEWS.md` is last, because a later pattern wins; a repository with
no `REVIEWS.md` keeps the line so the exclusion is in force from the
first commit of one.

The checker drops `REVIEWS.md` from its own candidate set for the same
reason, and the two exclusions have to move together. It lints the
whole tree on every run, not the changed files, so a file the workflow
never triggers on but the checker still reads is the worst of both: a
broken diagram merges green on the pull request that introduced it,
and then fails whichever unrelated markdown pull request comes next,
plus every developer's pre-push audit, naming a file that author never
touched. It is excluded rather than un-excluded because a diagram
inside generated review tracking is not what this lane is for; name
the file as an argument to lint it anyway. The pathspec is a literal,
so like the workflow's pattern it means the file at the repository
root and not a `docs/REVIEWS.md`.

Those paths are literals, so a repository that renames the workflow,
or keeps its exclusion list somewhere other than
`tools/mermaid-lint-exclude`, must update them to match. A path filter
that matches nothing looks exactly like a path filter that had nothing
to match, so the lane would silently stop running on changes to itself
-- which is the gap those entries were added to close. The same
applies to a repository that puts the action's step into an existing
gate job rather than taking the shipped workflow: that job's own
filter needs them.

What no path filter can name is the checker, which lives in
`shakenfist/actions` and is called at `@main`. A change to it reaches
this lane on the next run that something else triggers, and never
triggers one of its own. That is inherent to sharing at a moving ref
rather than an oversight here: the checker's own repository runs it
against a suite of fixtures on every pull request there, which is a
better test than this lane is, and a bad one surfaces in every adopter
on the next markdown change. The copied script this replaced could be
named in the filter, and the fleet held four versions of it instead.

## Repository-local exclusions

`REVIEWS.md` is the only exclusion that ships. A repository with a
tree of its own to leave alone writes it into
`tools/mermaid-lint-exclude`, one path per line, whole-line `#`
comments and blank lines ignored:

```
# Imported hourly from the sibling repositories by
# sync-external-docs.yml, and never edited here. A diagram broken
# upstream is fixed upstream.
docs/components
```

The file is optional; a repository with nothing to exclude does not
carry one, and it must be committed: an untracked copy stops the run
rather than narrowing it, because everything else this script trusts
comes from the index and CI only ever has what is in there.

Each line is turned into an `:(exclude,literal)` pathspec, so it is
the path it reads as and nothing else. Globs and pathspec magic are
not supported and cannot slip through as something else: under
`:(literal)` a line saying `docs/*.md` or `:(exclude)docs` names no
tracked file, which is the fatal case below. A directory name still
excludes everything beneath it.

The case this exists for is a machine-synced import of somebody
else's documentation. `shakenfist/shakenfist` carries 664 markdown
files under `docs/components/`, refreshed hourly from the sibling
repositories, and its `AGENTS.md` forbids editing them locally --
so a diagram broken in `instar` or `kerbside` would fail this lane
there, on the next pull request to touch any markdown, naming a file
whose author cannot fix it. That is the same complaint the
`REVIEWS.md` exclusion answers, and the answer is the same: lint it
in the repository where it can be fixed.

Two properties are worth knowing before adding a line.

A line that drops no tracked markdown file **fails the run** -- one
matching nothing at all, and one matching only files this lane never
reads, such as a directory of images. An exclusion is a claim about
what was not looked at, and a line that drops nothing reads, in a
green run, exactly like one that excluded a tree. So the run prints
what it dropped, and a name that drops nothing stops the run rather
than being believed. This is deliberately stricter than the built-in
`REVIEWS.md` pathspec, which a repository keeps whether or not the
file exists; an anticipatory line does not belong in this file, so add
it when the tree lands.

**The workflow's path filter is the other half, and does not read this
file** -- GitHub Actions has no way to. A repository that adds a line
here adds the matching `!path/**` (or `!path` for a single file) to
*both* of the workflow's `paths` lists, last, because a later pattern
wins. That is the one place an adopting repository's copy of the
workflow diverges from this template. The two must agree for the
reason the `REVIEWS.md` paragraphs above give.

## The pinned image

The checker -- `tools/mermaid-lint.sh` in `shakenfist/actions` -- pins
`ghcr.io/mermaid-js/mermaid-cli/mermaid-cli` to an exact tag *and* to
that tag's digest. A tag is mutable and this
runs a third-party container on a runner with a docker daemon, so the
digest is what actually pins it; the tag stays for readability.
Renovate's stock managers do not read a docker reference out of a
shell script, so unlike the rest of the fleet's dependencies this one
does not move on its own -- which is also why the digest costs nothing
in maintenance. Bump it deliberately when a mermaid feature is
missing, taking the new digest from the pull, and re-run the script
over the whole repository afterwards: a mermaid major version can
reject a diagram its predecessor accepted.

There is one copy of that pin in the fleet, and it is in that one
file: `IMAGE_TAG`, and the digest composed onto it -- two lines rather
than one because a digest is 71 characters and cannot be wrapped. It
used to travel into every adopting repository with the script, and the
`diagram-conversion` skill in the development repository carried a
third copy in a by-hand `docker run`, with a test comparing the two.
Both of those are gone: the adopters call the action, and the skill
names the checker instead of quoting its digest.

Nothing compares a second copy because there is no second copy, which
is the arrangement to keep. A digest quoted in two repositories with
nothing comparing them is the worst of the three options, so
`MermaidLintDeploymentTest` now asserts that neither the wrapper nor
the skill holds an image reference at all -- a digest reappearing in
either fails the suite rather than going unnoticed until the two
drift.
