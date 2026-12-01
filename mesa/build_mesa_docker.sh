#!/bin/bash
# Builds the Mesa SDK (static NVK) on macOS or Linux with Docker, instead of build-unified.sh, which only runs
# under MSYS2. Produces the folder tools/build_mac.sh passes as REXGLUE_SWITCH_NVK_SDK.
#
#   mesa/build_mesa_docker.sh [mesa-switch tree] [SDK output folder]
#
# Defaults: mesa/mesa-switch and mesa/sdk (both ignored by git). The tree is cloned at the commit this port's
# patch is for, the patch is applied, and mesa-switch's own build-switch.sh builds it in its Docker.rust image
# (arm64 on Apple silicon, no emulation). Needs git, Docker and devkitPro (for the ranlib below).
#
# Two traps, both silent until the NRO link:
#   - The image's devkitA64 `ar` loads Debian's LLVM 14 bfd plugin, which fails on the Rust objects of the
#     bundled std ("LLVM gold plugin has failed to create LTO module"). Those members are then left out of the
#     archive index, and the NRO link reports ~4,500 undefined core::/alloc:: symbols although `nm` shows them
#     defined. Re-indexing with the host's devkitA64 ranlib fixes it.
#   - The image has switch-zstd, so Mesa enables zstd and the link wants ZSTD_*. The patch passes
#     -Dzstd=disabled to build-switch.sh: nothing in the port needs it (sdk/cmake/rexglue_switch.cmake).
# The NRO also links -lz and -lexpat; they are copied from the image, which has the devkitPro packages, so the
# host devkitPro needs neither.
set -euo pipefail
RAIZ=$(cd "$(dirname "$0")/.." && pwd)
MESA=${1:-$RAIZ/mesa/mesa-switch}
SDK=${2:-$RAIZ/mesa/sdk}
COMMIT=1a8c1a66d6fd8d65f10107c4627ffc3606ba5631
IMAGE=devkitpro-mesa-rust
DEVKITPRO=${DEVKITPRO:-/opt/devkitpro}
RANLIB=$DEVKITPRO/devkitA64/bin/aarch64-none-elf-ranlib
[ -x "$RANLIB" ] || { echo "not found: $RANLIB (set DEVKITPRO)"; exit 1; }

if [ ! -d "$MESA/.git" ]; then
  git clone -q --filter=blob:none --no-checkout https://github.com/danfromtico/mesa-switch.git "$MESA"
  git -C "$MESA" checkout -q "$COMMIT"
  git -C "$MESA" apply "$RAIZ/mesa/mesa-switch-cod2.patch"
fi
[ "$(git -C "$MESA" rev-parse HEAD)" = "$COMMIT" ] || { echo "$MESA is not at $COMMIT"; exit 1; }
grep -q -- '-Dzstd=disabled' "$MESA/build-switch.sh" || { echo "$MESA does not carry mesa-switch-cod2.patch"; exit 1; }

# build-switch.sh builds the image only when it is missing, and mounts the tree at /project.
(cd "$MESA" && bash build-switch.sh)

LIB=$SDK/opt/devkitpro/portlibs/switch/lib
mkdir -p "$LIB"
cp "$MESA/builddir-switch/src/nouveau/vulkan/libvulkan.a" "$LIB/"
"$RANLIB" "$LIB/libvulkan.a" 2>/dev/null
docker run --rm -v "$LIB:/out" "$IMAGE" \
  cp /opt/devkitpro/portlibs/switch/lib/libz.a /opt/devkitpro/portlibs/switch/lib/libexpat.a /out/
indexados=$("$DEVKITPRO/devkitA64/bin/aarch64-none-elf-nm" -s "$LIB/libvulkan.a" 2>/dev/null \
  | sed -n '/Archive index/,/^$/p' | grep -c '4core9panicking9panic_fmt' || true)
[ "$indexados" -gt 0 ] || { echo "libvulkan.a index still lacks the Rust std"; exit 1; }
echo "Mesa SDK: $SDK/opt/devkitpro/portlibs/switch"
