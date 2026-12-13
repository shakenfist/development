---
name: review-tracking-adoption
description: Deploy the human code review tracking tooling (weAudit, stamps, REVIEWS.md, prune automation) to a Shaken Fist repository, or verify an existing deployment -- especially that expensive CI is skipped on review-only pull requests. Use when adopting a repo into review tracking, re-checking an adopted repo, or after adding new workflows to an adopted repo.
---

# Review Tracking Adoption Skill

Use this skill to deploy the whole-codebase human review tracking
tooling to a repository, and to verify a deployment -- fresh or
existing -- is complete.

## Source of truth

The adoption procedure is the numbered "Adopting a repository" list
in `docs/code-review-tracking.md`. Follow it from the doc rather
than from memory or from this file: the steps move, and several
encode non-obvious constraints (stale marks must not be blessed at
current content; the scope config is what opts the repo into the
`review-coverage` and `review-scope-completeness` audits). This
skill adds the verification pass the doc cannot make mechanical.

Steps 5 and 7 of that list mean copying
`templates/review-tracking/{review-tracking.sh,ci-prune-reviews.sh,prune-reviews.yml}`
into the target repo verbatim, not writing a repository-specific
version of any of them -- to `tools/review-tracking.sh`,
`tools/ci-prune-reviews.sh`, and
`.github/workflows/prune-reviews.yml` respectively. After copying,
verify byte-for-byte equality rather than trusting the copy:

```bash
for f in review-tracking.sh:tools/review-tracking.sh \
         ci-prune-reviews.sh:tools/ci-prune-reviews.sh \
         prune-reviews.yml:.github/workflows/prune-reviews.yml; do
    src=${f%%:*}; dst=${f#*:}
    if [ "$(git -C "${SHAKENFIST_DEVELOPMENT:?}" hash-object "templates/review-tracking/$src")" = \
         "$(git hash-object "$dst")" ]; then
        echo "ok       $dst"
    else
        echo "DRIFTED  $dst"
    fi
done
```

In shakenfist/development itself, `tools/review-tracking.sh`
deliberately differs from the template (its wrapper runs the script
in its own tree; see `templates/review-tracking/README.md`), so the
first pair is expected to report `DRIFTED` there and only there.

A mismatch means the copy drifted from the template -- fix the copy,
never the template to match it, since the whole point of a
byte-identical copy is that `import` can credit it against this
repository's own review of the template file.

Step 7 of the doc also has operator steps that must be done before
the workflow's first run: the `review-marks` environment and its
default-branch policy, and, where the default branch's ruleset
requires a pull request, the App's installation, its key and its
place among the ruleset's bypass actors. Every adopted repository
gets the environment with its policy, key or no key, and the key is
only ever an environment secret, never a repository or organisation
one. This skill does not repeat those steps; follow them from the
doc.

After writing or editing `.vscode/review-scope.toml`, run
`review-tracking.py scope-orphans` in the target repo. It lists
tracked files that are out of scope only because no `include`
pattern names them -- the silent half of how a file leaves the
review queue, and what `review-scope-completeness` fails on. Each
one needs either a pattern that covers it or an `exclude` entry
saying why not. Do not settle it by deleting the `include` list
unless that is the choice you would have made anyway.

Ground rules match standards-alignment: branch from the target's
default branch, never create the PR yourself, and run
`pre-commit run --all-files` before every commit.

## Verifying CI skips review-only pull requests

Step 8 of the adoption doc teaches build workflows to ignore
review-only changes. This check is deliberately part of an LLM
skill rather than `scripts/audit-check.py`: every project's CI is
shaped differently, and deciding which workflows are "expensive
build CI" versus "content scanner" takes judgment a deterministic
grep cannot supply. Run the verification:

- at the end of a fresh adoption,
- when asked to re-check an adopted repo, and
- whenever a new workflow lands in a repo that carries
  `.vscode/review-scope.toml`.

The procedure:

1. **Enumerate** every workflow in `.github/workflows/` and note
   which have a `pull_request` trigger. (Remember `on:` parses as
   the YAML boolean `True` key in Python.) Workflows without a
   `pull_request` trigger are out of scope -- push, schedule, and
   `issue_comment` bot workflows do not burn CI on review PRs.

2. **Classify** each `pull_request` workflow:

   - *Code-shaped / expensive* -- unit tests, lint, builds,
     functional test lanes, CodeQL, dependency-pin reconciliation:
     anything whose result cannot change when only review state
     changes. If the workflow backs no required status check, it
     must carry the trigger-level `paths-ignore` block with the
     three review state paths (`REVIEWS.md`, `.vscode/*.weaudit`,
     `.vscode/*.weaudit-shas.json`). If it does back a required
     check, trigger-level `paths-ignore` is the wrong tool -- see
     step 3.
   - *The scope config is not review state.* No pull request filter
     skips `.vscode/review-scope.toml` except CodeQL's, which also skips
     `docs/**` because CodeQL analyses neither. The scope config
     decides what is reviewed at all, so a pull request narrowing it
     must get lint and the automated reviewer. Remove it where an
     older adoption added it. The `review-scope-ci` audit fails the
     reviewer's workflow if it skips the file.
   - *Content scanners* -- gitleaks, bidi/zero-width or other
     Unicode smuggling checks, anything that reads prose: these
     must **not** skip review-only changes. Review notes are prose,
     and prose is where secrets or smuggled Unicode could land. The
     class is what a check reads, not how much of the tree it reads:
     gitleaks walks the whole tree and is still a content scanner.
   - *Whole-tree checks* -- a ratchet or a contract lint that
     measures the tree against a baseline rather than reading the
     diff: the source size ratchet, a runner-label or workflow
     contract lint. These skip review-only changes too, but not on
     the same filter output as the build jobs, because that output
     also skips `docs/**` and a source file under `docs/` does
     change a ratchet's verdict. They need a second output over the
     review paths alone. Classify these explicitly rather than
     passing over them: the argument for a whole-tree check taking
     no path filter is about `docs/**`, it reads as an argument
     against any filter, and ryll's ratchet job inherited it that
     way until a review-only pull request went red on an overrun
     already sitting on `develop`.
   - When unsure which side a workflow falls on, leave it running
     and say so in your report -- a wasted CI run is cheaper than
     an unscanned secret.

3. **Check the merge is not wedged.** Trigger-level `paths-ignore`
   is only safe while no skipped workflow provides a required status
   check: a workflow whose trigger never fires never starts, so it
   never reports any of its jobs, and a required check that never
   reports blocks the merge forever. Check rulesets and branch
   protection for the default branch:

   ```bash
   gh api repos/shakenfist/<repo>/rulesets --jq '.[].id' | while read -r id; do
       gh api "repos/shakenfist/<repo>/rulesets/$id" \
           --jq '.rules[] | select(.type == "required_status_checks")'
   done
   gh api "repos/shakenfist/<repo>/branches/<default>/protection" \
       --jq '.required_status_checks.contexts' 2>/dev/null
   ```

   If a required check's job would be skipped by `paths-ignore`, do
   not silently narrow the ignore list -- use the job-level form
   instead (see step 8 of `docs/code-review-tracking.md`, worked
   example in hunkydory's `codeql-analysis.yml`): a `check_paths`
   job feeding the real job's `needs:`/`if:`, so the workflow still
   starts and the required check reports "skipped" rather than never
   reporting at all. Still flag it, rather than restructuring it
   yourself, if the required check comes from a workflow the adopter
   cannot restructure (for example a third-party reusable workflow
   whose job graph is not under this repository's control).

   Where you add a job-level skip, read the merge gate that collects
   that job's result. It has to count a skipped dependency as
   success -- `map([.value.result == "success", .value.result ==
   "skipped"] | any) | all`, as ryll's `Can enqueue` does. A gate
   written `map(.value.result == "success") | all` goes red the first
   time anything legitimately skips, so relaxing it belongs in the
   same change, not a follow-up. Read the adopter's gate rather than
   assuming: kerbside-client's two gates still carry the strict form.

4. **Report** the classification table honestly: which workflows
   skip, which deliberately do not and why, and any you were unsure
   about. For a re-check that finds gaps, propose the `paths-ignore`
   additions as a branch on the target repo but leave the PR to
   Michael.

## Related pieces

- `docs/audits/review-coverage.md` -- the deterministic weekly backstop
  for review *backlog*; it does not check CI skipping.
- `docs/audits/review-scope-completeness.md` -- the weekly backstop for
  the review *scope*: nothing leaves the queue by omission.
- `docs/audits/review-tracking-templates.md` -- the three CI files
  stay byte-identical to `templates/review-tracking/`.
- `review-scope-ci` in `docs/audits/workflow-standards.md` -- a
  scope-only pull request still reaches the automated reviewer.
- The `pr-re-review` user skill -- bot re-reviews on PRs, unrelated
  to review-state PRs.
