// cod2 - native dirty-register emission and a checked PM4 marker for CoD2's D3D.
//
// DERIVATION: sub_820B8A78 walks r4's 64-bit dirty mask, starting at register r5 and data r6.
// It writes a type-0 packet for each run of set bits through the cursor at [r3], bounded by [r3+4].
// It is called by sub_820BA098, sub_820BAC28 and sub_820BA2B8; the six-word fetch emitter
// sub_820B8B38 stays unchanged.
// WHAT: copy complete runs without byte-swapping twice. Ring-full, zero masks and crossing views retain
// the original. The first 2048 eligible calls, then one in 4096, compare the planned bytes and cursor
// against the actual guest emitter before the native path is trusted. A difference disables it.
//
// For fragmented runs in side-effect-free register groups, one composite marker replaces the packets.
// Marker check mode follows the original packets; the ring compares their resulting registers. Apply
// mode starts only after 2048 successful ring checks and continues checking one in 4096 markers.
// No draw is skipped or reordered. OFF: cod2_d3d_registros_nativo=false; marker only: cod2_d3d_marcador=false.
// CHECK: python tools/comprobar_d3d_registros.py (actual CoD2 emitter, random masks and boundary cases).

#include "cod2_nativo_ganchos.h"

#include <rex/cvar.h>
#include <rex/hook.h>
#include <rex/logging.h>
#include <rex/platform.h>

#include <array>
#include <atomic>
#include <bit>
#include <cstdint>
#include <cstring>

REXCVAR_DEFINE_BOOL(cod2_d3d_registros_nativo, true, "COD2",
                    "Checked native emitter of CoD2 dirty-register runs (sub_820B8A78)")
    .lifecycle(rex::cvar::Lifecycle::kInitOnly);
REXCVAR_DEFINE_BOOL(cod2_d3d_marcador, true, "COD2",
                    "Batch fragmented CoD2 register runs into a PM4 marker after runtime equivalence checks")
    .lifecycle(rex::cvar::Lifecycle::kInitOnly);

namespace {
constexpr uint64_t kComprobar = 2048;
std::atomic<bool> g_consumidor{false}, g_fallo{false}, g_fallo_marcador{false};
std::atomic<uint64_t> g_comprobadas{0}, g_marcadores_comprobados{0};
thread_local uint32_t g_secuencia = 0;

uint32_t Ajuste(uint32_t direccion) {
#if REX_PLATFORM_WIN32 || (REX_PLATFORM_MAC && REX_ARCH_ARM64)
  return direccion >= 0xE0000000u ? 0x1000u : 0u;
#else
  return 0;
#endif
}
uint8_t* Ptr(uint8_t* base, uint32_t direccion) {
  return base + uint64_t(direccion) + Ajuste(direccion);
}
uint32_t Leer(uint8_t* base, uint32_t direccion) {
  uint32_t valor;
  std::memcpy(&valor, Ptr(base, direccion), 4);
  return __builtin_bswap32(valor);
}
void Guardar(uint8_t* base, uint32_t direccion, uint32_t valor) {
  valor = __builtin_bswap32(valor);
  std::memcpy(Ptr(base, direccion), &valor, 4);
}

struct Tramo {
  uint32_t registro, cuenta, origen;
};
struct Volcado {
  std::array<Tramo, 32> tramos{};
  uint32_t cantidad = 0, palabras = 0, escritura = 0, limite = 0, ultimo_salto = 0;
  uint64_t registro_final = 0;
  bool marcador = true;
};

bool Preparar(uint8_t* base, const PPCContext& ctx, Volcado& v) {
  uint64_t mascara = ctx.r4.u64;
  if (!mascara) return false;
  v.escritura = Leer(base, ctx.r3.u32);
  v.limite = Leer(base, ctx.r3.u32 + 4);
  uint64_t origen = ctx.r6.u32, registro = ctx.r5.u64;
  do {
    const uint32_t salto = std::countl_zero(mascara);
    mascara <<= salto;
    const uint32_t cuenta = std::countl_zero(~mascara);
    origen += uint64_t(salto) * 4;
    registro += salto;
    if (origen + uint64_t(cuenta) * 4 > 0x100000000ull ||
        (uint32_t(origen) >> 28) != (uint32_t(origen + cuenta * 4 - 1) >> 28)) return false;
    v.tramos[v.cantidad++] = {uint32_t(registro), cuenta, uint32_t(origen)};
    v.palabras += 1 + cuenta;
    v.marcador &= cod2::nativo::TramoDeVolcado(uint32_t(registro), cuenta);
    v.ultimo_salto = salto;
    origen += uint64_t(cuenta) * 4;
    registro += cuenta;
    mascara = cuenta == 64 ? 0 : mascara << cuenta;
  } while (mascara);
  v.registro_final = registro;
  const uint64_t fin = uint64_t(v.escritura) + uint64_t(v.palabras) * 4;
  return fin <= v.limite && fin <= 0xffffffffull &&
         (v.escritura >> 28) == (uint32_t(fin) >> 28);
}

uint32_t Emitir(uint8_t* base, const Volcado& v, uint32_t escritura, uint32_t modo, uint32_t secuencia) {
  if (modo) {
    Guardar(base, escritura + 4, 0xC0001000u | ((v.palabras + 1) << 16));
    Guardar(base, escritura + 8, cod2::nativo::kMarcadorMagia | modo);
    Guardar(base, escritura + 12, secuencia);
    escritura += 12;
  }
  for (uint32_t i = 0; i < v.cantidad; ++i) {
    const Tramo& t = v.tramos[i];
    Guardar(base, escritura + 4, ((modo ? t.cuenta : t.cuenta - 1) << 16) | t.registro);
    std::memmove(Ptr(base, escritura + 8), Ptr(base, t.origen), t.cuenta * 4);
    escritura += (1 + t.cuenta) * 4;
  }
  return escritura;
}
}  // namespace

namespace cod2::nativo {
void ActivarConsumidorMarcadores(bool activo) {
  g_consumidor.store(activo, std::memory_order_release);
}
void AnotarComprobacionMarcador(bool igual, uint32_t secuencia, uint32_t registro,
                                uint32_t en_registros, uint32_t en_marcador) {
  if (!igual) {
    if (!g_fallo_marcador.exchange(true)) {
      REXLOG_ERROR("[d3d_registros] marker disabled: sequence {}, register {:04X}, ring {:08X}, marker {:08X}",
                   secuencia, registro, en_registros, en_marcador);
    }
  } else {
    const uint64_t n = g_marcadores_comprobados.fetch_add(1, std::memory_order_relaxed) + 1;
    if (n == kComprobar) REXLOG_INFO("[d3d_registros] {} marker checks equal; apply mode enabled", n);
  }
}
}  // namespace cod2::nativo

REX_EXTERN(__imp__sub_820B8A78);
REX_HOOK_RAW(sub_820B8A78) {
  static const bool activo = REXCVAR_GET(cod2_d3d_registros_nativo);
  static const bool marcador_activo = REXCVAR_GET(cod2_d3d_marcador);
  Volcado v;
  if (!activo || g_fallo.load(std::memory_order_relaxed) ||
      !Preparar(base, ctx, v)) {
    __imp__sub_820B8A78(ctx, base);
    return;
  }
  const uint32_t dispositivo = ctx.r3.u32;
  const uint32_t secuencia = ++g_secuencia;
  const bool comprobar = g_comprobadas.load(std::memory_order_relaxed) < kComprobar || (secuencia & 4095) == 0;
  const bool marcador = v.cantidad >= 2 && v.marcador && marcador_activo &&
                        g_consumidor.load(std::memory_order_acquire) && !g_fallo_marcador.load(std::memory_order_relaxed);
  const uint64_t fin_aplicar = uint64_t(v.escritura) + uint64_t(v.palabras + 3) * 4;
  const bool aplicar = marcador && !comprobar &&
                       g_marcadores_comprobados.load(std::memory_order_relaxed) >= kComprobar &&
                       fin_aplicar <= v.limite && (v.escritura >> 28) == (uint32_t(fin_aplicar) >> 28);
  uint32_t escritura;
  if (comprobar) {
    // At most 64 values + 32 run headers. Snapshot before the guest emitter can modify any state.
    std::array<uint32_t, 96> esperado{};
    uint32_t k = 0;
    for (uint32_t i = 0; i < v.cantidad; ++i) {
      const Tramo& t = v.tramos[i];
      esperado[k++] = __builtin_bswap32(((t.cuenta - 1) << 16) | t.registro);
      std::memcpy(esperado.data() + k, Ptr(base, t.origen), t.cuenta * 4);
      k += t.cuenta;
    }
    __imp__sub_820B8A78(ctx, base);
    escritura = Leer(base, dispositivo);
    if (escritura != v.escritura + v.palabras * 4 ||
        std::memcmp(esperado.data(), Ptr(base, v.escritura + 4), v.palabras * 4)) {
      g_fallo.store(true, std::memory_order_relaxed);
      REXLOG_ERROR("[d3d_registros] native emitter disabled: guest packet/cursor mismatch, sequence {}", secuencia);
      return;
    }
    const uint64_t n = g_comprobadas.fetch_add(1, std::memory_order_relaxed) + 1;
    if (n == kComprobar) REXLOG_INFO("[d3d_registros] {} guest packet/cursor checks equal; native emitter enabled", n);
  } else {
    escritura = Emitir(base, v, v.escritura, aplicar ? cod2::nativo::kMarcadorAplicar : 0, secuencia);
    ctx.r4.u64 = escritura;
    ctx.r5.u64 = v.registro_final;
    ctx.r8.u64 = v.ultimo_salto;
    ctx.r9.u64 = v.limite;
    ctx.r10.u64 = Leer(base, escritura);
    ctx.r11.u64 = 0;
    ctx.r12.u64 = uint32_t(ctx.lr);
    ctx.lr = ctx.r12.u64;
    ctx.xer.ca = 1;
    ctx.cr0.compare<int32_t>(0, 0, ctx.xer);
    ctx.cr6.compare<uint64_t>(0, 0, ctx.xer);
    Guardar(base, dispositivo, escritura);
  }
  if (!marcador || aplicar) return;
  const uint64_t fin = uint64_t(escritura) + uint64_t(v.palabras + 3) * 4;
  if (fin > v.limite || (escritura >> 28) != (uint32_t(fin) >> 28)) return;
  escritura = Emitir(base, v, escritura, cod2::nativo::kMarcadorComprobar, secuencia);
  Guardar(base, dispositivo, escritura);
  ctx.r4.u64 = escritura;
}
