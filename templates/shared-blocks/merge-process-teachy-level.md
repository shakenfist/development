<!-- shared-block: merge-process-teachy-level v1 -->
Teachy level (shared block; do not edit -- the canonical copy lives
in shakenfist/development at
`templates/shared-blocks/merge-process-teachy-level.md`):

Before doing any review work, the assistant asks the
operator which teaching posture to adopt for this PR. The
answer shapes how findings are routed in Step 5.

Options:

- **None** -- land-and-follow-up. No PR comments to the
  contributor. All non-blocking findings become our own
  follow-up plan. Default when the contributor has
  repeatedly declined to iterate.
- **Light** -- post findings as a single PR comment, give
  the contributor a chance to address the blocking items.
  Prefer vague urgency ("take whatever time you need")
  over hard deadlines -- vague urgency tends to produce
  better engagement than ultimatums. If the contributor
  doesn't engage in a reasonable time (operator judgment),
  fall back to land-and-follow-up for the remainder.
  Default for a new contributor.
- **Full** -- iterate as long as the contributor engages.
  Only appropriate when the contributor has demonstrated
  they will respond to feedback and make changes. Rare.

The assistant should ask once at the start, record the
answer, and default to "none" only when the operator
confirms that's appropriate for this contributor.
<!-- shared-block-end -->
