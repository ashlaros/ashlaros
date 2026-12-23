#!/usr/bin/env bash
#
# Build the desktop that runs in a browser tab: a disk image and a saved,
# already started session that the page resumes.
#
#   browser/build.sh WORK [root] [disk] [snapshot]      default: all three
#   browser/build.sh WORK trace     record browser/hot-files (see trace.mjs)
#
# FAST=1 compresses less, for working on it.
#
# The kernel is unkernel (github.com/pithings/unkernel): Linux compiled to
# WebAssembly, running unmodified aarch64 programs. That is why this uses the
# aarch64 packages, the same ones the Raspberry Pi image installs.
#
# Runs on x86_64 in containers. Nothing from the aarch64 root is executed
# here: pacman only unpacks it, and it first runs in the browser machine.
set -euo pipefail

# Six weeks old and moving fast, so pinned by version and by hash.
readonly UNKERNEL=0.3.0-261211-8c60aa6
readonly UNKERNEL_SHA512="${UNKERNEL_SHA512:-8d3f45d0922c9a67579a2db6d7bb602160da1391edaae11492b963f268452c174a853aa55de6e4654a958286af1ba6144e1bca30e401f5d9d9ade10eae99fef2}"

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
[[ $# -ge 1 ]] || { echo "usage: build.sh WORK [root] [disk] [snapshot]" >&2; exit 2; }
mkdir -p "$1"
work=$(realpath "$1")
shift
[[ $# -gt 0 ]] || set -- root disk snapshot
mkdir -p "$work"/{root,out,js}

if [[ ! -f $work/js/web.mjs ]]; then
    curl -fsSL "https://registry.npmjs.org/unkernel/-/unkernel-$UNKERNEL.tgz" -o "$work/unkernel.tgz"
    echo "$UNKERNEL_SHA512  $work/unkernel.tgz" | sha512sum -c --quiet
    tar xzf "$work/unkernel.tgz" -C "$work/js" --strip-components=2 package/dist
    tar xzf "$work/unkernel.tgz" -C "$work/js" --strip-components=1 package/{THIRD-PARTY.md,LICENSE,LICENSE-MIT}
    docker run --rm -v "$work/js:/js" node:24-slim node -e '
        const { readdirSync, readFileSync, writeFileSync } = require("node:fs");
        for (const f of readdirSync("/js", { recursive: true }))
            if (/\.(mjs|wasm)$/.test(f)) writeFileSync(`/js/${f}.br`, require("node:zlib").brotliCompressSync(readFileSync(`/js/${f}`)))'
fi

for step; do
    echo "== $step" >&2
    case $step in
    root | disk)
        docker build -q -t ashlar-browser-build - <"$here/Dockerfile" >/dev/null
        docker run --rm -e FAST -v "$work:/work" -v "$here:/browser:ro" \
            -v "$here/../gpg-public-key.asc:/ashlaros.asc:ro" \
            ashlar-browser-build bash "/browser/$step.sh"
        ;;
    snapshot)
        docker run --rm -e FAST -v "$work:/work" -v "$here:/browser:ro" \
            node:24-slim node /browser/snapshot.mjs
        ;;
    trace)
        docker run --rm -v "$work:/work:ro" -v "$here:/browser:ro" \
            node:24-slim node /browser/trace.mjs >"$work/hot-files"
        cp "$work/hot-files" "$here/hot-files"
        ;;
    *) echo "unknown step $step" >&2; exit 2 ;;
    esac
done
