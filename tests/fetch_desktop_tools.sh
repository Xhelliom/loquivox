#!/bin/bash
# Download what tests/bench_desktop.py needs and this system lacks, into ONE folder.
#
#   tests/fetch_desktop_tools.sh [DIR]     (default: ~/.cache/loquivox/desktop-bench)
#
# Nothing is installed: no root, no pacman, nothing on the PATH. The programs only
# ever run inside the bench's sandbox. Delete the folder to undo. Versions and
# checksums are pinned (Arch x86_64 packages, Cua Driver release).
set -euo pipefail
dir=${1:-${XDG_CACHE_HOME:-$HOME/.cache}/loquivox/desktop-bench}
arch=https://archive.archlinux.org/packages
cua=https://github.com/trycua/cua/releases/download/cua-driver-rs-v0.84.1
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT

get() {  # URL SHA256
  local f; f=$tmp/$(basename "$1")
  curl -fsSL --retry 2 -o "$f" "$1"
  echo "$2  $f" | sha256sum -c --quiet
}
get $arch/c/cage/cage-0.3.1-1-x86_64.pkg.tar.zst d8a8a33d864b8aa85b63990ffd1956be20d56df2f50acde1713fd820d60f61a0
get $arch/w/wlroots0.20/wlroots0.20-0.20.2-1-x86_64.pkg.tar.zst 8b1da3fbf29cc45908d8de771bd22a5813b298a9049462df5b8952f23c3ffb8f
get $arch/w/wlr-randr/wlr-randr-0.5.0-1-x86_64.pkg.tar.zst cbefba7fd65a384eb44b12df6fbd36d871782827f21a4c793bff171a298887c9
get $arch/l/libliftoff/libliftoff-0.5.0-1-x86_64.pkg.tar.zst 59cf08c21500673a14287b83b89b6db5389134cc24c97d9222c7cddefa639ccf
get $arch/l/libdisplay-info/libdisplay-info-0.3.0-1-x86_64.pkg.tar.zst 07ab1479ec5e70aea174e2d0e340bd9364b507ed74f2df3bfd51b3c6f40e5787
get $cua/cua-driver-rs-0.84.1-linux-x86_64-binary.tar.gz 264a2e629ecb3d3b5217d361f604f043cba6883fafc439c0deb0a02d48b40a3a

mkdir -p "$dir/usr/bin"
for p in "$tmp"/*.pkg.tar.zst; do tar -xf "$p" -C "$dir" usr; done
tar -xzf "$tmp"/cua-driver-rs-*.tar.gz -C "$dir/usr/bin" cua-driver
echo "ready: $dir"
