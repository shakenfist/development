"""The criterion that a master plan ends with a push audit phase.

How a plan's phases are read is in audit/text/plan_phases.py.
"""

from audit.check import Check
from audit.plan_files import plan_file_paths, plan_index_target_path, plan_index_unreadable_detail
from audit.text.plan_index import (
    PLAN_INDEX_PATH, plan_index_entries, plan_index_summarise,
    plan_status_is_terminal,
)
from audit.text.plan_phases import (
    PLAN_AUDIT_PROBLEM, PLAN_AUDIT_RUNBOOK, PLAN_AUDIT_UNPHASED,
    plan_audit_phase_state,
)


class PlanAuditPhase(Check):
    id = 'plan-audit-phase'
    spec = 'docs/audits/plan-audit-phase.md'
    template = None
    issue_title = 'Push audit phase in master plans'

    def run(self, repo):
        """Check master plans end with a push audit phase.

        Every master plan's last phase runs the repository's
        PUSH-AUDIT.md over the accumulated diff of the whole plan.
        Last is the part of the rule that matters and the part that
        rots: an audit scheduled in the middle of a plan is outrun by
        the phases that follow it, and the plan reaches Complete with
        several phases nothing ever audited. The convention was swept
        into the fleet's plans by hand, and until this check existed
        nothing stopped the next plan from omitting it.

        A plan whose status is terminal -- Complete, Abandoned or
        Superseded -- and that does not carry the phase passes. That
        is the shared block's carve-out, not an oversight: a plan
        whose work has landed, or that was dropped or replaced, is not
        reopened to acquire a phase that would audit a diff nobody is
        going to write. It also decides the difference between a check
        that names the handful of plans still able to act on a finding
        and one that files an issue against every plan the fleet has
        ever closed. The converse is equally deliberate: such a plan
        that does carry the phase is not inspected either, because
        whether the audit was actually run is a judgement about a
        plan's own record, not something the presence of a heading can
        settle.

        A plan with no phases the check can read is not judged, but
        it is named. Follow-up plans, issue lists and single-commit
        plans are written without an Execution table, and there is no
        last phase for the rule to bind -- but a plan that keeps its
        phases under a heading this check does not recognise looks
        exactly the same from here, and passing it silently is how
        that stays undiscovered. Naming them in the result is what
        lets a person check the handful by hand.

        A plan whose index link names no file under docs/plans/ is
        named the same way, for the same reason. Whether the link is
        broken is docs-external-links' finding rather than this one's,
        but a plan this check walked past has to be visible as one.

        A plan the index links without recording a status is not
        judged either, and is named for the third time for the same
        reason. The carve-out above turns on the status, so a plan
        with none cannot be placed on either side of it: judging it
        would demand a push audit phase for a plan nobody has said is
        still open, which is the one thing the shared block's
        carve-out may forbid, and the check cannot tell which. That
        covers more than an empty cell in a status table -- a plan
        linked from prose, or from a bullet list in an index that is
        not a table yet, records no status either -- so the wording
        says the index records no status rather than naming a row.

        Repositories with no docs/plans/index.md are N/A -- whether
        every project should plan this way is a separate decision,
        made by plan-index rather than here. An index that is there
        and cannot be read is a finding, not an N/A: closing this
        criterion's issue as not applicable on the strength of a file
        the audit could not open is the same conflation the retirement
        criterion below had.
        """
        detail = plan_index_unreadable_detail(repo)
        if detail is not None:
            return self.fail(detail)

        index = repo.read(PLAN_INDEX_PATH)
        if index is None:
            return self.skip(f'No {PLAN_INDEX_PATH}')

        plans_dir = repo.join('docs', 'plans')
        # Built once rather than per link: the by-name fallback fires
        # for every index whose links are written from the repository
        # root, and that is a walk of docs/plans/ per plan.
        paths = plan_file_paths(plans_dir)
        judged = 0
        terminal = 0
        unphased = []
        unresolved = []
        statusless = []
        problems = []
        for name, target, status in plan_index_entries(index):
            path = plan_index_target_path(repo, plans_dir, target, name, paths)
            if path is None:
                # Whose fault a broken link is stays docs-external-
                # links' business, and this check does not fail for
                # one. But a plan it silently walked past is
                # indistinguishable from a plan it passed, so the name
                # is carried into the verdict rather than dropped.
                unresolved.append(name)
                continue
            if not status:
                # No status is not a terminal status, so this is not
                # the carve-out below; it is a refusal to judge. The
                # carve-out turns on what the status says, and a plan
                # the index never placed on either side of it would
                # otherwise be told to acquire a phase auditing a diff
                # that may never be written. Tested before the plan is
                # read so that a statusless plan with no phases lands
                # here rather than in unphased: not knowing whether a
                # plan is open is the stronger reason not to judge it.
                statusless.append(name)
                continue
            if plan_status_is_terminal(status):
                terminal += 1
                continue

            content = repo.read(repo.relative(path))
            if content is None:
                # An oversize plan, declined rather than judged on a
                # fragment. Reading the first 2 MB and reporting "no
                # push audit phase" would file an issue on another
                # repository about a phase that may sit just past the
                # cut.
                unresolved.append(name)
                continue
            state, detail = plan_audit_phase_state(content)
            if state == PLAN_AUDIT_UNPHASED:
                unphased.append(name)
                continue

            judged += 1
            if state == PLAN_AUDIT_PROBLEM:
                problems.append(f'{name} ({detail})')

        if not judged and not terminal and not unphased and not statusless:
            if unresolved:
                return self.skip(plan_index_summarise(
                    f'{PLAN_INDEX_PATH} links no master plan file that '
                    f'resolves', unresolved))
            return self.skip(f'{PLAN_INDEX_PATH} links no master plans')

        # The unjudged plans are named on both paths. A plan whose
        # phases this check cannot find is not the same thing as a
        # plan that is fine, and a verdict that only counts them
        # leaves nobody able to tell which was which.
        unjudged = []
        if unphased:
            unjudged.append(plan_index_summarise(
                f'{len(unphased)} plan(s) with no phases this check can '
                f'read, not judged', unphased))
        if statusless:
            unjudged.append(plan_index_summarise(
                f'{len(statusless)} plan(s) the index links without '
                f'recording a status, not judged', statusless))
        if unresolved:
            unjudged.append(plan_index_summarise(
                f'{len(unresolved)} plan(s) the index links but no file '
                f'under docs/plans/ matches, not judged', unresolved))

        if problems:
            # The remedy is per plan rather than in the preamble: an
            # audit that has not run yet is moved, one that ran and was
            # overtaken is joined by a second, and one sentence cannot
            # ask for both.
            found = plan_index_summarise(
                f'{len(problems)} of {judged} incomplete master plan(s) '
                f'do not end with a phase running {PLAN_AUDIT_RUNBOOK}, '
                f'which the plan-push-audit-phase shared block requires; '
                f'each is named with the fix it needs', problems)
            return self.fail('; '.join([found] + unjudged))

        # The count leads only when there is something behind it. A
        # repository where every linked plan was carved out or could
        # not be read has had nothing measured in it, and opening its
        # verdict with "0 ... end with a PUSH-AUDIT.md phase" reads as
        # a statement of compliance rather than of silence.
        parts = []
        if judged:
            parts.append(
                f'{judged} incomplete master plan(s) end with a '
                f'{PLAN_AUDIT_RUNBOOK} phase')
        if terminal:
            parts.append(f'{terminal} terminal-status plan(s) not judged')
        return self.ok('; '.join(parts + unjudged))
