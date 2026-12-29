"""The criterion about the plan index.

The other criteria about plans have modules of their own, each named for
what it measures. What they share is in audit/text/plan_index.py,
audit/text/plan_phases.py and audit/plan_files.py.
"""

import os
import re

from audit.check import Check
from audit.text.markdown import iter_markdown_table_rows
from audit.text.plan_index import (
    PLAN_INDEX_PATH, PLAN_LINK_RE, PLAN_PHASE_FILE_RE, PLAN_STATUSES,
    plan_cell_text, plan_index_summarise, plan_link_path, plan_quote,
    plan_table_columns,
)


# The leading columns every docs/plans/index.md table must carry, in
# this order. Chronological order is the reading order for a plan
# index, and a fixed column order is what lets tooling find the status
# without guessing.
PLAN_INDEX_LEAD_COLUMNS = ('date', 'plan')


PLAN_INDEX_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


class PlanIndex(Check):
    id = 'plan-index'
    spec = 'docs/audits/plan-index.md'
    template = 'templates/shared-blocks/'
    issue_title = 'Plan index'

    def run(self, repo):
        """Check docs/plans/index.md layout, ordering and statuses.

        The index is the one place that answers "what has this repository
        planned, and what still wants attention". That only works if it is
        mechanically readable, so every table in it leads with a Date
        column and a Plan column, rows run in date order, every master
        plan is listed, and status cells are drawn from the shared
        vocabulary rather than written as prose.

        Repositories with no docs/plans/ directory are N/A. Whether every
        project should plan this way is a separate decision.
        """
        plans_dir = os.path.join(repo.path, 'docs', 'plans')
        # The names listed here are quoted into the finding, so a
        # docs/plans that is a link out of the clone is not one.
        if not (os.path.isdir(plans_dir) and repo.exists('docs/plans')):
            return self.skip('No docs/plans/ directory')

        masters = sorted(
            name for name in os.listdir(plans_dir)
            if name.endswith('.md')
            and name != 'index.md'
            and not PLAN_PHASE_FILE_RE.search(name)
            and repo.isfile(f'docs/plans/{name}')
        )
        content = repo.read(PLAN_INDEX_PATH)
        if content is None:
            if not masters:
                return self.skip('No plans in docs/plans/')
            # "or could not be read" because read() answers None for
            # both, and a repository told its index is missing when a
            # directory or a dangling link is sitting at the path
            # looks for the wrong problem.
            return self.fail(
                f'{PLAN_INDEX_PATH} is missing or could not be read, so '
                f'none of the {len(masters)} plan(s) in docs/plans/ are '
                f'registered')

        linked = set()
        statuses = {s.lower() for s in PLAN_STATUSES}

        # Findings are gathered per table and only reported for tables that
        # turn out to list plans. An index may hold a table that is not a
        # plan listing at all, and holding a legend to the plan layout
        # would be a finding nobody could act on.
        tables = []
        current = None
        # A header is the row the separator underlines. Recognising it by
        # its position rather than by "has no links" means a data row that
        # happens to carry no link cannot be mistaken for the start of a
        # new table. That reading, and the fence handling that keeps an
        # example index out of it, are iter_markdown_table_rows' job: this
        # criterion, plan_index_entries and plan_phases all read the same
        # markdown, and three copies of the idiom is how a fix reaches two
        # of them.
        for offset, line, is_header, columns, cells in \
                iter_markdown_table_rows(content.splitlines(),
                                         columns=plan_table_columns):
            lineno = offset + 1
            for _, target in PLAN_LINK_RE.findall(line):
                # By basename on purpose: finished plans are filed
                # under docs/plans/completed/, and a link written from
                # there or from the repository root names the same plan.
                path = plan_link_path(target)
                if path is not None and path.endswith('.md'):
                    linked.add(os.path.basename(path))

            if cells is None:
                # Prose between tables ends the run of rows, so two
                # adjacent tables never compare dates across the boundary.
                current = None
                continue

            stripped = line.strip()
            if is_header:
                current = {
                    'columns': columns,
                    'lead_ok': (tuple(columns[:len(PLAN_INDEX_LEAD_COLUMNS)])
                                == PLAN_INDEX_LEAD_COLUMNS),
                    'header': (
                        f'line {lineno} starts '
                        f'"{plan_quote(" | ".join(cells[:2]))}"'),
                    'has_plans': False,
                    'previous_date': None,
                    'bad_dates': [],
                    'unsorted': [],
                    'bad_statuses': [],
                }
                tables.append(current)
                continue

            if current is None or len(current['columns']) < 2 or len(cells) < 2:
                continue
            if PLAN_LINK_RE.search(stripped):
                current['has_plans'] = True
            if not current['lead_ok']:
                # The column order is already reported; reading dates and
                # statuses out of the wrong columns would only add noise.
                continue

            plan = plan_quote(plan_cell_text(cells[1])) or f'line {lineno}'

            date = plan_cell_text(cells[0])
            if not PLAN_INDEX_DATE_RE.match(date):
                current['bad_dates'].append(
                    f'{plan} ("{plan_quote(date)}")')
            else:
                previous = current['previous_date']
                if previous is not None and date < previous:
                    current['unsorted'].append(f'{plan} ({date} after {previous})')
                current['previous_date'] = date

            if 'status' in current['columns']:
                index = current['columns'].index('status')
                if index < len(cells):
                    status = plan_cell_text(cells[index])
                    if status.lower() not in statuses:
                        excerpt = plan_quote(status, limit=40)
                        current['bad_statuses'].append(f'{plan} ("{excerpt}")')

        plan_tables = [t for t in tables if t['has_plans']]

        problems = []
        if not plan_tables:
            problems.append(
                'index has no plan table (it must list plans in a table '
                'led by Date and Plan columns, not as prose or a bullet '
                'list)'
            )

        bad_columns = [t['header'] for t in plan_tables if not t['lead_ok']]
        if bad_columns:
            problems.append(plan_index_summarise(
                f'{len(bad_columns)} table(s) not led by Date then Plan '
                f'columns', bad_columns))

        bad_dates = [item for t in plan_tables for item in t['bad_dates']]
        if bad_dates:
            problems.append(plan_index_summarise(
                f'{len(bad_dates)} row(s) without a YYYY-MM-DD date',
                bad_dates))

        unsorted = [item for t in plan_tables for item in t['unsorted']]
        if unsorted:
            problems.append(plan_index_summarise(
                f'{len(unsorted)} row(s) out of date order', unsorted))

        bad_statuses = [item for t in plan_tables for item in t['bad_statuses']]
        if bad_statuses:
            problems.append(plan_index_summarise(
                f'{len(bad_statuses)} status cell(s) outside the shared '
                f'vocabulary ({", ".join(PLAN_STATUSES)})', bad_statuses))

        unregistered = [name for name in masters if name not in linked]
        if unregistered:
            problems.append(plan_index_summarise(
                f'{len(unregistered)} master plan(s) not listed in the '
                f'index', unregistered))

        if problems:
            return self.fail('; '.join(problems))
        return self.ok(
            f'{PLAN_INDEX_PATH} lists {len(masters)} plan(s) in date '
            f'order with statuses from the shared vocabulary')
