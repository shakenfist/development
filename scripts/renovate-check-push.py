#!/usr/bin/env python3
"""Check that Renovate's token can push to every repository it manages.

One central Renovate run holds one token for the whole organisation, so
a repository that token cannot write is a repository Renovate reads,
plans updates for, and then fails to act on -- once an hour, with
nothing but a line in a log to say so. This runs before Renovate on
every run and fails the job naming every repository that is not
writable, rather than stopping at the first.

The repository set is derived rather than listed, by the same rule
Renovate applies with `requireConfig: "required"`: every unarchived
repository in the organisation whose default branch carries a Renovate
configuration. A list of names here would be a second copy of the
fleet, and would be wrong the first time a repository was added or
retired.

What this cannot see, and does not try to: whether the token may push
a change to a file under .github/workflows/. `permissions.push` does
not cover that. A classic personal access token needs the `workflow`
scope as well, and a fine-grained one needs Workflows: write; without
it GitHub refuses the push even on a repository the token can
otherwise write. Most of what this fleet's Renovate proposes is
exactly that -- action pins, and the Renovate version a custom manager
bumps -- so a pass here does not mean those branches will land. That
has to be established by pushing one, which is what the cutover's
canary run is for.

Usage:
    RENOVATE_TOKEN=... python3 scripts/renovate-check-push.py --org shakenfist

Standard library only, like the audit scripts: the runner image has
python3 and git but no gh, and this runs hourly, so it installs
nothing.
"""

import argparse
import os
import sys

import github_api


def can_push(full_name, token):
    """True when the token has push access to the repository.

    Asked per repository rather than read from the listing above,
    because a single repository read is what a dispatch of this probe
    against one repository has to be able to do, and because a listing
    that omitted a repository would otherwise be reported as that
    repository being writable.
    """
    payload, _ = github_api.api_get(f'{github_api.API_ROOT}/repos/{full_name}', token)
    return (payload.get('permissions') or {}).get('push') is True


def main(argv=None):
    parser = argparse.ArgumentParser(description='Check Renovate can push to every repository it manages')
    parser.add_argument('--org', required=True, help='GitHub organisation to probe')
    parser.add_argument('--expect-at-least', type=int, default=0, metavar='N',
                        help='fail when fewer than N repositories are managed. A floor under the '
                             'derived set rather than a list of it: the derivation above stays '
                             'authoritative, and this only catches a token that lost sight of most '
                             'of the fleet. Retiring a repository means moving the number.')
    args = parser.parse_args(argv)

    token = os.environ.get('RENOVATE_TOKEN')
    if not token:
        print('RENOVATE_TOKEN is not set, so there is nothing to probe', file=sys.stderr)
        return 1

    try:
        managed, seen = github_api.managed_repositories(args.org, token)
        print(f'{seen} repositories in {args.org}, {len(managed)} of them managed by Renovate')
        for full_name in managed:
            print(f'  {full_name}')
        # An empty set is a failure rather than a pass. A token that can
        # see nothing, or a listing that quietly came back empty, would
        # otherwise report that every repository Renovate manages is
        # writable, which is true and useless.
        if not managed:
            print(f'no repository in {args.org} carries {github_api.CONFIG_FILE}, which cannot be right',
                  file=sys.stderr)
            return 1
        # And a set smaller than the fleet is a failure for the same
        # reason, one step short of empty. /orgs/{org}/repos returns
        # only what the token can see, so a token that lost visibility
        # to most of the organisation shrinks this set and Renovate's
        # autodiscovery together: every repository still in it is
        # writable, and the ones that vanished are managed by nobody.
        # The derivation is what says which repositories those are;
        # this number only says how few of them is too few, so
        # retiring a repository from the fleet means moving it.
        if len(managed) < args.expect_at_least:
            print(f'only {len(managed)} repositories in {args.org} are managed by Renovate, '
                  f'and at least {args.expect_at_least} were expected: the token has probably '
                  'lost visibility to part of the fleet', file=sys.stderr)
            return 1
        unwritable = [full_name for full_name in managed if not can_push(full_name, token)]
    except github_api.GitHubApiError as e:
        print(f'{e}', file=sys.stderr)
        return 1

    if unwritable:
        print(f'the token cannot push to {len(unwritable)} of {len(managed)} repositories:', file=sys.stderr)
        for full_name in unwritable:
            print(f'  {full_name}', file=sys.stderr)
        return 1

    print(f'the token can push to all {len(managed)} repositories')
    return 0


if __name__ == '__main__':
    sys.exit(main())
