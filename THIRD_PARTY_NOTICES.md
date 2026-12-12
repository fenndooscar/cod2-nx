# Third-party notices

COD2-NX is built on the work of other projects. Their licenses apply to their code and to the parts of this
repository derived from it.

## Projects this port is derived from

| Project | Used for | License |
|---|---|---|
| [NFSMW Recompiled](https://github.com/madelrandel-blip/NFSMW-Recompiled) by madelrandel-blip | The recompilation project the fork descends from: the shape of `app/` (hooks, configuration, codegen setup) and tools. It recompiles Need for Speed: Most Wanted, **not** this game; there is no Call of Duty 2 recompilation project by the same author | GPL-3.0 |
| [ReXGlue SDK](https://github.com/rexglue/rexglue-sdk) by Tom Clay, with portions from [Xenia](https://xenia.jp) (Ben Vanik and the Xenia contributors) | `sdk/`: code generator, Xbox 360 kernel and runtime, GPU command processing | BSD-3-Clause (`sdk/LICENSE`) |
| [XenosRecomp](https://github.com/hedge-dev/XenosRecomp) by hedge-dev and contributors | `shaders/XenosRecomp`: Xenos microcode to HLSL translator | MIT (`shaders/LICENSE.md`) |
| [mesa-switch](https://github.com/danfromtico/mesa-switch) by danfromtico, on top of [Mesa](https://mesa3d.org) | The Vulkan driver (NVK) and shader compiler (NAK) for Horizon, linked into the NRO; `mesa/` holds the changes | MIT (Mesa's licenses per file) |

The Horizon (Switch) layer added to `sdk/` is under the SDK's BSD-3-Clause license, and the changes in `shaders/`
and `mesa/` under the licenses of those projects (MIT), so they can be reused by other ports. The rest of this
repository is GPL-3.0 (`LICENSE`).

## Code adapted from mw2nx

[mw2nx](https://github.com/kyokoxdev/mw2nx) by kyokoxdev is a sibling port of Call of Duty: Modern Warfare 2 with the
same SDK and build shape. It is GPL-3.0, the same license as this repository. These files are adapted from it:

| File here | Adapted from | What changed |
|---|---|---|
| [`app/src/cod2_memoria_invitado.h`](app/src/cod2_memoria_invitado.h) | `mw2mp/src/mw2mp_guest_memory.h` | The `COD2_GUEST_MEMORY_PLAIN` name and CMake wiring, CoD2's own measurements and comments, and the smaller header this repo needs (no Campaign/Multiplayer split) |
| [`tools/barreras_invitado.py`](tools/barreras_invitado.py) | `tools/guest_barriers.py` | The repository's tool naming, a `--check` mode used by `tools/build.ps1`, and CoD2's file names (`cod2_recomp.*.cpp`) |
| [`app/src/cod2_paginas_escritura.h`](app/src/cod2_paginas_escritura.h), [`app/src/cod2_paginas_escritura.cpp`](app/src/cod2_paginas_escritura.cpp) | `mw2mp/src/mw2mp_page_writes.h`, `mw2mp/src/mw2mp_page_writes.cpp` | CoD2's namespace, guest-to-physical helper and comments; the 512 MB / 4 KB page and 64 KB region layout is the same design |
| `CacheGeometria` in [`app/src/cod2_nativo_dibujos.cpp`](app/src/cod2_nativo_dibujos.cpp) | `mw2mp/src/native/render/mw2mp_native_draws.cpp` (the vertex and index caches by writes) | A smaller version for this renderer: two pools, direct-mapped tables, a sampled guard, and the deferred sky's pin; no GPU skinning or in-place path |
| [`tools/setjmp_locales.py`](tools/setjmp_locales.py) | `tools/setjmp_locals.py` | CoD2's setjmp saves r14-r31, f14-f31 and cr0-cr7 (no VMX, ctr or xer); the `ctx.`-aware model, `--verify`/`--fix` and the self-test, with no MW2 addresses |

The `skip_msr = true` value in [`app/overrides.toml`](app/overrides.toml) follows the same setting in
`mw2mp/overrides.toml`, including the criterion for accepting a site (only `lwarx`/`ldarx` + `stwcx.`/`stdcx.` and
arithmetic inside, no calls or other stores). The flag itself is part of the ReXGlue SDK, not mw2nx code.

## NPDM values from nx-hbloader

[`tools/switch/forwarder/cod2_forwarder.npdm.json`](tools/switch/forwarder/cod2_forwarder.npdm.json) copies the
kernel-capability values of nx-hbloader's `hbl.json` (Switchbrew, ISC licence,
<https://github.com/switchbrew/nx-hbloader>): CPU ids 0-3, priorities 28..59, 39-bit address space and
`application_type` 1. No nx-hbloader source or binary is included; the forwarder documentation says where the loader
itself comes from.

## Libraries

Libraries used by the SDK, the NRO and the code generator, fetched from the submodules of ReXGlue SDK v0.10.0
(`tools/fetch_thirdparty.py`):

| Library | License |
|---|---|
| [FFmpeg](https://ffmpeg.org) (libavcodec, libavutil: the WMV3 decoder for the cutscenes), from `wmarti/FFmpeg` at `0604b464c7cb` | LGPL-2.1-or-later (configured without GPL parts) |
| [libmspack](https://www.cabextract.org.uk/libmspack/) by Stuart Caie (LZX decompression) | LGPL-2.1 |
| [glslang](https://github.com/KhronosGroup/glslang) | BSD-3-Clause and others (see its LICENSE.txt) |
| [SPIRV-Tools](https://github.com/KhronosGroup/SPIRV-Tools) | Apache-2.0 |
| [SPIRV-Headers](https://github.com/KhronosGroup/SPIRV-Headers), [Vulkan-Headers](https://github.com/KhronosGroup/Vulkan-Headers) | MIT, Apache-2.0 |
| [Vulkan Memory Allocator](https://github.com/GPUOpen-LibrariesAndSDKs/VulkanMemoryAllocator) | MIT |
| [fmt](https://github.com/fmtlib/fmt), [spdlog](https://github.com/gabime/spdlog) | MIT |
| [xxHash](https://github.com/Cyan4973/xxHash) | BSD-2-Clause |
| [SIMDe](https://github.com/simd-everywhere/simde) | MIT |
| [toml++](https://github.com/marzer/tomlplusplus) | MIT |
| [Dear ImGui](https://github.com/ocornut/imgui) | MIT |
| [o1heap](https://github.com/pavel-kirienko/o1heap) | MIT |
| [utfcpp](https://github.com/nemtrif/utfcpp) | BSL-1.0 |
| [CLI11](https://github.com/CLIUtils/CLI11) | BSD-3-Clause |
| AES-128 by LuoPeng (`thirdparty/aes_128`) | MIT |
| [libnx](https://github.com/switchbrew/libnx) and the devkitA64 runtime (newlib, libstdc++) | ISC; newlib and GCC runtime licenses |

### FFmpeg and libmspack (LGPL)

This port modifies these files of the SDK's third-party tree; the modified copies are in `sdk/thirdparty`:

- `FFmpeg/libavcodec/fft_template.c` and `FFmpeg/libavcodec/mdct_template.c`
- `FFmpeg/config.h`, plus `FFmpeg/config_switch_aarch64.h`, `FFmpeg/config_cod2_wmv3.h` and `FFmpeg/config_cod2_bink.h`
  (all new): the configuration for AArch64 Horizon, for a build limited to the WMV3 decoder, and for the Bink decoder
  the game's own cutscenes need
- `ffmpeg-overlay/codec_list.c`: registers the WMV3 and Bink decoders
- `CMakeLists.txt`: builds the libraries for the Switch

The rest of FFmpeg and libmspack is the unmodified upstream source at the commits pinned by ReXGlue SDK v0.10.0.
Everything needed to rebuild and relink the NRO with a modified version of either library is in this repository and
in [docs/building.md](docs/building.md).

## Installer page

The [installer page](https://github.com/fenndooscar/cod2-nx-installer) runs WebAssembly builds of the shader translator
and packer from `shaders/`, libmspack (LZX), and [DirectXShaderCompiler](https://github.com/microsoft/DirectXShaderCompiler)
v2025.1 (University of Illinois/NCSA Open Source License, with LLVM's license terms). Its own notices are in that
repository.

## Trademarks

Call of Duty and Call of Duty 2 are trademarks of Activision Publishing, Inc. Nintendo Switch is a trademark of
Nintendo. Xbox 360 is a trademark of Microsoft. This project is not affiliated with or endorsed by any of them.
