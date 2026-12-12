// cod2 - write stamps for the guest's physical memory: when each 4 KB page was last written, as far as we see.
//
// WHY
// The native renderer copies the same static geometry from guest memory into GPU buffers on every draw. A
// persistent copy stays correct while no page of its range was written since the copy was made, and the stamps
// answer that without reading the bytes (hashing them costs what copying them costs). This is the mechanism
// mw2nx uses for its vertex and index caches; CoD2's own numbers are in tools/... (console A/B pending).
//
// WHO STAMPS
// The native CRT hooks (cod2_crt_nativo.cpp: the game's memmove and memset, which is how the asset loader fills
// geometry) and any native replacement that writes guest memory. Writers with plain guest stores that we do not
// hook are caught by the cache's sampled guard, which then marks the range's 64 KB regions as always changing
// (MarcarVolatil), so that range is copied every time and cannot serve stale data.
//
// HOW IT READS
// The cache checks SinCambios(physical, bytes, since): no page of the range has a stamp >= since. A copy made in
// epoch E is therefore valid while no write happened in E or later: a write in the same epoch, before or after
// the copy, makes it stale (a copy too many, never a stale one).
//
// OFF WITHOUT A REBUILD
// cod2_nativo_cache_vertices = false and cod2_nativo_cache_indices = false stop the caches; the stamps stay
// recorded but nothing reads them. The stamps cost one atomic load and a compare per hooked copy.

#pragma once

#include <algorithm>
#include <atomic>
#include <cstdint>

namespace cod2::paginas {

// 512 MB of physical memory in 4 KB pages, and the newest stamp of each 64 KB region (16 pages). A region with
// nothing stamped since answers for all its pages in one load; most lookups miss every page's line, so this is
// the difference between one cache line and up to 64.
inline constexpr uint32_t kPaginas = 1u << 17;
inline constexpr uint32_t kRegiones = 1u << 13;

extern std::atomic<bool> g_activo;
extern std::atomic<uint32_t> g_epoca;
extern std::atomic<uint32_t> g_marcas[kPaginas];
extern std::atomic<uint32_t> g_regiones[kRegiones];
extern std::atomic<bool> g_usar_regiones;

// Out of line: the function is called from the CRT hooks, and inlining the loop into every caller would grow the
// image for no gain (the hook is not in a per-draw path).
[[gnu::noinline]] void MarcarFisica(uint32_t fisica, uint32_t bytes);

// The physical address of a guest address, as the renderer keys its caches. 0xA0000000 and up are views of
// physical memory; the 0xE0000000 view starts one page into the heap (the same offset the PC CRT uses).
inline uint32_t FisicaDeInvitado(uint32_t invitado) {
  return (invitado & 0x1FFFFFFFu) + (invitado >= 0xE0000000u ? 0x1000u : 0u);
}

inline void MarcarInvitado(uint32_t invitado, uint32_t bytes) {
  if (invitado >= 0xA0000000u && g_activo.load(std::memory_order_relaxed)) [[unlikely]] {
    MarcarFisica(FisicaDeInvitado(invitado), bytes);
  }
}

// The range's pages count as written in every epoch from now on: a writer we do not stamp was caught there.
void MarcarVolatil(uint32_t fisica, uint32_t bytes);

// True when no page of [fisica, fisica + bytes) was stamped in `desde` or later.
inline bool SinCambios(uint32_t fisica, uint32_t bytes, uint32_t desde) {
  if (bytes == 0) {
    return true;
  }
  const uint32_t primera = (fisica & 0x1FFFFFFFu) >> 12;
  const uint32_t ultima = std::min<uint32_t>(((fisica & 0x1FFFFFFFu) + bytes - 1) >> 12, kPaginas - 1);
  if (g_usar_regiones.load(std::memory_order_relaxed)) {
    for (uint32_t r = primera >> 4; r <= ultima >> 4; ++r) {
      if (g_regiones[r].load(std::memory_order_acquire) < desde) {
        continue;  // nothing stamped in this region since
      }
      const uint32_t hi = std::min(ultima, (r << 4) + 15);
      for (uint32_t p = std::max(primera, r << 4); p <= hi; ++p) {
        if (g_marcas[p].load(std::memory_order_acquire) >= desde) {
          return false;
        }
      }
    }
    return true;
  }
  for (uint32_t p = primera; p <= ultima; ++p) {
    if (g_marcas[p].load(std::memory_order_acquire) >= desde) {
      return false;
    }
  }
  return true;
}

// True when a page of the range was stamped in `desde` or later by a write, not by MarcarVolatil.
inline bool EscritoDesde(uint32_t fisica, uint32_t bytes, uint32_t desde) {
  if (bytes == 0) {
    return false;
  }
  const uint32_t primera = (fisica & 0x1FFFFFFFu) >> 12;
  const uint32_t ultima = std::min<uint32_t>(((fisica & 0x1FFFFFFFu) + bytes - 1) >> 12, kPaginas - 1);
  for (uint32_t r = primera >> 4; r <= ultima >> 4; ++r) {
    if (g_regiones[r].load(std::memory_order_acquire) < desde) {
      continue;
    }
    const uint32_t hi = std::min(ultima, (r << 4) + 15);
    for (uint32_t p = std::max(primera, r << 4); p <= hi; ++p) {
      const uint32_t marca = g_marcas[p].load(std::memory_order_acquire);
      if (marca >= desde && marca != UINT32_MAX) {
        return true;
      }
    }
  }
  return false;
}

inline uint32_t Epoca() { return g_epoca.load(std::memory_order_relaxed); }
void SiguienteEpoca();
void Activar(bool activo);

}  // namespace cod2::paginas
