#!/usr/bin/env python3

"""Tests for the unreadable-file verdict at its call sites.

`Check.unreadable()` itself is tested in test_audit_seams.py, which
also carries `DeclaredReadsAreGuardedTest`, the lint refusing the
`skip()` this verdict replaced. This module asks the other half of the
question: that each converted site reaches the verdict, and that the
finding names the path the criterion actually gated on.

The sites are enumerated once, in CONVERTED_SITES, and
test_every_converted_site_is_covered() compares that list with the
tree. Five scattered copies of one test are how a count stops matching
the code, and the count was wrong in three places before this module
existed: a seventh site added without a case here fails that test
rather than going unnoticed.

Its own module rather than more of test_packaging.py, which is twice
the source-size threshold already, and test_packaging_renovate.py is
the precedent for splitting it by theme.

Run with: python3 scripts/tests/test_packaging_unreadable.py
"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audit.checks import packaging  # noqa: E402
from audit.checks import source_size  # noqa: E402
from tests.base import REPO_ROOT, CheckTestCase  # noqa: E402


#: Every criterion which gates on a property and then reads the file
#: it named, with the property it gates on and the path it reads.
#: Six, one per criterion. Two of them select between two manifest
#: names, which is where this got it wrong, so those carry both.
CONVERTED_SITES = (
    (packaging.DependencyNameNormalization, 'has_pyproject_toml',
     ('pyproject.toml',)),
    (packaging.VersionFileGitignore, 'has_pyproject_toml',
     ('pyproject.toml',)),
    (packaging.PythonVersionTargeting, 'has_pyproject_toml',
     ('pyproject.toml',)),
    (packaging.Flake8Wrap, 'has_flake8wrap', ('tools/flake8wrap.sh',)),
    (packaging.RustUnwrapLint, 'has_cargo_toml',
     ('Cargo.toml', 'src/Cargo.toml')),
    (source_size.RustFunctionLengthLint, 'has_cargo_toml',
     ('Cargo.toml', 'src/Cargo.toml')),
)

#: How a converted site is spelled, for the count below.
UNREADABLE_CALL_RE = re.compile(r'\bself\.unreadable\(repo,')


class ConvertedSiteTest(CheckTestCase):
    """Each site reaches the verdict, naming the path it gated on.

    The property gating the criterion asks whether a name is occupied;
    the read asks whether the audit will read what occupies it. This
    branch is reached exactly when the two disagree -- a directory
    called `pyproject.toml`, a file over the 2 MB cap, a file that
    cannot be opened -- and every site used to answer it with the same
    `skip()` as the absent case, which says the repository is not the
    kind of repository the criterion is about and closes its open
    issue on the strength of a file nobody read.

    A `fail` and not the `error` development#472 asked for;
    `Check.unreadable` carries that reasoning.

    Occupied with a directory, which is the shape every filesystem and
    every user can make. test_audit_seams.py covers the others.
    """

    def run_site(self, check_class, prop, path):
        """The criterion, over a repository where `path` is a directory."""
        self.fresh_fixture()
        self.check_class = check_class
        os.makedirs(os.path.join(self.fixture.path, path))
        return self.check(**{prop: True})

    def test_each_site_names_the_path_its_criterion_gated_on(self):
        for check_class, prop, paths in CONVERTED_SITES:
            for path in paths:
                with self.subTest(check=check_class.id, path=path):
                    self.assert_unreadable(
                        self.run_site(check_class, prop, path), path)

    def test_a_manifest_selection_does_not_name_the_other_name(self):
        """The defect the per-site cases above exist to catch.

        `has_cargo_toml` is satisfied by either `Cargo.toml` or
        `src/Cargo.toml`, and the two Rust criteria used to choose
        between them by which one `read()` would return -- so a root
        `Cargo.toml` occupied by a directory failed that test, the
        selection fell through to `src/Cargo.toml`, and the finding
        asserted the presence of a path the repository did not have,
        in an issue filed against it.

        Asserted separately because a substring cannot see it:
        'Cargo.toml is there but ...' is a substring of
        'src/Cargo.toml is there but ...', which is why the one test
        originally written for this branch was green over the wrong
        sentence. `assert_unreadable` compares the whole detail, and
        this adds the direction a whole-string comparison cannot
        state: never the other name.
        """
        for check_class, prop, paths in CONVERTED_SITES:
            if len(paths) < 2:
                continue
            with self.subTest(check=check_class.id):
                result = self.run_site(check_class, prop, 'Cargo.toml')
                self.assertNotIn('src/Cargo.toml', result['details'])


class ConvertedSiteCoverageTest(unittest.TestCase):
    """The list above is the tree's, not a snapshot of it."""

    def test_every_converted_site_is_covered(self):
        """A seventh site added without a case here fails this.

        Counted from the source rather than written down, because the
        written-down count was wrong in the pull request title, the
        policy page and a test docstring at the same time, each
        disagreeing with the other two. One number, derived.
        """
        found = 0
        for module in ('packaging.py', 'source_size.py'):
            path = os.path.join(
                REPO_ROOT, 'scripts', 'audit', 'checks', module)
            with open(path, encoding='utf-8') as f:
                found += len(UNREADABLE_CALL_RE.findall(f.read()))
        self.assertEqual(
            found, len(CONVERTED_SITES),
            f'{found} self.unreadable() site(s) in the checks package, '
            f'{len(CONVERTED_SITES)} listed in CONVERTED_SITES: add the new '
            'site there with the path its criterion gates on')


if __name__ == '__main__':
    unittest.main()
