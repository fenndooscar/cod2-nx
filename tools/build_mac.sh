#!/bin/bash
# Builds the NRO of the default tree (app/) for the Switch on macOS or Linux: app/out/sw8/cod2.nro.
# tools/build.ps1 in bash.
#
#   tools/build_mac.sh [Mesa SDK]
#
# The Mesa SDK defaults to mesa/sdk/opt/devkitpro/portlibs/switch, what mesa/build_mesa_docker.sh writes.
# Needs devkitPro (DEVKITPRO, default /opt/devkitpro), CMake, Ninja and the generated code (tools/codegen.sh).
# The first run configures app/out/sw8; later runs only build. PGO stays off (pgo/README.md): COD2_PGO=usar or
# generar in the environment changes that on the first configure.
set -euo pipefail
RAIZ=$(cd "$(dirname "$0")/.." && pwd)
MESA_SDK=${1:-$RAIZ/mesa/sdk/opt/devkitpro/portlibs/switch}
export DEVKITPRO=${DEVKITPRO:-/opt/devkitpro}
export PATH=$DEVKITPRO/tools/bin:$PATH
OUT=$RAIZ/app/out/sw8
JOBS=${JOBS:-$(($(getconf _NPROCESSORS_ONLN) / 2))}
[ -f "$MESA_SDK/lib/libvulkan.a" ] || { echo "no lib/libvulkan.a under $MESA_SDK (mesa/build_mesa_docker.sh)"; exit 1; }

if [ ! -f "$OUT/CMakeCache.txt" ]; then
  cmake -S "$RAIZ/app" -B "$OUT" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_TOOLCHAIN_FILE="$RAIZ/tools/switch/cmake/switch-devkitA64.cmake" -DREXSDK_DIR="$RAIZ/sdk" \
    -DREXGLUE_SWITCH_NVK_SDK="$MESA_SDK" -DCOD2_PGO="${COD2_PGO:-}" -DCOD2_BUILD_LAUNCHER=OFF
fi
# The NRO is a POST_BUILD step of the `cod2` target, not a ninja output: with the ELF up to date a missing NRO is
# never rebuilt. Removing the ELF forces the relink and the step (same as tools/build.ps1).
[ -f "$OUT/cod2.nro" ] || rm -f "$OUT/cod2"
SECONDS=0
cmake --build "$OUT" -j "$JOBS"
[ -f "$OUT/cod2.nro" ] || { echo "the build left no $OUT/cod2.nro"; exit 1; }
echo "Built $OUT/cod2.nro in $((SECONDS / 60)) min"
