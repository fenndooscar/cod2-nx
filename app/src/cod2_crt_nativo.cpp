// cod2 - native CRT byte operations derived from Call of Duty 2's own executable.
//
// DERIVATION: sub_8229E570 (memset) replicates r4's low byte into r5 bytes and leaves r3 intact.
// sub_8229DD00 copies forwards in 128-byte blocks and also leaves r3 intact. The overlap dispatcher
// sub_82298610 tail-calls it when dst < src, so memmove semantics are required, not memcpy.
// These are CoD2 addresses; no NFSMW CRT address is used.
//
// The typed SDK CRT bridge does not undo the Win32 physical-alias +0x1000 adjustment on pointer returns.
// Raw hooks keep the original r3 (including its upper bits) and translate only the accessed addresses.
// Alias-boundary crossings and wrapping ranges retain the guest path. Count zero touches no memory.
// OFF WITHOUT A REBUILD: cod2_crt_nativo = false. Check: python tools/comprobar_crt_nativo.py.

#include <rex/cvar.h>
#include <rex/hook.h>
#include <rex/platform.h>

#include <cstdint>
#include <cstring>

#include "cod2_paginas_escritura.h"

REXCVAR_DEFINE_BOOL(cod2_crt_nativo, true, "COD2",
                    "Use native memmove/memset for verified CoD2 CRT entries; false restores guest code")
    .lifecycle(rex::cvar::Lifecycle::kInitOnly);

namespace {
uint32_t DesplazamientoCrt(uint32_t direccion) {
#if REX_PLATFORM_WIN32 || (REX_PLATFORM_MAC && REX_ARCH_ARM64)
  return direccion >= 0xE0000000u ? 0x1000u : 0u;
#else
  return 0;
#endif
}

bool TramoCrt(uint32_t direccion, uint32_t bytes) {
  const uint64_t fin = uint64_t(direccion) + bytes;
  return fin <= 0x100000000ull &&
         (!bytes || ((direccion >> 28) == (uint32_t(fin - 1) >> 28) &&
                     DesplazamientoCrt(direccion) == DesplazamientoCrt(uint32_t(fin - 1))));
}

uint8_t* PunteroCrt(uint8_t* base, uint32_t direccion) {
  return base + uint64_t(direccion) + DesplazamientoCrt(direccion);
}
}  // namespace

REX_EXTERN(__imp__sub_8229DD00);
REX_HOOK_RAW(sub_8229DD00) {
  static const bool activo = REXCVAR_GET(cod2_crt_nativo);
  const uint32_t destino = ctx.r3.u32, origen = ctx.r4.u32, bytes = ctx.r5.u32;
  // ponytail: retain cross-view copies in guest code; use heap backing metadata if these become hot.
  const bool distintas_vistas = destino >= 0x80000000u && origen >= 0x80000000u &&
                               (destino >> 28) != (origen >> 28);
  if (!activo || distintas_vistas || !TramoCrt(destino, bytes) || !TramoCrt(origen, bytes) ||
      (destino > origen && uint64_t(destino) < uint64_t(origen) + bytes)) {
    __imp__sub_8229DD00(ctx, base);
    cod2::paginas::MarcarInvitado(destino, bytes);  // the guest path wrote the same range
    return;
  }
  if (bytes) {
    std::memmove(PunteroCrt(base, destino), PunteroCrt(base, origen), bytes);
    cod2::paginas::MarcarInvitado(destino, bytes);
  }
}

REX_EXTERN(__imp__sub_8229E570);
REX_HOOK_RAW(sub_8229E570) {
  static const bool activo = REXCVAR_GET(cod2_crt_nativo);
  const uint32_t destino = ctx.r3.u32, bytes = ctx.r5.u32;
  if (!activo || !TramoCrt(destino, bytes)) {
    __imp__sub_8229E570(ctx, base);
    cod2::paginas::MarcarInvitado(destino, bytes);  // the guest path wrote the same range
    return;
  }
  if (bytes) {
    std::memset(PunteroCrt(base, destino), uint8_t(ctx.r4.u32), bytes);
    cod2::paginas::MarcarInvitado(destino, bytes);
  }
}
