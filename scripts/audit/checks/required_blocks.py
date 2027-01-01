"""The criteria that a document carries the shared blocks it must.

push-audit is about a runbook and plan-template about a template, but
both ask the same question of a fixed list of blocks. The validator they
share is in audit/text/shared_blocks.py, and the blocks in live plans
are measured by plan_blocks.py.
"""

import os
import re

from audit.check import Check
from audit.files import check_file_contains, unreadable_file_detail
from audit.text.shared_blocks import validate_shared_blocks


# The blocks every PUSH-AUDIT.md must carry. Named here rather than
# inline so docs/audits/push-audit.md can be tested against the list:
# a block required by the check but absent from its spec page files a
# fleet issue naming something the page never mentions.
PUSH_AUDIT_BLOCKS = [
    'readme-discipline', 'llm-doc-discipline',
    'diagram-discipline', 'comment-proportion',
    'source-file-size', 'plan-references-in-code',
    'plan-phase-references', 'log-context',
    'path-traversal-review', 'python-version-discipline',
    'functional-test-coverage', 'reading-guide-discipline',
    'test-tooling-separation', 'evidence-controls',
    'embedded-languages', 'audit-range-rule',
]


# Shared blocks every PLAN-TEMPLATE.md must carry. The model roster
# is deliberately separate from the rest of the step guidance: it
# churns whenever a model ships or retires, and keeping it apart
# means the issue filed against a lagging repository names the
# roster rather than the surrounding prose.
#
# plan-phase-landing is enforced as of 2026-09-20, and follows
# plan-push-audit-phase because it amends it: it states the one
# exception to that block's account of the Merged column. It was
# required rather than offered because a rule aimed at a systemic
# problem -- merge conflicts and round-trip pull requests over
# prose -- is adopted only by the repositories that were already
# going to adopt it, which is not the ones causing the problem.
# The cost was eight of the ten applicable repositories marked
# non-compliant on the next scheduled run. See
# templates/shared-blocks/README.md.
PLAN_TEMPLATE_BLOCKS = [
    'plan-file-conventions',
    'plan-status-vocabulary',
    'subagent-execution-model',
    'plan-planning-effort',
    'subagent-step-guidance',
    'subagent-model-roster',
    'plan-review-checklist',
    'plan-closeout-sections',
    'plan-push-audit-phase',
    'plan-phase-landing',
]


class PushAudit(Check):
    id = 'push-audit'
    spec = 'docs/audits/push-audit.md'
    template = 'templates/shared-blocks/'
    issue_title = 'Pre-push audit file'

    def __init__(self, blocks_dir=None):
        """The canonical blocks to compare against.

        A parameter rather than a constant so the tests can point the
        check at a fixture directory. Constructor state because a Check
        is instantiated once and asked to run many times.
        """
        self.blocks_dir = blocks_dir

    def run(self, repo):
        """Check the pre-push audit file name and its shared blocks.

        The pre-push audit runbook must be named PUSH-AUDIT.md (the
        historical PUSH-TEMPLATE.md name is flagged as legacy) and must
        embed the current PUSH_AUDIT_BLOCKS shared blocks -- the
        documentation and code-quality standards, plus the three criteria
        delegated to the reviewer because no grep can judge them.
        A repository with neither file fails, because every repository
        this check runs on must have a runbook.

        The runbook must also be reachable. Checking only its contents
        is how it went untriggered: across the fleet the file was
        current and correct in eight repositories while three AGENTS.md
        files mentioned it at all, and exactly one of those said when to
        run it. Mention is what this check measures. AGENTS.md is loaded
        into every session, which makes it the one place a reference is
        certain to be read.
        """
        # Only the file that would be audited can stop the audit: a
        # readable PUSH-AUDIT.md is audited whatever state a leftover
        # PUSH-TEMPLATE.md is in, and the legacy name is flagged below
        # either way.
        detail = unreadable_file_detail(repo, 'PUSH-AUDIT.md')
        has_new = repo.isfile('PUSH-AUDIT.md')
        if not detail and not has_new:
            detail = unreadable_file_detail(repo, 'PUSH-TEMPLATE.md')
        if detail:
            return self.fail(detail)

        has_legacy = os.path.lexists(repo.join('PUSH-TEMPLATE.md'))
        if not has_new and not has_legacy:
            return self.fail(
                "no PUSH-AUDIT.md (copy a skeleton; development's templates/push-audit/README.md says which to pick)")

        problems = []
        if has_legacy:
            problems.append(
                'legacy filename PUSH-TEMPLATE.md (rename to '
                'PUSH-AUDIT.md and update references)'
            )

        filename = 'PUSH-AUDIT.md' if has_new else 'PUSH-TEMPLATE.md'
        content = repo.read(filename)
        problems += validate_shared_blocks(
            content,
            required=PUSH_AUDIT_BLOCKS,
            blocks_dir=self.blocks_dir,
        )

        # The reference check. Match the filename the repository
        # actually uses, so a repository on the legacy name is told
        # about the rename once rather than being told twice that
        # nothing points at a file it does not have.
        if not repo.isfile('AGENTS.md'):
            problems.append(
                f'no AGENTS.md to reference {filename} from (see the '
                'llm-tooling audit)'
            )
        elif not check_file_contains(
            repo, 'AGENTS.md', re.escape(filename)
        ):
            problems.append(
                f'AGENTS.md does not reference {filename} (an audit '
                'nothing points at does not get run)'
            )

        if problems:
            return self.fail('; '.join(problems))
        return self.ok(
            'PUSH-AUDIT.md carries current shared blocks and is '
            'referenced from AGENTS.md')


class PlanTemplate(Check):
    id = 'plan-template'
    spec = 'docs/audits/plan-template.md'
    template = 'templates/shared-blocks/'
    issue_title = 'Plan template'

    def __init__(self, blocks_dir=None):
        """The canonical blocks to compare against.

        A parameter rather than a constant so the tests can point the
        check at a fixture directory. Constructor state because a Check
        is instantiated once and asked to run many times.
        """
        self.blocks_dir = blocks_dir

    def run(self, repo):
        """Check PLAN-TEMPLATE.md carries the current shared blocks.

        The generic half of a plan template -- phase file naming, the
        sub-agent execution model, the effort ladder, the model roster,
        the review checklist and the close-out sections -- is shared
        fleet-wide; only the project-specific half (what to read before
        planning, the success criteria) is written per repository.

        Repositories with no PLAN-TEMPLATE.md at all are N/A: whether
        every project should have one is a separate decision.
        """
        content = repo.read('PLAN-TEMPLATE.md')
        if content is None:
            detail = unreadable_file_detail(repo, 'PLAN-TEMPLATE.md')
            if detail:
                return self.fail(detail)
            return self.skip('No PLAN-TEMPLATE.md')
        problems = validate_shared_blocks(
            content,
            required=PLAN_TEMPLATE_BLOCKS,
            blocks_dir=self.blocks_dir,
        )

        if problems:
            return self.fail('; '.join(problems))
        return self.ok('PLAN-TEMPLATE.md carries current shared blocks')
