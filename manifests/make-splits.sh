#!/bin/bash
#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# Create or update the split/* branches that hzos.xml syncs from. Each of them has
# the history of a single directory of this repository, with that directory as root.
#
# Only local branches named split/* are touched. Nothing is checked out or pushed.
#

set -euo pipefail

# directory:branch, has to match hzos.xml
SPLITS=(
    "device/meta/hollywood:split/device_meta_hollywood"
    "vendor/meta/hollywood:split/vendor_meta_hollywood"
    "horizon:split/horizon"
    "identity:split/identity"
    "ui/hzos-shell:split/ui_hzos_shell"
)

usage() {
    echo "Usage: $0 [--apply]"
    echo "Without --apply, only show what would be done."
}

APPLY=false
case "${1:-}" in
    "") ;;
    --apply) APPLY=true ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
esac

cd "$(dirname "$0")"
cd "$(git rev-parse --show-toplevel)"

echo "Repository: $PWD ($(git log -1 --format='%h %s'))"

STATUS=0
for SPLIT in "${SPLITS[@]}"; do
    PREFIX="${SPLIT%%:*}"
    BRANCH="${SPLIT#*:}"

    if ! git cat-file -e "HEAD:$PREFIX" 2>/dev/null; then
        echo "$PREFIX: MISSING, it has not been committed yet"
        STATUS=1
        continue
    fi
    if [ -n "$(git status --porcelain -- "$PREFIX")" ]; then
        echo "$PREFIX: WARNING, uncommitted changes will not be included"
    fi
    if [ "$APPLY" = false ]; then
        echo "$PREFIX: would update $BRANCH"
        continue
    fi

    COMMIT="$(git subtree split --quiet --prefix="$PREFIX" HEAD)"
    git update-ref "refs/heads/$BRANCH" "$COMMIT"
    echo "$PREFIX: updated $BRANCH to ${COMMIT:0:12}"
done

exit $STATUS
