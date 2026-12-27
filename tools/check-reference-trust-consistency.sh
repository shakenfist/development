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
# rather than fixed. Delete it once PLAN-workflow-ref-trust.md is
# complete and no page carries a second copy of these facts.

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
    local matches status=0
    matches=$(grep -oE -- "$3" <<<"$4") || status=$?
    if [ "${status}" -eq 0 ]; then
        printf 'FAIL: %s in docs/%s:\n%s\n' "$1" "${2#"${DOCS}/"}" "${matches}"
        findings=1
    elif [ "${status}" -ne 1 ]; then
        printf 'FAIL: grep errored (status %s) checking for %s\n' "${status}" "$1"
        exit 1
    fi
}

# require <page> <description> <regex>: the owning page must still
# match, or the pattern has stopped seeing the fact and its silence
# about the other pages means nothing.
require() {
    if ! grep -qE -- "$3" <<<"$(flatten "$1")"; then
        printf 'FAIL: %s is no longer found on docs/%s, which owns it\n' "$2" "${1#"${DOCS}/"}"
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
stale='(^|[^0-9-])(14|22)( [A-Za-z-]+){0,3} (a|per|each) day'

# third-party-action-pinning.md owns the pinning decision, which is
# made: calling it "a separate decision" anywhere contradicts it.
undecided='[Pp]in(s|ned|ning)?[^a-z].{0,200}separate decision|separate decision.{0,200}[^a-z][Pp]in'

# moving-ref-source-protection.md owns what covers shakenfist/actions
# and its fork pull requests. No secret-scan.yml does: that file is
# development's, and a second page saying otherwise sends a reader to a
# gate which is not there.
attached='(actions|[Ff]ork).{0,200}secret-scan\.yml|secret-scan\.yml.{0,200}(actions|[Ff]ork)'

require "${MOVING}" 'the reference count' "${count}"
require "${MOVING}" 'the pull request bound' "${bound}"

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
# Rewording either of them fails this check, and the fix is to update
# the wording below to match the page, not to drop the check. Each
# wording is required to be present first, so that a reworded page
# fails loudly rather than leaving a pattern which matches nothing.
# shellcheck disable=SC2016  # Markdown backticks, matched literally.
true_dev='`development`'"'"'s `gitleaks` is in `secret-scan.yml`'
# shellcheck disable=SC2016
true_no='no `secret-scan.yml`'
require "${MOVING}" 'the development secret-scan.yml wording' "${true_dev}"
require "${MOVING}" 'the no-secret-scan.yml wording' "${true_no}"
for page in "${SECRETS}" "${MOVING}"; do
    text=$(flatten "${page}")
    text=${text//"${true_dev}"/}
    text=${text//"${true_no}"/}
    report 'secret-scan.yml attached to actions or forks' "${page}" "${attached}" "${text}"
done

if [ "${findings}" -ne 0 ]; then
    exit 1
fi
echo "Reference-trust facts are consistent across ${#PAGES[@]} pages."
