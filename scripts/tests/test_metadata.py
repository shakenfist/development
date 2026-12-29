#!/usr/bin/env python3

"""The derived metadata tables, pinned against what they used to be.

AUDIT_METADATA, ISSUE_TITLES and COLUMN_NAMES are views over
registry.CHECKS now rather than hand-written tables. That removes the
class of bug where a criterion is scheduled but missing from one of
them -- there is nothing left to be missing from -- and replaces it
with a smaller one: a class attribute edited carelessly changes a table
that reaches other people's repositories.

So the tables are frozen here as literals. A new criterion adds a line;
a changed line is supposed to be hard.

Run with: python3 -m unittest tests.test_metadata
"""

import ast
import importlib.util
import inspect
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.check import STATUSES, ToolFailure  # noqa: E402
from audit.github import FakeGitHub  # noqa: E402
from audit.registry import CHECKS  # noqa: E402
from audit.repo import Repo  # noqa: E402
from audit_common import (  # noqa: E402
    AUDIT_METADATA, ISSUE_TITLE_PREFIX, ISSUE_TITLES, RETIRED_ISSUE_TITLES,
)
from tests.base import REPO_ROOT  # noqa: E402


def _update_docs():
    """Load audit-update-docs.py, whose hyphen makes it unimportable."""
    path = os.path.join(REPO_ROOT, 'scripts', 'audit-update-docs.py')
    spec = importlib.util.spec_from_file_location('audit_update_docs', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#: The tables as they stood when they became derived views, on
#: 2026-09-01. Frozen deliberately.
#:
#: ISSUE_TITLES is the idempotency key for filing and closing:
#: audit-manage-issues.py finds a check's open issue by its title,
#: so a renamed entry orphans every open issue for that criterion
#: across the fleet. Deriving the table from class attributes put
#: 45 of those strings within reach of a careless edit, and this
#: is what makes such an edit fail a test rather than reach a
#: scheduled run. A new criterion adds a line here; a changed line
#: is supposed to be hard.
FROZEN_METADATA = {
    'llm-tooling': {'spec': 'docs/audits/llm-tooling.md', 'template': None},
    'llm-doc-structure': {
        'spec': 'docs/audits/llm-doc-structure.md',
        'template': None,
    },
    'llm-context-lint': {
        'spec': 'docs/audits/llm-context-lint.md',
        'template': None,
    },
    'llm-context-lint-ci': {
        'spec': 'docs/audits/llm-context-lint-ci.md',
        'template': None,
    },
    'llm-doc-naming': {
        'spec': 'docs/audits/llm-doc-naming.md',
        'template': None,
    },
    'readme-structure': {
        'spec': 'docs/audits/readme-structure.md',
        'template': None,
    },
    'readme-absolute-links': {
        'spec': 'docs/audits/readme-absolute-links.md',
        'template': None,
    },
    'docs-external-links': {
        'spec': 'docs/audits/docs-external-links.md',
        'template': None,
    },
    'diagram-format': {
        'spec': 'docs/audits/diagram-format.md',
        'template': None,
    },
    'docs-line-references': {
        'spec': 'docs/audits/docs-line-references.md',
        'template': None,
    },
    'reading-guide': {
        'spec': 'docs/audits/reading-guide.md',
        'template': None,
    },
    'mermaid-lint-ci': {
        'spec': 'docs/audits/mermaid-lint-ci.md',
        'template': 'templates/mermaid-lint/',
    },
    'plan-phase-references': {
        'spec': 'docs/audits/plan-phase-references.md',
        'template': None,
    },
    'plan-source-references': {
        'spec': 'docs/audits/plan-source-references.md',
        'template': None,
    },
    'plan-history-in-source': {
        'spec': 'docs/audits/plan-history-in-source.md',
        'template': None,
    },
    'plan-index': {
        'spec': 'docs/audits/plan-index.md',
        'template': 'templates/shared-blocks/',
    },
    'plan-audit-phase': {
        'spec': 'docs/audits/plan-audit-phase.md',
        'template': None,
    },
    'push-audit': {
        'spec': 'docs/audits/push-audit.md',
        'template': 'templates/shared-blocks/',
    },
    'plan-template': {
        'spec': 'docs/audits/plan-template.md',
        'template': 'templates/shared-blocks/',
    },
    'plan-retirement': {
        'spec': 'docs/audits/plan-retirement.md',
        'template': None,
    },
    'plan-shared-blocks': {
        'spec': 'docs/audits/plan-shared-blocks.md',
        'template': 'templates/shared-blocks/',
    },
    'release-process': {
        'spec': 'docs/audits/release-process.md',
        'template': 'templates/release-automation/',
    },
    'renovate': {
        'spec': 'docs/audits/renovate.md',
        'template': 'templates/renovate/',
    },
    'pin-indirect-dependencies': {
        'spec': 'docs/audits/pin-indirect-dependencies.md',
        'template': 'templates/pin-indirect-dependencies/',
    },
    'dependency-name-normalization': {
        'spec': 'docs/audits/dependency-name-normalization.md',
        'template': None,
    },
    'unused-declared-dependency': {
        'spec': 'docs/audits/unused-declared-dependency.md',
        'template': None,
    },
    'undeclared-direct-dependency': {
        'spec': 'docs/audits/undeclared-direct-dependency.md',
        'template': None,
    },
    'renovate-lockstep-groups': {
        'spec': 'docs/audits/renovate-lockstep-groups.md',
        'template': None,
    },
    'npm-pin-indirect-dependencies': {
        'spec': 'docs/audits/npm-pin-indirect-dependencies.md',
        'template': None,
    },
    'npm-unused-declared-dependency': {
        'spec': 'docs/audits/npm-unused-declared-dependency.md',
        'template': None,
    },
    'npm-undeclared-direct-dependency': {
        'spec': 'docs/audits/npm-undeclared-direct-dependency.md',
        'template': None,
    },
    'pyproject-usage': {
        'spec': 'docs/audits/pyproject-usage.md',
        'template': None,
    },
    'version-file-gitignore': {
        'spec': 'docs/audits/version-file-gitignore.md',
        'template': None,
    },
    'release-artifacts-exclude-plans': {
        'spec': 'docs/audits/release-artifacts-exclude-plans.md',
        'template': None,
    },
    'console-logging': {
        'spec': 'docs/audits/console-logging.md',
        'template': None,
    },
    'header-sanitization': {
        'spec': 'docs/audits/security-sanitization.md',
        'template': None,
    },
    'python-version-targeting': {
        'spec': 'docs/audits/python-version.md',
        'template': None,
    },
    'rust-unwrap-lint': {
        'spec': 'docs/audits/rust-unwrap-lint.md',
        'template': None,
    },
    'flake8wrap': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'self-hosted-runners': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'static-runner-tags': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'vm-runner-size': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'cloud-runner-size': {
        'spec': 'docs/audits/cloud-runner-size.md',
        'template': None,
    },
    'ci-review-automation': {
        'spec': 'docs/audits/ci-review-automation.md',
        'template': 'templates/ci-review-automation/',
    },
    'workflow-permissions': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'pre-commit-config': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'devpi-fallback': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'devpi-stale-ip': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'expensive-lane-path-filter': {
        'spec': 'docs/audits/expensive-lane-path-filter.md',
        'template': None,
    },
    'merge-group-cancellation': {
        'spec': 'docs/audits/merge-group-cancellation.md',
        'template': None,
    },
    'secret-scanning-ci': {
        'spec': 'docs/audits/secret-handling.md',
        'template': None,
    },
    'fuzz-nightly-reporting': {
        'spec': 'docs/audits/fuzz-nightly-reporting.md',
        'template': None,
    },
    'scheduled-workflow-health': {
        'spec': 'docs/audits/scheduled-workflow-health.md',
        'template': None,
    },
    'reusable-workflow-secrets': {
        'spec': 'docs/audits/reusable-workflow-secrets.md',
        'template': None,
    },
    'pre-commit-node-version': {
        'spec': 'docs/audits/pre-commit-node-version.md',
        'template': None,
    },
    'fork-guards': {
        'spec': 'docs/audits/fork-guards.md',
        'template': None,
    },
    'fork-inventory': {
        'spec': 'docs/audits/fork-inventory.md',
        'template': None,
    },
    'review-marks-pre-commit': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'review-coverage': {
        'spec': 'docs/audits/review-coverage.md',
        'template': None,
    },
    'review-scope-completeness': {
        'spec': 'docs/audits/review-scope-completeness.md',
        'template': None,
    },
    'review-tracking-templates': {
        'spec': 'docs/audits/review-tracking-templates.md',
        'template': 'templates/review-tracking/',
    },
    'review-scope-ci': {
        'spec': 'docs/audits/workflow-standards.md',
        'template': None,
    },
    'sfui-vendor': {'spec': 'docs/audits/sfui-vendor.md', 'template': None},
    'scope-coverage': {
        'spec': 'docs/audits/scope-coverage.md',
        'template': None,
    },
    'export-repo-config': {
        'spec': 'docs/audits/export-repo-config.md',
        'template': 'templates/export-repo-config/',
    },
    'default-branch-naming': {
        'spec': 'docs/audits/default-branch-naming.md',
        'template': None,
    },
    'github-security': {
        'spec': 'docs/audits/github-security.md',
        'template': 'templates/codeql/',
    },
    'mach33labs-homepage': {
        'spec': 'docs/audits/mach33labs-links.md',
        'template': None,
    },
    'mach33labs-package-urls': {
        'spec': 'docs/audits/mach33labs-links.md',
        'template': None,
    },
    'security-policy': {
        'spec': 'docs/audits/security-policy.md',
        'template': 'templates/security-policy/',
    },
    'delete-branch-on-merge': {
        'spec': 'docs/audits/delete-branch-on-merge.md',
        'template': None,
    },
    'merge-queue-config': {
        'spec': 'docs/audits/merge-queue-config.md',
        'template': None,
    },
    'release-merge-queue': {
        'spec': 'docs/audits/release-merge-queue.md',
        'template': None,
    },
    'release-environment-protection': {
        'spec': 'docs/audits/release-environment-protection.md',
        'template': None,
    },
    'bypass-actor-identity': {
        'spec': 'docs/audits/bypass-actor-identity.md',
        'template': None,
    },
    'moving-ref-source-protection': {
        'spec': 'docs/audits/moving-ref-source-protection.md',
        'template': None,
    },
    'eol-distro': {
        'spec': 'docs/audits/eol-distro.md',
        'template': None,
    },
    'eol-producers': {
        'spec': 'docs/audits/eol-producers.md',
        'template': None,
    },
    'source-size-ratchet': {
        'spec': 'docs/audits/source-size-ratchet.md',
        'template': 'templates/source-size-ratchet/',
    },
    'rust-function-length-lint': {
        'spec': 'docs/audits/rust-function-length-lint.md',
        'template': None,
    },
    'merge-process': {
        'spec': 'docs/audits/merge-process.md',
        'template': 'templates/merge-process/',
    },
    'third-party-action-pinning': {
        'spec': 'docs/audits/third-party-action-pinning.md',
        'template': None,
    },
    'test-tooling-separation': {
        'spec': 'docs/audits/test-tooling-separation.md',
        'template': None,
    },
    'audit-range-template': {
        'spec': 'docs/audits/audit-range-template.md',
        'template': 'templates/audit-range/',
    },
}

FROZEN_ISSUE_TITLES = {
    'llm-tooling': 'LLM tooling',
    'llm-doc-structure': 'AGENTS.md / ARCHITECTURE.md structure',
    'llm-context-lint': 'LLM context linting',
    'llm-context-lint-ci': 'LLM context linting in pre-commit and CI',
    'llm-doc-naming': 'Agent instruction file naming',
    'diagram-format': 'Diagram format',
    'docs-line-references': (
        'Documentation names code by symbol, not line number'),
    'reading-guide': 'Reading guide',
    'mermaid-lint-ci': 'Mermaid diagrams linted in CI',
    'release-process': 'Release process',
    'ci-review-automation': 'CI review automation',
    'renovate': 'Renovate',
    'pin-indirect-dependencies': 'Pin indirect dependencies',
    'dependency-name-normalization': 'Dependency name normalization',
    'unused-declared-dependency': 'Unused declared dependency',
    'undeclared-direct-dependency': 'Undeclared direct dependency',
    'renovate-lockstep-groups': 'Renovate lockstep groups',
    'npm-pin-indirect-dependencies': 'Pin indirect npm dependencies',
    'npm-unused-declared-dependency': 'Unused declared npm dependency',
    'npm-undeclared-direct-dependency': 'Undeclared direct npm dependency',
    'export-repo-config': 'Export repo config',
    'default-branch-naming': 'Default branch naming',
    'github-security': 'GitHub security settings',
    'security-policy': 'Security policy',
    'delete-branch-on-merge': 'Delete branch on merge',
    'merge-queue-config': 'Merge queue reasonability',
    'release-merge-queue': 'Release merge queue',
    'release-environment-protection': 'Release environment protection',
    'bypass-actor-identity': 'Bypass actor identity',
    'moving-ref-source-protection': 'Moving ref source protection',
    'workflow-permissions': 'Workflow standards',
    'pre-commit-config': 'Workflow standards (linting)',
    'review-marks-pre-commit': 'Workflow standards (review marks)',
    'review-scope-ci': 'Workflow standards (review scope)',
    'flake8wrap': 'Workflow standards (flake8wrap)',
    'self-hosted-runners': 'Workflow standards (self-hosted runners)',
    'static-runner-tags': 'Workflow standards (static runner tags)',
    'vm-runner-size': 'Workflow standards (vm runner size)',
    'cloud-runner-size': 'Cloud-building runner size',
    'devpi-fallback': 'Workflow standards (devpi cache fallback)',
    'devpi-stale-ip': 'Workflow standards (devpi cache address)',
    'expensive-lane-path-filter': 'Expensive lane path filtering',
    'merge-group-cancellation': 'Merge group run cancellation',
    'pyproject-usage': 'pyproject.toml usage',
    'version-file-gitignore': 'Generated version file',
    'release-artifacts-exclude-plans': 'Release artifacts exclude docs/plans',
    'console-logging': 'Console script logging setup',
    'header-sanitization': 'HTTP header sanitization',
    'python-version-targeting': 'Python version targeting',
    'rust-unwrap-lint': 'Rust unwrap lint',
    'readme-absolute-links': 'README absolute links',
    'docs-external-links': 'Links out of docs/ are absolute',
    'readme-structure': 'README structure',
    'plan-phase-references': 'Plan phase references',
    'plan-source-references': 'Plan references in source',
    'plan-history-in-source': 'Plan history in source',
    'plan-index': 'Plan index',
    'plan-audit-phase': 'Push audit phase in master plans',
    'push-audit': 'Pre-push audit file',
    'plan-template': 'Plan template',
    'plan-retirement': 'Completed plans awaiting retirement',
    'plan-shared-blocks': 'Shared blocks in plan files',
    'secret-scanning-ci': 'Secret scanning in CI',
    'fuzz-nightly-reporting': 'Fuzz nightly reporting',
    'scheduled-workflow-health': 'Scheduled workflow health',
    'reusable-workflow-secrets': 'Reusable workflow secrets',
    'pre-commit-node-version': 'Pre-commit Node version',
    'fork-guards': 'Fork guards',
    'fork-inventory': 'Fork inventory',
    'review-coverage': 'Human review coverage',
    'review-scope-completeness': 'Human review scope completeness',
    'review-tracking-templates': 'Review tracking templates',
    'sfui-vendor': 'sfui vendored copy',
    'scope-coverage': 'Audit scope against the organisation',
    'mach33labs-homepage': 'Website links to mach33labs',
    'mach33labs-package-urls': 'Package metadata links to mach33labs',
    'eol-distro': 'End-of-life distributions',
    'eol-producers': 'End-of-life runner labels offered',
    'source-size-ratchet': 'Source size ratchet',
    'rust-function-length-lint': 'Rust function length lint',
    'merge-process': 'External contribution merge process',
    'third-party-action-pinning': 'Third-party action pinning',
    'test-tooling-separation': 'Tooling tests kept apart from product tests',
    'audit-range-template': 'Audit range template',
}

#: The order of CHECKS, frozen. The module docstring of
#: scripts/audit/registry.py says the order is part of the bytes of the
#: published results JSON, and nothing has pinned it since the ORDER
#: table that once did was deleted: the uniqueness test catches a
#: duplicate and not a reshuffle. A new criterion is appended here at
#: the position it holds in CHECKS; a moved or renamed one is supposed
#: to be hard.
FROZEN_CHECK_ORDER = [
    'llm-tooling',
    'llm-doc-structure',
    'llm-context-lint',
    'llm-context-lint-ci',
    'llm-doc-naming',
    'readme-structure',
    'readme-absolute-links',
    'docs-external-links',
    'diagram-format',
    'docs-line-references',
    'reading-guide',
    'mermaid-lint-ci',
    'plan-phase-references',
    'plan-source-references',
    'plan-history-in-source',
    'plan-index',
    'plan-audit-phase',
    'push-audit',
    'plan-template',
    'plan-retirement',
    'plan-shared-blocks',
    'release-process',
    'renovate',
    'pin-indirect-dependencies',
    'dependency-name-normalization',
    'pyproject-usage',
    'version-file-gitignore',
    'release-artifacts-exclude-plans',
    'console-logging',
    'header-sanitization',
    'python-version-targeting',
    'rust-unwrap-lint',
    'flake8wrap',
    'unused-declared-dependency',
    'undeclared-direct-dependency',
    'renovate-lockstep-groups',
    'npm-pin-indirect-dependencies',
    'npm-unused-declared-dependency',
    'npm-undeclared-direct-dependency',
    'self-hosted-runners',
    'static-runner-tags',
    'vm-runner-size',
    'cloud-runner-size',
    'eol-distro',
    'eol-producers',
    'ci-review-automation',
    'workflow-permissions',
    'pre-commit-config',
    'devpi-fallback',
    'devpi-stale-ip',
    'expensive-lane-path-filter',
    'review-scope-ci',
    'merge-group-cancellation',
    'secret-scanning-ci',
    'fuzz-nightly-reporting',
    'scheduled-workflow-health',
    'reusable-workflow-secrets',
    'pre-commit-node-version',
    'fork-guards',
    'fork-inventory',
    'review-marks-pre-commit',
    'review-coverage',
    'review-scope-completeness',
    'review-tracking-templates',
    'sfui-vendor',
    'export-repo-config',
    'default-branch-naming',
    'github-security',
    'security-policy',
    'delete-branch-on-merge',
    'merge-queue-config',
    'release-merge-queue',
    'release-environment-protection',
    'bypass-actor-identity',
    'moving-ref-source-protection',
    'scope-coverage',
    'mach33labs-homepage',
    'mach33labs-package-urls',
    'source-size-ratchet',
    'rust-function-length-lint',
    'merge-process',
    'third-party-action-pinning',
    'test-tooling-separation',
    'audit-range-template',
]

FROZEN_COLUMN_NAMES = {
    'workflow-permissions': 'Permissions',
    'pre-commit-config': 'Linting',
    'review-marks-pre-commit': 'Review marks',
    'review-scope-ci': 'Review scope',
    'flake8wrap': 'flake8wrap',
    'self-hosted-runners': 'Runners',
    'static-runner-tags': 'Static tags',
    'vm-runner-size': 'VM size',
    'devpi-fallback': 'devpi fallback',
    'devpi-stale-ip': 'devpi IP',
    'mach33labs-homepage': 'GitHub Website',
    'mach33labs-package-urls': 'Package URLs',
}


class FrozenMetadataTest(unittest.TestCase):
    def test_audit_metadata_matches_the_frozen_table(self):
        self.assertEqual(AUDIT_METADATA, FROZEN_METADATA)

    def test_issue_titles_match_the_frozen_table(self):
        """A renamed title orphans every open issue for that criterion."""
        self.assertEqual(ISSUE_TITLES, FROZEN_ISSUE_TITLES)

    def test_check_order_matches_the_frozen_list(self):
        """The results JSON reports checks in this order."""
        self.assertEqual([c.id for c in CHECKS], FROZEN_CHECK_ORDER)

    def test_column_names_match_the_frozen_table(self):
        self.assertEqual(_update_docs().COLUMN_NAMES, FROZEN_COLUMN_NAMES)


class RetiredIssueTitlesTest(unittest.TestCase):
    """RETIRED_ISSUE_TITLES closes issues fleet-wide on every run.

    So an entry has to be one no live criterion files under: otherwise
    each run would close the issue a failing check had just refreshed,
    and the next would file it again.
    """

    def check(self, retired):
        live = set(ISSUE_TITLES.values())
        for title in retired:
            self.assertNotIn(title, live,
                             f'{title!r} is retired but still filed by a check')
            self.assertFalse(
                title.startswith(ISSUE_TITLE_PREFIX),
                f'{title!r} carries the prefix, so it would never match')
        self.assertEqual(len(retired), len(set(retired)))

    def test_no_retired_title_is_live(self):
        self.check(RETIRED_ISSUE_TITLES)

    def test_the_guard_catches_a_live_title(self):
        with self.assertRaises(AssertionError):
            self.check((ISSUE_TITLES['eol-distro'],))

    def test_the_guard_catches_a_prefixed_title(self):
        with self.assertRaises(AssertionError):
            self.check(('Consistency: Something old',))


class DerivationTest(unittest.TestCase):
    """What the derivation guarantees that the old tables did not."""

    def test_every_registered_check_appears_in_every_table(self):
        ids = {check.id for check in CHECKS}
        self.assertEqual(set(AUDIT_METADATA), ids)
        self.assertEqual(set(ISSUE_TITLES), ids)

    def test_no_criterion_is_registered_twice(self):
        """CHECKS is the whole schedule, so it is also the whole order.

        There used to be a second table, ORDER, pinning the sequence
        the results JSON reports in, and a test that the two listed the
        same ids. The registry is one list now and its order is the
        order, so the only way it can disagree with itself is by
        scheduling the same criterion twice -- which would report the
        check twice and double-count it in the summary.
        """
        ids = [check.id for check in CHECKS]
        self.assertEqual(sorted(ids), sorted(set(ids)),
                         'a criterion is registered twice in CHECKS')

    def test_every_check_declares_a_spec_and_an_issue_title(self):
        for check in CHECKS:
            self.assertTrue(check.spec, f'{check.id} has no spec')
            self.assertTrue(check.issue_title,
                            f'{check.id} has no issue title')

    def test_every_spec_file_exists(self):
        missing = [
            check.id for check in CHECKS
            if not os.path.exists(os.path.join(REPO_ROOT, check.spec))
        ]
        self.assertEqual(missing, [])

    def test_every_named_template_exists(self):
        missing = [
            check.id for check in CHECKS
            if check.template
            and not os.path.exists(os.path.join(REPO_ROOT, check.template))
        ]
        self.assertEqual(missing, [])

    def test_no_spec_page_carries_a_consistency_audit_marker(self):
        """Specs are hand-written and reviewed; markers mean generated.

        AGENTS.md says never to add a table or a marker to a criterion
        specification, and PLAN-TEMPLATE.md lists it as a success
        criterion, because a marked region is where
        `audit-update-docs.py` writes and a spec page is where a human
        review mark lives. Two spec pages asserted it of themselves
        (test_distros.py), so adding a criterion was the one moment
        the rule was enforced by review alone -- and
        `plan-shared-blocks.md` shipped with an inert
        `consistency-audit:compliance` marker on that path. Asserting
        it over every registered spec makes the next one fail here
        instead.

        `compliance.md` is the generated page and carries the real
        markers, and no criterion declares it as its spec, so it is
        excluded by construction rather than by name.
        """
        marked = []
        for check in CHECKS:
            path = os.path.join(REPO_ROOT, check.spec)
            if not os.path.exists(path):
                # A declared spec that does not exist is
                # test_every_spec_file_exists' finding, so skipping it
                # here reports one cause once rather than never.
                continue
            with open(path) as f:
                content = f.read()
            if 'consistency-audit:' in content:
                marked.append(check.spec)
        self.assertEqual(sorted(set(marked)), [])

    def test_every_spec_page_links_its_compliance_section(self):
        """The spec says where the per-project table went.

        PLAN-audit-compliance-split moved the tables out of the specs
        and left each one a `## Projects` section pointing at the
        anchor on `compliance.md`. A spec without it is a page whose
        reader cannot get from the standard to who meets it, which is
        the half of the split that is easy to forget when the marker
        it replaced was what used to be copied.
        """
        missing = []
        for check in CHECKS:
            path = os.path.join(REPO_ROOT, check.spec)
            if not os.path.exists(path):
                continue  # test_every_spec_file_exists', as above.
            with open(path) as f:
                content = f.read()
            if '## Projects' not in content:
                missing.append(check.spec)
        self.assertEqual(sorted(set(missing)), [])

    def test_criteria_sharing_a_spec_page_all_declare_a_column(self):
        """The step that broke the 2026-08-12 run, made structural.

        A criterion that shares its specification with another cannot
        be labelled from the spec name alone, so it needs a column
        heading. It is a class attribute now, which means it travels
        with the check rather than waiting in a second table.
        """
        by_spec = {}
        for check in CHECKS:
            by_spec.setdefault(check.spec, []).append(check)

        missing = [
            check.id for checks in by_spec.values() if len(checks) > 1
            for check in checks if not check.column
        ]
        self.assertEqual(missing, [])

    def test_issue_titles_are_unique(self):
        """Two criteria sharing a title would close each other's issues."""
        titles = [check.issue_title for check in CHECKS]
        self.assertEqual(len(titles), len(set(titles)))


class ContractTest(unittest.TestCase):
    """What must be true of every criterion, whoever writes the next one.

    These read the registry rather than any particular check, so a
    criterion added next year is held to them without anybody
    remembering to.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def repo(self, **props):
        detected = Repo(self.tmp.name, 'testrepo', 'shakenfist').props
        detected.update(props)
        return Repo(self.tmp.name, 'testrepo', 'shakenfist',
                    github=FakeGitHub(), props=detected)

    #: What results() reports for a check that raised ToolFailure. Not
    #: a status: it stands in for the `error` run_check() would report,
    #: and is accepted only from a ToolFailure, so any other exception
    #: still escapes and fails the test.
    TOOL_FAILURE = 'tool failure'

    def results(self, repo):
        # applies() inside the guard, as registry.run_check() has it:
        # an applicability test can be the thing that asks git, and a
        # criterion whose applies() raises here is reported `error` by
        # the scheduler rather than aborting the run.
        for check in CHECKS:
            try:
                reason = check.applies(repo)
                if reason is not None:
                    yield check, check.skip(reason)
                    continue
                yield check, check.run(repo)
            except ToolFailure as e:
                yield check, {'id': check.id, 'status': self.TOOL_FAILURE,
                              'details': str(e)}

    def assert_valid(self, check, result):
        """A verdict, or the tooling failing and saying so.

        A fixture with no git and a FakeGitHub with nothing scripted is
        a run in which the tools cannot answer, so ToolFailure is the
        correct outcome for the checks that ask them. Anything else
        raising is the bug these tests exist for.
        """
        self.assertEqual(result['id'], check.id)
        self.assertIn(result['status'], STATUSES + (self.TOOL_FAILURE,))
        self.assertTrue(result['details'],
                        f'{check.id} returned an empty details')

    #: The per-item lists audit-manage-issues.py renders into an issue
    #: body. A list under any other key reaches the result JSON and
    #: nothing else, so the issue says "remove each" without listing
    #: them -- which is how three criteria's lists went unrendered.
    RENDERED_ITEM_KEYS = {'missing', 'findings'}

    def test_every_extra_result_key_is_one_the_issue_renders(self):
        """A criterion's per-item list goes under a key the body shows.

        Read from the source rather than from results, because most of
        these lists are only built on a fail path no fixture here
        reaches. A `**` expansion is refused too: it would carry keys
        this test cannot see.
        """
        checks_dir = os.path.join(REPO_ROOT, 'scripts', 'audit', 'checks')
        unrendered = []
        for filename in sorted(os.listdir(checks_dir)):
            if not filename.endswith('.py'):
                continue
            path = os.path.join(checks_dir, filename)
            with open(path, encoding='utf-8') as f:
                tree = ast.parse(f.read(), filename=path)
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id == 'self'
                        and node.func.attr in ('ok', 'fail', 'skip', 'result')):
                    continue
                for keyword in node.keywords:
                    if keyword.arg not in self.RENDERED_ITEM_KEYS:
                        unrendered.append(
                            f'{filename}:{node.lineno} {keyword.arg or "**"}')
        self.assertEqual([], unrendered)

    def test_every_check_is_registered_exactly_once(self):
        ids = [check.id for check in CHECKS]
        self.assertEqual(sorted(ids), sorted(set(ids)))

    def test_only_five_checks_take_a_constructor_argument(self):
        """Pins the set CheckTestCase.check(check_args=) exists for.

        `base.py` and docs/consistency-audits.md both name these five
        rather than pointing at a grep, because five is the content
        of the sentence and not an accident of who calls it. Naming
        them only stays honest if a sixth cannot appear quietly, so
        it is asserted here rather than left to a reader to re-derive.
        """
        takes_argument = {}
        for check in CHECKS:
            parameters = inspect.signature(
                type(check).__init__).parameters
            named = [name for name, parameter in parameters.items()
                     if name != 'self'
                     and parameter.kind not in (parameter.VAR_POSITIONAL,
                                                parameter.VAR_KEYWORD)]
            if named:
                takes_argument[type(check).__name__] = named
        self.assertEqual(
            {'PushAudit': ['blocks_dir'],
             'PlanTemplate': ['blocks_dir'],
             'PlanSharedBlocks': ['blocks_dir'],
             'SfuiVendor': ['canonical_url'],
             'MergeProcess': ['blocks_dir']},
            takes_argument)

    def test_every_check_declares_an_id(self):
        for check in CHECKS:
            self.assertTrue(check.id, f'{type(check).__name__} has no id')

    def test_an_empty_directory_produces_a_valid_result_from_every_check(self):
        """The audit meets repositories it was not designed against.

        An empty directory is the cheapest stand-in for one: no git, no
        workflows, no pyproject. A criterion may report its tooling
        failing here, but it may not raise anything else.
        """
        for check, result in self.results(self.repo()):
            with self.subTest(check=check.id):
                self.assert_valid(check, result)

    def test_an_empty_directory_is_a_tool_failure_exactly_where_expected(self):
        """Pins which criteria cannot measure without git or GitHub.

        Every other check reaches a verdict about an empty directory
        from what is, or is not, on disk. These ask git for the index
        or GitHub for a setting, neither of which can answer here. A
        check joining the set has started asking a tool something; one
        leaving it has stopped saying when the tool did not answer, and
        is reporting a verdict built on nothing.
        """
        failed = sorted(check.id for check, result in self.results(self.repo())
                        if result['status'] == self.TOOL_FAILURE)
        self.assertEqual([
            'audit-range-template', 'bypass-actor-identity',
            'default-branch-naming', 'delete-branch-on-merge',
            'github-security', 'header-sanitization', 'llm-doc-naming',
            'mach33labs-homepage', 'merge-process', 'merge-queue-config',
            'mermaid-lint-ci',
            'plan-history-in-source', 'plan-source-references',
            'pyproject-usage', 'reading-guide', 'security-policy',
            'source-size-ratchet',
        ], failed)

    def test_a_docs_only_repository_produces_a_valid_result(self):
        for check, result in self.results(self.repo(is_docs_only=True)):
            with self.subTest(check=check.id):
                self.assert_valid(check, result)

    def test_a_directory_that_is_not_a_checkout_produces_a_valid_result(self):
        """Several criteria shell out to git; only ToolFailure may escape."""
        for check, result in self.results(self.repo(not_python=True)):
            with self.subTest(check=check.id):
                self.assert_valid(check, result)

    def test_every_check_is_reachable_from_a_test_module(self):
        """The guard that stops the next criterion arriving untested.

        It asserts reachability, not coverage: that some module under
        scripts/tests/ instantiates the check. A class nobody exercises
        would still pass, and no cheap test can tell the difference.
        What it does catch is the common case -- a criterion added to
        the registry with no test module touching it at all, which is
        how seventeen of the forty-five came to have none.
        """
        here = os.path.dirname(os.path.abspath(__file__))
        bodies = []
        for name in sorted(os.listdir(here)):
            if name.startswith('test_') and name.endswith('.py'):
                with open(os.path.join(here, name)) as f:
                    bodies.append(f.read())

        untested = []
        for check in CHECKS:
            name = type(check).__name__
            pattern = re.compile(
                rf'\.{name}\(|check_class = \w+\.{name}\b')
            if not any(pattern.search(body) for body in bodies):
                untested.append(check.id)
        self.assertEqual(untested, [])


if __name__ == '__main__':
    unittest.main()
