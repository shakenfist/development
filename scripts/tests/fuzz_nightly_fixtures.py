"""Fixtures for the two suites that test FuzzNightlyReporting."""

from tests.base import CheckTestCase

GOOD_NIGHTLY = """\
name: Fuzz
on:
  schedule:
    - cron: '0 4 * * *'
permissions:
  contents: read
  issues: write
jobs:
  fuzz:
    steps:
      - run: cargo fuzz run $TARGET
      - run: tools/ci/report-fuzz-crash.sh "$TARGET" "$CRASH" "$LOG"
"""


class FuzzNightlyTestCase(CheckTestCase):
    """The fixtures both halves of the FuzzNightlyReporting suite build on."""

    def _targets(self):
        """Give the fixture a cargo-fuzz layout."""
        self.fixture.write('src/fuzz/fuzz_targets/fuzz_parse.rs', '// target\n')

    def _reporter(self):
        self.fixture.write('tools/ci/report-fuzz-crash.sh',
                           '#!/bin/bash\ngh issue create --title x\n')
