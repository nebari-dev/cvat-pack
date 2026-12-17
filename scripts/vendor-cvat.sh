#!/usr/bin/env bash
# Re-vendor the upstream CVAT Helm chart into chart/charts/cvat and re-apply
# this pack's patches (patches/*.patch), so a CVAT upgrade is mechanical.
#
# Usage: scripts/vendor-cvat.sh <cvat tag>      e.g. scripts/vendor-cvat.sh v2.85.0
#        (or: make -C dev vendor CVAT_VERSION=v2.85.0)
#
# What it does:
#   1. Sparse-clones cvat-ai/cvat at the tag: helm-chart/, the directories
#      its symlinks point into, and the repo's root files (LICENSE).
#   2. Builds the chart's own dependencies (helm dependency build), so the
#      subcharts' .tgz files are vendored too and nothing is fetched at
#      render time.
#   3. Replaces chart/charts/cvat with that chart, adds CVAT's LICENSE (MIT)
#      beside it, and applies every patch in patches/ in name order.
#
# A patch that no longer applies stops the script with the tree left as
# patched so far: fix or regenerate the patch against the new chart
# (README.md, "Upgrading CVAT"), then run the script again.
#
# Needs: git, helm, patch, network access to GitHub and to the chart
# repositories in CVAT's Chart.yaml.
set -euo pipefail

tag=${1:?usage: $0 <cvat tag, e.g. v2.85.0>}
repo_root=$(cd "$(dirname "$0")/.." && pwd)
dest=${CVAT_CHART_DIR:-$repo_root/chart/charts/cvat}
helm=${HELM:-helm}

work=$(mktemp -d "${TMPDIR:-/tmp}/vendor-cvat.XXXXXX")
trap 'rm -rf "$work"' EXIT

echo "Fetching cvat-ai/cvat $tag"
git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$tag" \
  --filter=blob:none --sparse https://github.com/cvat-ai/cvat.git "$work/cvat"
# helm-chart/ plus every directory its symlinks point into (analytics/ links
# to ../components/analytics), so that cp -L below copies real files.
git -C "$work/cvat" sparse-checkout set helm-chart
links=$(find "$work/cvat/helm-chart" -type l -exec readlink {} \; |
  sed -n 's|^\.\./||p' | sort -u)
if [ -n "$links" ]; then
  # shellcheck disable=SC2086 # one path per word
  git -C "$work/cvat" sparse-checkout add $links
fi

echo "Building the chart's dependencies"
"$helm" dependency build "$work/cvat/helm-chart"

echo "Replacing $dest"
rm -rf "$dest"
mkdir -p "$(dirname "$dest")"
cp -RL "$work/cvat/helm-chart" "$dest"
cp "$work/cvat/LICENSE" "$dest/LICENSE"

for p in "$repo_root"/patches/*.patch; do
  echo "Applying patches/$(basename "$p")"
  patch -p1 -s -d "$dest" < "$p"
done
if find "$dest" \( -name '*.orig' -o -name '*.rej' \) | grep -q .; then
  echo "patch left .orig or .rej files in $dest: review the patches" >&2
  exit 1
fi

version=$(sed -n 's/^version: *//p' "$dest/Chart.yaml")
echo "Vendored CVAT chart $version ($tag) into ${dest#"$repo_root"/}."
echo "Next: update the image pins and tests (README.md, \"Upgrading CVAT\")."
