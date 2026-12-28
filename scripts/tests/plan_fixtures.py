"""Fixtures for a file a plan check must decline to read in full."""

import os

from audit.repo import READ_MAX_BYTES


def link_outside(case, rel, content):
    """Commit-ready symlink at rel to a file outside case's checkout.

    git tracks symlinks, so this is how a repository points the walk
    at a file on the runner it does not contain. The target is in a
    tempdir() rather than written through FixtureRepo, which joins
    every path under the checkout.
    """
    target = os.path.join(case.tempdir(), 'outside.py')
    with open(target, 'w') as f:
        f.write(content)
    link = os.path.join(case.fixture.path, rel)
    os.makedirs(os.path.dirname(link), exist_ok=True)
    os.symlink(target, link)


def oversize(content):
    """content padded past READ_MAX_BYTES, the cap on every read."""
    return content + 'x' * (READ_MAX_BYTES + 1 - len(content))
