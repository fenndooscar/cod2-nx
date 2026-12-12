# CoD2 optimization transfer: checked changes and remaining gates

This records the CoD2 adaptation of the NFSMW optimization checklist. Guest addresses below were read from
CoD2's own generated functions and checked against the locally available loaded image. NFSMW addresses and
profiles were not reused. See the [glossary](glossary.md) for the renderer terminology.

## Applied changes

| Area | CoD2 derivation and behavior | Switch or regression control |
|---|---|---|
| mfmsr/mtmsrd atomics | 184 `mfmsr` regions in 97 of CoD2's generated functions and 205 `mtmsrd` leaves (21 alternate exits of the same section, whose path holds only the CAS store and two branches). Every leave matches the region's saved register, has its `r13` enter before it and at least one CAS inside; the straight-line region holds only `lwarx`/`ldarx` + `stwcx.`/`stdcx.` and address/compare arithmetic, no calls or other stores. `skip_msr = true` drops the generator's global recursive lock and its two `seq_cst` fences; the CAS stays. Evidence and the placement trap (a root key, not under `[functions]`): [overrides.toml](../app/overrides.toml). | `skip_msr = false` and regenerate. MW2 measured 30 to 50 FPS on its 330 sites; CoD2's console A/B has not been run, so no FPS is claimed here. |
| Plain guest memory | `sdk/resources/templates/codegen/pch_h.inja` writes every guest load and store `volatile`. With `COD2_GUEST_MEMORY_PLAIN` the generated code uses `may_alias` accesses ([cod2_memoria_invitado.h](../app/src/cod2_memoria_invitado.h)), and [barreras_invitado.py](../tools/barreras_invitado.py) puts `REX_GUEST_BARRIER()` after every label and ordering instruction: 84,381 labels and 79 ordering sites in the current tree. | `COD2_GUEST_MEMORY_PLAIN=0` in the environment for one build (the option is ON by default in `build.ps1`); `build.ps1` also runs the barrier check before compiling. MW2 measured a generated file 8 % smaller and bo2 +5.8 % on the console; CoD2's own A/B has not been run. |
| Geometry cache | Two persistent buffers per `cod2_nativo_cache_vertices_mb` hold vertex and 16-bit index ranges whose guest pages have no write stamp newer than the copy ([page stamps](../app/src/cod2_paginas_escritura.h), `CacheGeometria` in [cod2_nativo_dibujos.cpp](../app/src/cod2_nativo_dibujos.cpp)). The ring budget this targets: 14.0 ms per frame of vertex copies and 6.87 us per draw of index scan+upload. Writers that do not stamp are caught by a sampled hash, which marks their 64 KB regions volatile. | `cod2_nativo_cache_vertices = false`, `cod2_nativo_cache_indices = false`; the cache is init-only. Console A/B pending; mw2nx measured +5.4 % and +1.1 %. |
| D3D polling | `sub_820B43A0`, eight direct callers. The poll receives `{device, last_tick, last_read_pointer}`; the read-pointer address is at device `+10384`, and device byte `+10433` mask `0x04` declares a hang. Sleep only while progress is unchanged, then execute the original poll, including its timeout/recovery logic. | `cod2_espera_anillo_bloqueante=false`; the bounded sleep is `cod2_espera_anillo_max_us=2000`. Applies only to the native renderer. |
| Full D3D waits | `sub_820A58E0`, thirteen direct callers. Time the entire original wait separately from its individual polls. | Same wait switch; the report names the actual CoD2 caller LR. |
| CRT | `sub_8229E570` fills bytes; `sub_8229DD00` copies forward and is also the forward-overlap branch of `sub_82298610`. Native adapters preserve the complete incoming `r3`, skip zero-length accesses, and retain the original for wrapping ranges, view crossings, possible cross-view aliases, and right-overlapping forward copies. | `cod2_crt_nativo=false`, init only. These are raw hooks; the stock typed SDK pointer-return conversion is not used. |
| Dirty registers | `sub_820B8A78` emits scalar dirty-mask runs; called by `sub_820BA098`, `sub_820BAC28`, and `sub_820BA2B8`. Bulk-copy run values with the original byte order. Zero masks and insufficient ring room retain the original emitter. | `cod2_d3d_registros_nativo=false`, init only. First 2048 eligible calls, then one in 4096, compare exact packet bytes and cursor against the real guest emitter. A difference disables the native path. |
| Compound marker | Batch two or more fragmented runs of that scalar emitter into a `COD` PM4 NOP, preserving span order and values. This is per emitter invocation; it does not replace the whole FlushState or the six-word fetch writer `sub_820B8B38`. | `cod2_d3d_marcador=false`, init only. First 2048 ring comparisons retain the ordinary packets, then enable apply mode with periodic comparisons. Only side-effect-free register spans are accepted. No marker is produced without the native consumer. |
| Vertex prefixes | Reuse a shorter prefix of an already uploaded range at the same physical origin and byte order, within the same upload frame and synchronization generation. The existing table supplies an O(1) lookup; no across-frame pointer cache was added. | `cod2_nativo_dedupe_vertices_prefijos=false` restores exact sizes. Full-content fingerprint mode retains exact-size lookups. The C6 report includes `prefixes ... MB`, separate from total savings. |
| Texture binding lifecycle | Reproduced the `(0 de 4)` pending-texture guard with a valid index and pointer when a second upload arrives before the first deferred copy is collected. Collect the first copy before reserving staging space for the refresh. | Existing `cod2_nativo_texturas_enlace_hilo=false` disables the worker. First uploads remain asynchronous; invalid indices and pointers still disable the path. |

Implementations: [ring waits](../app/src/cod2_espera_anillo.cpp), [CRT adapters](../app/src/cod2_crt_nativo.cpp),
[register emitter](../app/src/cod2_d3d_registros_nativo.cpp), [vertex table](../app/src/cod2_nativo_vertices_dedupe.h),
and [draw/texture lifecycle](../app/src/cod2_nativo_dibujos.cpp).

The original texture-binding log combines index, pointer and duplicate-copy checks in one message. The reproduction
proves and fixes the valid duplicate-copy case; confirming which subcondition caused that particular console event
still requires another console run. The protection remains intact.

The [direct-call normalizer](../tools/llamadas_directas.py) now restores an earlier `__imp__sub_*` direct call when
that address acquires a hook. This matters after adding hooks to an already normalized generated tree: all callers
must reach the hook, including callers converted by a previous build.

The codegen changes above rewrite the translated functions, and the geometry cache changes the renderer's hot
`Dibujar` path, so the profile in `pgo/cod2/` was recorded against different code. Retrain it before treating a
`COD2_PGO=usar` build as profile-optimized; the line-number checksums in the `.gcda` files no longer match, and GCC
drops the counters for functions whose control flow changed.

## Register localization is still gated

All four production flags remain off: `cr_as_local`, `xer_as_local`, `ctr_as_local`, and `non_volatile_as_local`.
An isolated CR-only regeneration was produced under the local ignored build output; production generated code was
not replaced by it. The flags are not included in the claimed optimization results.

A concrete CFG counterexample exists in `sub_820EF8F8`: switch case 21 jumps through `loc_820EF984` to
`loc_820EF98C`, bypassing both comparisons that define `cr6`, then tests `cr6.lt`. The baseline reads the incoming
context flag; the CR-only candidate reads a zero-initialized local flag. The lexical scanner misses this because
it sees an earlier comparison in textual order. This proves a possible semantic difference for that case; no
reachability assumption about the game's actual callback inputs is used to declare the global flag safe.

Two prerequisite bugs were repaired in the SDK:

- Returning shared calls copy back CR, XER and CTR as well as r/f/v before restoring the ancestor context.
- Returning `bctrl` and `blrl` calls use the sharing protocol, preserving the original indirect target and LR order.

See [shared-call emission](../sdk/src/codegen/builders/context.cpp),
[indirect-call emission](../sdk/src/codegen/builders/control_flow.cpp), and the
[executable emitter check](../tools/comprobar_compartir_registros.py).

These fixes do not resolve every localization requirement. The spill set is still discovered in source-emission
order, locals begin at zero, and a register first encountered after a call or on a later backedge may be absent from
its handoff. Globally enabling nonvolatile locals also omits save/restore helper calls from context-sharing owners.
Setjmp snapshots only the context, not C++ locals. Marking every suspicious address would not repair these mechanisms.

The [lexical scanner](../tools/lee_antes.py) now recognizes both `ctx.*` and bare registers. On the current CoD2
baseline and the isolated CR candidate it reports 84 candidate functions, rather than the old false zero. This is
navigation evidence, not 84 proven bugs or a safety certification: it has no CFG/call summaries and handles partial
writes coarsely. Some candidates are already exception funclets handled by codegen.

Before enabling a global flag, establish path-sensitive definitions and cross-call register liveness, including
indirect transfers and setjmp/longjmp, then inspect the actual emitted handoffs. The new
[CR flow gate](../tools/comprobar_flujo_cr.py) checks individual bits, reachable branches/loops/switches, must-definitions,
known direct-call summaries and return liveness. Its assertion suite passes. Both 21,017-body audits remain `BLOCKED`:
the isolated tree contains the local read-before-definition above, 28 incoming `mfcr` bit reads need separate
packing/save classification, and imports, indirect calls, traps and nonlocal context effects remain unresolved.
Those unresolved sites are not a count of game bugs. Zero known call-output witnesses does not classify unknown
callees; a `PASS` would cover only the supplied modeled C++ subset.

Configuration precedence also matters: the [manifest](../app/cod2_manifest.toml) loads the hand-written overrides
before the gap declarations, and a later function declaration replaces the earlier declaration rather than merging
its fields. Any future exceptions require a final overlay with complete function declarations.

## Why the small targets were not removed

The supplied native console run 018 (`switch-logs/logs-nro/cod2_018.log`, no longer in the tree; the numbers are
transcribed in [console-runs.md](console-runs.md), section 4.2) shows three different workloads:

| Interval ending | Frame rate | Actual GPU time | Draws/frame | Vertex upload/frame |
|---|---:|---:|---:|---:|
| 20:00:16 | 12.6 FPS | 35.51 ms | 616 | 85.32 MiB |
| 20:02:36 | 50.3 FPS | 10.71 ms | 117 | 1.26 MiB |
| 20:03:36 | 18.85 FPS | 29.37 ms | 663 | 19.1 MiB |

These are console-log intervals, not a before/after result for this change. The run used CPU 1020 MHz, GPU
460.8 MHz, and memory 2131.2 MHz. Keep clocks and scene identical in an A/B comparison.

The repeated `128x128` resolves to `1E126000` are **color** resolves: 25,714 over 221 frames in one report. A depth
attachment does not make this a depth shadow-map resolve. A low texture-lookup report count cannot prove the results
unused, because per-fetch sampler caches bypass repeated lookup counters. No small pass was deleted without proving
its producer/consumer chain. The new prefix reuse reduces an independently bounded class of redundant vertex copies.

The inherited 41–49% dedupe and cheap-shadow figures are NFSMW measurements, not CoD2 forecasts. CoD2's worst supplied
interval only saved about 4% with exact dedupe. Shader hashes hard-coded for the NFSMW sky/composite/bright-pass and
its shadow-min sampler were not found in CoD2's library; enabling their switches would not establish an applied win.

`ns_trabajo_gpu` measures submit-to-fence-collection age, including queue residence and delayed collection. It is not
GPU execution time. CPU copying, ring work, GPU execution and presentation overlap; their times cannot be added as
an FPS prediction. The Switch GPU is Maxwell, not a tile-based renderer.

## Reproducible checks

The checks use existing compilers and vendored headers. Extracted guest bodies stay in temporary files, never in
tracked sources.

```powershell
python tools/comprobar_llamadas_directas.py
python tools/comprobar_espera_anillo.py
python tools/comprobar_crt_nativo.py
python tools/comprobar_d3d_registros.py
python tools/comprobar_compartir_registros.py
python -B tools/comprobar_flujo_cr.py --self-test
python tools/comprobar_enlaces_texturas.py
pwsh -File tools/comprobar_build.ps1
clang++ -std=c++20 -O1 -I app/src tools/pc/probar_dedupe_vertices.cpp -o app/out/comprobar-dedupe.exe
app/out/comprobar-dedupe.exe
python tools/comprobar_huecos.py
python tools/comprobar_pgo.py --build app/out/pgo-usar --pgo pgo/cod2
python tools/comprobar_orden.py
python tools/comprobar_orden.py --map app/out/optimizar-pgo-usado/cod2.map
```

The CRT check compares the actual two leaf bodies over alignments, block/tail sizes, overlaps and exact `r3` return
values, and separately starts with native CRT disabled. The register-emitter check compares 10,000 masks against the
actual guest emitter and its save/restore helpers, including packet bytes, cursor and volatile control state. The
sharing check compiles and executes actual emitted snippets in 18 cases; it does not prove whole-game localization.
The texture regression fails on the old duplicate-copy lifecycle and passes with the new ordering, while keeping
corrupt-index rejection. The vertex check includes prefix bounds, order, fingerprint behavior, off mode, guest sync
and upload-slot invalidation.

The whole list passes on the current tree. The PGO check proves that the trained build consumed the profile; the
order check's default map is the release build, so pass `--map app/out/optimizar-pgo-usado/cod2.map` to check the
trained one. Four of the checks that compile C++ need the MSVC/Windows SDK `INCLUDE` and `LIB` variables loaded,
because clang 23.1.3 does not auto-detect the VS 18 BuildTools installation and stops with
`fatal error: 'cassert' file not found`; they pass with the variables set.

PC native validation reached the training mission in a window, with a captured 3D scene. Its live guards completed
2048 packet/cursor comparisons and 2048 ring marker comparisons before enabling apply mode. The Xenos run with
`cod2_video_bink_nativo=false` also rendered a campaign scene, verified by a separate window capture. The launcher's
native-C6 scene detector cannot confirm Xenos, so its negative automatic status was not used as a rendering result.
Console frame-time benefits of these changes and the console texture event remain unmeasured: the console logs are
not an A/B for them ([console-runs.md](console-runs.md)). The SD-card PGO dumps now exist (see
[PGO training](#pgo-training)); the release build's console baseline is in the same page.

## PGO training

The profile is no longer missing. `pgo/cod2/` holds 89 `.gcda` files (1.95 MB) recorded on the console on
2026-10-25 from the [training NRO](../app/out/optimizar-pgo/cod2.nro) (53,569,733 B, SHA-256 `f87e4d57…`).
`volcados.txt`, which the console copy under `switch-logs/pgo/` carried and which is not in the tree (its two lines are
transcribed in [console-runs.md](console-runs.md), section 7), reports two completed dumps, 17,591 ms and
13,491 ms; the dumper's period is 180 s, so the recording covers at least about six minutes of play. `gcov-dump`
reads 27,266 instrumented function records, of which 6,517 (23.9 %) executed at least one arc. The native paths ran:
`cod2_nativo_dibujos` 74.3e9 hits, `cod2_crt_nativo` 186.9e6, `cod2_d3d_registros_nativo` 74.1e6,
`cod2_espera_anillo` 581,703 and `cod2_video_bink_nativo` 1.14e6 ([console-runs.md](console-runs.md), section 7).

The profile is game-derived and must stay out of the repository ([AGENTS.md](../AGENTS.md) rule 1 and trap 3): a
`.gcda` counts how often each recompiled function ran, and every recompiled function is named after its guest
address. `.gitignore` covers `pgo/*/*.gcda` and `pgo/*/volcados.txt`, and that rule must stay. The deleted NFSMW
profiles must never be restored: a profile matches a function by a fingerprint of its name, so a profile recorded for
one game is worthless for another.

Consumption is proven, not assumed. All 90 objects of `cod2` and `cod2_recomp` carry `.gnu.lto_.profile`, and their
`.gnu.lto_.opts` records `-fprofile-use=…/pgo/cod2`; the only object without a `.gcda` is `cod2_init.cpp`, which has
constant tables only. The `cod2` link passes `-fprofile-use` into the LTO LTRANS stage, and the counters add up to
106,187,869,278. `python tools/comprobar_pgo.py --build app/out/pgo-usar --pgo pgo/cod2` re-checks the cache mode,
the compile and link flags, the one-to-one `.gcda` inventory and the counter total; it fails on a cache that says
`COD2_PGO=''` and on a forward-slash `-fprofile-prefix-path`, and `--muestra` recompiles one translation unit with
and without the profile and shows the code differs. The profile also describes this tree:
the newest source compiled into the training ELF was written at 19:43 on 2026-10-17 and the ELF at 20:28, and the
line-number checksums stored in the `.gcda` match the current generated sources for all 20,944 generated guest
records (the other 6,322 of the 27,266 are not generated guest functions).

Two trained builds exist locally. They are ignored, not committed:

| Build | NRO | SHA-256 prefix | Linked |
|---|---:|---|---|
| Pre-fix | 47,446,213 B | `CD520DA4` | 2026-10-25 13:02 |
| Final | 47,446,213 B | `34EB9925` | 2026-10-25 13:46 |

The pre-fix build is preserved in `app/out/optimizar-pgo-usado-antes/`; the final one is in `app/out/pgo-usar/` and
`app/out/optimizar-pgo-usado/`, with its unstripped ELF, `cod2.map` and `cod2.nacp`. The release NRO the console ran
is [app/out/optimizar-release/cod2.nro](../app/out/optimizar-release/cod2.nro), 46,287,045 B, SHA-256 `28215e5c…`.
The trained ELF's `.text` is 32,775,576 B (`0x1F41D98`) against 31,650,456 B (`0x1E2F298`): 1,125,120 B more, +3.55 %.
`.rodata` grows by 288 B, `.data` is unchanged and `.bss` by 64 B, so essentially all the growth is executable code;
the NRO grows from 46,287,045 B to 47,446,213 B (+2.50 %). Profile-guided `-O3` inlines into the hot paths and
`-fprofile-partial-training` stops treating unmeasured code as cold, so the code grows instead of shrinking. That
is a real instruction-cache and address-translation cost, not a speed measurement; the hot-function ordering below
exists partly to contain it. The NRO container is the same as the release one (`HOMEBREW` header, same ASET
layout); only the size fields, segment sizes and build ID differ. The default build cache is back to empty PGO mode
and its standard NRO/ELF/map are restored from the verified release; normal build commands will recompile any
instrumentation-only intermediate objects when needed. The training NRO itself counts branches and functions; it is
not a trained optimized build, and the matching release ELF and map should be kept when collecting profiler samples.

### The `.text.hot.` ordering defect

With profile feedback GCC enables `-freorder-functions` and emits 821 function sections as `.text.hot.<symbol>`.
`app/orden_funciones.ld` matched only `*(.text.<symbol>)`, so 303 of its 1015 listed functions — the profile-hot
ones — matched nothing, and the linker placed them contiguously after the whole ordered block without a word. It is
[trap 1](../AGENTS.md) in a new form. In the pre-fix map 703 functions matched their plain `.text.<symbol>` entry,
303 matched only under `.text.hot.`, and 9 were genuinely absent (assembly and exception entries, and `main`);
`sub_823800D8` sat at `0x2f2fa0`. The `sw8` and release maps passed the old presence-only check (1007 of 1015
placed), which is why the state went unnoticed: the check's default map was the release build.

The fix is in the tree:

- [app/orden_funciones.ld](../app/orden_funciones.ld) writes `*(.text.hot.<symbol>)` next to every
  `*(.text.<symbol>)`: 1668 pairs for 1015 functions.
- [tools/calientes.py](../tools/calientes.py) writes both patterns and counts functions, not pattern lines, when it
  keeps the size of the hot region.
- [tools/comprobar_orden.py](../tools/comprobar_orden.py) reads the `hot.`, `unlikely.` and `cold.` prefixes as the
  same function, compares the map's placement order against the order the script asks for and fails with
  `FALLO DE ORDEN`, and reads only the "Linker script and memory map" half of the map.

After relinking, the check passes: 1006 of 1015 functions placed, the 9 known exceptions, in the requested order, and
`sub_823800D8` moved from `0x2f2fa0` to `0x23e0`. The profile's hottest functions are `sub_823800D8` with
14,806,009,810 counters, then `sub_8237FE40` 1,966,593,079, `sub_822C3040` 784,244,425, `sub_82090A20`
513,361,216 and `sub_82383218` 505,628,292. The rest of that ranking was written to a temporary file and is not in
the tree.

### Still unmeasured

No console log measures the trained build: the 20 `cod2_*.log` files were copied at 12:10 on 2026-10-25, before it
existed, and none of them can be assigned to the training build ([console-runs.md](console-runs.md), section 2). The
release build's console baseline is 19.4-27.2 FPS median (36.8-51.6 ms) at play load in the native-renderer
launches; the busy sessions (016 and 018-020) put 13.4-28.4 % of presented frames over 60 ms, and the worst interval
is 11.3 FPS (88.4 ms, 669 draws, 122.91 MB of vertices). The page warns that no interval in it is an A/B result, and that the
logs do not label the scene. The next step is one console session with the same scene, clocks and settings,
comparing the trained NRO against the release one. Until then no FPS gain may be claimed for PGO, and release FPS
must not be compared against the instrumented training build.

[Build instructions](building.md#the-pgo-profile) and the [profile procedure](../pgo/README.md) describe the SD path
and how to collect a profile. The build script reconfigures the requested PGO mode even with an existing CMake
cache; an empty profile folder is an error for `COD2_PGO=usar`.

## Where the frame actually goes, and the two walls behind 60 FPS

The user reports that frames are faster when the camera looks at the edge of the map (floor, sky, a wall with no
level behind it) than at a wall with geometry behind it, and asks whether the whole level can be avoided. It can be
measured, and the answer is in the log rather than in the drawing: the cost tracks **render passes**, not pixels.
Grouping the `C6 forma del fotograma` lines of the PGO run by their scene-pass count and taking the median frame
time of each group gives `ms = 1.7 + 3.29 x passes` (`switch-logs/pgo-logs/`, 4 passes 13.0 ms through 20 passes
98.0 ms). At the run's usual 13 passes that is 44.4 ms of 45.9, so ~96 % of the frame is the passes. Looking at the
sky collapses the pass count; looking at a wall keeps it. Culling geometry would not touch the passes themselves.

`python tools/comprobar_anillo.py` re-derives the ring thread's budget from a log block and asserts that the parts add
up. On the PGO run (`cod2_001.log`, block 21:27:59, 45.9 ms/frame, 21.7 FPS):

| the ring thread's 45.4 ms | ms/frame | share |
|---|---:|---:|
| vertex copies the ring does on the copy thread's behalf | 14.00 | 30.5 % |
| recording draws (`op 22`, 383 of them at 30.7 us) | 13.22 | 28.8 % |
| polling `WAIT_REG_MEM` | 9.96 | 21.7 % |
| Swap / present | 3.15 | 6.9 % |
| `DRAW_INDX_2` (the resolve path) | 2.96 | 6.4 % |
| registers, shader loads, NOP | 0.84 | 1.8 % |

Three readings of that log are wrong and the check exists to keep them out:

- `anillo: grabando 99 % de un nucleo, esperando al juego 23 % (WAIT_REG_MEM 22, ...)` prints **overlapping**
  percentages - the wait is inside the ring time. Real recording is ~47 % of a core, and the verdict line double
  counts.
- `op 3C 521.9 ms/s` is not the poll. The packet timer wraps the whole handler, and `EsperarSubidas()` - the ring
  copying vertices because the copy thread fell behind - is called from inside it. The poll is 217.8 ms/s of the
  521.9; the copies are 304.1.
- 94.5 % of the 18,359 `WAIT_REG_MEM` packets never loop at all. The `2,538 vueltas` are 508 waits on two guest
  memory words, ~5 ms each.

Against 60 FPS (16.7 ms) both walls have to fall: the ring thread at 45.4 ms, and the GPU at 26.76 ms of which
**18.80 ms is in passes whose target is narrower than 320 px**. Neither is reachable by one change. What is measurable
first, in order:

1. **The ring's 14.0 ms of copying.** The dedicated thread exists (`cod2_nativo_subidas_hilo`), and `ayudandolo 13.2
   ms (279 copias)` per frame says the ring is doing its work. `EsperarSubidas` drains the whole queue at every one of
   ~72 waits per frame (`app/src/cod2_nativo_dibujos.cpp`:7937 and `TomarYCopiar`:8056), so the thread always wakes to
   an empty queue. The copy thread's priority is `0x2E` (`cod2_nativo_dibujos.cpp`:979), *below* the ring's `0x2D`
   (`cod2_nativo_sistema.cpp`:404): raising it is a toml A/B with no rebuild, and is the first thing to try.
2. **Small passes: 18.80 ms of the GPU's 26.76.** The images are allocated `alto = max(720, pitch)`
   (`cod2_nativo_dibujos.cpp`:1664) for what are often 320x256 or 128x128 targets - only the render area is trimmed
   (`cod2_nativo_pase_area_util`). A 320-wide bloom living in a 320x720 image pays for 720 rows.
3. **The record cost of a draw: 30.7 us**, of which `indices` (6.87) and `grabar` (7.8) are the largest. The index
   stage is O(indices) with no cache - 334.0 MB of indices per run against a vertex path that has `DedupeVertices` -
   and the converted indices are then copied a second time into the upload buffer.

### The `WAIT_REG_MEM` poll

`cod2_nativo_espera_regmem_giro_us` (default 50) spins before sleeping: `Sleep(1 ms)` used to be paid from the very
first miss, so a poll satisfied a microsecond later cost a whole pause. The ceiling is small and is stated here rather
than promised: the 508 waits that do sleep need ~5 ms each, so only the overshoot (up to 1 ms per wait, ~2.3 waits
per frame) is recoverable, and `0` restores the old path. `cod2_nativo_espera_regmem_us = 100` is the next A/B - it
sets the quantum itself - but is not the default because nobody has measured whether Horizon rounds a 100 us
nanosleep up to the tick.

This change is built and was not measured on the console. `app/out/optimizar-espinita/` holds it: `cod2.nro`
47,458,501 B, SHA-256 `15D6C75E…`, `.text` ending at `0x1f44c98` (the previous build ended at `0x1F41D98`, so the two
are told apart by the span as well as by the hash). What was verified: the tree builds, `comprobar_pgo.py` passes (89
`.gcda` for 90 objects, `-fprofile-use` on the link), `comprobar_orden.py` places 1006 of 1015 functions in order, and
both cvar names are present in the NRO's string table. What was not: any console frame rate. The A/B is
`cod2_nativo_espera_regmem_giro_us = 0` against `50` on the same route, read from `WAIT_REG_MEM ... esperas, vueltas`
and `[tiron] esperas (ms): ... WAIT_REG_MEM X (N)`.
