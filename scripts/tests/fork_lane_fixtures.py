"""Workflow fixtures, and the corpus, that the fork lane suites share."""

#: The fork guard, in the two operand orders a contributor may write it.
#: GitHub evaluates them identically, so a reader that knows only one
#: reports a guarded job as unguarded.
FORK_GUARD = 'github.event.pull_request.head.repo.full_name == github.repository'
FORK_GUARD_REVERSED = 'github.repository == github.event.pull_request.head.repo.full_name'

#: A runner the fleet writes, one GitHub supplies, and the fleet label
#: whose text contains a GitHub image name. The third is the shape the
#: complement test has to get right: `ubuntu-22-04` is one of this
#: fleet's own pools, and a substring reading of it drops the job out
#: of the measured population altogether.
FLEET_RUNNER = '[self-hosted, static]'
HOSTED_RUNNER = 'ubuntu-latest'
OVERLAPPING_RUNNER = '[self-hosted, ubuntu-22-04, s]'
BOUND_RUNNER = '[bound-debian-13, bound-xl, bind-${{ github.run_id }}]'

#: Each fork event in all three spellings a workflow may declare it in.
#: They are listed per event rather than once, because
#: `pull_request_target` is a different key and not a longer spelling of
#: `pull_request`: a fixture exercising one event proves nothing about
#: the other.
PULL_REQUEST_SPELLINGS = (
    'on:\n  pull_request:\n    branches: [develop]\n',
    'on: [pull_request]\n',
    'on: pull_request\n',
)
PULL_REQUEST_TARGET_SPELLINGS = (
    'on:\n  pull_request_target:\n    branches: [develop]\n',
    'on: [pull_request_target]\n',
    'on: pull_request_target\n',
)
ON_PULL_REQUEST = PULL_REQUEST_SPELLINGS[0]
ON_PULL_REQUEST_TARGET = PULL_REQUEST_TARGET_SPELLINGS[0]
ON_PUSH = 'on:\n  push:\n    branches: [develop]\n'
ON_WORKFLOW_CALL = 'on:\n  workflow_call:\n'

#: A step that puts the fork's own commit in the working tree, and one
#: that reads it as data while running base-branch tooling. The second
#: is the fork-safe lane: it is what gives a fork a CI signal at all
#: where every `pull_request` lane skips, so a criterion that reads it
#: as a finding forbids the arrangement the posture depends on.
HEAD_CHECKOUT_STEPS = [
    '      - uses: actions/checkout@v5',
    '        with:',
    '          ref: ${{ github.event.pull_request.head.sha }}',
]
DATA_ONLY_STEPS = [
    '      - uses: actions/checkout@v5',
    '      - run: |',
    '          git fetch origin "+refs/pull/${{ github.event.pull_request.number }}/head"',
    '          git diff --name-only HEAD..FETCH_HEAD',
]


def fork_job(name='build', runs_on=FLEET_RUNNER, condition=None, steps=None,
             uses=None, allowlisted=False):
    """One job block, written the way the fleet writes them."""
    lines = [f'  {name}:']
    if condition is not None:
        lines.append(f'    if: {condition}')
    if uses is not None:
        lines.append(f'    uses: {uses}')
        return '\n'.join(lines) + '\n'
    marker = '  # audit-ok: fork-guards -- reads its file list from the API' if allowlisted else ''
    lines.append(f'    runs-on: {runs_on}{marker}')
    lines.append('    steps:')
    lines.extend(steps if steps is not None else ['      - run: make test'])
    return '\n'.join(lines) + '\n'


def fork_workflow(triggers=ON_PULL_REQUEST, jobs=None):
    """A workflow file: an `on:` section as written, and a `jobs:` block."""
    return f'name: Fixture\n\n{triggers}\njobs:\n{fork_job() if jobs is None else jobs}'


def raw_job(*lines, name='build'):
    """A job block written line by line, for the shapes `fork_job` cannot spell."""
    return '\n'.join([f'  {name}:'] + list(lines)) + '\n'


def head_job(*step_lines):
    """A self-hosted job whose steps are the lines given."""
    return raw_job('    runs-on: [self-hosted, static]', '    steps:', *step_lines)


PRT_CALL = ('    uses: org/shared/.github/workflows/lane.yml@main\n'
            '    with:\n'
            '      ref: ${{ github.event.pull_request.head.sha }}')

#: The corpus both readings of reachability are held to. A repository is
#: a mapping of workflow name to content, and each entry is a shape that
#: changes a verdict: a trigger spelling, a label that reads as a GitHub
#: image name, a `workflow_call` edge whose caller's guard decides the
#: callee, a `pull_request_target` lane of each kind. Two readings of one
#: question in one repository is the drift the corpus exists to stop, so
#: new shapes belong here rather than in a fixture only one of them sees.
FORK_LANE_CORPUS = {
    'an unguarded pull_request lane on a fleet runner': {
        'ci.yml': fork_workflow(),
    },
    'a guarded pull_request lane': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=FORK_GUARD)),
    },
    'a pull_request lane guarded the other way round': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=FORK_GUARD_REVERSED)),
    },
    'a lane no fork event reaches': {
        'release.yml': fork_workflow(triggers=ON_PUSH),
    },
    'a job pinned to an event a fork cannot raise': {
        'ci.yml': fork_workflow(jobs=fork_job(condition="github.event_name == 'push'")),
    },
    'a fleet label whose text contains a GitHub image name': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on=OVERLAPPING_RUNNER)),
    },
    'a GitHub-hosted lane': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on=HOSTED_RUNNER)),
    },
    'a bound runner': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on=BOUND_RUNNER)),
    },
    'a pull_request written as a flow sequence': {
        'ci.yml': fork_workflow(triggers=PULL_REQUEST_SPELLINGS[1]),
    },
    'a pull_request written as a bare scalar': {
        'ci.yml': fork_workflow(triggers=PULL_REQUEST_SPELLINGS[2]),
    },
    'a pull_request_target written as a flow sequence': {
        'ci.yml': fork_workflow(triggers=PULL_REQUEST_TARGET_SPELLINGS[1]),
    },
    'a pull_request_target written as a bare scalar': {
        'ci.yml': fork_workflow(triggers=PULL_REQUEST_TARGET_SPELLINGS[2]),
    },
    'a data-only pull_request_target lane': {
        'fork-safe.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET,
                                       jobs=fork_job(steps=DATA_ONLY_STEPS)),
    },
    'a pull_request_target lane that checks out the head': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET,
                                      jobs=fork_job(steps=HEAD_CHECKOUT_STEPS)),
    },
    'a workflow_call callee behind an unguarded caller': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', uses='./.github/workflows/tests.yml')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'a pull_request_target lane on a GitHub-hosted runner that checks out the head': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET,
                                      jobs=fork_job(runs_on='ubuntu-latest', steps=HEAD_CHECKOUT_STEPS)),
    },
    'a workflow_call callee two hops behind an unguarded caller': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', uses='./.github/workflows/tests.yml')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL,
                                   jobs=fork_job(name='call', uses='./.github/workflows/leaf.yml')),
        'leaf.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'a workflow_call callee behind a guarded caller': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', condition=FORK_GUARD,
                                              uses='./.github/workflows/tests.yml')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'a workflow_call callee reached both ways': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', condition=FORK_GUARD,
                                              uses='./.github/workflows/tests.yml')),
        'nightly.yml': fork_workflow(
            jobs=fork_job(name='call', uses='./.github/workflows/tests.yml')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'an allowlisted unguarded lane': {
        'ci.yml': fork_workflow(jobs=fork_job(allowlisted=True)),
    },
    # The shapes below are the ones a stricter reader of the same workflows
    # accepts, one per construct: each `runs-on:` form, each way an `if:`
    # can carry the fork guard without deciding anything, and each way a
    # `pull_request_target` job can put the head in its tree.
    'a runs-on written as a block sequence': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on:', '      - self-hosted', '      - static',
            '    steps:', '      - run: make test')),
    },
    'a runs-on written as one comma-separated string': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on='self-hosted, static')),
    },
    'a runs-on resolved through a matrix list': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on: ${{ matrix.runner }}', '    strategy:', '      matrix:',
            '        runner: [self-hosted, ubuntu-latest]', '    steps:', '      - run: make test')),
    },
    'a runs-on resolved through a matrix include': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on: ${{ matrix.runner }}', '    strategy:', '      matrix:', '        include:',
            '          - runner: [self-hosted, static]', '    steps:', '      - run: make test')),
    },
    'a runs-on written as a group and labels mapping': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on:', '      group: fleet', '      labels: [self-hosted, static]',
            '    steps:', '      - run: make test')),
    },
    'a runs-on written as a group with no labels': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    runs-on:', '      group: fleet', '    steps:', '      - run: make test')),
    },
    'a runs-on that is an empty list': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on='[]')),
    },
    'a runs-on written as a flow mapping': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on='{group: fleet}')),
    },
    'a runs-on that is an expression nothing resolves': {
        'ci.yml': fork_workflow(jobs=fork_job(runs_on='${{ inputs.runner }}')),
    },
    'a pull_request written as a flow mapping': {
        'ci.yml': fork_workflow(triggers='on: {pull_request: {}}\n'),
    },
    'a pull_request among other events in a flow sequence': {
        'ci.yml': fork_workflow(triggers='on: [push, pull_request]\n'),
    },
    'a guard reached only through an event-name arm under pull_request': {
        'ci.yml': fork_workflow(jobs=fork_job(
            condition=f"github.event_name != 'pull_request' || {FORK_GUARD}")),
    },
    'a guard reached only through an event-name arm under pull_request_target': {
        'ci.yml': fork_workflow(
            triggers=ON_PULL_REQUEST_TARGET,
            jobs=fork_job(condition=f"github.event_name != 'pull_request' || {FORK_GUARD}")),
    },
    'a guard that is one arm of an or with an unrelated test': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=f"inputs.force || {FORK_GUARD}")),
    },
    'a guard anded with another test': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=f"{FORK_GUARD} && !cancelled()")),
    },
    'a guard inside brackets after a function call': {
        'ci.yml': fork_workflow(jobs=fork_job(condition=f"always() && ({FORK_GUARD})")),
    },
    'a guard written inside an expression wrapper': {
        'ci.yml': fork_workflow(jobs=fork_job(condition='${{ ' + FORK_GUARD + ' }}')),
    },
    'a guard split across lines by a folded scalar': {
        'ci.yml': fork_workflow(jobs=raw_job(
            '    if: >-', '      github.event.pull_request.head.repo.full_name', '      == github.repository',
            '    runs-on: [self-hosted, static]', '    steps:', '      - run: make test')),
    },
    'a job pinned to several events a fork cannot raise': {
        'ci.yml': fork_workflow(jobs=fork_job(
            condition="github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'")),
    },
    'a job whose event test is negated': {
        'ci.yml': fork_workflow(jobs=fork_job(condition="github.event_name != 'push'")),
    },
    'a job pinned to an event beside a test that is not an event': {
        'ci.yml': fork_workflow(jobs=fork_job(condition="github.event_name == 'push' || inputs.dry_run == false")),
    },
    'a workflow_call callee named with a ref': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', uses='./.github/workflows/tests.yml@main')),
        'tests.yml': fork_workflow(triggers=ON_WORKFLOW_CALL),
    },
    'a workflow_call callee in another repository': {
        'ci.yml': fork_workflow(jobs=fork_job(name='call', uses='org/shared/.github/workflows/tests.yml@main')),
    },
    'a pull_request_target lane that checks out the fork repository by name': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - uses: actions/checkout@v5', '        with:',
            '          repository: ${{ github.event.pull_request.head.repo.full_name }}')),
    },
    'a pull_request_target lane that hands the head to a checkout through env': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - uses: actions/checkout@v5', '        env:', '          TARGET: ${{ github.head_ref }}')),
    },
    'a pull_request_target lane that checks out the merge commit': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - uses: actions/checkout@v5', '        with:',
            '          ref: ${{ github.event.pull_request.merge_commit_sha }}')),
    },
    'a pull_request_target lane that checks out refs/pull': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - uses: actions/checkout@v5', '        with:',
            '          ref: refs/pull/${{ github.event.number }}/merge')),
    },
    'a pull_request_target lane that hands the head to a reusable workflow': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=raw_job(PRT_CALL)),
    },
    'a pull_request_target lane that runs gh pr checkout with the number': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: gh pr checkout ${{ github.event.pull_request.number }}')),
    },
    'a pull_request_target lane that runs gh pr checkout with no head reference': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: gh pr checkout 123')),
    },
    'a pull_request_target lane that checks out the head ref in a script': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: git checkout ${{ github.head_ref }}')),
    },
    'a pull_request_target lane that adds a worktree at FETCH_HEAD': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: git worktree add ../head FETCH_HEAD')),
    },
    'a pull_request_target lane that applies the fetched head': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: git diff HEAD..FETCH_HEAD | git apply')),
    },
    'a pull_request_target lane that restores files from the fetched head': {
        'labeller.yml': fork_workflow(triggers=ON_PULL_REQUEST_TARGET, jobs=head_job(
            '      - run: git restore --source=FETCH_HEAD .')),
    },
}
