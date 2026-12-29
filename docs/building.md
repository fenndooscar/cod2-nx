# Building the port yourself

## In short

Players do not need this page: the [installer page](https://fenndooscar.github.io/cod2-nx-installer/) makes the package
from their own copy of the game, with the released NROs. This page is for building the NRO (the Switch program) and
the shader library yourself, from the source code in this repository.

The steps, in order: get the missing libraries, extract the game, build the graphics driver, build the code
generator, translate the game to C++, build the NRO, build the shader library, and copy everything to the SD card.
Each step says what to do and why. If a word is new to you, it is in the [glossary](glossary.md).

Everything was first done on Windows 10/11 (64-bit). The scripts are PowerShell, bash (Git Bash or MSYS2) and Python.
The whole chain has since been run on macOS on Apple silicon too; see [On macOS](#on-macos) for the commands, which
replace the PowerShell scripts and the MSYS2 driver build.

## What you need

- [devkitPro](https://devkitpro.org/wiki/Getting_Started), with devkitA64 (the compiler for the Switch) and libnx (the
  Switch library). It installs to `C:/devkitPro`; if you put it somewhere else, set the `DEVKITPRO` environment
  variable to that folder. The installer also leaves `DEVKITPRO=/opt/devkitpro` in the machine environment, which is
  the path the MSYS2 shell uses and does not exist for a native Windows program; the toolchain file ignores it when it
  does not point at a real `libnx/switch.specs`, so the usual location works without you doing anything.
- CMake 3.25 or newer, Ninja, Git, and Python 3.10 or newer, all three on `PATH` (they are run by name).
- A C++ compiler for your PC, to build the code generator. Clang 20 or newer was used. **The LLVM installer does not
  add `C:\Program Files\LLVM\bin` to `PATH`**, so `clang` will not be found in a new shell until you add it by hand.
  This is the one thing people trip over first; the build stops with `CMAKE_C_COMPILER not set`.
- Your own copy of Call of Duty 2 for Xbox 360 (an ISO or the extracted files). Nothing from the game is in this
  repository, and nothing made from it may be added to it.
- About 16 GB of RAM. The translated game code is big, and the final optimization step ([LTO](glossary.md#lto)) alone
  takes about ten minutes.

Only if you need them:

- MSYS2 and Rust, to build the graphics driver yourself (see [mesa/README.md](../mesa/README.md)).
- The Vulkan SDK (for its DXC and spirv-val tools) and MinGW g++, to build the shader library on your PC instead of in
  the installer page.
- Emscripten, to rebuild the tools that the installer page runs in the browser (`shaders/wasm/`).

## On macOS

Verified on macOS (Apple silicon) with Apple clang 21, CMake 4.4, Ninja 1.13, devkitPro (devkitA64 16.1) in
`/opt/devkitpro`, Docker Desktop and the Vulkan SDK 1.4.363.1 in `~/VulkanSDK`. The steps are the same as below; only
the commands change. Python is `python3` there, so pass `PYTHON=python3` where a script runs Python.

```sh
python3 tools/fetch_thirdparty.py                                   # 1
python3 tools/fase1_extraer.py path/to/COD2.iso -o assets/game_root # 2
mesa/build_mesa_docker.sh                                           # 3, writes mesa/sdk
cmake -S sdk -B out/host -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++
cmake --build out/host --target rexglue                             # 4, writes sdk/out/mac-arm64/rexglue
PYTHON=python3 REXGLUE=sdk/out/mac-arm64/rexglue bash tools/codegen.sh app   # 5
tools/build_mac.sh                                                  # 6, app/out/sw8/cod2.nro
shaders/cod2_regenerar_biblioteca.sh                                # 7, app/out/sw8/cod2_shaders.nfsp
```

Step 3 does not use `build-unified.sh`, which only runs under MSYS2: `mesa/build_mesa_docker.sh` runs mesa-switch's
own Docker build (`build-switch.sh`) and then fixes two things that only show at the NRO link. Its header explains
both. Step 7 needs `MESA` pointing at the mesa-switch tree if it is not `mesa/mesa-switch`.

The SD card is copied by hand (step 8): the layout is the one below, with `COPYFILE_DISABLE=1` so macOS writes no
`._*` files next to each game file.

## 1. Get the missing libraries

**Why:** to keep the repository small, `sdk/thirdparty` only has the files this port changed. The rest comes from the
[ReXGlue](glossary.md#rexglue) version this port is based on (v0.10.0).

```sh
python tools/fetch_thirdparty.py
```

It downloads the rest, and it never overwrites a file that is already there, so the port's changes stay. Two things it
also does, both needed to make the tree buildable: it leaves a `.git` marker in each vendored library (the SDK's CMake
refuses to configure without one), and it replaces the symbolic links Git writes as small text files on Windows
(`libmspack`, `MoltenVK`) with real copies. On a first run it reports about 18,900 files copied; a second run reports
`0 files copied` and is harmless.

## 2. Extract the game

**Why:** the code generator needs the game's program, `default.xex`, and the port needs the game files.

```sh
python tools/fase1_extraer.py path/to/COD2.iso -o assets/game_root
```

This extracts the disc into `assets/game_root` ("fase1_extraer" means "phase 1: extract"). Git ignores the `assets/`
folder, so the game never ends up in the repository.

Call of Duty 2 for Xbox 360 is a single worldwide release (Title ID `415607D1`); the disc also carries a second
program, `default_mp.xex`, for multiplayer (Title ID `415607DA`), which is a different one and would need its own
build. The main folder, `app/`, points at `assets/game_root/default.xex` — the single-player program. The
[editions](editions.md) machinery came with the fork and is still set up for the many regional editions of Need for
Speed: Most Wanted; it has not been adapted yet.

## 3. Build the graphics driver

**Why:** the NRO carries its own Vulkan driver, [NVK](glossary.md#nvk), with this port's changes.

Follow [mesa/README.md](../mesa/README.md): build [mesa-switch](https://github.com/danfromtico/mesa-switch) at commit
`1a8c1a66d6f` with `mesa/mesa-switch-cod2.patch` applied. That page also lists what has to be installed first — the
MSYS2 **CLANG64** host tools, a native gcc, a Rust toolchain with the `aarch64-unknown-linux-gnu` target, and
`switch-libdrm_nouveau` built from source (devkitPro's package server refuses to serve it). None of them come with
devkitPro. The result is an SDK folder. The app needs its subfolder `opt/devkitpro/portlibs/switch`, which contains
`lib/libvulkan.a`.

Verified on this machine: the driver builds, stages, and `tools/build.ps1` links the NRO against it.

## 4. Build the code generator

**Why:** the code generator (`rexglue`) is the program that translates the game to C++. It runs on your PC, so you
build it with your PC's compiler, not with the Switch one.

```sh
cmake -S sdk -B out/host -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++
cmake --build out/host --target rexglue
```

`out/host` is only where CMake keeps its build records. The program itself is written next to the SDK's other
output, in `sdk/out/win-amd64/rexglue.exe` (the SDK puts its binaries under `out/<platform>`). That is the path the
next step needs.

This version has a change that makes the translated code faster: the Xbox 360 processor's registers live in normal C++
variables, shared by the pieces of a split function (`share_registers`, see [toolchain.md](toolchain.md)).

## 5. Translate the game to C++

```sh
REXGLUE=sdk/out/win-amd64/rexglue.exe tools/codegen.sh app
```

This does the following:

1. It runs the code generator with the settings in `app/cod2_manifest.toml`. The C++ goes to `app/generated/default`,
   which git ignores because it is made from the game.
2. It runs `tools/llamadas_directas.py` ("direct calls"). It turns calls between translated functions into direct C++
   calls, so that LTO can optimize across files.
3. It runs `tools/barreras_invitado.py` ("guest barriers"). It puts `REX_GUEST_BARRIER()` after every label and every
   ordering instruction. The line is empty unless the build enables plain guest loads and stores, and with them it is
   what keeps the translated code ordered (see [toolchain.md](toolchain.md#guest-memory-volatile-or-plain)).
4. It runs `tools/copia_literal.py` ("literal copy") when a source asks for the copies. It writes
   `app/src/copias_literales/`: exact copies of five game functions. The [guards](glossary.md#guard) of their native
   replacements compare against them (see [native-renderer.md](native-renderer.md)).

Then check the declarations, before building anything:

```sh
python tools/comprobar_huecos.py
```

Every address declared in `app/huecos.toml` has to have got a body in the generated C++. A declaration without one is
not a code generator error: it is registered in the function table anyway and surfaces much later, at link time, as
`lld-link: error: undefined symbol: sub_XXXXXXXX`, with nothing pointing at the TOML. The command exits 1 and names
the reason. The two reasons are a data block embedded in `.text` and an import thunk; both are handled by
`tools/huecos_excluir.txt`.

If a run dies with `Call to invalid or unregistered function at guest address 0x...`, that address is an entry point
the analysis never found. Add it to `app/huecos.toml` as a bare `"0xADDR" = { }` line and regenerate; `tools/huecos.py
--comprobar 0xADDR` says whether the address is a function start and which gap it falls in.

## 6. Build the NRO

From PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File tools\build.ps1 -MesaSdk C:\path\to\mesa-sdk\opt\devkitpro\portlibs\switch
```

Or by hand:

```sh
cmake -S app -B app/out/sw8 -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_TOOLCHAIN_FILE=$PWD/tools/switch/cmake/switch-devkitA64.cmake \
  -DREXSDK_DIR=$PWD/sdk \
  -DREXGLUE_SWITCH_NVK_SDK=/path/to/mesa-sdk/opt/devkitpro/portlibs/switch \
  -DCOD2_PGO= -DCOD2_GUEST_MEMORY_PLAIN=ON -DCOD2_BUILD_LAUNCHER=OFF
python tools/barreras_invitado.py --check
cmake --build app/out/sw8 -j 4
```

`tools/build.ps1` passes `-DCOD2_GUEST_MEMORY_PLAIN=ON` by default and runs the barrier check itself; set
`COD2_GUEST_MEMORY_PLAIN=0` in the environment for the volatile A/B (an explicit `-DCOD2_GUEST_MEMORY_PLAIN` on an
existing cache is overwritten on the next `build.ps1` run). Plain guest memory without the barrier lines is a data
race the guest cannot see, which is why the check is before the compile.

The toolchain file path has to be absolute: CMake reads a relative `CMAKE_TOOLCHAIN_FILE` from the build folder, not
from where you run the command. On Windows use `$PWD` from Git Bash, or the full path from PowerShell.

The result is `app/out/sw8/cod2.nro`. Rename it to `cod2-nx.nro` when you copy it to the SD card (step 8).

`cod2.nro` is not a ninja output: it is a POST_BUILD step of the `cod2` target, so `cmake --build` only regenerates it
when it relinks the ELF. If the ELF is already up to date and you deleted the NRO, `ninja` reports `no work to do`,
the build succeeds, and no NRO appears. `tools/build.ps1` handles this by removing the ELF when the NRO is missing, and
it fails with `the build left no app/out/sw8/cod2.nro` if the build still leaves none. If you build by hand and the NRO
is missing, delete `app/out/sw8/cod2` and build again. The script also checks CMake's actual exit code so an old NRO
cannot hide a failed compiler process. If `cmake` on PATH resolves to devkitPro's MSYS2 build, select the native Windows
one with `-CMake 'C:\Program Files\CMake\bin\cmake.exe'`.

[The build script](../tools/build.ps1) reconfigures on every invocation, so `-Pgo generar`, `-Pgo usar`, or the default
empty mode also takes effect with an existing cache. `-BuildDirectory app/out/sw8-pgo` selects a separate build folder;
its first build must compile that folder's dependencies too. Preserve a release NRO before instrumenting the default
folder, and restore empty PGO mode when returning to a normal build.

See [CoD2 optimization transfer](optimizing-cod2.md) for the checked D3D/CRT changes, runtime controls, and register
localization gates. Local correctness/build checks do not establish a console FPS improvement.

On Switch, uploads now prefer CPU-cached memory (`cod2_nativo_subida_memoria = 1`); the copy workers finish and the
written range is flushed before submission. Runs 015/016 measured roughly 3 GB/s cached writes versus 1.3 GB/s
uncached, plus 0.53 ms flushing 8 MB. Use `0` for the SDK's old choice or `2` for uncached when comparing console
frame times. This throughput result is not a measured FPS improvement. The later native run 018 measured
3143 MB/s cached versus 2994 MB/s uncached, plus 0.76 ms flushing 8 MiB; it does not reproduce the earlier twofold
throughput gap. Use a matched-scene console A/B run to choose the faster mode.

Do not add the logs' CPU copy time to `ns_trabajo_gpu` as potential frame-time savings: the latter is submission-to-
collection age, including queue residence, and jobs overlap. Runs 015/016 also do not establish inherited helper
thread pinning: libnx's pthread creation explicitly restores the process core mask. An accepted preferred core and
an immediate current-core reading are not evidence of a permanently restricted mask. Neither the affinity theory
nor the former texture-generation theory explains the movie's skipped shader draws.

Build options, in `app/CMakeLists.txt`:

| Option | Normally | What it does |
|---|---|---|
| `COD2_LTO` | ON | Optimizes the translated code and the app as a whole at the end of the build ([LTO](glossary.md#lto)). It uses 2 jobs (`-flto=2`), because more do not fit in 16 GB of RAM. |
| `COD2_PGO` | empty | `usar` ("use") builds with the recorded profile in `pgo/<edition>`; CoD2's is in `pgo/cod2/`. `generar` ("generate") builds a special NRO that records a new profile. Leave it empty for a normal build (see below). |
| `COD2_ORDEN_FUNCIONES` | ON | Puts the functions that run most at the start of the program (list in `app/orden_funciones.ld`), which makes them faster to fetch. It also makes the link write `cod2.map` next to the ELF, which is what `tools/comprobar_orden.py` reads to check that the list did something: the linker ignores an entry it cannot match, silently. |

The icon for the Homebrew Menu is not included. Put a 256x256 JPEG at `tools/switch/icono/cod2_icono.jpg`, or the
NRO gets libnx's default icon.

### The PGO profile

[PGO](glossary.md#pgo) uses a record of which code runs most. **`pgo/cod2/` holds the CoD2 profile recorded on
2026-10-25** (89 `.gcda`, 1.95 MB), and it stays ignored: `.gitignore` covers `pgo/*/*.gcda` and
`pgo/*/volcados.txt`, and the files must never be committed, because they are derived from the game. The profiles
that came with the fork were deleted and must never be restored: a GCC profile matches each function by a
fingerprint of its name, and every recompiled function is named after its guest address, so a profile recorded for
one game is worthless for another.

To record one:

1. Configure with `-DCOD2_PGO=generar` and build, or run:

   ```powershell
   & tools/build.ps1 -MesaSdk C:\path\to\mesa-sdk\opt\devkitpro\portlibs\switch `
     -CMake 'C:\Program Files\CMake\bin\cmake.exe' -Pgo generar
   ```

2. Use that training NRO in the existing SD installation and play several representative scenes for at least six
   minutes. The NRO writes counters to `sdmc:/switch/cod2-nx/pgo/` every three minutes; verify the files were written
   before ending the session. Instrumentation can slow the game; it is not a release-performance comparison.
3. Copy the resulting `.gcda` files into `pgo/cod2/` for this tree. Keep the matching source and build paths.
4. Build with `-Pgo usar` or `-DCOD2_PGO=usar`. An empty profile folder now fails configuration instead of silently
   producing an untrained build. Return to empty `-Pgo ''` for a build without profile use.
5. Check the build and the ordered functions:

   ```powershell
   python tools/comprobar_pgo.py --build app/out/pgo-usar --pgo pgo/cod2
   python tools/comprobar_orden.py --map app/out/optimizar-pgo-usado/cod2.map
   ```

   The first checks that the build is set up to consume the profile and that every object has a matching `.gcda`;
   the second proves that the functions listed in `app/orden_funciones.ld`, including their `.text.hot.<symbol>`
   sections, are in the requested order in the map. Use the build folder and map of your own build; the paths above
   are the ones this tree used.

The [profile procedure](../pgo/README.md) lists what to collect and what the recorded set contains. Building the
instrumented NRO supplies no FPS gain by itself, and the trained NRO built on 2026-10-25
(`app/out/optimizar-pgo-usado/`) has not been measured on the console; see
[CoD2 optimization transfer](optimizing-cod2.md#pgo-training).

**Why the folder paths matter:** GCC finds each function in the profile by a fingerprint of its name. For functions
that only exist inside one file (`static` functions, or those in an anonymous namespace), the fingerprint also includes
the path of that file. So those functions only match if you build from the same folder paths the profile was recorded
with. Otherwise GCC builds them without the profile: a small loss, not an error.

[toolchain.md](toolchain.md) has the details and the traps.

## 7. Build the shader library

The game's [shaders](glossary.md#shader) are Xbox 360 [microcode](glossary.md#microcode) inside the disc files.
`cod2_shaders.nfsp` has them translated to [SPIR-V](glossary.md#spir-v) (see [shaders.md](shaders.md)). The
installer page builds it in the browser from the disc; you only need this step to build it on your PC.

```powershell
powershell -ExecutionPolicy Bypass -File shaders\cod2_regenerar_biblioteca.ps1
```

It needs clang++ on `PATH` and DXC and spirv-val from the Vulkan SDK, and it leaves the library next to the NRO
(`app/out/sw8/cod2_shaders.nfsp`). `shaders/README.md` says what each step does and what is verified.

The movie player compiles three more shaders from embedded HLSL at runtime. A fastfile-only library lacks them:
console runs 015/016 report an unidentified movie pixel shader and skip the video draw before texture preparation.
Capture the original containers in a windowed PC run (startup-only `cod2_nativo_volcar_shaders`; empty disables capture), then include
them when building the library:

```powershell
powershell -File tools/pc/jugar.ps1 -Ventana 960x540 -Extra --cod2_nativo_volcar_shaders=C:/path/to/captures
powershell -File shaders/cod2_regenerar_biblioteca.ps1 -ShadersDinamicos C:/path/to/captures
```

Keep the captures and library ignored: both contain game-derived data. Replace `cod2_shaders.nfsp` alongside the NRO
when installing the video fix. The NRO also hooks the movie's direct `BeginVertices` writer (`sub_820A6908`): it
records the bound shader objects because D3D patches the VS before it reaches the ring. The old indexed-only hooks
never saw these draws, so updating the library alone is also insufficient. For native-renderer PC tests, copy the
library to `app/out/pc/cod2_shaders.nfsp`; `tools/pc/jugar.ps1` carries it into its runtime folder when available.

The containers (the files that hold the shaders) are taken out of the disc files. For Call of Duty 2 they are not
loose files: they are assets inside the `.ff` [fastfiles](glossary.md#fastfile), which are a 20-byte big-endian
header followed by a single zlib stream. `tools/extraer_shaders.py` inflates them and writes the containers out;
the `.sh` pipeline below starts from that folder and needs MinGW g++ and bash instead.

## 8. Copy it to the SD card

The NRO expects this layout, the same one the installer page makes:

```
sdmc:/switch/cod2-nx/
    cod2-nx.nro         the NRO, renamed
    cod2.toml           the startup settings (cvars)
    cod2_shaders.nfsp   the shader library (built from the game data; not distributed)
    game_root/          the files of the disc, loose
```

`tools/preparar_sd.ps1` ("prepare SD") builds that tree for you, from the built NRO, `app/cod2.toml`,
`assets/game_root` and the shader library:

```powershell
powershell -ExecutionPolicy Bypass -File tools\preparar_sd.ps1 -Destino E:\
powershell -ExecutionPolicy Bypass -File tools\preparar_sd.ps1 -Destino E:\ -Comprobar
```

`-Destino` is the root of the SD card, or any folder to stage the tree in. The script refuses to write inside the
repository (5 GB of game data there would be a `.gitignore` problem), checks the free space before it starts, and
`-Comprobar` only reports what is missing or the wrong size. It copies with `robocopy`, so a copy that is interrupted
can be resumed by running it again.

Three things that are not obvious:

- **The NRO has to be named `cod2-nx.nro`.** The name is what the Homebrew Menu shows and what a
  [forwarder](glossary.md#forwarder) looks for.
- **The game files have to be loose under `game_root/`; the ISO cannot be used.** On the Switch a disc image has to be
  mapped whole into RAM, because Horizon has no file `mmap`
  (`sdk/src/core/mapped_memory_switch.cpp`, cap 256 MB), and the game's ISO is about 7 GB. The extracted folder is
  read with `pread` instead and has no such limit.
- **`cod2_shaders.nfsp` goes next to the NRO**, in the root of the tree (`sdmc:/switch/cod2-nx/cod2_shaders.nfsp`):
  `cod2_nativo_sistema.cpp` loads it with `GetExecutableFolder()`, and `cod2_nativo_shaders.cpp` is what identifies
  the shader of each draw with it. Without it the native renderer runs and records nothing. It is built from the
  game's own data, so it is not distributed with the port — step 7 above builds it, and `tools/preparar_sd.ps1`
  copies it when it is there (`-Biblioteca` overrides the path; `-Comprobar` reports it like the rest).

`cod2.toml` has the settings read at startup ([cvars](glossary.md#cvar)). The one the installer page gives players is
`release/cod2.toml` in the [installer's repository](https://github.com/fenndooscar/cod2-nx-installer).

Start the NRO from the Homebrew Menu in [title takeover](glossary.md#title-takeover) mode (hold R while you start a
game), or with a [forwarder](glossary.md#forwarder). Started from the album, it does not get enough memory.

## Other editions

**Not adapted to Call of Duty 2 yet.** The tools are here and work, but every file under `tools/editions/*/` holds
Need for Speed: Most Wanted addresses, and no PGO set exists for an edition tree (the CoD2 profile in `pgo/cod2/`
describes the main tree). The one case this game has is `default_mp.xex` (multiplayer), which is a different program
and would need its own tree:

- `tools/editions/crear_arbol.py` ("create tree") makes a copy of the app, `app_<edition>`, with all of our addresses
  translated to that edition.
- `tools/editions/build_edition.ps1` builds it from the same folder paths as the main one, so the PGO profile matches.

[editions.md](editions.md) explains the machinery as it was used for the other game.
