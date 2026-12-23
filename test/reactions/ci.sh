#!/usr/bin/env bash
# Build, install and start ashlaros-reactions on Arch as it is today.
# Run as root in a throwaway archlinux:base-devel container, from the
# repository root; .github/workflows/reactions.yml does.
set -euo pipefail

work=$(mktemp -d)
chmod 755 "$work"

# -Syu, not -Sy: the point is the OpenCV a machine that updated today has
pacman -Syu --noconfirm --needed base-devel curl libarchive >/dev/null

# the package itself rather than the files in the tree, so its depends,
# its paths and the models it unpacks are part of the test
cp -R packages/ashlaros-reactions "$work/package"
id builder >/dev/null 2>&1 || useradd -m builder
chown -R builder: "$work/package"
# --nodeps: nothing is compiled, and pacman installs the depends below
runuser -u builder -- bash -c "cd '$work/package' && makepkg --nodeps --noconfirm"
pacman -U --noconfirm "$work"/package/*.pkg.tar.*

# MediaPipe's sample photos, pinned: fetched rather than kept here, as the
# model bundle in the PKGBUILD is
mkdir "$work/photos"
for name in thumb_up victory fist portrait; do
  curl -fsSL --retry 3 -o "$work/photos/$name.jpg" \
    "https://storage.googleapis.com/mediapipe-assets/$name.jpg"
done
(cd "$work/photos" && sha256sum --check) <<'SUMS'
5d673c081ab13b8a1812269ff57047066f9c33c07db5f4178089e8cb3fdc0291  thumb_up.jpg
84cb8853e3df614e0cb5c93a25e3e2f38ea5e4f92fd428ee7d867ed3479d5764  victory.jpg
43fa1cabf3f90d574accc9a56986e2ee48638ce59fc65af1846487f73bb2ef24  fist.jpg
a6f11efaa834706db23f275b6115058fa87fc7f14362681e6abe14e82749de3e  portrait.jpg
SUMS

python test/reactions/startup.py "$work/photos"
