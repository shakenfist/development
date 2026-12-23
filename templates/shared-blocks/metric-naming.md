<!-- shared-block: metric-naming v1 -->
Metric naming (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/metric-naming.md`):

- This rule gives every component's Prometheus exposition one
  vocabulary, so a reader holding two expositions side by side can
  tell which numbers are the same number and which only look alike.
  It governs the exposition only, not the field names of any
  structured log record.
- A name is `<prefix><stem><unit suffix>`. The legal unit suffixes
  are `_total` for a counter, `_seconds_total` for a counter of
  time, `_bytes_total` for a counter of bytes, `_bytes` for a gauge
  of bytes, and no suffix on a gauge of a count. The suffix is the
  longest trailing match from that set, so the stem of
  `andris_channel_bytes_total` is `channel`. The stem is what
  remains, kept whole: neither singularised nor reordered. The stem
  is non-empty, so a name that is a prefix and a suffix alone, such
  as `andris_bytes_total`, does not conform. The set is deliberately
  closed, which leaves histograms out of scope at v1: a `_seconds`
  histogram base name or gauge is an amendment to the canonical copy
  of this block.
- The registered prefixes are `andris_` and `kerbside_proxy_`. A
  new component registers its own by amending the canonical copy of
  this block, never its own copy of it.
- Every label's value set is a closed enumeration; an unbounded or
  random value is forbidden. A `channel` label takes the lowercase
  SPICE channel names as the protocol crate's `ChannelType::name()`
  spells them, and each metric documents its own subset rather than
  this block enumerating one set. Session identity is never a
  label: a session id is random and a server sees many, so a label
  of one grows the series set without bound. The exposition names
  no secret.
- Process cost uses the standard bare `process_*` namespace
  (`process_cpu_seconds_total`, `process_resident_memory_bytes`),
  not a component prefix in front of it. Names in that namespace
  are the upstream convention, not this rule's to spell, so they
  are exempt from the prefix, suffix and stem rules (including
  suffixes outside the legal set, such as
  `process_start_time_seconds`) and reserve no stem. A conforming
  exposition carries both namespaces.
- A new stem must not be a differently-spelled variant of a
  reserved one, except by the sanctioned constructions below. A
  table row records a stem; it is not an exemption from this
  rule. Reserved stems, with the component that defines each
  today:

  | Stem | A name using it | Defined by |
  |------|-----------------|------------|
  | `frames` | `andris_frames_total` | andris |
  | `refreshes` | `andris_refreshes_total` | andris |
  | `streams_created` | `andris_streams_created_total` | andris |
  | `streams_destroyed` | `andris_streams_destroyed_total` | andris |
  | `stream_frames` | `andris_stream_frames_total` | andris |
  | `stream` | `andris_stream_bytes_total` | andris |
  | `stream_server_drops` | `andris_stream_server_drops_total` | andris |
  | `audio_frames` | `andris_audio_frames_total` | andris |
  | `audio_drops` | `andris_audio_drops_total` | andris |
  | `audio_starts` | `andris_audio_starts_total` | andris |
  | `audio_stops` | `andris_audio_stops_total` | andris |
  | `sessions` | `andris_sessions_total` | andris |
  | `sessions_live` | `andris_sessions_live` | andris |
  | `draws` | `andris_draws_total` | andris |
  | `draw` | `andris_draw_bytes_total` | andris |
  | `channel` | `andris_channel_bytes_total` | andris |
  | `window_wait` | none yet | andris (reserved, undefined) |
  | `budget_wait` | none yet | andris (reserved, undefined) |
  | `active_connections` | `kerbside_proxy_active_connections` | kerbside_proxy |
  | `connections` | `kerbside_proxy_connections_total` | kerbside_proxy |
  | `authorized` | `kerbside_proxy_authorized_total` | kerbside_proxy |
  | `denied` | `kerbside_proxy_denied_total` | kerbside_proxy |
  | `firewall_verdicts` | `kerbside_proxy_firewall_verdicts_total` | kerbside_proxy |
  | `ack_window_set` | `kerbside_proxy_ack_window_set_total` | kerbside_proxy |
  | `ack_window_messages` | `kerbside_proxy_ack_window_messages_total` | kerbside_proxy |
  | `ack_window_acks` | `kerbside_proxy_ack_window_acks_total` | kerbside_proxy |
  | `ack_window_stalls` | `kerbside_proxy_ack_window_stalls_total` | kerbside_proxy |
  | `ack_window_stalled` | `kerbside_proxy_ack_window_stalled_seconds_total` | kerbside_proxy |
  | `transcode_unsupported` | `kerbside_proxy_transcode_unsupported_total` | kerbside_proxy (`transcode` feature) |

  One name does not conform and is not reserved:
  `kerbside_proxy_bytes_relayed_total` counts what `channel` names,
  spelled backwards and without the channel label its relay already
  knows. It is renamed to `kerbside_proxy_channel_bytes_total`.
  Predating this rule is not an exemption: a name that still
  carries an old spelling is a finding.

  Three constructions are sanctioned, and the table holds
  examples of each rather than a list to be extended by hand:
  - A gauge of a count takes the total's stem with `_live` after
    it (`sessions_live` beside `sessions`). `active_<stem>`
    (`active_connections` beside `connections`) is kerbside's
    existing spelling and is not used for a new metric.
  - A count and a duration of one thing differ by `s` and `ed`
    (`ack_window_stalls` beside `ack_window_stalled`).
  - A plural stem counts things and the singular carries their
    size in bytes (`draws` beside `draw`). The `stream` family is
    the same construction with longer count stems: each
    `stream*` count stem (`streams_created`, `stream_frames`)
    sits beside the singular `stream`, which carries bytes.
  Any other near-variant is admitted only by a row whose Stem
  cell ends `(deliberate variant of <stem>)`. The rule binds new
  stems; every pair already in the table is a sanctioned
  construction.
- Some names look alike and are different measurements. A reader
  must not equate them:
  - Ack-window stalling. kerbside's `ack_window_stalls` and
    `ack_window_stalled` are an observed lower bound, inferred from
    the wire by a relay that does not run the server it watches.
    andris's `window_wait` and `budget_wait` are the server's own
    sender waits, against its own thresholds. Never add one to the
    other. A per-channel seconds total sums across channels, so it
    can exceed the interval it covers.
  - Sessions against channel connections. A session is one client
    holding the desktop and has several channels. A gauge of
    connections is named for connections, and `sessions` and
    `sessions_live` are reserved for sessions.
  - Containment, not addition. `andris_draw_bytes_total` and
    `andris_stream_bytes_total` are subsets of
    `andris_channel_bytes_total`, because draw bodies and video
    frames are written on the display channel; summing them with
    it double counts.
- To add a metric: pick the component's prefix; check the stem is
  not a variant of a reserved one; use a legal suffix; make every
  label's value set closed; keep session identity out of labels;
  document the metric in the component's own metrics documentation;
  and add its stem to the reserved table in the canonical copy of
  this block. A stem two components define is written once, with
  both in its 'Defined by' cell, comma separated. Table cells
  have a fixed grammar: 'Defined by' is component names, comma
  separated, optionally followed by one parenthetical annotation
  that is not a component; the annotation `(reserved, undefined)`
  means no component exports the stem yet, so the row is exempt
  from the check that a defined stem is found. The Stem cell is a
  stem, optionally followed by `(deliberate variant of <stem>)`,
  which is an annotation and not part of the stem.
- What this rule cannot do: it cannot assert that two components
  mean the same thing by the same name. Only review can, and a name
  that passes every rule here can still be the wrong name. Nor can
  it assert that a label's value set is closed: that is a property
  of the code that sets the label, so only review catches an
  unbounded one.
<!-- shared-block-end -->
