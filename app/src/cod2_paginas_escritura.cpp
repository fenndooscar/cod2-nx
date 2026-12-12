// cod2 - write stamps for the guest's physical memory. See cod2_paginas_escritura.h.
//
// Adapted from mw2nx's mw2mp/src/mw2mp_page_writes.h (GPL-3.0); see THIRD_PARTY_NOTICES.md.

#include "cod2_paginas_escritura.h"

namespace cod2::paginas {

std::atomic<bool> g_activo{false};
std::atomic<uint32_t> g_epoca{1};
std::atomic<uint32_t> g_marcas[kPaginas] = {};
std::atomic<uint32_t> g_regiones[kRegiones] = {};
std::atomic<bool> g_usar_regiones{true};

void MarcarFisica(uint32_t fisica, uint32_t bytes) {
  if (bytes == 0) {
    return;
  }
  const uint32_t epoca = g_epoca.load(std::memory_order_relaxed);
  const uint32_t primera = (fisica & 0x1FFFFFFFu) >> 12;
  const uint32_t ultima = std::min<uint32_t>(((fisica & 0x1FFFFFFFu) + bytes - 1) >> 12, kPaginas - 1);
  // Atomic max, not load-then-store: a concurrent MarcarVolatil (UINT32_MAX) must never be lowered back to an
  // epoch. compare_exchange_weak updates `viejo` on failure, so a MAX seen by the retry stops the loop.
  for (uint32_t p = primera; p <= ultima; ++p) {
    uint32_t viejo = g_marcas[p].load(std::memory_order_relaxed);
    while (viejo < epoca &&
           !g_marcas[p].compare_exchange_weak(viejo, epoca, std::memory_order_release,
                                              std::memory_order_relaxed)) {
    }
  }
  for (uint32_t r = primera >> 4; r <= ultima >> 4; ++r) {
    uint32_t viejo = g_regiones[r].load(std::memory_order_relaxed);
    while (viejo < epoca &&
           !g_regiones[r].compare_exchange_weak(viejo, epoca, std::memory_order_release,
                                                std::memory_order_relaxed)) {
    }
  }
}

void MarcarVolatil(uint32_t fisica, uint32_t bytes) {
  if (bytes == 0) {
    return;
  }
  // Whole 64 KB regions, not only the range's pages: a writer we do not stamp fills a buffer in pieces, and the
  // other ranges of that buffer would each be served stale until the guard caught them too (mw2nx measured 28
  // misses in ~10 regions that way). Once volatile, the range is copied every draw for the rest of the run.
  const uint32_t primera = ((fisica & 0x1FFFFFFFu) >> 12) & ~15u;
  const uint32_t ultima =
      std::min<uint32_t>((((fisica & 0x1FFFFFFFu) + bytes - 1) >> 12) | 15u, kPaginas - 1);
  for (uint32_t p = primera; p <= ultima; ++p) {
    g_marcas[p].store(UINT32_MAX, std::memory_order_release);
  }
  for (uint32_t r = primera >> 4; r <= ultima >> 4; ++r) {
    g_regiones[r].store(UINT32_MAX, std::memory_order_release);
  }
}

void SiguienteEpoca() { g_epoca.fetch_add(1, std::memory_order_relaxed); }

void Activar(bool activo) { g_activo.store(activo, std::memory_order_relaxed); }

}  // namespace cod2::paginas
