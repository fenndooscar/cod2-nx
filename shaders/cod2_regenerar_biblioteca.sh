#!/bin/bash
# cod2 - regenerate the shader library (regenerar biblioteca) on macOS or Linux: cod2_regenerar_biblioteca.ps1 in bash.
#
#   MESA=<mesa-switch tree> shaders/cod2_regenerar_biblioteca.sh [game root] [destination]
#
# Same five steps as the PowerShell script: extract the containers from the fastfiles, build the translator,
# translate to HLSL, compile with DXC and validate with spirv-val, then pack the library and check it.
# The defaults match it: game root assets/game_root, work folder assets/shaders_ff, destination
# app/out/sw8/cod2_shaders.nfsp. MESA is the mesa-switch source tree (its src/util/xxhash.h is the one the
# translator is built with), VULKAN_SDK the folder holding bin/dxc and bin/spirv-val, and Include/ for the check.
set -euo pipefail
RAIZ=$(cd "$(dirname "$0")/.." && pwd)
GAME_ROOT=${1:-$RAIZ/assets/game_root}
DESTINO=${2:-$RAIZ/app/out/sw8/cod2_shaders.nfsp}
MESA=${MESA:-$RAIZ/mesa/mesa-switch}
VULKAN_SDK=${VULKAN_SDK:-$(ls -d "$HOME"/VulkanSDK/*/macOS 2>/dev/null | tail -1)}
PY=${PYTHON:-python3}
CXX=${CXX:-clang++}
SALIDA=$RAIZ/assets/shaders_ff
DXC=$VULKAN_SDK/bin/dxc
VAL=$VULKAN_SDK/bin/spirv-val
for f in "$DXC" "$VAL" "$MESA/src/util/xxhash.h"; do
  [ -e "$f" ] || { echo "not found: $f (set VULKAN_SDK or MESA)"; exit 1; }
done
paso() { echo "== $*"; }

rm -rf "$SALIDA"
mkdir -p "$SALIDA/hlsl" "$SALIDA/spirv"
paso "extract the containers from $GAME_ROOT"
"$PY" "$RAIZ/tools/extraer_shaders.py" "$SALIDA/contenedores" --game-root "$GAME_ROOT"

paso "build the translator"
"$CXX" -std=c++23 -O1 -DNOMINMAX -I"$RAIZ/shaders" -I"$RAIZ/shaders/XenosRecomp" \
  -I"$RAIZ/sdk/thirdparty/fmt/include" -I"$MESA/src/util" -include "$RAIZ/shaders/pch_min.h" \
  -DFMT_HEADER_ONLY -DXXH_INLINE_ALL -DCOD2_RECOMP \
  "$RAIZ/shaders/cod2_hlsl.cpp" "$RAIZ/shaders/XenosRecomp/shader_recompiler.cpp" -o "$RAIZ/shaders/cod2_hlsl"

paso "translate to HLSL"
"$RAIZ/shaders/cod2_hlsl" "$SALIDA/contenedores" "$SALIDA/hlsl" "$RAIZ/shaders/XenosRecomp/shader_common.h"

paso "compile with DXC and validate"
: > "$SALIDA/dxc.log"
n=0
for f in "$SALIDA"/hlsl/*.hlsl; do
  base=$(basename "$f" .hlsl)
  if [[ $base == p_* ]]; then perfil=ps_6_6; extra=(); else perfil=vs_6_6; extra=(-fvk-invert-y); fi
  "$DXC" -T "$perfil" -spirv -E main -HV 2021 -fspv-target-env=vulkan1.2 -fvk-use-dx-layout \
    -Werror=parameter-usage ${extra[@]+"${extra[@]}"} -Fo "$SALIDA/spirv/$base.spv" "$f" 2>> "$SALIDA/dxc.log" \
    || { echo "DXC rejected $base (see $SALIDA/dxc.log)"; exit 1; }
  "$VAL" --target-env vulkan1.2 --scalar-block-layout "$SALIDA/spirv/$base.spv"
  n=$((n + 1))
done
echo "   $n shaders compiled and validated"

paso "pack the library"
"$CXX" -std=c++23 -O1 -DNOMINMAX -I"$RAIZ/shaders" -I"$RAIZ/app/src" -I"$RAIZ/sdk/thirdparty/xxHash" \
  "$RAIZ/shaders/cod2_empaquetar.cpp" "$RAIZ/app/src/cod2_shader_library.cpp" -o "$RAIZ/shaders/cod2_empaquetar"
rm -f "$SALIDA/cod2_shaders.nfsp"
"$RAIZ/shaders/cod2_empaquetar" "$SALIDA/contenedores" "$SALIDA/spirv" "$SALIDA/cod2_shaders.nfsp"

paso "check the library"
"$CXX" -std=c++23 -O1 -DNOMINMAX -I"$RAIZ/shaders" -I"$RAIZ/app/src" -I"$RAIZ/app/src/aparcado" \
  -I"$VULKAN_SDK/include" -I"$RAIZ/sdk/thirdparty/xxHash" \
  "$RAIZ/shaders/cod2_probar_biblioteca.cpp" "$RAIZ/app/src/cod2_shader_library.cpp" \
  "$RAIZ/app/src/aparcado/cod2_shader_vulkan.cpp" -o "$RAIZ/shaders/cod2_probar_biblioteca"
"$RAIZ/shaders/cod2_probar_biblioteca" "$SALIDA/cod2_shaders.nfsp" "$SALIDA/contenedores"

mkdir -p "$(dirname "$DESTINO")"
cp "$SALIDA/cod2_shaders.nfsp" "$DESTINO"
echo "library: $DESTINO ($(wc -c < "$DESTINO" | tr -d ' ') bytes)"
