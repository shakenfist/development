#!/usr/bin/env python3

"""Tests for audit/checks/runners.py.

Run with: python3 scripts/tests/test_runners.py
"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import runners  # noqa: E402
from audit.text import workflows  # noqa: E402
from tests.base import REPO_ROOT, CheckTestCase, repo_text  # noqa: E402


VM_SIZE_LABELS = runners.VM_SIZE_LABELS
STATIC_ALLOWED_LABELS = workflows.STATIC_ALLOWED_LABELS
parse_runner_labels = workflows.parse_runner_labels
literal_runner_labels = workflows.literal_runner_labels


class RunnerLabelParsingTest(unittest.TestCase):
    """The two label parsers must agree about what an expression is.

    They answer different questions -- parse_runner_labels() gives up
    on a line it cannot fully resolve, literal_runner_labels() drops
    what it cannot resolve and keeps the rest -- but they must not
    disagree about which *elements* are unresolvable. Nothing tested
    these before, which is how a refactor changed one of them without
    a failure.
    """

    def test_an_expression_in_a_trailing_comment_is_not_a_label(self):
        # The comment is stripped before the expression test, so a
        # perfectly literal runs-on stays judgeable no matter what its
        # comment mentions. Testing the raw value here would skip the
        # line, and a skip in StaticRunnerTags reports pass.
        value = '[self-hosted, static, s]  # was ${{ matrix.runner }}'
        self.assertEqual(
            ['self-hosted', 'static', 's'],
            parse_runner_labels(value))
        self.assertEqual(
            ['self-hosted', 'static', 's'],
            literal_runner_labels(value))

    def test_a_bare_expression_is_unjudgeable(self):
        self.assertIsNone(
            parse_runner_labels('${{ matrix.runner }}'))

    def test_one_expression_element_makes_the_line_unjudgeable(self):
        self.assertIsNone(parse_runner_labels(
            "[self-hosted, '${{ matrix.os }}', s]"))

    def test_a_comma_inside_an_expression_is_not_a_separator(self):
        # Splitting on it would leave fragments which no longer carry
        # the '${{' marking them unresolvable, so literal_runner_labels
        # would take them for labels -- and a fragment which happened
        # to read 'm' would excuse a sizeless job.
        value = ("[self-hosted, vm, "
                 "'${{ format('{0},{1}', matrix.a, matrix.b) }}']")
        self.assertEqual(
            ['self-hosted', 'vm'],
            literal_runner_labels(value))
        self.assertIsNone(parse_runner_labels(value))


class VmRunnerSizeTest(CheckTestCase):
    """Every 'vm' runs-on has to name a size, and 'xs' is an answer."""

    check_class = runners.VmRunnerSize

    # The phrases delimiting the size list in the specification. Named
    # rather than inlined so a reword fails with an explanation.
    SIZE_SENTENCE_START = '* Sizes are '
    SIZE_SENTENCE_END = 'variants.'

    def test_an_empty_workflows_directory_does_not_apply(self):
        self.fixture.workflows({})
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No workflow files found')

    def _check(self, workflows):
        """The check over a repository made of these workflows."""
        self.fixture.workflows(workflows)
        return self.check(has_workflows_dir=True)

    def _job(self, runs_on):
        return (
            'on:\n  pull_request:\njobs:\n  build:\n'
            '    runs-on: %s\n'
            '    steps:\n      - run: true\n' % runs_on
        )

    def test_a_sized_vm_job_passes(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-12, s]')})
        self.assert_pass(result)

    def test_a_sizeless_vm_job_is_a_finding(self):
        # The defect this check exists for: no size element, so the
        # conductor falls back to xs and nobody chose it.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-12]')})
        self.assert_fail(result, containing='ci.yml:5')

    def test_a_vm_job_with_no_os_label_is_still_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm]')})
        self.assert_fail(result)

    def test_xs_counts_as_naming_a_size(self):
        # The rule is that the size is chosen, not that it is large.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-12, xs]')})
        self.assert_pass(result)

    def test_bigdisk_variants_count_as_sizes(self):
        result = self._check({'ci.yml': self._job(
            "[self-hosted, vm, 'debian-13', 'xl-bigdisk']")})
        self.assert_pass(result)

    def test_s_cloud_counts_as_a_size(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s-cloud]')})
        self.assert_pass(result)

    def test_s_cluster_counts_as_a_size(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s-cluster]')})
        self.assert_pass(result)

    def test_a_size_must_match_exactly(self):
        # Membership is an exact lookup. 's-clouds' contains both 's'
        # and 's-cloud' and is neither, so it must not pass by prefix
        # or substring.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s-clouds]')})
        self.assert_fail(result, containing='ci.yml:5')

    def test_a_literal_size_beside_a_matrix_expression_passes(self):
        # kerbside-patches' shape: the OS comes from the matrix, the
        # size is written literally beside it.
        result = self._check({'ci.yml': self._job(
            "[self-hosted, vm, '${{ matrix.test.runs_on }}', 'xl']")})
        self.assert_pass(result)

    def test_a_matrix_expression_alone_does_not_excuse_a_missing_size(self):
        # The sibling job in the same file writes the size literally,
        # so an expression here is not evidence a size arrives -- and
        # skipping the line would hide a real sizeless deploy job.
        result = self._check({'ci.yml': self._job(
            "[self-hosted, vm, '${{ matrix.test.runs_on }}']")})
        self.assert_fail(result)

    BIND = (
        '"bind-${{ github.run_id }}-${{ github.run_attempt }}-'
        'build-${{ strategy.job-index }}"')

    def test_a_bound_job_passes_without_vm_or_a_plain_size(self):
        # The bound form names no vm, plain image or plain size, and
        # its bind- element is an expression which needs no marker.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-s, %s]' % self.BIND)})
        self.assert_pass(result)

    def test_a_bound_job_with_an_expression_image_passes(self):
        result = self._check({'ci.yml': self._job(
            "[self-hosted, 'bound-${{ matrix.test.runs_on }}', "
            "bound-s, %s]" % self.BIND)})
        self.assert_pass(result)

    def test_a_bound_job_with_an_expression_size_needs_a_marker(self):
        runs_on = (
            "[self-hosted, bound-debian-13, 'bound-${{ matrix.size }}', "
            "%s]" % self.BIND)
        self.assert_fail(
            self._check({'ci.yml': self._job(runs_on)}),
            containing='ci.yml:5')
        result = self._check({'ci.yml': self._job(
            runs_on + '  # audit-ok: vm-runner-size, sized by matrix')})
        self.assert_pass(result)

    def test_bound_without_bind_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-s]')})
        self.assert_fail(result, containing='ci.yml:5')
        self.assertIn('bind-', result['details'])

    def test_bind_beside_vm_and_a_plain_size_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s, %s]' % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')
        self.assertIn('no plain image, size or "vm" label',
                      result['details'])

    def test_a_plain_size_beside_a_bound_job_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-s, s, %s]' % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')

    def test_an_unknown_bound_size_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-huge, %s]' % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')

    def test_a_bound_job_with_no_size_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, %s]' % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')

    def test_a_plain_image_beside_a_bound_job_is_a_finding(self):
        # A plain image on the bound runner is as much a way in for an
        # unbound job as a plain size is.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, debian-13, bound-debian-13, bound-s, %s]'
            % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')
        self.assertIn('debian-13', result['details'])

    def test_a_bare_expression_beside_a_bound_job_is_a_finding(self):
        # It could evaluate to a plain image or size.
        result = self._check({'ci.yml': self._job(
            "[self-hosted, '${{ matrix.os }}', bound-debian-13, "
            "bound-s, %s]" % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')

    def test_the_marker_does_not_excuse_a_bind_only_job(self):
        # Only a size arriving through an expression is excusable; a
        # bind- token with no bound- labels is a malformed binding.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, %s]  # audit-ok: vm-runner-size' % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')

    def test_a_bound_job_with_no_image_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-s, %s]' % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')

    def test_a_bound_job_with_two_sizes_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-s, bound-xl, %s]'
            % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')

    def test_a_literal_bind_token_is_a_finding(self):
        # The same token in every run would let concurrent runs take
        # each other's bound runners.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-s, bind-functional]')})
        self.assert_fail(result, containing='ci.yml:5')
        self.assertIn('github.run_id', result['details'])

    def test_a_bound_job_without_self_hosted_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[bound-debian-13, bound-s, %s]' % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')
        self.assertIn('self-hosted', result['details'])

    def test_a_bind_token_without_run_attempt_is_a_finding(self):
        # A re-run would share the earlier attempt's token.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-s, '
            '"bind-${{ github.run_id }}-functional"]')})
        self.assert_fail(result, containing='ci.yml:5')

    def test_run_id_outside_an_expression_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-s, '
            '"bind-github.run_id-${{ github.run_attempt }}"]')})
        self.assert_fail(result, containing='ci.yml:5')

    def test_two_sizes_and_no_image_is_a_finding(self):
        # Two bound- labels, the right count, but both are sizes.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-s, bound-xl, %s]' % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')
        self.assertIn('two bound sizes', result['details'])

    def test_a_bound_job_with_two_images_and_no_size_is_a_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-rocky-9, %s]'
            % self.BIND)})
        self.assert_fail(result, containing='ci.yml:5')

    def test_a_bound_finding_does_not_hide_a_sizeless_vm_job(self):
        result = self._check({
            'a.yml': self._job('[self-hosted, bound-debian-13]'),
            'b.yml': self._job('[self-hosted, vm, debian-12]')})
        self.assert_fail(result, containing='a.yml:5')
        self.assertIn('b.yml:5', result['details'])

    def test_static_jobs_are_not_in_scope(self):
        # A static runner must name no size; that is the complementary
        # check's business, and this one must not contradict it.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, static]')})
        self.assert_pass(result)

    def test_the_offending_line_is_named(self):
        # A finding has to say where, because the fix is per-line.
        result = self._check({
            'a.yml': self._job('[self-hosted, vm, debian-12]'),
            'b.yml': self._job('[self-hosted, vm, debian-12, m]'),
        })
        self.assert_fail(result, containing='a.yml:5')
        self.assertNotIn('b.yml', result['details'])

    def test_a_repository_without_workflows_is_not_applicable(self):
        self.assert_skip(self.check(has_workflows_dir=False))

    def test_a_trailing_comment_does_not_hide_the_finding(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-12]  # sized later')})
        self.assert_fail(result, containing='ci.yml:5')

    def test_every_offending_line_is_reported(self):
        # The fix is per-line, so a file with two sizeless jobs has to
        # name both -- stopping at the first would hide the second
        # until the next run.
        job = ('    runs-on: [self-hosted, vm, debian-12]\n'
               '    steps:\n      - run: true\n')
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n  build:\n' + job +
            '  deploy:\n' + job)})
        self.assert_fail(result, containing='ci.yml:5')
        self.assertIn('ci.yml:9', result['details'])

    def test_the_offender_names_the_labels_it_found(self):
        # Matching StaticRunnerTags: the issue body is what
        # somebody fixing this reads, and the labels say which job.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-12]')})
        self.assertIn('(self-hosted, vm, debian-12)', result['details'])

    def test_the_remediation_names_every_size_accepted(self):
        # A job which needs the disk must be able to find its answer
        # in the issue body, not only in the specification.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-12]')})
        for label in VM_SIZE_LABELS:
            self.assertIn(label, result['details'])

    def test_an_audit_ok_marker_exempts_the_line(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-12]  '
            '# audit-ok: vm-runner-size, sized by the caller')})
        self.assert_pass(result)

    def test_an_audit_ok_marker_on_the_line_above_exempts_it(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n  build:\n'
            '    # audit-ok: vm-runner-size, sized by the caller\n'
            '    runs-on: [self-hosted, vm, debian-12]\n'
            '    steps:\n      - run: true\n')})
        self.assert_pass(result)

    def test_a_block_sequence_runs_on_is_not_examined(self):
        # A documented limitation rather than a behaviour we want:
        # RUNS_ON_RE needs a value on the same line, so this shape is
        # invisible to the check. Nothing in scope writes one. If that
        # changes, this test is the place the decision is recorded.
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n  build:\n'
            '    runs-on:\n      - self-hosted\n      - vm\n'
            '      - debian-12\n'
            '    steps:\n      - run: true\n')})
        self.assert_pass(result)

    def test_the_size_vocabulary_matches_the_specification(self):
        # VM_SIZE_LABELS is a copy of CI_SIZES in shakenfist/private-ci
        # which this repository cannot reach, so the least it can do is
        # keep its own two copies in step.
        content = repo_text('docs', 'audits', 'workflow-standards.md')
        start = content.find(self.SIZE_SENTENCE_START)
        self.assertNotEqual(
            -1, start,
            f'{self.SIZE_SENTENCE_START!r} no longer introduces the '
            f'size list in workflow-standards.md')
        end = content.find(self.SIZE_SENTENCE_END, start)
        self.assertNotEqual(
            -1, end,
            f'{self.SIZE_SENTENCE_END!r} no longer ends the size list '
            f'in workflow-standards.md')
        documented = set(re.findall(r'`([^`]+)`', content[start:end]))
        self.assertEqual(set(VM_SIZE_LABELS), documented)


class WorkflowJobKeyLinesTest(unittest.TestCase):
    """The key line and the body must come from one scan of the file.

    CloudRunnerSize reads a job's runner from the body and a marker
    which may sit on the job key, so the two readers have to agree
    about where each job starts; they are projections of one scan so
    that they cannot drift apart.
    """

    WORKFLOW = (
        'on:\n  pull_request:\njobs:\n'
        '  one:  # audit-ok: cloud-runner-size, a reason\n'
        '    runs-on: [self-hosted, vm, debian-13, m]\n'
        '  "two":\n'
        '    runs-on: [self-hosted, static]\n')

    def test_the_key_line_is_returned_with_its_comment(self):
        keys = workflows.workflow_job_key_lines(self.WORKFLOW)
        self.assertEqual(
            '  one:  # audit-ok: cloud-runner-size, a reason', keys['one'])

    def test_a_quoted_key_is_returned_under_its_bare_name(self):
        keys = workflows.workflow_job_key_lines(self.WORKFLOW)
        self.assertEqual('  "two":', keys['two'])

    def test_the_two_readers_see_the_same_jobs(self):
        self.assertEqual(
            [name for name, _ in
             workflows.workflow_job_blocks(self.WORKFLOW)],
            list(workflows.workflow_job_key_lines(self.WORKFLOW)))

    def test_the_key_line_is_not_part_of_the_body(self):
        # The body starts after the key line, which is why a
        # body-based reader needs the line handed to it.
        bodies = dict(workflows.workflow_job_blocks(self.WORKFLOW))
        self.assertNotIn('one:', bodies['one'])


class CloudRunnerSizeTest(CheckTestCase):
    """A job that builds a cloud has to ask for a cloud size.

    The criterion is about which pending pool the job joins, not how
    big its runner is: s-cloud and s-cluster have s's footprint and
    exist so that a cloud job stops setting every lint runner's
    capacity claim.
    """

    check_class = runners.CloudRunnerSize

    # The default cloud builder for the fixtures below. Written as the
    # fleet writes it, at a moving @main.
    BUILDER = 'shakenfist/actions/build-smoke-cluster@main'

    def _check(self, workflows):
        """The check over a repository made of these workflows."""
        self.fixture.workflows(workflows)
        return self.check(has_workflows_dir=True)

    def _job(self, runs_on, uses=BUILDER, steps=None):
        return (
            'on:\n  pull_request:\njobs:\n  deploy:\n'
            '    runs-on: %s\n'
            '    steps:\n%s'
            % (runs_on, steps or '      - uses: %s\n' % uses))

    def test_a_cloud_job_on_a_plain_size_is_a_finding(self):
        # The defect this check exists for: the job builds a cloud, so
        # it sets the claim of every lint job pending on debian-13/s.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s]')})
        self.assert_fail(result, containing='ci.yml:deploy')
        self.assertIn('build-smoke-cluster', result['details'])

    def test_s_cloud_passes(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s-cloud]')})
        self.assert_pass(result)

    def test_s_cluster_passes(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s-cluster]')})
        self.assert_pass(result)

    def test_a_lint_job_is_not_a_finding(self):
        # The no-false-positive case the whole design rests on.
        # Detection by callee is coarse, and its one guarantee is that
        # a job which builds nothing is never flagged -- whatever size
        # it asks for.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s]',
            steps=('      - uses: actions/checkout@v7\n'
                   '      - run: flake8 .\n'))})
        self.assert_skip(result, containing='No job')

    def test_the_marker_excuses_the_job(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, m]  '
            '# audit-ok: cloud-runner-size, the deploy needs the RAM')})
        self.assert_pass(result)
        # An excused job is the one job which does not name a cloud
        # size, so the pass detail must not claim that it does.
        self.assertIn('1 marked as deliberate exceptions',
                      result['details'])

    def test_the_pass_detail_claims_nothing_extra_without_a_marker(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s-cloud]')})
        self.assert_pass(result)
        self.assertNotIn('deliberate exceptions', result['details'])

    def test_the_marker_on_the_job_key_line_excuses_the_job(self):
        # 'runs-on:' is usually a job's first line, which makes the
        # job key the line immediately above it. The specification
        # promises that placement, and vm-runner-size -- which scans
        # raw workflow lines -- honours it, so reading the marker from
        # the job body alone would make this a false finding against a
        # maintainer who followed the documented escape hatch.
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n'
            '  deploy:  # audit-ok: cloud-runner-size, needs the RAM\n'
            '    runs-on: [self-hosted, vm, debian-13, m]\n'
            '    steps:\n      - uses: %s\n' % self.BUILDER)})
        self.assert_pass(result)

    def test_the_job_key_line_of_another_job_does_not_excuse_it(self):
        # The key line stands in only for the job it opens. Reading
        # the raw file around a 'runs-on:' instead would let a marker
        # on the job above excuse the job below.
        job = ('    runs-on: [self-hosted, vm, debian-13, m]\n'
               '    steps:\n      - uses: %s\n' % self.BUILDER)
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n'
            '  one:  # audit-ok: cloud-runner-size, needs the RAM\n'
            + job + '  two:\n' + job)})
        self.assert_fail(result, containing='ci.yml:two')
        self.assertNotIn('ci.yml:one', result['details'])

    def test_the_marker_on_the_line_above_excuses_the_job(self):
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n  deploy:\n'
            '    # audit-ok: cloud-runner-size, the deploy needs the RAM\n'
            '    runs-on: [self-hosted, vm, debian-13, m]\n'
            '    steps:\n      - uses: %s\n' % self.BUILDER)})
        self.assert_pass(result)

    def test_the_sibling_marker_does_not_excuse_the_job(self):
        # vm-runner-size's marker answers "the size comes from an
        # expression", which is not an answer to "the size is not a
        # cloud token". Sharing one marker would let either statement
        # silence both criteria.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s]  '
            '# audit-ok: vm-runner-size')})
        self.assert_fail(result, containing='ci.yml:deploy')

    def test_every_cloud_builder_is_recognised(self):
        for callee in sorted(runners.CLOUD_BUILDING_CALLEES):
            if callee.endswith('.yml'):
                # A reusable workflow is called at job level, where
                # there is no runs-on; covered on its own below.
                continue
            with self.subTest(callee=callee):
                self.fresh_fixture()
                result = self._check({'ci.yml': self._job(
                    '[self-hosted, vm, debian-13, s]',
                    uses='shakenfist/actions/%s@main' % callee)})
                self.assert_fail(result, containing=callee)

    def test_a_job_calling_two_builders_names_both(self):
        # The realistic shape: set the environment up, then deploy
        # into it. Both names belong in the finding, because the
        # maintainer reading the issue is looking for why the job
        # counts as cloud-building at all.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s]',
            steps=('      - uses: shakenfist/actions/'
                   'setup-kerbside-environment@main\n'
                   '      - uses: shakenfist/actions/'
                   'deploy-kolla-ansible@main\n'))})
        self.assert_fail(result, containing='setup-kerbside-environment')
        self.assertEqual(
            ['ci.yml:deploy (calls setup-kerbside-environment, '
             'deploy-kolla-ansible on "s")'],
            result['findings'])

    def test_a_relative_composite_reference_is_recognised(self):
        # shakenfist/actions calls its own composites by path.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, m]',
            uses='./deploy-proxmox-on-shakenfist')})
        self.assert_fail(result, containing='ci.yml:deploy')

    def test_a_pinned_composite_reference_is_recognised(self):
        # Renovate pins third-party actions to a sha with the release
        # in a trailing comment; a fleet composite could be pinned the
        # same way, and the reference is matched with the version
        # dropped.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, l]',
            uses=('shakenfist/actions/build-smoke-cluster@'
                  '0123456789abcdef0123456789abcdef01234567  # v1.2.3'))})
        self.assert_fail(result, containing='ci.yml:deploy')

    def test_a_commented_out_call_is_not_a_call(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s]',
            steps=('      # - uses: %s\n'
                   '      - run: true\n' % self.BUILDER))})
        self.assert_skip(result, containing='No job')

    def test_a_call_named_in_a_trailing_comment_is_not_a_call(self):
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s]',
            steps='      - run: true  # uses: %s\n' % self.BUILDER)})
        self.assert_skip(result, containing='No job')

    def test_a_job_with_no_literal_size_is_the_siblings_finding(self):
        # Reporting it here too would file two issues for one edit,
        # and vm-runner-size's message already names the cloud sizes.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13]')})
        self.assert_skip(result, containing='none of which names a literal')

    def test_an_expression_size_is_not_judged(self):
        # smoke-cluster.yml's own shape: the size is derived from the
        # topology input, so nothing in the file says what it is.
        result = self._check({'ci.yml': self._job(
            "[self-hosted, vm, debian-13, \"${{ inputs.topology == "
            "'localhost' && 's-cloud' || 's-cluster' }}\"]")})
        self.assert_skip(result, containing='none of which names a literal')

    def test_a_bound_cloud_job_is_out_of_scope(self):
        # A bound runner's combination key carries the job's own token,
        # so it shares a claim with nothing and the reason for the
        # cloud sizes does not apply. kerbside and kerbside-patches
        # build their cloud jobs this way.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, bound-debian-13, bound-l, '
            '"bind-${{ github.run_id }}-${{ github.run_attempt }}-sf"]')})
        self.assert_skip(result, containing='none of which names a literal')

    def test_a_reusable_workflow_caller_is_out_of_scope(self):
        # A job calling a reusable workflow has no runs-on of its own.
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n  smoke:\n'
            '    uses: shakenfist/actions/.github/workflows/'
            'smoke-cluster.yml@main\n'
            '    with:\n      component: ryll\n')})
        self.assert_skip(result, containing='none of which names a literal')

    def test_a_static_job_is_not_in_scope(self):
        # No vm label, so no combination of the kind this is about.
        result = self._check({'ci.yml': self._job('[self-hosted, static]')})
        self.assert_skip(result, containing='none of which names a literal')

    def test_a_block_sequence_runs_on_is_not_examined(self):
        # The blind spot the sibling runner checks share: the pattern
        # needs a value on the same line. Recorded rather than wanted.
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n  deploy:\n'
            '    runs-on:\n      - self-hosted\n      - vm\n'
            '      - debian-13\n      - s\n'
            '    steps:\n      - uses: %s\n' % self.BUILDER)})
        self.assert_skip(result, containing='none of which names a literal')

    def test_every_offending_job_is_reported(self):
        # The fix is per job, so a pass naming only the first would
        # hide the rest until the next weekly run.
        job = ('    runs-on: [self-hosted, vm, debian-13, s]\n'
               '    steps:\n      - uses: %s\n' % self.BUILDER)
        result = self._check({'ci.yml': (
            'on:\n  pull_request:\njobs:\n  one:\n' + job +
            '  two:\n' + job)})
        self.assert_fail(result, containing='ci.yml:one')
        self.assertIn('ci.yml:two', result['details'])
        self.assertEqual(2, len(result['findings']))

    def test_a_sized_job_does_not_hide_an_unsized_sibling(self):
        result = self._check({
            'a.yml': self._job('[self-hosted, vm, debian-13, s-cloud]'),
            'b.yml': self._job('[self-hosted, vm, debian-13, xl]')})
        self.assert_fail(result, containing='b.yml:deploy')
        self.assertNotIn('a.yml', result['details'])

    def test_the_findings_are_carried_for_the_issue_body(self):
        # audit-manage-issues.py renders a findings list as bullets
        # under the issue's Findings heading, which is where the
        # per-job locations belong.
        result = self._check({'ci.yml': self._job(
            '[self-hosted, vm, debian-13, s]')})
        self.assertEqual(['ci.yml:deploy (calls build-smoke-cluster on "s")'],
                         result['findings'])

    def test_a_repository_without_workflows_is_not_applicable(self):
        self.assert_skip(self.check(has_workflows_dir=False))

    def test_an_empty_workflows_directory_does_not_apply(self):
        self.fixture.workflows({})
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No workflow files found')

    def test_the_cloud_sizes_are_part_of_the_size_vocabulary(self):
        # The vocabulary is one list. A cloud token this check demands
        # which vm-runner-size does not know would make the two
        # criteria contradict each other on the same line.
        self.assertTrue(
            runners.CLOUD_SIZE_LABELS.issubset(runners.VM_SIZE_LABELS))

    def test_every_cloud_builder_is_named_in_the_specification(self):
        # The check's list is the fleet's, and the specification is
        # what somebody picking up the issue reads; a builder in one
        # and not the other is a rule nobody can look up.
        content = repo_text('docs', 'audits', 'cloud-runner-size.md')
        for callee in sorted(runners.CLOUD_BUILDING_CALLEES):
            self.assertIn('`%s`' % callee, content)

    def test_the_specification_names_both_cloud_sizes(self):
        content = repo_text('docs', 'audits', 'cloud-runner-size.md')
        for size in sorted(runners.CLOUD_SIZE_LABELS):
            self.assertIn('`%s`' % size, content)

    def test_the_specification_names_the_exception_marker(self):
        # The escape hatch is only an escape hatch if the page the
        # issue links to says what to write. The marker and the page
        # could otherwise drift apart silently.
        self.assertIn(
            'audit-ok: cloud-runner-size',
            repo_text('docs', 'audits', 'cloud-runner-size.md'))


class SelfHostedRunnerLabelPositionTest(CheckTestCase):
    """A GitHub-hosted label only counts where a runner can be named.

    The check scans every line rather than only 'runs-on:' lines, so
    that matrix values feeding 'runs-on: ${{ matrix.os }}' are caught.
    That breadth is what made it read image names, artifact names and
    job names as runner references.
    """

    check_class = runners.SelfHostedRunners

    def test_an_empty_workflows_directory_does_not_apply(self):
        self.fixture.workflows({})
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No workflow files found')

    def _check(self, workflow):
        """The check over a repository whose one workflow is this."""
        self.fixture.workflow('ci.yml', workflow)
        return self.check(has_workflows_dir=True)

    def test_a_bare_runs_on_is_reported(self):
        result = self._check('jobs:\n  a:\n    runs-on: ubuntu-latest\n')
        self.assert_fail(result, containing='ubuntu-latest')

    def test_a_list_element_is_reported(self):
        result = self._check(
            'jobs:\n  a:\n    runs-on: [foo, windows-latest]\n')
        self.assert_fail(result)

    def test_a_matrix_item_is_reported(self):
        # The reason the check scans every line: this feeds
        # runs-on: ${{ matrix.os }} somewhere else in the file.
        result = self._check(
            'jobs:\n  a:\n    strategy:\n      matrix:\n'
            '        os:\n          - ubuntu-24.04\n'
            '          - macos-latest\n')
        self.assert_fail(result, containing='ubuntu-24.04')

    def test_a_quoted_matrix_item_is_reported(self):
        result = self._check(
            'jobs:\n  a:\n    strategy:\n      matrix:\n'
            "        os:\n          - 'windows-11-arm'\n")
        self.assert_fail(result)

    def test_a_matrix_include_mapping_is_reported(self):
        result = self._check(
            'jobs:\n  a:\n    strategy:\n      matrix:\n'
            '        include:\n          - os: ubuntu-24.04-arm\n')
        self.assert_fail(result)

    def test_self_hosted_on_the_same_line_is_not_reported(self):
        result = self._check(
            'jobs:\n  a:\n    runs-on: [self-hosted, ubuntu-24.04]\n')
        self.assert_pass(result)

    def test_a_marked_exception_is_not_reported(self):
        result = self._check(
            'jobs:\n  a:\n'
            '    # audit-ok: github-hosted-runner\n'
            '    runs-on: macos-latest\n')
        self.assert_pass(result)

    def test_an_image_path_is_not_a_runner(self):
        # shakenfist's functional-tests.yml names Shaken Fist image
        # labels this way. The trailing path separator before the label
        # is what distinguishes it from a value position.
        result = self._check(
            'jobs:\n  a:\n    steps:\n'
            "      - run: echo 'sf://label/ci-images/ubuntu-2404'\n")
        self.assert_pass(result)

    def test_a_job_name_containing_a_label_is_not_a_runner(self):
        result = self._check(
            'jobs:\n  a:\n    steps:\n'
            "      - run: echo 'ubuntu-2404-slim-primary'\n")
        self.assert_pass(result)

    def test_a_label_inside_a_shell_command_is_not_a_runner(self):
        # shakenfist/actions uploads an artifact named ubuntu-2004 from
        # inside an ssh command. Reporting it asked for an audit-ok
        # marker on a line which never described a runner.
        result = self._check(
            'jobs:\n  a:\n    steps:\n'
            '      - run: |\n'
            '          ssh host "${setup} ubuntu-2004 /srv/ci/ubuntu:20.04"\n')
        self.assert_pass(result)

    def test_a_name_ending_in_a_label_is_not_a_runner(self):
        result = self._check(
            'jobs:\n  a:\n    steps:\n'
            '      - uses: actions/upload-artifact@v7\n'
            '        with:\n          name: build-ubuntu-latest\n')
        self.assert_pass(result)

    def test_a_trailing_comment_does_not_hide_a_real_runner(self):
        result = self._check(
            'jobs:\n  a:\n    runs-on: ubuntu-latest  # why not\n')
        self.assert_fail(result)

    def test_no_workflows_directory_is_not_applicable(self):
        self.assert_skip(self.check(has_workflows_dir=False))


class StaticRunnerTagsTest(CheckTestCase):
    """A 'static' runner request may only ask for what is advertised."""

    check_class = runners.StaticRunnerTags

    # The phrases delimiting the advertised label list in the
    # specification. Named rather than inlined so a reword fails with
    # an explanation.
    LABEL_SENTENCE_START = '* **Measured** by `static-runner-tags`: '
    LABEL_SENTENCE_END = 'A `static` job must request'

    def test_an_empty_workflows_directory_does_not_apply(self):
        self.fixture.workflows({})
        self.assert_skip(self.check(has_workflows_dir=True),
                         containing='No workflow files found')

    def test_without_workflows_it_does_not_apply(self):
        self.assert_skip(self.check(), containing='No .github/workflows/')

    def test_a_bare_static_request_passes(self):
        self.fixture.workflow(
            'ci.yml',
            'jobs:\n  a:\n    runs-on: [self-hosted, static]\n')
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_an_extra_label_beside_static_fails(self):
        self.fixture.workflow(
            'ci.yml',
            'jobs:\n  a:\n    runs-on: [self-hosted, static, debian-12]\n')
        self.assert_fail(self.check(has_workflows_dir=True),
                         containing='debian-12')

    def test_a_request_without_static_is_not_this_criterion(self):
        self.fixture.workflow(
            'ci.yml',
            'jobs:\n  a:\n    runs-on: [self-hosted, vm, debian-12]\n')
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_a_label_behind_an_expression_is_not_judged(self):
        """Nothing in the file says what the expression resolves to."""
        self.fixture.workflow(
            'ci.yml',
            'jobs:\n  a:\n    runs-on: ${{ matrix.runner }}\n')
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_the_persistent_label_passes(self):
        """The persistent VMs do advertise it, and the pods do not.

        This is how a job that cannot run on a runner pod -- a PyPI
        publish, which runs a Docker action on an image with no Docker
        -- reaches a machine. A finding here would send the fleet back
        to '[self-hosted, static]' and those jobs onto pods that
        cannot run them, which is the one failure this criterion is
        placed to prevent rather than cause.
        """
        self.fixture.workflow(
            'ci.yml',
            'jobs:\n  a:\n'
            '    runs-on: [self-hosted, static, persistent]\n')
        self.assert_pass(self.check(has_workflows_dir=True))

    def test_persistent_does_not_excuse_an_impossible_label(self):
        """Widening the set by one label widens it by one label."""
        self.fixture.workflow(
            'ci.yml',
            'jobs:\n  a:\n'
            '    runs-on: [self-hosted, static, persistent, s]\n')
        result = self.check(has_workflows_dir=True)
        # The whole offender, not '(s)' alone: the message's own
        # 'job(s)' and 'label(s)' would satisfy that, and so would an
        # offender wrongly reading 'ci.yml:3 (persistent, s)'.
        self.assert_fail(result, containing='ci.yml:3 (s)')

    def test_the_remediation_names_the_persistent_form(self):
        """A reader given only '[self-hosted, static]' would drop it.

        The finding is read by whoever fixes the workflow, and the
        label they need is the one the message used to tell them to
        delete.
        """
        self.fixture.workflow(
            'ci.yml',
            'jobs:\n  a:\n    runs-on: [self-hosted, static, l]\n')
        result = self.check(has_workflows_dir=True)
        self.assert_fail(result,
                         containing='[self-hosted, static, persistent]')

    def test_the_label_vocabulary_matches_the_specification(self):
        # STATIC_ALLOWED_LABELS is a copy of
        # static_runner_flavor_labels in mach33labs/33fl, which this
        # repository cannot reach, so the least it can do is keep its
        # own two copies in step. Granting a label here that the pool
        # does not advertise costs a queued job nobody is watching.
        content = repo_text('docs', 'audits', 'workflow-standards.md')
        start = content.find(self.LABEL_SENTENCE_START)
        self.assertNotEqual(
            -1, start,
            f'{self.LABEL_SENTENCE_START!r} no longer introduces the '
            f'advertised label list in workflow-standards.md')
        end = content.find(self.LABEL_SENTENCE_END, start)
        self.assertNotEqual(
            -1, end,
            f'{self.LABEL_SENTENCE_END!r} no longer ends the advertised '
            f'label list in workflow-standards.md')
        span = content[start + len(self.LABEL_SENTENCE_START):end]
        documented = set(re.findall(r'`([^`]+)`', span))
        self.assertEqual(set(STATIC_ALLOWED_LABELS), documented)


class ShippedTemplateRunnersTest(CheckTestCase):
    """The fleet's own runner criteria, run over the templates we ship.

    The fixture cases above prove the checks behave. These prove that
    what this repository hands the fleet would pass them.
    `templates/release-automation/release.yml` shipped
    `runs-on: [self-hosted, static, persistent]` while
    STATIC_ALLOWED_LABELS held only 'self-hosted' and 'static', so
    every repository adopting it would have had a static-runner-tags
    issue filed against it inviting that label's deletion -- and this
    suite stayed green from the day the template landed until #455
    fixed the constant. The `actionlint-templates` hook checks that a
    label is *declared*, not that the fleet's own audit accepts it,
    and the per-criterion cases above only ever see fixtures.

    Every workflow under templates/ is copied into one fixture
    repository's .github/workflows/, with its path flattened so that
    two release.yml copies do not collide, and the real criteria are
    run over it. A template added later is covered on the day it
    lands with nothing to add here, which is the point: the runner
    request nobody thought to check is the one this catches.
    """

    TEMPLATES = os.path.join(REPO_ROOT, 'templates')

    def setUp(self):
        super().setUp()
        self.shipped = {}
        for directory, _, names in os.walk(self.TEMPLATES):
            for name in sorted(names):
                if not name.endswith(('.yml', '.yaml')):
                    continue
                path = os.path.join(directory, name)
                relative = os.path.relpath(path, self.TEMPLATES)
                with open(path) as f:
                    content = f.read()
                self.fixture.workflow(relative.replace(os.sep, '-'), content)
                self.shipped[relative] = content

    def _requesting(self, label):
        """The shipped templates whose `runs-on:` names this label."""
        found = set()
        for relative, content in self.shipped.items():
            for line in content.splitlines():
                match = workflows.RUNS_ON_RE.match(line)
                if not match:
                    continue
                if label in (parse_runner_labels(match.group(1)) or []):
                    found.add(relative)
        return sorted(found)

    def test_the_templates_were_found(self):
        """Guard the scan, not the criteria.

        A walk that selected nothing would make the three cases below
        pass while measuring nothing, which is the shape of the
        failure this class exists to catch one level down. The two
        label groups are named rather than counted so that a template
        losing its `runs-on:` line shows up here instead of being
        absorbed by whatever is left.
        """
        self.assertTrue(
            self.shipped,
            'no workflow templates found under %s' % self.TEMPLATES)
        self.assertTrue(self._requesting('static'),
                        'no shipped template requests a static runner')
        self.assertTrue(self._requesting('vm'),
                        'no shipped template requests a vm runner')

    def test_no_shipped_template_requests_impossible_static_labels(self):
        self.assert_pass(runners.StaticRunnerTags().run(self.repo()))

    def test_every_shipped_template_vm_job_names_a_size(self):
        self.assert_pass(runners.VmRunnerSize().run(self.repo()))

    def test_no_shipped_template_asks_for_a_github_hosted_runner(self):
        self.assert_pass(runners.SelfHostedRunners().run(self.repo()))


if __name__ == '__main__':
    unittest.main()
