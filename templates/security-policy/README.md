# Security policy template

The `SECURITY.md` every public Shaken Fist repository carries: how to
report a vulnerability privately, what a reporter can expect, and
which versions receive fixes. Why the policy says what it says is in
[the security-policy audit](https://github.com/shakenfist/development/blob/main/docs/audits/security-policy.md).

## Files

| File | Destination | Description |
|------|-------------|-------------|
| `SECURITY.md` | `SECURITY.md` | The policy. GitHub shows it on the repository's Security tab and links it from the new-issue page |

## Adopting it

1. Copy `SECURITY.md` to the top level of the repository and replace
   both `{{REPO}}` placeholders with the repository's name.
2. Fill in the per-repository section, between the
   `<!-- per-repository section: begin -->` and
   `<!-- per-repository section: end -->` markers, if the short form
   there does not fit. That section holds the supported versions and,
   where the repository has a security model worth stating, a
   `## Scope` saying what is and is not a vulnerability, with a link to
   the repository's own documentation. Leave the markers themselves
   alone.
3. Enable private vulnerability reporting, without which the file's
   reporting link answers 404 to outsiders:

   ```bash
   gh api -X PUT repos/shakenfist/<repo>/private-vulnerability-reporting
   ```

## How drift is caught

The `security-policy` criterion compares each copy with this template
everywhere outside the per-repository section, after substituting the
repository's name, and fails a copy that differs. So a change to the
policy is a change here, after which the audit files an issue against
each repository whose copy is now stale, and those issues are the
re-sync's work queue. Bring a copy forward by hand, keeping its
per-repository section: the `template-resync` helper copies files byte
for byte, which would overwrite that section and leave `{{REPO}}`
behind.

The template stays a template rather than becoming a caller stub
because there is no workflow to delegate: it is a document, and
GitHub reads it from the repository that carries it.
