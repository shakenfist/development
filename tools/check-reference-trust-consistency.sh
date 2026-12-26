#!/bin/bash

# Check that no fact about reference trust (which ref a `uses:` line may
# name, and what makes a moving one safe) is stated differently on the
# pages which each carry part of that policy. A second copy of a fact is
# the one which is not updated, and a contributor elsewhere in the fleet
# reads these pages from the link in a filed issue. Run by hand; it
# takes no arguments, only reads, and exits non-zero on a finding.
#
# Deliberately not a pre-commit hook or a CI step. It is a one-shot
# check: these are patterns over prose, which a permanent hook would
# fail on unrelated edits, and a guard which does that gets deleted
# rather than fixed.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOCS="${HERE}/../docs"

TEMPLATES="${DOCS}/templates.md"
SECRETS="${DOCS}/audits/reusable-workflow-secrets.md"
MOVING="${DOCS}/audits/moving-ref-source-protection.md"
PINNING="${DOCS}/audits/third-party-action-pinning.md"
PAGES=("${TEMPLATES}" "${SECRETS}" "${MOVING}" "${PINNING}")

findings=0

# A page as one line, so a claim wrapped across lines is still matched.
flatten() {
    tr '\n' ' ' < "$1" | tr -s ' '
}

# report <description> <page> <regex> <text>: every match is a finding.
report() {
    local matches
    if matches=$(grep -oE -- "$3" <<<"$4"); then
        printf 'FAIL: %s in docs/%s:\n%s\n' "$1" "${2#"${DOCS}/"}" "${matches}"
        findings=1
    fi
}

# The owning page must still match, or the pattern has stopped seeing
# the fact and its silence about the other pages means nothing.
require() {
    if ! grep -qE -- "$2" <<<"$(flatten "${MOVING}")"; then
        printf 'FAIL: %s is no longer found on the page which owns it\n' "$1"
        findings=1
    fi
}

for page in "${PAGES[@]}"; do
    if [ ! -r "${page}" ]; then
        printf 'FAIL: cannot read %s\n' "${page}"
        exit 1
    fi
done

# moving-ref-source-protection.md owns the count of references to
# shakenfist/actions, with its method: a copy elsewhere goes stale when
# the owner is re-counted. "N third-party references" is another fact.
# The backticks in the patterns below are Markdown, matched literally.
# shellcheck disable=SC2016
count='[0-9][0-9,]* (such |`shakenfist/actions` )?references'

# moving-ref-source-protection.md owns the daily pull request bound,
# which is derived from that count: a copy elsewhere outlives it.
bound='[0-9]+( [A-Za-z-]+){0,3} (a|per|each) day'

# 14 and 22 are superseded consumer counts, wrong even on the owner.
stale='(^|[^0-9])(14|22)( [A-Za-z-]+){0,3} (a|per|each) day'

# third-party-action-pinning.md owns the pinning decision, which is
# made: calling it "a separate decision" anywhere contradicts it.
undecided='[Pp]in(s|ned|ning)?[^a-z].{0,200}separate decision|separate decision.{0,200}[^a-z][Pp]in'

# moving-ref-source-protection.md owns what covers shakenfist/actions
# and its fork pull requests. No secret-scan.yml does: that file is
# development's, and a second page saying otherwise sends a reader to a
# gate which is not there.
attached='(actions|[Ff]ork).{0,200}secret-scan\.yml|secret-scan\.yml.{0,200}(actions|[Ff]ork)'

require 'the reference count' "${count}"
require 'the pull request bound' "${bound}"

for page in "${PAGES[@]}"; do
    text=$(flatten "${page}")
    if [ "${page}" != "${MOVING}" ]; then
        report 'a second copy of the reference count' "${page}" "${count}" "${text}"
        report 'a second copy of the pull request bound' "${page}" "${bound}" "${text}"
    fi
    report 'a stale pull request bound' "${page}" "${stale}" "${text}"
    report 'pinning called undecided' "${page}" "${undecided}" "${text}"
done

# The two true things said about secret-scan.yml sit close to `actions`
# by their nature, so proximity alone would fail them. Take exactly
# those wordings out before looking; any other mention is judged.
# Rewording either of them therefore fails this check. That is the
# cost of matching a claim rather than a token, and the fix is to
# update the wording below to match the page -- not to drop the
# check, which exists because attaching that file to shakenfist/actions
# was a false claim this fleet's documentation carried for months.
for page in "${SECRETS}" "${MOVING}"; do
    text=$(flatten "${page}")
    # shellcheck disable=SC2016
    text=${text//'`development`'"'"'s `gitleaks` is in `secret-scan.yml`'/}
    # shellcheck disable=SC2016
    text=${text//'no `secret-scan.yml`'/}
    report 'secret-scan.yml attached to actions or forks' "${page}" "${attached}" "${text}"
done

if [ "${findings}" -ne 0 ]; then
    exit 1
fi
echo "Reference-trust facts are consistent across ${#PAGES[@]} pages."
