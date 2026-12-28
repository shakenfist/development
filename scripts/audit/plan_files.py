"""Finding the plans in a checkout without leaving it.

audit/text/plan_index.py reads what an index says; this finds the files
it names. A repository can commit a link that points anywhere on the
runner, so each path is proved to be inside the clone before it is read.
"""

import os

from audit.files import unreadable_file_detail
from audit.repo import path_is_within
from audit.text.plan_index import PLAN_INDEX_PATH


def plan_path_is_contained(root, candidate):
    """True when candidate resolves inside root, symlinks included.

    os.path.normpath is textual, and does not stop a symlink committed
    inside docs/plans/: the linked file would be read and quoted into
    an issue. This is Repo.contains() with a narrower root -- a plan
    has to sit under docs/plans/, not merely in the repository -- so it
    shares that primitive rather than writing the comparison again.
    """
    return path_is_within(root, candidate)


def plan_file_paths(plans_dir):
    """Basename to path for every markdown file under plans_dir.

    Built once by the caller and handed to plan_index_target_path,
    the way plan_file_names() is handed to plan_reference_resolves()
    in audit/checks/plan_references.py:
    the by-name fallback fires for every link an index writes from the
    repository root rather than from beside itself, and walking the
    tree once per link is a walk per plan for no answer that changes.

    First one wins: a basename that appears twice resolves to whichever
    copy os.walk reaches first.
    """
    paths = {}
    for dirpath, _dirnames, filenames in os.walk(plans_dir):
        for filename in filenames:
            if filename.endswith('.md'):
                paths.setdefault(filename, os.path.join(dirpath, filename))
    return paths


def plan_index_target_path(repo, plans_dir, target, name, paths):
    """The plan file an index link names, or None if there is none.

    Resolved as the link is written first, so that a plan linked from
    docs/plans/completed/ is found where it actually sits. A target
    that does not resolve that way is looked up by basename in
    `paths`, the plan_file_paths() map of everything under
    docs/plans/, which is how plan_references.py resolves a bare
    name too, and covers an index whose links are written from the
    repository root rather than from beside it.

    Held to two roots. docs/plans/ is the narrower rule: a plan sits
    there. The repository is the one that keeps the read inside the
    clone, and it is not implied by the first: when docs/plans is
    itself a symlink out of the clone, every candidate resolves
    inside the directory it points at, so the narrower comparison
    passes a path the audit was never pointed at.
    """
    def contained(path):
        return (plan_path_is_contained(plans_dir, path)
                and repo.contains(path))

    candidate = os.path.normpath(os.path.join(plans_dir, target))
    root = os.path.normpath(plans_dir)
    if (candidate == root or candidate.startswith(root + os.sep)) \
            and os.path.isfile(candidate) \
            and contained(candidate):
        return candidate
    # The by-name fallback needs the same proof. plan_file_paths()
    # walks docs/plans/, so every value in the map is textually
    # inside it, which says nothing about where a symlink there
    # points.
    fallback = paths.get(name)
    if fallback is not None and contained(fallback):
        return fallback
    return None


def plan_index_unreadable_detail(repo):
    """Why docs/plans/index.md is there and cannot be read, or None.

    unreadable_file_detail() for the plan index, with one thing added:
    the question is only asked when docs/plans is the repository's own
    directory. A docs/plans that is itself a link out of the clone is
    not a directory this audit has, which is what plan-index decides
    when it skips with "No docs/plans/ directory" -- so an index
    inside one is absent rather than unreadable, and the two criteria
    reading the same index say the same thing about it.
    """
    if not repo.exists('docs/plans'):
        return None
    return unreadable_file_detail(repo, PLAN_INDEX_PATH)
