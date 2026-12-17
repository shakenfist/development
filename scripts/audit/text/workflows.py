"""Reading workflow YAML without a YAML parser.

The audit scripts are stdlib only and deliberately have no PyYAML
dependency, so everything here is line based. That is not only a
dependency decision: several criteria are about what a file says
rather than what it means -- whether a marker comment sits on the
right line, whether a label was written literally or behind an
expression -- and a parsed document has already thrown that away.
"""

import itertools
import re


# The value portion of a `runs-on:` line, e.g. the
# '[self-hosted, static]' in 'runs-on: [self-hosted, static]'.
RUNS_ON_RE = re.compile(r'^\s*runs-on:\s*(.+?)\s*$')


# Labels that legitimately accompany 'static' on a static runner.
# Anything else (a size like 's'/'l', 'vm', or an operating system
# label like 'debian-12') describes a runner attribute the static
# pool does not advertise, so the job would never be scheduled.
#
# 'persistent' is advertised, by the persistent VMs alone. The static
# pool has two kinds of provider now: those VMs, and the ARC runner
# pods on the k3s CI cluster, which carry 'static' but deliberately
# not 'persistent'. So '[self-hosted, static, persistent]' is how a
# job that cannot run on a pod -- the PyPI publish jobs, which run a
# Docker action on an image with no Docker -- insists on a machine.
# The authority is static_runner_flavor_labels in 33fl's
# group_vars/all/static_runners.yml, which this repository cannot
# reach; see docs/audits/workflow-standards.md.
STATIC_ALLOWED_LABELS = frozenset({'self-hosted', 'static', 'persistent'})


# GitHub-hosted runner labels (e.g. ubuntu-latest, windows-2022,
# macos-15, ubuntu-24.04-arm). Self-hosted runner labels never use
# these names.
GITHUB_HOSTED_LABEL_RE = re.compile(
    r'\b(?:ubuntu|windows|macos)-(?:latest|\d+(?:\.\d+)?)'
    r'(?:-(?:arm|arm64|large|xlarge))?\b'
)


# Marker acknowledging a deliberate exception, placed on the
# offending line or the line immediately above it.
RUNNER_EXCEPTION_RE = re.compile(r'audit-ok:\s*github-hosted-runner')


# A GitHub Actions expression, which we cannot resolve statically.
# Non-greedy so two expressions on one line stay two spans.
EXPRESSION_RE = re.compile(r'\$\{\{.*?\}\}')


def split_outside_expressions(text):
    """Split on the commas which are not inside a '${{ ... }}' span.

    A naive split() breaks "${{ format('{0},{1}', a, b) }}" into
    fragments, and every fragment after the first has lost the '${{'
    that marks it unresolvable -- so a caller filtering on that marker
    would take the fragments for labels.
    """
    spans = [match.span() for match in EXPRESSION_RE.finditer(text)]
    parts = []
    start = 0
    for i, char in enumerate(text):
        if char != ',':
            continue
        if any(lo <= i < hi for lo, hi in spans):
            continue
        parts.append(text[start:i])
        start = i + 1
    parts.append(text[start:])
    return parts


def split_runner_labels(value):
    """Split the value of a `runs-on:` line into its label strings.

    Handles the inline-list form ('[self-hosted, static]') and the
    bare-scalar form ('static'). Individual elements may still be
    GitHub Actions expressions; callers decide what to do with those.
    """
    # Drop a trailing inline comment (runner labels never contain
    # ' #', so this is safe).
    value = re.sub(r'\s+#.*$', '', value).strip()
    if value.startswith('['):
        inner = value[1:]
        if inner.endswith(']'):
            inner = inner[:-1]
        parts = split_outside_expressions(inner)
    else:
        parts = [value]

    labels = []
    for part in parts:
        label = part.strip().strip('"').strip("'").strip()
        if label:
            labels.append(label)
    return labels


def parse_runner_labels(value):
    """Parse the labels from the value of a `runs-on:` line.

    Returns a list of label strings, or None when the value contains a
    GitHub Actions expression we cannot resolve statically (e.g.
    '${{ matrix.runner }}') -- for a check which must see every label
    to judge a line, one unresolvable element makes the whole line
    unjudgeable.

    The test is applied to the split labels, not to the raw value, so
    that an expression named in a trailing comment does not make a
    perfectly literal `runs-on:` unjudgeable. Both this and
    literal_runner_labels() must reach the same verdict about which
    elements are expressions, or the two disagree about the same line.
    """
    labels = split_runner_labels(value)
    if any('${{' in label for label in labels):
        return None
    return labels


# A job bound to a runner of its own writes 'bound-<image>',
# 'bound-<size>' and one 'bind-<token>' element, and no 'vm' label
# (shakenfist/private-ci docs/capacity-claims.md, "Binding a job to its
# runner"). The prefixes are that repository's contract, as
# VM_SIZE_LABELS in checks/runners.py is: if private-ci changes its
# binding grammar, these and the checks reading them change with it, or
# correctly bound jobs become findings fleet-wide.
BOUND_PREFIX = 'bound-'
BIND_PREFIX = 'bind-'


def is_bound_runner_value(value):
    """Whether a `runs-on:` value uses the bound form at all.

    A bound job names no 'vm' label and its 'bind-' element is always an
    expression, so a check that looks for 'vm' among the statically
    known labels never sees one. This reads the raw elements instead.
    """
    return any(
        label.startswith((BOUND_PREFIX, BIND_PREFIX))
        for label in split_runner_labels(value))


def literal_runner_labels(value):
    """The statically-known labels of a `runs-on:` line.

    Unlike parse_runner_labels() this does not give up when part of
    the value is an expression; it drops the unresolvable elements and
    returns the rest. That suits a check asking whether a particular
    label is *present*, because the fleet writes such labels literally
    even when a sibling element is a matrix expression -- see
    kerbside-patches' functional-tests.yml, which pairs
    "'${{ matrix.test.runs_on }}'" with a literal 'xl'.
    """
    return [
        label for label in split_runner_labels(value)
        if '${{' not in label
    ]


# A runner label only names a runner when it sits where YAML puts a
# value: after "runs-on:", as an element of a "[...]" list, or as a
# "- " item in a matrix. The same text inside a shell command is not a
# runner reference -- shakenfist/actions ships a step which uploads an
# image artifact named "ubuntu-2004", and reporting that asked someone
# to mark a deliberate exception on a line which never described a
# runner at all.
RUNNER_VALUE_PREFIXES = frozenset({':', '-', '[', ','})


RUNNER_VALUE_SUFFIXES = frozenset({',', ']', '#'})


def is_runner_label_value(line, start, end):
    """Does a matched label sit where a YAML value could?

    Scanning every line, rather than only "runs-on:" lines, is
    deliberate -- matrix values feeding "runs-on: ${{ matrix.os }}"
    have to be caught too -- so the position test replaces the
    context a "runs-on:" anchor would have given.

    The test is about token boundaries, not just neighbouring
    characters. A label glued to preceding text is part of a longer
    name ("build-ubuntu-latest"), and only a sequence opener can
    legitimately abut one; a label separated by whitespace is a value
    when what precedes it opens one.
    """
    before = line[:start]
    after = line[end:]

    # Treat 'ubuntu-latest' the same as ubuntu-latest.
    if before.endswith(('"', "'")):
        before = before[:-1]
    if after.startswith(('"', "'")):
        after = after[1:]

    if before and not before.endswith((' ', '\t')):
        # Glued to what comes before, so this is the tail of a longer
        # name unless a list or flow-sequence opener abuts it.
        if not before.endswith(('[', ',')):
            return False
    else:
        stripped = before.rstrip()
        if stripped and stripped[-1] not in RUNNER_VALUE_PREFIXES:
            return False

    if after and not after.startswith((' ', '\t')):
        if not after.startswith((',', ']')):
            return False
    else:
        stripped = after.lstrip()
        if stripped and stripped[0] not in RUNNER_VALUE_SUFFIXES:
            return False

    return True


# A job key: indented, optionally quoted, and optionally followed by a
# comment. Which indentation makes it a job rather than a key inside
# one is decided by workflow_job_blocks().
WORKFLOW_JOB_RE = re.compile(
    r"""^([ \t]+)(["']?)([A-Za-z_][A-Za-z0-9_-]*)\2:[ \t]*(?:#.*)?$""")


def _workflow_job_records(content):
    """Split a workflow into (job name, key line, job text) triples.

    Line-based rather than YAML-parsed, to avoid a PyYAML
    dependency, and matching how the rest of this module reads
    workflows. A job is a key under a top-level "jobs:", at the
    indentation of the first key there -- two spaces in the fleet, but
    YAML allows any depth -- whether quoted or not and whether or not
    a comment follows it. The block runs to the next such key or to
    the end of the file.

    Every spelling matters because the readers built on this are
    guards: a job this cannot see has no block at all, so a
    `secrets: inherit` in it reports a pass, for the reason
    SECRETS_INHERIT_RE gives.

    The two public readers below are both projections of this one
    scan, so where a job starts is decided once and they cannot
    disagree about it.
    """
    lines = content.splitlines()
    in_jobs = False
    indent = None
    blocks = []
    for line in lines:
        if line and not line[0].isspace():
            in_jobs = line.startswith('jobs:')
            indent = None
            continue
        if not in_jobs:
            continue
        match = WORKFLOW_JOB_RE.match(line)
        if match and indent is None:
            indent = match.group(1)
        if match and match.group(1) == indent:
            blocks.append([match.group(3), line, []])
        elif blocks:
            blocks[-1][2].append(line)
    return [(name, key, '\n'.join(body)) for name, key, body in blocks]


def workflow_job_blocks(content):
    """Split a workflow into (job name, job text) pairs.

    The job's own key line is not part of the text: the readers built
    on this ask about a job's contents, and a key line is not one of
    them. workflow_job_key_lines() has it for the caller which needs
    it.
    """
    return [(name, body) for name, _, body in _workflow_job_records(content)]


def workflow_job_key_lines(content):
    """Each job's key line, by job name.

    For a reader which has to see a comment written on the job key
    itself -- an audit-ok marker, say, which is "the line immediately
    above" a `runs-on:` that opens the job body, and which a check
    scanning raw workflow lines would find there. The body
    workflow_job_blocks() returns starts after the key line, so a
    body-based reader cannot see it at all.
    """
    return {name: key for name, key, _ in _workflow_job_records(content)}


# Quoting and a trailing comment are both forms GitHub Actions treats
# as identical to a bare "secrets: inherit", and the commented form is
# the realistic evasion: a maintainer who reads the template text or
# receives the audit issue is more likely to write
# "secrets: inherit  # TODO: drop once migrated" than to delete the
# line. Anchoring on end-of-line let both through, and a security guard
# reporting pass while the exposure stands is worse than no guard --
# the compliance page then positively asserts the repository is clean.
# The explicit mapping form ("secrets:" followed by named entries) is
# still deliberately not matched: that caller passes what it names.
SECRETS_INHERIT_RE = re.compile(
    r"""\s*secrets:\s*['"]?inherit['"]?\s*(#.*)?$""")


def calls_with_inherited_secrets(content, reusable):
    """Does any job call the named reusable workflow with "secrets: inherit"?

    reusable is the called workflow's file name, such as
    "pr-auto-review.yml". Commented-out lines are ignored, so a job
    which has had its inherit commented away is not a finding.
    """
    uses_re = re.compile(r'uses:.*' + re.escape(reusable))
    for _, body in workflow_job_blocks(content):
        lines = [line for line in body.splitlines()
                 if not line.lstrip().startswith('#')]
        if not any(uses_re.search(line) for line in lines):
            continue
        if any(SECRETS_INHERIT_RE.match(line) for line in lines):
            return True
    return False


JOB_USES_RE = re.compile(r"""uses:\s*['"]?([^'"\s#]+)""")


def jobs_inheriting_secrets(content):
    """Every job which calls a reusable workflow with "secrets: inherit".

    Returns (job name, called workflow) pairs in file order, whatever
    the callee: a reusable workflow in another repository, or one in
    this repository by relative path.

    Only a job-level uses: is a call. A step's uses: names an action,
    and a step written "- name: ..." with its uses: on the next line
    looks just like a job key but for its indentation, so the job's
    own keys are taken to be the ones at the shallowest indentation in
    its body. Commented-out lines are ignored, as they are in
    calls_with_inherited_secrets().
    """
    found = []
    for name, body in workflow_job_blocks(content):
        lines = [line for line in body.splitlines()
                 if line.strip() and not line.lstrip().startswith('#')]
        if not lines:
            continue
        indent = min(len(line) - len(line.lstrip()) for line in lines)
        keys = [line for line in lines
                if len(line) - len(line.lstrip()) == indent]
        callee = None
        for line in keys:
            match = JOB_USES_RE.match(line.lstrip())
            if match:
                callee = match.group(1)
        if callee and any(SECRETS_INHERIT_RE.match(line) for line in keys):
            found.append((name, callee))
    return found


def strip_trailing_comment(line):
    """Cut a line at the `#` that starts a comment, if there is one.

    A `#` opens a comment in YAML only where it follows whitespace or
    starts the line, and the shell and Python that a `run:` block
    scalar carries spell it the same way. Quotes are tracked, so
    `run: gh issue create --title "crash # 3"` keeps its argument: a
    `#` inside a string is data rather than a comment. An unbalanced
    quote leaves the rest of the line alone, which errs towards
    keeping text rather than discarding code.
    """
    quote = None
    for index, char in enumerate(line):
        if quote is not None:
            if char == quote:
                quote = None
        elif char in '"\'':
            quote = char
        elif char == '#' and (index == 0 or line[index - 1] in ' \t'):
            return line[:index].rstrip()
    return line


def strip_yaml_comments(text, trailing=False):
    """Drop comments from a block of YAML.

    Full-line comments always go. Concurrency keys and `if:`
    conditions are routinely explained by a comment directly above
    them that quotes the very expression being warned about, so
    matching comment text would read those explanations as the code
    they describe.

    `trailing` extends that to a comment at the end of a line of
    code, which reads wrong in both directions: `- run: echo done  #
    TODO: gh issue create` describes filing an issue rather than
    filing one, and `- run: make build  # replaces make fuzz-all` is
    not an invocation of the fuzz targets. It is off by default
    because the criteria written before it are calibrated against the
    full-line behaviour, and widening what a check cannot see is not
    a change to make on their behalf without measuring the fleet.
    """
    lines = [
        line for line in text.splitlines()
        if not line.lstrip().startswith('#')
    ]
    if trailing:
        lines = [strip_trailing_comment(line) for line in lines]
    return '\n'.join(lines)


def indented_block(body, key):
    """Extract the `key:` mapping from a job or workflow body.

    Returns the block's text (without the key line), or None when
    there is none. The block runs from the key to the next line at or
    below its indentation, which covers both the inline and the
    folded (`>-`) forms the fleet uses.
    """
    lines = strip_yaml_comments(body).splitlines()
    collected = None
    indent = None
    for line in lines:
        if collected is None:
            match = re.match(r'^(\s*)' + re.escape(key) + r':\s*$', line)
            if match:
                collected = []
                indent = len(match.group(1))
            continue
        if not line.strip():
            collected.append(line)
            continue
        if len(line) - len(line.lstrip()) <= indent:
            break
        collected.append(line)
    if collected is None:
        return None
    return '\n'.join(collected)


# A sequence item: the dash followed by the step's first key, or alone
# on its line with the keys starting on the next.
STEP_ITEM_RE = re.compile(r'^(\s*)-(?:\s|$)')


#: A `steps:` key line, with or without a trailing comment, for finding
#: a list written at the key's own indentation rather than under it.
SAME_INDENT_STEPS_RE = re.compile(r'^(\s*)steps:\s*(?:#.*)?$')


def steps_region(body):
    """The lines holding a job's `steps:` sequence, or None if it has none.

    YAML lets a block sequence sit at its key's own indentation as well
    as indented under it, and the two mean the same thing.
    indented_block() collects only the deeper form, so a job whose steps
    are level with `steps:` reads as a job with no steps -- which is
    what a job calling a reusable workflow looks like, so the mistake is
    silent and says "nothing runs here" about a job that runs
    everything. The fleet has one such workflow.

    The fallback also recovers a normally-indented list whose key
    carries a trailing comment, which indented_block()'s end-of-line
    anchor on `steps:` misses.

    Only step parsing is widened. indented_block() keeps its meaning,
    because 38 other readers depend on it.
    """
    nested = indented_block(body, 'steps')
    if nested is not None and nested.strip():
        return nested

    lines = strip_yaml_comments(body).splitlines()
    # Only a key at the job's own depth is the job's `steps:`; a deeper
    # one is a `with:` input or a scalar that happens to share the name.
    job_depth = min((len(line) - len(line.lstrip()) for line in lines if line.strip()), default=0)
    for position, line in enumerate(lines):
        match = SAME_INDENT_STEPS_RE.match(line)
        if match is None or len(match.group(1)) != job_depth:
            continue
        indent = len(match.group(1))
        region = []
        for rest in lines[position + 1:]:
            if not rest.strip():
                region.append(rest)
                continue
            stripped = rest.lstrip()
            depth = len(rest) - len(stripped)
            if depth > indent or (depth == indent and stripped.startswith('-')):
                region.append(rest)
                continue
            break
        return '\n'.join(region)
    return nested


def workflow_step_blocks(body):
    """Split a job body's `steps:` list into per-step text.

    Line based, like the rest of this module. A step is a sequence
    item under the job's `steps:` key, and its block runs from the
    dash to the next item at the same indentation. Anything indented
    further -- a `with:` mapping, the lines of a `run:` script --
    stays part of the step that contains it.

    Returns an empty list for a job with no `steps:`, which is what a
    job that calls a reusable workflow looks like.
    """
    steps = steps_region(body)
    if steps is None:
        return []

    indent = None
    blocks = []
    for line in steps.splitlines():
        match = STEP_ITEM_RE.match(line)
        if match and (indent is None or len(match.group(1)) == indent):
            indent = len(match.group(1))
            blocks.append([line])
        elif blocks:
            blocks[-1].append(line)
    return ['\n'.join(lines) for lines in blocks]


# The action a step invokes. The optional dash covers a `uses:` written
# as the first key of the step, where the sequence marker shares the
# line, and the optional tail a comment after the reference, which is
# how Renovate records the release a digest pin stands for
# (`uses: owner/action@<sha>  # v3.0.0`). A `#` with no space before it
# is part of the value in YAML, so only a spaced one starts the comment.
STEP_USES_RE = re.compile(r'^\s*(?:-\s+)?uses:\s*(\S+)(?:\s+#.*)?\s*$', re.MULTILINE)


def step_uses(step):
    """The action a step invokes, with its version, or None.

    None for a step which runs a script rather than an action. This is
    the reference exactly as written, quotes aside, for the rules that
    care which release of an action is called; step_action() is the
    same reading with the version dropped.
    """
    match = STEP_USES_RE.search(strip_yaml_comments(step))
    if not match:
        return None
    return match.group(1).strip().strip('"').strip("'")


def step_action(step):
    """The action a step invokes, without its version.

    Returns None for a step which runs a script rather than an action.
    The version is dropped because every caller here is asking which
    action this is, not which release of it -- and the fleet pins
    majors, so matching on the full string would need updating each
    time one moves.
    """
    uses = step_uses(step)
    if uses is None:
        return None
    return uses.split('@')[0]


# One `key: value` pair, captured from a step's `with:` mapping.
WITH_ENTRY_RE = re.compile(
    r'^(\s*)([A-Za-z_][A-Za-z0-9_-]*):\s*(.*?)\s*$'
)


def step_with_inputs(step):
    """The inputs a step passes, as a dict of key to raw value string.

    Only the top level of the `with:` mapping: a nested mapping under
    one of the inputs describes that input's value, not another
    input, and folding the two together would let a nested key answer
    a question asked about a real one.

    A trailing inline comment is dropped, on the same reasoning as
    split_runner_labels(): the alternative is every caller comparing
    against a value with an explanation stuck to the end of it, and
    "fetch-depth: 0  # needed for setuptools_scm" is how the fleet
    actually writes these.
    """
    return mapping_entries(indented_block(step, 'with'))


def job_outputs(body):
    """The outputs a job declares, as a dict of name to raw value string.

    Read the same way as step_with_inputs(), and for the same reasons:
    the top level of the mapping only, trailing comments dropped.
    """
    return mapping_entries(indented_block(body, 'outputs'))


def job_with_inputs(body):
    """The `with:` inputs a job passes to a reusable workflow.

    Read as step_with_inputs() reads a step's: the top level of the
    mapping only, with a trailing comment dropped, so two values that
    differ only in what a comment says about them are the same value
    -- which is what GitHub passes. A block scalar is recorded as its
    indicator: it is present, which is what merge-group-cancellation's
    collision check asks about.
    """
    return mapping_entries(indented_block(body, 'with'))


def mapping_entries(block):
    """The top-level `key: value` pairs of a mapping block, as a dict.

    `block` is what indented_block() returned, so None -- no such key
    -- is an empty mapping rather than an absent one.
    """
    if block is None:
        return {}

    entries = {}
    indent = None
    for line in block.splitlines():
        match = WITH_ENTRY_RE.match(line)
        if not match:
            continue
        depth = len(match.group(1))
        if indent is None:
            indent = depth
        if depth == indent:
            value = re.sub(r'\s+#.*$', '', match.group(3)).strip()
            entries[match.group(2)] = value
    return entries


def mapping_value_lines(block, key):
    """The lines of one entry's value in a mapping block, stripped.

    An input such as `workflows:` or `path:` takes either an inline
    value or a block scalar (`workflows: |`) with one item per line,
    and mapping_entries() records only the indicator of the second.
    Reading the lines below it here, rather than in each caller, is
    what stops a list written as a block scalar reading as one item
    called '|'. Blank lines are dropped, and an absent key, or a block
    of None, is an empty list. Only the top level of the mapping is
    read, as mapping_entries() reads it.
    """
    if block is None:
        return []
    lines = block.splitlines()
    indent = None
    for position, line in enumerate(lines):
        match = WITH_ENTRY_RE.match(line)
        if not match:
            continue
        if indent is None:
            indent = len(match.group(1))
        if len(match.group(1)) != indent or match.group(2) != key:
            continue
        value = re.sub(r'\s+#.*$', '', match.group(3)).strip()
        if not BLOCK_INDICATOR_RE.match(value):
            return [value] if value else []
        depth = len(match.group(1))
        return [later.strip() for later in itertools.takewhile(
                    lambda text: not text.strip() or len(text) - len(text.lstrip()) > depth,
                    lines[position + 1:])
                if later.strip()]
    return []


def step_keys(step):
    """A step's own keys, mapped to their inline value.

    job_level_keys() applied to one step. The sequence marker is
    replaced by the indentation it stands for first, so the step's
    first key sits at the same depth as the rest of them rather than
    being read as a level of its own -- without that, `if:` on the line
    after `- name:` is not a key of the step at all. A dash alone on its
    line carries no key, and its keys below already sit at their own
    depth, so that line is simply dropped.
    """
    step = re.sub(r'^[ \t]*-[ \t]*(?:\n|$)', '', step, count=1)
    return job_level_keys(re.sub(r'^(\s*)- ', r'\1  ', step, count=1))


# The three spellings of a manual trigger: a mapping key under `on:`,
# a flow sequence, and a bare scalar. Matched against the workflow
# header alone, so an `if:` inside a job which tests for the event
# cannot be mistaken for the trigger which enables it.
WORKFLOW_DISPATCH_RE = re.compile(r'^\s+workflow_dispatch:', re.MULTILINE)
WORKFLOW_DISPATCH_FLOW_RE = re.compile(
    r'^on:\s*\[[^\]]*\bworkflow_dispatch\b', re.MULTILINE
)
WORKFLOW_DISPATCH_SCALAR_RE = re.compile(
    r'^on:\s*workflow_dispatch\s*$', re.MULTILINE
)


def has_workflow_dispatch(content):
    """Can this workflow be started by hand?

    The question matters wherever a workflow's jobs assume the ref
    they were triggered on: a dispatch arrives on a branch, and every
    assumption about a tag stops holding.
    """
    header = strip_yaml_comments(content.split('\njobs:')[0])
    return bool(
        WORKFLOW_DISPATCH_RE.search(header)
        or WORKFLOW_DISPATCH_FLOW_RE.search(header)
        or WORKFLOW_DISPATCH_SCALAR_RE.search(header)
    )


JOB_KEY_RE = re.compile(r'^(\s*)([A-Za-z_][A-Za-z0-9_-]*):\s*(.*?)\s*$')

# A YAML block scalar header: '|' or '>', with an optional chomping
# indicator and an optional indentation indicator, which YAML takes in
# either order -- '|2-' as well as '|-2'. It introduces the value
# rather than being part of it. The one copy: npm_dependencies.py reads
# `run:` blocks with it too, and the two had drifted apart over which
# order they accepted.
BLOCK_INDICATOR_RE = re.compile(r'^[|>](?:\d+[-+]?|[-+]?\d*)$')


def job_level_keys(body):
    """The job's own keys, mapped to their inline value.

    A job body keeps its original indentation, so the job's own keys
    are the shallowest in it -- everything belonging to a step, or to
    a mapping inside a step, is indented further. Reading only that
    level is what stops a step's `if:` answering a question asked
    about the job's.

    A key which introduces a block rather than a scalar maps to the
    empty string: present, with its value somewhere below.
    """
    lines = [line for line in body.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]
    if not lines:
        return {}
    indent = min(len(line) - len(line.lstrip()) for line in lines)

    keys = {}
    for position, line in enumerate(lines):
        match = JOB_KEY_RE.match(line)
        if not match or len(match.group(1)) != indent:
            continue
        value = re.sub(r'\s+#.*$', '', match.group(3)).strip()
        # A value continued over later lines -- a folded "if: >-", or a
        # plain scalar simply wrapped -- is gathered in, because a
        # condition read as absent is a criterion that silently passes.
        # An empty value introduces a block (steps:, permissions:) and
        # is left alone: its contents are not the key's value.
        if value:
            value = ' '.join(
                [BLOCK_INDICATOR_RE.sub('', value)]
                + [later.strip() for later in
                   itertools.takewhile(
                       lambda text: len(text) - len(text.lstrip()) > indent,
                       lines[position + 1:])]
            ).strip()
        keys[match.group(2)] = value
    return keys


# A job name as GitHub Actions accepts one. Finding names rather than
# splitting on punctuation is what lets one reader cover all three
# spellings of `needs:` -- the brackets, commas, quotes and sequence
# dashes are all simply not part of a name.
JOB_NAME_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_-]*')


def job_needs(body):
    """The jobs a job needs, as a list of names.

    `needs:` has three spellings -- a scalar, a flow sequence, and a
    block sequence -- and job_level_keys() only sees the first two,
    because the third introduces a block and so reads as the empty
    string. A dependency read as absent is a job counted out of
    whatever the caller was measuring, so the block form is read here
    rather than left to each caller to remember.

    Only the job's own `needs:` is read, at the job's own indentation,
    for the same reason job_level_keys() reads only that level.
    """
    keys = job_level_keys(body)
    if 'needs' not in keys:
        return []
    if keys['needs']:
        return JOB_NAME_RE.findall(keys['needs'])

    lines = [strip_trailing_comment(line)
             for line in body.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]
    indent = min(len(line) - len(line.lstrip()) for line in lines)
    block = None
    for line in lines:
        depth = len(line) - len(line.lstrip())
        if block is None:
            if depth == indent and re.match(r'^\s*needs:\s*$', line):
                block = []
            continue
        if depth <= indent:
            break
        block.append(line)
    return JOB_NAME_RE.findall('\n'.join(block or []))


# An `if:` which confines a job to a tag. The fleet writes the first
# form; the second is the equivalent GitHub offers, accepted so the
# criterion is about the property rather than one spelling of it.
TAG_GUARD_RE = re.compile(
    r"startsWith\(\s*github\.ref\s*,\s*'refs/tags/"
    r"|github\.ref_type\s*==\s*'tag'"
)


def job_is_tag_guarded(body):
    """Is this job confined to runs triggered by a tag?"""
    condition = job_level_keys(body).get('if')
    if not condition:
        return False
    return bool(TAG_GUARD_RE.search(condition))


# The clause which pins a job to the push event. Without it the guard
# tests only the ref, and a workflow_dispatch aimed at a tag satisfies
# it.
PUSH_EVENT_RE = re.compile(r"github\.event_name\s*==\s*'push'")


def job_is_push_guarded(body):
    """Is this job confined to a tag *pushed*, rather than any tag ref?

    A dispatch can be aimed at a tag, so the ref test passes there and
    the job runs -- re-signing and force-pushing a tag that already
    exists, rewriting a signed object someone may already have
    verified. Testing the event as well is what closes that, and costs
    nothing: re-running a failed release uses "Re-run jobs", which
    keeps the event of the original run.
    """
    condition = job_level_keys(body).get('if')
    if not condition:
        return False
    return bool(
        TAG_GUARD_RE.search(condition) and PUSH_EVENT_RE.search(condition)
    )


# The flow-mapping spelling of a job's environment,
# `environment: {name: release, url: ...}`, reduced to its name.
FLOW_ENVIRONMENT_NAME_RE = re.compile(r'^\{.*?\bname\s*:\s*([^,}]+)')


def unquote(value):
    """A YAML scalar without the quotes around it."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in '\'"':
        return value[1:-1]
    return value


def job_environment(body):
    """The environment a job names, as written, or None.

    `environment:` takes a name, or a mapping whose `name:` is the
    name, in either block or flow form. A mapping without a name is
    returned as the empty string rather than None: the job has the key,
    and a caller that read it as absent would stop asking about it. A
    value holding an expression is returned whole, because cutting a
    name out of it would stop at the expression's own braces.
    """
    keys = job_level_keys(body)
    if 'environment' not in keys:
        return None
    value = keys['environment']
    if not value:
        return unquote(mapping_entries(indented_block(body, 'environment')).get('name', ''))
    if '${{' in value:
        return value
    match = FLOW_ENVIRONMENT_NAME_RE.match(value)
    if match:
        return unquote(match.group(1))
    if value.startswith('{'):
        return ''
    return unquote(value)


def trigger_re(name):
    r"""A block-form `on:` trigger key, as written under `on:`.

    Built rather than spelled out three times because the three
    triggers this module looks for kept drifting apart: the trailing
    comment was allowed for on `merge_group` and not on the other two,
    which made `schedule:  # nightly at 04:00` read as an absence of
    any schedule. A trigger line that carries a comment is still a
    trigger, in every direction that matters -- for `merge_group` the
    blind spot hides a queue lane, for `schedule` and `workflow_call`
    it fails a repository that got the nightly right.

    `[ \t]` rather than `\s`, which matches a newline and would let
    the match run off the trigger line onto a comment below it. That
    produces no wrong answers on today's inputs, because anything it
    matches has already matched on the trigger line alone, but the
    regex should mean what it looks like it means.
    """
    return re.compile(
        r'^[ \t]{1,4}' + re.escape(name) + r':[ \t]*(?:#.*)?$', re.MULTILINE)


def flow_trigger_re(name):
    """The same trigger written in flow style, `on: [a, b]`.

    Anchored on a bare `^on:`, so a quoted `"on":` header reads as no
    trigger at all; `scalar_trigger_re` shares that blind spot. The
    consequence is worked through in `fork_triggers`
    (tools/fork-lane-survey.py).
    """
    return re.compile(
        r'^on:[ \t]*\[[^\]]*\b' + re.escape(name) + r'\b', re.MULTILINE)


def scalar_trigger_re(name):
    """The same trigger written as a bare scalar, `on: name`.

    The one event the workflow runs on, with no filter of any kind,
    since a scalar has nowhere to put one. Anchored on a bare `^on:`
    like `flow_trigger_re`, so a quoted `"on":` reads as no trigger.
    """
    return re.compile(
        r'^on:[ \t]*' + re.escape(name) + r'[ \t]*(?:#.*)?$', re.MULTILINE)


# On a merge_group event github.ref is the per-attempt queue branch,
# gh-readonly-queue/<base>/pr-<N>-<SHA>, and GitHub mints a fresh SHA
# every time it rebuilds the group. A concurrency group keyed on it is
# therefore unique per rebuild, cancel-in-progress never matches, and
# superseded runs build whole clouds nobody is waiting on. See
# docs/audits/merge-group-cancellation.md.
MERGE_GROUP_TRIGGER_RE = trigger_re('merge_group')
MERGE_GROUP_FLOW_RE = flow_trigger_re('merge_group')
MERGE_GROUP_SCALAR_RE = scalar_trigger_re('merge_group')

WORKFLOW_CALL_TRIGGER_RE = trigger_re('workflow_call')
WORKFLOW_CALL_FLOW_RE = flow_trigger_re('workflow_call')


SCHEDULE_TRIGGER_RE = trigger_re('schedule')

PUSH_TRIGGER_RE = trigger_re('push')
PUSH_FLOW_RE = flow_trigger_re('push')
PUSH_SCALAR_RE = scalar_trigger_re('push')


# An event named by equality in a condition, such as the
# 'pull_request' of "github.event_name == 'pull_request'".
EVENT_NAME_EQUALITY_RE = re.compile(
    r"github\.event_name\s*==\s*'([a-z_]+)'"
)


def concurrency_block(body):
    """Extract a `concurrency:` mapping from a job or workflow body."""
    return indented_block(body, 'concurrency')


# A concurrency block which cancels the run it supersedes. Only the
# literal true: an expression here is usually a condition on the
# event, and what it evaluates to on any one event is not read.
CANCEL_IN_PROGRESS_RE = re.compile(r'cancel-in-progress:\s*true')


def workflow_header(content):
    """Everything in a workflow file above its `jobs:` key."""
    return content.split('\njobs:')[0]
