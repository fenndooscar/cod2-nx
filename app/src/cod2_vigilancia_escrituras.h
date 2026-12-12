// cod2 - a compile-time store watch: which generated-code store first touches each slice of a watched guest range.
//
// The failure this exists for
//     CacheGeometria (cod2_nativo_dibujos.cpp) keeps a persistent GPU copy of a vertex or index range while no page
//     of its guest source was written since the copy, and warns
//         [nativo] cache de geometria: <physical> (<bytes>) cambio sin marca de escritura
//     when a re-read of the bytes shows they changed anyway. The warning names the range but not the writer: the
//     write stamps only see the game's memmove/memset (cod2_crt_nativo.cpp) and native code, so a plain guest store
//     leaves no trace. ReXGlue's generated code writes every guest store as REX_STORE_U8/U16/U32/U64
//     (sdk/resources/templates/codegen/pch_h.inja); the reason the stamps miss a writer is exactly that those
//     stores reach memory without passing through anything the port can see.
//
// What this does instead
//     With COD2_WATCH_STORES (CMake option, OFF by default; never in a release) cod2_memoria_invitado.h wraps those
//     four macros so every guest store also checks whether it lands in one watched range, and the first store that
//     touches each of the range's 1024 slices is logged once, with the guest address, the store's size, the guest's
//     ctx.lr and the host return address of the generated function. That is the writer the cache guard was missing:
//     its physical address in the warning is the base of the range to watch, and the log names the instruction and
//     the caller.
//
// How to use it
//     Configure with -DCOD2_WATCH_STORES=ON, start the game and set the range from the console (or cod2.toml):
//       cod2_nativo_vigilar_base = <guest address of the range; the console takes decimal, cod2.toml 0x...>
//       cod2_nativo_vigilar_kb   = <size of the range in KB; 0 = off>
//     The two cvars may also be set at runtime (console): a change re-reads both and clears the bitmap. The first
//     store after that configures the watch if nobody called Configurar() yet, so a cod2.toml range works without
//     wiring anything. The range is split into 1024 equal slices (one 64 KB slice for a 64 MB range) and each slice
//     logs its first writer once.
//
// What is not covered
//     - VMX stores and the reservation store. The generated `stvx` writes through REX_RAW_ADDR, the same macro
//       `lvx`, `lwarx` and `stwcx` read/write through (sdk/src/codegen/builders/memory.cpp, builders/helpers.h), so
//       wrapping it would report loads as stores. `stvebx/stvehx/stvewx` and `stvlx/stvrx` go through REX_STORE_U*,
//       so only the 16-byte `stvx` and `stwcx` are missed. Native code and the guest's own CRT writes do not go
//       through the macros at all: those are already seen by the write stamps.
//
// Off without a rebuild
//     The option OFF removes the block from the generated code's precompiled header entirely. With the option ON,
//     cod2_nativo_vigilar_kb = 0 (the default) leaves one atomic load on each guest store and nothing else; the
//     bitmap is not read and nothing is logged. The watch writes no guest memory and changes no result: the stores
//     stay volatile (as the generator wrote them), so they are not merged.

#pragma once

#include <atomic>
#include <cstdint>

namespace cod2::vigilancia {

// One bit per slice of the watched range. A range of R bytes therefore has slices of ceil(R / kRegiones) bytes.
inline constexpr uint32_t kRegiones = 1024;

// 512 MB of guest physical memory, as cod2_paginas_escritura.h counts it.
inline constexpr uint32_t kFinFisica = 0x20000000u;

// g_estado: nothing read yet (the first store configures), off, or watching.
inline constexpr uint32_t kSinConfigurar = 0;
inline constexpr uint32_t kApagado = 1;
inline constexpr uint32_t kActivo = 2;

extern std::atomic<uint32_t> g_estado;
extern std::atomic<uint32_t> g_fisica;  // first physical byte of the watched range
extern std::atomic<uint32_t> g_bytes;   // length in bytes; 0 = off
extern std::atomic<uint32_t> g_region;  // bytes per slice
extern std::atomic<uint32_t> g_mapa[kRegiones / 32];

// Read the two cvars, recompute the range and clear the bitmap. Safe to call at any time; the store watch calls it
// once on its own if nobody has (see VigilarAlmacen), and the console's changes call it again.
void Configurar();

// One write of `bytes` at guest address `invitado` (a physical address is also accepted). On the first write to each
// slice of the watched range it logs that writer once: guest address, physical address, size, ctx.lr if the caller
// has it, and the host return address of the caller of this function. Out of line on purpose: the return address
// then names the generated function (or the native caller), and the store path stays one call.
[[gnu::noinline]] void Vigilar(uint32_t invitado, uint32_t bytes, uint32_t lr = 0);

// What the wrapped REX_STORE_* macros call. One relaxed atomic load when the watch is off; always_inline keeps the
// call to Vigilar in the generated function, so its __builtin_return_address(0) is the store's own code.
[[gnu::always_inline]] inline void VigilarAlmacen(uint32_t invitado, uint32_t bytes, uint32_t lr) {
  if (g_estado.load(std::memory_order_relaxed) != kApagado) {
    Vigilar(invitado, bytes, lr);
  }
}

}  // namespace cod2::vigilancia
