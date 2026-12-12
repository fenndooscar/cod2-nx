// cod2 - a compile-time store watch for a guest range. See cod2_vigilancia_escrituras.h.
//
// The store side is in the generated code: cod2_memoria_invitado.h redefines REX_STORE_U8/U16/U32/U64 when
// COD2_WATCH_STORES is defined, and calls cod2::vigilancia::VigilarAlmacen(). This file holds the range and the
// 1024-bit map of the slices already reported, reads the two cvars, and writes the one log line per slice.
//
// The cvars are registered by hand rather than with REXCVAR_DEFINE_UINT32: their setter is where the range is
// applied, so cod2.toml, the environment and the console all reconfigure the watch at the moment the value is set.
// A change callback would not do: rex::cvar::LoadConfig applies the config file through the flag's setter and does
// not run callbacks (sdk/src/core/cvar.cpp, ApplyFromSource vs SetFlagFromSource), and this SDK never calls
// FinalizeInit(), so there is no later "cvars are ready" event to wait for.

#include "cod2_vigilancia_escrituras.h"

#include <charconv>
#include <cstdint>
#include <string>
#include <string_view>

#include <rex/cvar.h>
#include <rex/logging.h>

#include "cod2_paginas_escritura.h"

namespace {

// The two values as the cvars hold them. Written by the setters at the bottom of this file, which run from
// cod2.toml, the environment (`REX_COD2_NATIVO_VIGILAR_KB=...`) and the console; each call re-reads both.
uint32_t g_base = 0;
uint32_t g_kb = 0;

}  // namespace

namespace cod2::vigilancia {

std::atomic<uint32_t> g_estado{kSinConfigurar};
std::atomic<uint32_t> g_fisica{0};
std::atomic<uint32_t> g_bytes{0};
std::atomic<uint32_t> g_region{0};
std::atomic<uint32_t> g_mapa[kRegiones / 32] = {};

void Configurar() {
  // Off first: a store on another thread that is already inside Vigilar reads a consistent "nothing to do" state
  // while the fields below change. The bitmap is cleared before the watch is armed again.
  g_estado.store(kApagado, std::memory_order_release);

  const uint32_t invitado = g_base;
  uint64_t bytes = uint64_t(g_kb) * 1024u;
  const uint32_t fisica = paginas::FisicaDeInvitado(invitado);
  if (bytes == 0) {
    return;
  }
#if !defined(COD2_WATCH_STORES)
  REXLOG_WARN("[nativo] vigilancia de escrituras: cod2_nativo_vigilar_kb is set but this build was configured "
              "without COD2_WATCH_STORES; the generated code's stores are not instrumented");
  return;
#endif
  if (fisica >= kFinFisica) {
    REXLOG_WARN("[nativo] vigilancia de escrituras: base {:08X} is outside the 512 MB of guest physical memory; "
                "the watch stays off",
                invitado);
    return;
  }
  if (fisica + bytes > kFinFisica) {
    REXLOG_WARN("[nativo] vigilancia de escrituras: the range at {:08X} ({} KB) runs past the 512 MB of guest "
                "physical memory; watching only up to the end",
                invitado, bytes / 1024u);
    bytes = kFinFisica - fisica;
  }
  for (std::atomic<uint32_t>& palabra : g_mapa) {
    palabra.store(0, std::memory_order_relaxed);
  }
  // Equal slices, at least one byte: a 64 MB range gets 64 KB slices, the same granularity as the write stamps.
  const uint32_t region = uint32_t((bytes + kRegiones - 1) / kRegiones);
  const uint32_t regiones = uint32_t((bytes + region - 1) / region);
  g_fisica.store(fisica, std::memory_order_relaxed);
  g_bytes.store(uint32_t(bytes), std::memory_order_relaxed);
  g_region.store(region, std::memory_order_relaxed);
  g_estado.store(kActivo, std::memory_order_release);
  REXLOG_INFO("[nativo] vigilancia de escrituras: {:08X} (guest {:08X}), {} KB in {} regions of {} bytes; the "
              "first store into each region is logged",
              fisica, invitado, bytes / 1024u, regiones, region);
}

void Vigilar(uint32_t invitado, uint32_t bytes, uint32_t lr) {
  if (g_estado.load(std::memory_order_acquire) == kSinConfigurar) {
    Configurar();
  }
  if (g_estado.load(std::memory_order_relaxed) != kActivo) {
    return;
  }
  const uint32_t fisica = paginas::FisicaDeInvitado(invitado);
  const uint32_t base = g_fisica.load(std::memory_order_relaxed);
  const uint32_t largura = g_bytes.load(std::memory_order_relaxed);
  const uint32_t region = g_region.load(std::memory_order_relaxed);
  if (region == 0 || fisica < base || fisica - base >= largura) {
    return;
  }
  const uint32_t indice = (fisica - base) / region;
  if (indice >= kRegiones) {
    return;
  }
  const uint32_t mascara = 1u << (indice & 31);
  const uint32_t visto = g_mapa[indice >> 5].fetch_or(mascara, std::memory_order_acq_rel);
  if (visto & mascara) {
    return;  // this region's first store was already reported
  }
  const auto pc = reinterpret_cast<uintptr_t>(__builtin_return_address(0));
  REXLOG_INFO("[nativo] vigilancia de escrituras: {:08X} (guest {:08X}) {} bytes from pc {:#x} lr {:08X} "
              "[region {} of {:08X}]",
              fisica, invitado, bytes, pc, lr, indice, base + indice * region);
}

}  // namespace cod2::vigilancia

namespace {

bool LeerUint32(std::string_view texto, uint32_t& fuera) {
  const auto [fin, error] = std::from_chars(texto.data(), texto.data() + texto.size(), fuera);
  return error == std::errc() && fin == texto.data() + texto.size();
}

rex::cvar::FlagRegistrar g_cvar_base({
    "cod2_nativo_vigilar_base",
    rex::cvar::FlagType::Uint32,
    "COD2",
    "Diagnostic build (COD2_WATCH_STORES): guest address of the range whose first stores are logged (decimal; the "
    "cache guard's warning prints it as physical)",
    [](std::string_view valor) {
      uint32_t leido = 0;
      if (!LeerUint32(valor, leido)) {
        return false;
      }
      g_base = leido;
      cod2::vigilancia::Configurar();
      return true;
    },
    []() { return std::to_string(g_base); },
    [](std::string_view) {},
    rex::cvar::Lifecycle::kHotReload,
    {},
    "0",
    false});

rex::cvar::FlagRegistrar g_cvar_kb({
    "cod2_nativo_vigilar_kb",
    rex::cvar::FlagType::Uint32,
    "COD2",
    "Diagnostic build (COD2_WATCH_STORES): size in KB of the range watched by cod2_nativo_vigilar_base (0 = off)",
    [](std::string_view valor) {
      uint32_t leido = 0;
      if (!LeerUint32(valor, leido)) {
        return false;
      }
      g_kb = leido;
      cod2::vigilancia::Configurar();
      return true;
    },
    []() { return std::to_string(g_kb); },
    [](std::string_view) {},
    rex::cvar::Lifecycle::kHotReload,
    {},
    "0",
    false});

}  // namespace
