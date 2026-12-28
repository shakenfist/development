"""Fixtures for the two suites that test PlanRetirement."""

import time

from tests.base import CheckTestCase


class PlanRetirementTestCase(CheckTestCase):
    """The retirement clock, over synthetic histories of a real index.

    Every case here builds a git history and lets the check read it,
    rather than mocking what git says. The criterion's whole subject is
    what the index said on an earlier day, so a fixture with no history
    would be testing the row reader and calling it the clock.
    """

    HEADER = ('| Date | Plan | Intent | Status |\n'
              '|------|------|--------|--------|\n')

    def index(self, *rows):
        """An index holding one Date | Plan | Intent | Status table."""
        return (
            '# Plans index\n\nEvery plan, oldest first.\n\n'
            + self.HEADER + ''.join(rows)
        )

    def row(self, link, status, name='A plan', date='2026-01-01'):
        return f'| {date} | [{name}]({link}) | Intent | {status} |\n'

    def days_ago(self, days):
        """A commit date `days` days back, in git's raw date format.

        Raw seconds rather than a formatted date because the check
        reads the commit date as an integer and compares it with
        `time.time()`: handing git the same clock the check reads is
        what keeps a case built around the 90-day boundary from turning
        on the runner's timezone.
        """
        return f'{int(time.time()) - days * 86400} +0000'

    def history(self, revisions, files=None):
        """Commit each (days ago, index content) revision, oldest first.

        A README is committed first, older than every revision, so that
        the index's own first revision is not the repository's: a
        history whose oldest commit creates the index is the shape that
        cannot be dated, and only the cases about that shape should
        have it.
        """
        fixture = self.fresh_fixture()
        fixture.init_git()
        oldest = max(days for days, _ in revisions) + 10
        fixture.commit_files(
            {'README.md': 'Fixture.\n'}, 'base', when=self.days_ago(oldest))
        for days, content in revisions:
            fixture.commit_files(
                {'docs/plans/index.md': content},
                f'index as it stood {days} days ago',
                when=self.days_ago(days))
        if files:
            fixture.commit_files(files, 'touch the plans', when=self.days_ago(1))
        return fixture
