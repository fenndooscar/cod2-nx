// cod2 - plain guest loads and stores, and the compiler barriers that keep them ordered.
//
// Adapted from mw2nx's mw2mp/src/mw2mp_guest_memory.h (GPL-3.0); see THIRD_PARTY_NOTICES.md.
//
// WHAT THIS CHANGES
// The code generator writes every guest load and store as a volatile access
// (sdk/resources/templates/codegen/pch_h.inja, REX_LOAD_* / REX_STORE_*). That keeps the accesses
// in program order and stops the compiler from dropping any of them: the game reloads the same
// float constants and fields over and over, and each reload stays a load, a byte swap and often a
// conversion. With COD2_GUEST_MEMORY_PLAIN the generated code reaches guest memory through ordinary
// accesses of may_alias types instead, so the compiler may merge, reorder and drop them inside one
// straight-line block. On MW2 a typical generated file came out 8 % smaller, 156 of its 207
// functions shorter (mw2nx/mw2mp/src/mw2mp_guest_memory.h); bo2 measured +5.8 % on the console.
//
// WHAT STILL ORDERS THEM
// The guest relies on two things volatile also gave:
//   - a loop that spins on a flag must read it again on every pass;
//   - stores must not cross a sync/lwsync/eieio/isync.
// REX_GUEST_BARRIER() is a compiler barrier on all of guest memory. tools/barreras_invitado.py
// places it after every label (every branch target, so every loop's back edge lands on one) and
// after every ordering instruction, which the code generator emits as a comment only. Between two
// barriers the compiler may reorder one straight-line block; another thread cannot tell that from a
// different interleaving. MMIO (REX_MM_*), the lwarx reservation load and the stwcx compare-and-swap
// are not changed.
//
// The barrier operand is an object as large as the guest window (4 GB plus the 0xE0000000 view's
// page offset), not "memory": ctx is a __restrict parameter, and a plain memory clobber would push
// the PPCContext fields the compiler keeps in host registers out to memory and back at every label.
//
// OFF WITHOUT A REBUILD
// COD2_GUEST_MEMORY_PLAIN=OFF at configure time (tools/build.ps1 passes ON by default; set the
// environment variable COD2_GUEST_MEMORY_PLAIN=0 for one build). The barrier lines stay in the
// generated code and become empty, so the recompiled code is what the generator wrote.

#pragma once

#if defined(COD2_GUEST_MEMORY_PLAIN)

typedef struct {
  unsigned char bytes[0x100001000ull];
} cod2_guest_all;
#define REX_GUEST_BARRIER() __asm__ __volatile__("" : "+m"(*(cod2_guest_all*)base))

typedef u8 __attribute__((may_alias)) cod2_guest_u8;
typedef u16 __attribute__((may_alias)) cod2_guest_u16;
typedef u32 __attribute__((may_alias)) cod2_guest_u32;
typedef u64 __attribute__((may_alias)) cod2_guest_u64;

#undef REX_LOAD_U8
#undef REX_LOAD_U16
#undef REX_LOAD_U32
#undef REX_LOAD_U64
#undef REX_STORE_U8
#undef REX_STORE_U16
#undef REX_STORE_U32
#undef REX_STORE_U64
#define REX_LOAD_U8(x) (*(cod2_guest_u8*)(base + (u32)(x) + REX_PHYS_HOST_OFFSET(x)))
#define REX_LOAD_U16(x) __builtin_bswap16(*(cod2_guest_u16*)(base + (u32)(x) + REX_PHYS_HOST_OFFSET(x)))
#define REX_LOAD_U32(x) __builtin_bswap32(*(cod2_guest_u32*)(base + (u32)(x) + REX_PHYS_HOST_OFFSET(x)))
#define REX_LOAD_U64(x) __builtin_bswap64(*(cod2_guest_u64*)(base + (u32)(x) + REX_PHYS_HOST_OFFSET(x)))
#define REX_STORE_U8(x, y) (*(cod2_guest_u8*)(base + (u32)(x) + REX_PHYS_HOST_OFFSET(x)) = (y))
#define REX_STORE_U16(x, y) \
  (*(cod2_guest_u16*)(base + (u32)(x) + REX_PHYS_HOST_OFFSET(x)) = __builtin_bswap16(y))
#define REX_STORE_U32(x, y) \
  (*(cod2_guest_u32*)(base + (u32)(x) + REX_PHYS_HOST_OFFSET(x)) = __builtin_bswap32(y))
#define REX_STORE_U64(x, y) \
  (*(cod2_guest_u64*)(base + (u32)(x) + REX_PHYS_HOST_OFFSET(x)) = __builtin_bswap64(y))

#else

#define REX_GUEST_BARRIER() ((void)0)

#endif

// Diagnostic (CMake COD2_WATCH_STORES, OFF by default; never in a release): every guest store also checks whether
// it lands in a watched range of physical memory and, for the first store into each of the range's 1024 slices,
// logs the guest address, the size, ctx.lr and the host return address of the generated function. This is how the
// writer behind cache_geometria's "cambio sin marca de escritura" warning is found: the stamps do not see plain
// guest stores, and these are exactly those stores. The range comes from the cvars
// cod2_nativo_vigilar_base / cod2_nativo_vigilar_kb; see src/cod2_vigilancia_escrituras.h for how to use it, what
// it does not cover (16-byte VMX stvx, which shares REX_RAW_ADDR with the vector loads) and how to turn it off.
// The stores stay volatile, so the diagnostic build does not merge them.
#if defined(COD2_WATCH_STORES)
#include "cod2_vigilancia_escrituras.h"

#undef REX_STORE_U8
#undef REX_STORE_U16
#undef REX_STORE_U32
#undef REX_STORE_U64
#define REX_STORE_U8(x, y)                                                                        \
  ({                                                                                              \
    u32 cod2_dir_vigilada = (u32)(x);                                                             \
    ::cod2::vigilancia::VigilarAlmacen(cod2_dir_vigilada, 1, (u32)ctx.lr);                        \
    *(volatile u8*)(base + cod2_dir_vigilada + REX_PHYS_HOST_OFFSET(cod2_dir_vigilada)) = (y);    \
  })
#define REX_STORE_U16(x, y)                                                                             \
  ({                                                                                                    \
    u32 cod2_dir_vigilada = (u32)(x);                                                                   \
    ::cod2::vigilancia::VigilarAlmacen(cod2_dir_vigilada, 2, (u32)ctx.lr);                              \
    *(volatile u16*)(base + cod2_dir_vigilada + REX_PHYS_HOST_OFFSET(cod2_dir_vigilada)) =              \
        __builtin_bswap16(y);                                                                           \
  })
#define REX_STORE_U32(x, y)                                                                             \
  ({                                                                                                    \
    u32 cod2_dir_vigilada = (u32)(x);                                                                   \
    ::cod2::vigilancia::VigilarAlmacen(cod2_dir_vigilada, 4, (u32)ctx.lr);                              \
    *(volatile u32*)(base + cod2_dir_vigilada + REX_PHYS_HOST_OFFSET(cod2_dir_vigilada)) =              \
        __builtin_bswap32(y);                                                                           \
  })
#define REX_STORE_U64(x, y)                                                                             \
  ({                                                                                                    \
    u32 cod2_dir_vigilada = (u32)(x);                                                                   \
    ::cod2::vigilancia::VigilarAlmacen(cod2_dir_vigilada, 8, (u32)ctx.lr);                              \
    *(volatile u64*)(base + cod2_dir_vigilada + REX_PHYS_HOST_OFFSET(cod2_dir_vigilada)) =              \
        __builtin_bswap64(y);                                                                           \
  })
#endif
