"""Fixtures for the three suites that test PlanAuditPhase."""

import os

from tests.base import CheckTestCase


class PlanAuditPhaseTestCase(CheckTestCase):
    """The plans and index that each PlanAuditPhase suite builds on."""

    HEADER = (
        '| Date | Plan | Intent | Status |\n'
        '|------|------|--------|--------|\n'
    )

    # An index that tracks no status at all. plan-index allows this:
    # a Status column is optional, so a table of this shape is
    # registered but not tracked, and every plan in it is unjudgeable.
    NO_STATUS_HEADER = (
        '| Date | Plan | Intent |\n'
        '|------|------|--------|\n'
    )

    ONE_ROW = (
        '| 2026-01-01 | [One](PLAN-one.md) | Do one | In progress |\n'  # audit-ok: plan-reference
    )

    def _plan(self, phases):
        """A plan whose Execution table holds the given phases.

        Each phase is a title, or a (title, status) pair where the
        phase's own status matters -- an audit phase that has already
        run wants a different fix from one that has not.
        """
        rows = ''
        for n, phase in enumerate(phases, 1):
            title, status = (
                phase if isinstance(phase, tuple) else (phase, 'Not started')
            )
            rows += f'| {n}. {title} | {status} |\n'
        return (
            '# A plan\n'
            '\n'
            '## Execution\n'
            '\n'
            '| Phase | Status |\n'
            '|-------|--------|\n'
            f'{rows}'
        )

    def _audit_plan(self, phases):
        """The same, ending with a push audit phase that names it."""
        return (
            self._plan(list(phases) + ['Push audit'])
            + '\n'
            'The last phase runs `PUSH-AUDIT.md` over the accumulated\n'
            'diff of every phase in this plan.\n'
        )

    def _check(self, files, index=None, links=None, outside=None):
        """Run the check over a docs/plans/ built from the arguments.

        files maps plan file names to content; index is the content of
        index.md, or None to leave it out entirely.

        The directory is created before anything is written to it,
        because an index linking no plans is one of the cases and a
        check that walks docs/plans/ distinguishes an empty directory
        from an absent one. No method here runs the check twice, so
        the fixture setUp made is enough; makedirs without exist_ok is
        what would say so if one ever did.

        outside maps names to content written in a directory the
        checkout does not contain, and links maps a name inside
        docs/plans/ to one of them -- which is how a repository points
        the audit at a file it does not contain, since git tracks
        symlinks.

        That pair is built here rather than through FixtureRepo, which
        joins every path under the checkout and so can express neither
        half. The rule this migration followed is that a helper earns
        its place in base.py at its second caller, and this is the only
        migrated class that needs a symlink; SfuiVendorTest keeps its
        own two-repository arrangement for the same reason. The
        directory half needs nothing new: tempdir() already is that
        helper, and it is what the escape wants -- a throwaway
        directory that is deliberately not the repository under test,
        cleaned up with the fixture, rather than a fixed name beside
        it that two suites running at once would race over.
        """
        os.makedirs(os.path.join(self.fixture.path, 'docs', 'plans'))
        if outside or links:
            elsewhere = self.tempdir()
            for name, content in (outside or {}).items():
                with open(os.path.join(elsewhere, name), 'w') as f:
                    f.write(content)
            for name, target in (links or {}).items():
                os.symlink(
                    os.path.join(elsewhere, target),
                    os.path.join(self.fixture.path, 'docs', 'plans', name))
        self.fixture.write_all({
            os.path.join('docs', 'plans', name): content
            for name, content in files.items()
        })
        if index is not None:
            self.fixture.write(os.path.join('docs', 'plans', 'index.md'),
                               index)
        return self.check()
