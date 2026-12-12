# Console runs: sessions, frame times and the training dumps

The protocol for a new A/B is [ab-testing.md](ab-testing.md); this page records what the existing logs prove.

A record of what the console evidence in `switch-logs/` proves, with the log line behind every number. The console
clock reads 2024-01-xx (the artifacts are from 2026-10-17), so timestamps order events inside a launch and are not
dates. Terms are defined in the [glossary](glossary.md); the measurement rules are [measuring.md](measuring.md)'s.
Where the files cannot answer a question this page says so.

Sections 1-7 describe the first log set (`switch-logs/logs-nro/`, 20 files, no longer in the tree: only the numbers
transcribed here survive). Section 8 compares the two runs of 2026-10-25, which are in the tree as
`switch-logs/pgo-logs/` and `switch-logs/optimizar-release-logs/`. Log citations are `file:line`.

## In short

- The 20 `cod2_*.log` files are **seven time bands, not one run**. At least two builds are present: 001-012 never
  print the `[ajustes]` startup block that 013-020 print.
- **Six launches ran the native renderer** (014-016, 018-020; `cod2_018.log:108`). Only they have frame-level
  records (`[tiron]`, `C6 forma`, `C2:` interval reports). The other launches ran the SDK/Xenos path.
- **Native play load: 19.4-27.2 FPS median**, 36.8-51.6 ms frames. In the last three sessions 13.4-28.4 % of
  presented frames were slower than 60 ms. The highest rates (42-61 FPS) come from intervals with 8-117 draws per
  frame, against 310-663 draws in the play intervals; take them as light load, not as play.
- **`rex_crash.log` is stale.** Its bytes are identical to the copies in six earlier log folders, its image span is
  `0x1D17000` against the release build's `0x1E30000`, and its two dumps predate the release NRO. They are not
  evidence about the release run.
- **`rex_perfil.log`'s per-frame counters are all zero** in this build (`por fotograma: 0 dibujados`, `0 envios
  medidos`, 41 lines); only its FPS column is usable. The cod2 logs' `C6`/`[tiron]` lines prove what was drawn.
- **The training dumps prove a run, not a speed**: 89 `.gcda`, two completed 3-minute dumps, the native renderer and
  the optimised paths exercised, 23.9 % of instrumented functions executed. No scene, duration or FPS.

## 1 The files and their sessions

A band is a contiguous internal time range; consecutive files inside a band are relaunches of the same console
session (017 ends 19:57:58 and 018 starts 19:58:38; 019 ends 19:14:37 and 020 starts 19:15:07). "Slow" is the count
of `[tiron] fotograma de` lines, i.e. the frames over the `[tiron]` threshold (60 ms by default, section 3). "C6
forms" is the count of `C6 forma del fotograma` lines, the native renderer's per-frame pass shape.

| file | internal span (2024) | length | renderer | slow | C6 forms | band |
|---|---|---|---:|---|---:|---:|
| `cod2_001.log` | 01-08 21:21:31 - 21:40:10 | 18m39s | SDK (164 pipeline-state lines) | 0 | 0 | A1 |
| `cod2_002.log` | 01-08 22:09:55 - 22:27:16 | 17m21s | SDK (154) | 0 | 0 | A1 |
| `cod2_003.log` | 01-09 03:03:58 - 03:06:12 | 2m14s | SDK (112) | 0 | 0 | A2 |
| `cod2_004.log` | 01-09 04:15:17 - 04:17:07 | 1m50s | SDK (16) | 0 | 0 | A2 |
| `cod2_005.log` | 01-09 06:08:56 - 06:10:46 | 1m49s | SDK (130) | 0 | 0 | A2 |
| `cod2_006.log` | 01-09 06:12:29 - 06:16:15 | 3m45s | SDK (136) | 0 | 0 | A2 |
| `cod2_007.log` | 01-09 07:10:25 - 07:14:02 | 3m37s | SDK (156) | 0 | 0 | A2 |
| `cod2_008.log` | 01-09 17:22:06 | 0 | a single `[rendimiento]` line, then nothing | 0 | 0 | A2 |
| `cod2_009.log` | 01-09 17:23:21 - 17:25:58 | 2m37s | SDK (134) | 0 | 0 | A2 |
| `cod2_010.log` | 01-09 17:26:19 - 17:29:10 | 2m51s | SDK (110) | 0 | 0 | A2 |
| `cod2_011.log` | 01-09 17:31:20 - 17:33:42 | 2m22s | SDK (112) | 0 | 0 | A2 |
| `cod2_012.log` | 01-09 22:28:40 - 22:31:22 | 2m42s | SDK (82) | 0 | 0 | A2 |
| `cod2_013.log` | 01-14 03:48:30 - 03:51:17 | 2m46s | SDK (170) | 0 | 0 | B1 |
| `cod2_014.log` | 01-14 04:05:27 - 04:09:03 | 3m35s | native (`:108`), menu: 0 draws | 7 | 0 | B1 |
| `cod2_015.log` | 01-14 05:43:17 - 05:47:55 | 4m38s | native (`:108`) | 173 | 1,992 | B2 |
| `cod2_016.log` | 01-14 18:02:07 - 18:07:52 | 5m44s | native (`:108`) | 1,863 | 5,325 | B3 |
| `cod2_017.log` | 01-14 19:56:03 - 19:57:58 | 1m54s | SDK (162) | 0 | 0 | B4 |
| `cod2_018.log` | 01-14 19:58:38 - 20:04:10 | 5m31s | native (`:108`) | 1,018 | 2,903 | B4 |
| `cod2_019.log` | 01-22 19:07:22 - 19:14:37 | 7m14s | native (`:108`) | 2,080 | 4,735 | B5 |
| `cod2_020.log` | 01-22 19:15:07 - 19:22:37 | 7m29s | native (`:108`) | 2,099 | 5,233 | B5 |

The SDK-path launches did render — `cod2_001.log` has 164 `Creating graphics pipeline state` lines — but they do not
write the native renderer's frame records, so their frame times are not in this table and their `0` in the slow and
C6 columns means "line not written by that renderer", not "no slow frames". `cod2_008.log` is a single
`[rendimiento]` line: a launch that ended before creating anything.

## 2 Which build each file ran

No log prints an NRO hash, name or version. The available identifiers, in order of strength:

1. **Image span.** Only `rex_perfil.log` prints one: `imagen 0x8819c4000, codigo hasta 0x8837f4000` (`:1`), a code
   region of `0x1E30000` bytes. That is the release ELF's `.text` (`0x1E2F298`, `readelf -S`) rounded to 4 KiB.
   The training ELF's `.text` is `0x23AE518` (rounded `0x23AF000`), so `rex_perfil.log` is a release-build launch.
2. **The `[ajustes]` startup block.** Every launch from 013 on prints it (`cod2_013.log:1-2`), every launch 001-012
   does not. Those are different builds; 001-012's build is not identified by anything else in the logs.
3. **Native startup and feature numbers.** The six native launches print the same `Sistema grafico nativo (C1)` line
   at `:108` and build numbers 179/184/185/186/187 (e.g. `cod2_018.log:118-259`). That is consistent with the release
   build but does not prove it, because no feature number is unique to it.

| artifact or log | `.text` end (page-rounded) |
|---|---|
| release ELF `app/out/optimizar-release/cod2` | `0x1E30000` |
| training ELF `app/out/optimizar-pgo/cod2` | `0x23AF000` |
| `rex_perfil.log:1` (the release run) | `0x1E30000` |
| `rex_crash.log` dumps (section 5) | `0x1D17000` |
| `optimizar-base` / `sw8.anterior` / `pgo-usado` | `0x1E2C000` / `0x1D02000` / `0x1F42000` |

Consequences:

- The native launches of bands B1-B5 (014-016, 018-020) are the release-era sessions and carry the performance
  record. 013 and 017 print the later build's `[ajustes]` startup block but no native records, so the renderer was
  switched off for those launches, not absent from the build.
- **No log can be assigned to the training build.** The training NRO would print the same messages (the PGO dumper
  logs nothing), no log carries a PGO marker, and no log shows a stall of the 13-18 s the dumps took (the largest
  non-startup `[tiron]` frame is 4.0 s in 015). That is absence of evidence, not proof of absence; either way, none
  of these logs is a measurement of the training build's speed.

## 3 What the renderer actually drew

`cod2_014.log` is the one native launch that drew nothing: 0 `C6 forma` lines, 0 draws per frame, GPU 0.0-1.3 ms per
Swap (median 0.92); it is a menu loop. The other five drew every frame:

| launch | median draws/frame | median vertex MB/frame | `C6 forma` lines | example frame shape |
|---|---:|---:|---:|---|
| `cod2_015.log` | 310 | 38.35 | 1,992 | `Cxcx` (4 scene passes), `cxcxcxc` (7) — `cod2_015.log:278-284` |
| `cod2_016.log` | 427 | 67.31 | 5,325 | `Cxcx` (4), `cxcxcxc` (7) — `cod2_016.log:288-292` |
| `cod2_018.log` | 412 | 25.73 | 2,903 | `Zcxcx` (5), `PccccccccZ` (13) — `cod2_018.log:3557-3558` |
| `cod2_019.log` | 348 | 44.47 | 4,735 | `x` (1), `Cxcx` (4) — `cod2_019.log:230,307` |
| `cod2_020.log` | 395 | 42.90 | 5,233 | `x` (1), `Cxcx` (4) — `cod2_020.log:229,282` |

The draw and vertex numbers are the medians of the launches' 20 s reports: draws are `grabados` from the `C6 etapas`
line, vertices are the `vertices N MB` field of `C6 contadores`, divided by the presented-frame count of the same
report (section 4). The `[tiron]` count is a different thing: the renderer writes three lines for every frame slower
than `cod2_nativo_tiron_ms` (default 60 ms, `app/src/cod2_nativo_destinos.cpp:624, 2037`); the smallest frame the
`[tiron]` lines record in any native launch is 63.6-66.0 ms, consistent with the threshold. The counts are therefore
how many frames went over that threshold, not the total.

**`rex_perfil.log` must not be used for this.** Its per-frame block reads `por fotograma: 0 dibujados | ... 0.0
envios` and `gpu: 0.0 ms por fotograma ocupada ... (0 envios medidos)` in all 41 reports that have it
(`rex_perfil.log:219-220` and repeats). Those counters are not fed by the native renderer in this build, so a zero
there says nothing about what was drawn. The log does have one usable column: its `juego N fps` figure, which
changes with the load (9.4 FPS at startup `:214`, 45.8 `:423`, 61.5 `:1226`, then 12.8-35.9).

## 4 Frame-time distribution

### 4.1 The manual FPS diagnostics

Pressed six times across the native sessions (L+R+ZR, [measuring.md](measuring.md)); each line is self-contained:

| line | time | frames | seconds | frame ms | FPS | GPU ms/frame | draws | draws/frame |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `cod2_014.log:675` | 04:08:52 | 108 | 1.8 | 16.7 | 60.0 | 1.33 | 0 | 0 |
| `cod2_015.log:2196` | 05:45:14 | 293 | 13.5 | 46.2 | 21.6 | 27.41 | 108,002 | 369 |
| `cod2_016.log:2197` | 18:03:48 | 373 | 18.0 | 48.4 | 20.7 | 27.85 | 159,373 | 427 |
| `cod2_016.log:2254` | 18:03:50 | 47 | 2.4 | 51.3 | 19.5 | 28.25 | 21,060 | 448 |
| `cod2_018.log:3551` | 20:00:16 | 186 | 14.8 | 79.6 | 12.6 | 35.51 | 114,589 | 616 |
| `cod2_020.log:14778` | 19:22:13 | 36 | 2.4 | 65.9 | 15.2 | 32.47 | 15,974 | 444 |

`GPU ms/frame` is real GPU busy time from the GPU timestamp marks; the same line's `hueco entre trabajos` is the
idle gap (44.1 ms in the 018 row). The port also prints, in every 20 s report, the submit-to-fence-collection age
(`C2: trabajos de GPU ... N ms cada uno`, the port's `ns_trabajo_gpu`); it is not GPU time. For the 018 rows of
section 4.2 it is 41-112 ms per work and 41-160 ms per Swap, e.g. 109.2 ms per Swap at 20:03:36
(`cod2_018.log:8644`) against 29.37 ms of GPU time in the same interval.

### 4.2 One launch in full: `cod2_018.log`

Every 20 s report of band B4's native session. Frame count is the `C2: presentar ... (N)` count, FPS is that count
over the time between reports (wall clock), GPU is `GPU real por Swap`, draws and vertices are per presented frame.

| report end | frames | FPS | frame ms | GPU ms/Swap | draws/f | vertex MB/f | sources (present / GPU / draws / vertex) |
|---|---:|---:|---:|---:|---:|---:|---|
| 20:00:01 | 729 | 36.4 | 27.5 | 6.63 | 100 | 10.99 | 2304 / 2299 / 2305 / 2310 |
| 20:00:16 | 186 | 12.6 | 79.6 | 35.51 | 616 | 85.32 | 3528 / 3523 / 3529 / 3533 |
| 20:00:36 | 278 | 13.9 | 72.0 | 36.86 | 544 | 75.01 | 5049 / 5044 / 5050 / 5054 |
| 20:00:56 | 348 | 17.4 | 57.6 | 35.37 | 488 | 52.83 | 5808 / 5803 / 5809 / 5813 |
| 20:01:16 | 428 | 21.4 | 46.7 | 28.69 | 412 | 33.54 | 6428 / 6423 / 6429 / 6433 |
| 20:01:36 | 424 | 21.2 | 47.2 | 26.30 | 386 | 36.20 | 7095 / 7090 / 7096 / 7100 |
| 20:01:56 | 395 | 19.7 | 50.8 | 27.70 | 411 | 51.88 | 7569 / 7564 / 7570 / 7574 |
| 20:02:16 | 995 | 49.9 | 20.0 | 3.91 | 42 | 4.54 | 7704 / 7699 / 7705 / 7709 |
| 20:02:36 | 1006 | 50.3 | 19.9 | 10.71 | 117 | 1.26 | 7822 / 7817 / 7823 / 7827 |
| 20:02:56 | 659 | 33.0 | 30.3 | 20.38 | 309 | 15.94 | 8084 / 8079 / 8085 / 8089 |
| 20:03:16 | 425 | 21.2 | 47.1 | 31.03 | 552 | 25.73 | 8262 / 8257 / 8263 / 8267 |
| 20:03:36 | 377 | 18.9 | 53.0 | 29.37 | 663 | 19.10 | 8653 / 8648 / 8654 / 8658 |
| 20:03:56 | 502 | 25.1 | 39.9 | 29.02 | 420 | 7.18 | 8854 / 8848 / 8856 / 8864 |

The 20:00:16 / 20:02:36 / 20:03:36 rows are the three intervals published in
[optimizing-cod2.md](optimizing-cod2.md) lines 81-83, here re-derived exactly (frames = presented Swaps). The manual
diagnosis inside the 20:00:16 interval names the wall: the ring thread was "grabando 100 % de un nucleo", waiting on
the game 12 % and on vertex copies 4 % (`cod2_018.log:3552`), and the verdict was the ring thread
(`cod2_018.log:3554`).

### 4.3 Median, slow-frame share, best and worst per native launch

Medians are over the launch's 20 s intervals. The slow share is `[tiron]` count divided by the presented frames of
the same launch (approximate: the two counts cover slightly different windows).

| launch | intervals | median FPS | median frame ms | median GPU ms | slow frames >60 ms | share | best | worst |
|---|---:|---:|---:|---:|---:|---:|---|---|
| `cod2_014.log` | 8 | 60.0 | 16.7 | 0.92 | 7 | 0.1 % | 60.1 @04:08:52 | 55.3 @04:06:50 |
| `cod2_015.log` | 11 | 27.2 | 36.8 | 22.38 | 173 | 2.6 % | 42.6 @05:44:40 | 17.6 @05:47:54 |
| `cod2_016.log` | 15 | 19.5 | 51.3 | 27.85 | 1,863 | 28.4 % | 49.2 @18:03:30 | 11.3 @18:07:51 |
| `cod2_018.log` | 13 | 21.2 | 47.1 | 28.69 | 1,018 | 13.4 % | 50.3 @20:02:36 | 12.6 @20:00:16 |
| `cod2_019.log` | 18 | 19.7 | 50.8 | 23.62 | 2,080 | 23.8 % | 55.6 @19:08:45 | 13.7 @19:14:25 |
| `cod2_020.log` | 20 | 19.4 | 51.6 | 27.16 | 2,099 | 23.8 % | 36.1 @19:16:30 | 12.4 @19:20:10 |

Reading:

- The best intervals are the emptiest: 55.6 FPS has 8 draws/frame and 1.85 ms of GPU (`cod2_019.log:798` block);
  49.2 has 53 draws and 3.83 ms (`cod2_016.log:1776`); 42.6 has 38 draws and 3.57 ms (`cod2_015.log:1728`); and
  `cod2_014.log` is the menu at the 60 FPS cap. All of them have 8-117 draws per frame against 310-663 in the play
  intervals, so they are the light loads of the set; the logs do not label the scene.
- The play load is 19-27 FPS median. The worst single interval is 11.3 FPS: 226 frames in 19.97 s (88.4 ms), GPU
  39.79 ms, 669 draws and 122.91 MB of vertices per frame (`cod2_016.log:14943` and its C2/C6 block).
- In bands B3-B5, 13.4-28.4 % of presented frames were over 60 ms. The slow frames cluster at a 66-67 ms median
  and an 83-84 ms 90th percentile; the logs record the requested presentation mode but not the achieved pacing, so
  whether that is the 60 Hz vblank grid (4 and 5 refreshes) is an observation, not a measurement.
- **One interval is not a series.** Adjacent intervals swing from 19.7 to 49.9 FPS in `cod2_018.log` with no code
  change; the logs do not label the scene, so no interval on this page is an A/B result for an optimization. The
  only A/B in the evidence is the profiler's mode rotation, in section 4.4.

### 4.4 The profiler's own rate and its GPU-work removal rotation

`rex_perfil.log` is one profiler session (one image base at `:1`, one `Muestreo de pilas` header at `:3`; the mode
rotation at the end is a cycle of its reports, not a second run), with 44 reports whose durations sum to 409.7 s (the
last five are 5 s, 4.8 s, 5 s, 9.4 s and 5 s, not 10 s each, so the nominal 44 × 10 s does not apply). Its usable
column is the rate: 9.4 FPS at startup (`:214`), 45.8 (`:423`) and 61.5 (`:1226`) as the scene loads, then
12.8-35.9 for the rest.

At the end the automatic GPU-work removal rotation ran ([measuring.md](measuring.md), "Splitting a frame that is cut
into render passes"). The tail of the file reads, in order: 5 s `normal`, 4.8 s `a peticion`, 5 s `sin dibujados`,
9.4 s `normal`, 5 s `sin nada` — not the documented order (`normal`, `sin nada`, `sin dibujados`, …), so the cycle
was interrupted or restarted and the log does not say why. The numbers: `sin dibujados` 16.0 FPS (`:60281`), `sin
nada` 26.2 FPS (`:63444`), after a 9.4 s `normal` report at 18.1 FPS. Removing all the GPU work in that spot only
reached 26.2 FPS (about 38 ms per frame), which puts the floor outside the GPU work there. It is a 5 s sample of one
unidentified spot; do not generalise it.

## 5 The two crash dumps in `rex_crash.log`

The file holds two faults (`abort()` at `:1-3`, a data abort at `:43-49`) from two processes: different thread ids
(56463 and 57199), different image bases, and both print the same code region `0x1D17000`.

**They are stale, not from the release run.**

1. `0x1D17000` is not the release build (`0x1E30000`, section 2) and matches no NRO preserved under `app/out`.
2. `rex_crash.log` is opened with `Write | Append` and created only if absent
   (`sdk/src/core/exception_handler_switch.cpp:408-428`), so new faults append and nothing is cleared. The 1150-byte
   copy in `switch-logs/logs-old-3` (session dated 2026-10-11 23:04) is byte-for-byte the first 1150 bytes of the
   current file: the `abort()` was already there on 11 October. The data abort first appears in the 4103-byte copy of
   `logs-old-5` (2026-10-12 10:21). Every copy from `logs-old-5` through `logs-nro` is byte-identical (SHA-256
   `55159DF9…`), so neither dump was written during the release session.
3. The release NRO was built 2026-10-17 19:23, five days later. A crash in the release run would have appended a
   third dump; the file did not change.

**The two dumps are two incidents**, not one: the `abort()` existed before the data abort was appended, and the
image bases differ. **Neither can be attributed to the optimization work**, because the release build produced no
dump and the faulting build is not preserved; they cannot be called pre-existing either, for the same reason.

Symbolized against the release map (indicative only — the faulting build is about 1.15 MB shorter, so code after the
layout divergence has moved; the thread-start frames are identical in every build):

| dump | offset | nearest name in the release map |
|---|---|---|
| 1 `abort()` | pc `0x590894` | `NtResumeThread_entry` +0x2e4 |
| 1 | #01 `0x5922cc` | `NtSuspendThread_entry` +0xa5c |
| 1 | #02 `0x8eb74` | `VulkanCommandProcessor::EndSubmission` +0x7f4 |
| 1 | #03 `0x4340c` | `CommandProcessor::ExecutePacketType3` +0xe8c |
| 1 | #04-#05 `0x35594/0x35770` | `__imp__sub_822C3040` +0xa94/+0xc70 (recompiled guest function 0x822C3040) |
| 1 | #06-#10 `0xfd5c..0x3ee8` | `XHostThread::Execute`, `XThread::Create` lambda, `ThreadStartRoutine`, `__thread_entry`, `_EntryWrap` |
| 2 data abort | pc `0x444` | `memset` +0xc4 |
| 2 | lr `0x1c66e60` | `nvk_cmd_buffer_flush_push_descriptors` +0x10 |
| 2 | #00-#03 `0x1d14078..0x80758` | `drop_in_place<Box<OpAnnotate>>` (NAK), `__imp__sub_823427B8`, `to_utf16`, `__imp__sub_822FBBD8` |

The `abort()` dump has no register context (the handler passes a null dump), so its frame list is a stack walk, not
a call chain (`sdk/src/core/exception_handler_switch.cpp:487`); its scan also contains startup leftovers
(`toml::do_parse_file`, `Runtime::Setup`), which confirms it is a scan. The release map attributes these symbols to
LTO objects (`…ltransNNN.ltrans.o`), so a source file cannot be named from it; for the recompiled ones the symbol
itself carries the guest address.

The data abort is a `dc zva, x3` inside `memset` (the instruction bytes at `0x444` of the release ELF are identical):
`far = 0x329f53000 = x3`, `x0 = 0x329f52918`, `x2 = 0x5AD8`, so a zero-fill of `[0x329f52918, 0x329f583f0)` faulted
on a page inside its range. `esr 0x92000047` is a write (`WnR=1`) with a translation fault at level 3 (DFSC `0x7`).
The dump also prints `far en region 0x329e32000+0x1c6000 tipo 0x5 permisos 0x3` — a readable heap region — which
contradicts an unmapped page; either the mapping changed between fault and report or the line is not describing the
faulting page. Not established.

## 6 How the release run ended

- `rex_stderr.log` has 462 lines; the last non-SaltyNX line is 98 (`[nvk] ZCULL: plano de 16608 bytes ...`), and
  99-462 are all `[saltynx] el cargador no permite svcSetResourceLimitLimitValue`. No shutdown, error or trace.
- No `cod2_*.log` under `switch-logs/` (124 files) contains a shutdown, exit or close message, so a normal exit
  leaves no trace and its absence proves nothing by itself.
- The last two launches stop mid-line: `cod2_019.log:15567` ends on a `[` (last byte `0x5B`) and `cod2_020.log:16232`
  ends on a comma (last byte `0x2C`). The port's own PGO README notes that HOME can terminate the app without a
  normal exit (`pgo/README.md`, step 3).
- Nothing was appended to `rex_crash.log` in this session (section 5).

**Not established as a normal exit.** The last logged launch was cut mid-write, no fault was recorded, and the side
log ends in unrelated warnings. HOME-close, an unrecorded fault, or a lost final write cannot be told apart here.

## 7 The PGO training dumps

The console copy that arrived as `switch-logs/pgo/` held 89 `.gcda` files and `volcados.txt`; the `.gcda` files now
live in `pgo/cod2/` (ignored, never committed) and `volcados.txt` is not in the tree. Its two lines were
`volcado 1: 17591 ms` and `volcado 2: 13491 ms`. There was no `cod2_*.log` in that copy and no `.gcno` (`.gcno` count in
the repository: 0).

The dumper (`app/src/cod2_pgo.cpp`) sleeps 180 s, calls `__gcov_dump()`, `__gcov_reset()`, and repeats. Two completed
dumps therefore mean the instrumented build ran for **at least about six minutes**, and libgcov accumulates across
dumps, so the files hold both windows combined. The two dumps took 17.6 s and 13.5 s. The files' mtimes are all
2026-10-25 12:21:21-22, i.e. the copy time (the 20 cod2 logs were copied at 12:10), not the run.

Coverage from `aarch64-none-elf-gcov-dump -l` over all 89 files:

| measure | value |
|---|---:|
| instrumented functions | 27,266 |
| functions with at least one non-zero arc | 6,517 (23.9 %) |
| counter entries / non-zero | 380,511 / 58,641 (15.4 %) |
| total arc hits | 106,187,869,278 |
| objects: generated code / port+SDK | 67 / 22 |
| `OBJECT_SUMMARY runs=` | 1 in all 89 files |

Selected objects: `cod2_nativo_dibujos.cpp` 74.3e9 hits (1,454 functions, 1,062 all-zero); `cod2_crt_nativo.cpp`
186.9e6 (31/26); `cod2_d3d_registros_nativo.cpp` 74.1e6 (54/45); `cod2_espera_anillo.cpp` 581,703 (79/66);
`cod2_video_bink_nativo.cpp` 1.14e6 (56/46); `cod2_pgo.cpp` 5.1e6 (9/4).

The profiles were then copied into `pgo/cod2/` (89 files with the same names and sizes, mtimes 2026-10-25 12:21:21)
and a non-instrumented rebuild was linked from them. `app/out/optimizar-pgo-usado/cod2.nro` today holds the final
2026-10-25 13:46 build, 47,446,213 bytes, SHA-256 `34EB9925…`; the 13:02 pre-fix build (`CD520DA4…`) is preserved in
`app/out/optimizar-pgo-usado-antes/`. The build directory `app/out/pgo-usar/` records `COD2_PGO=usar`
(`CMakeCache.txt`), and `tools/comprobar_pgo.py` proves that the link consumed `pgo/cod2/` (see
[optimizing-cod2.md](optimizing-cod2.md)). **No log in this repository measures either trained build**: the console
logs were copied at 12:10, before the first one was linked.

**Proves:** the instrumented build ran for at least two 3-minute dump intervals, with the native renderer drawing, the
CRT hooks, the dirty-register emitter, the ring wait and Bink video exercised, and the dump path working on the
console (13-18 s per dump). The generated code executed about a quarter of its functions.

**Does not prove:** no scene or level (arcs only; 76 % of functions never ran, which shows the run was partial, not
that they are dead); no session duration beyond the two dump intervals; no FPS, frame time or GPU time for the
training build (no log, and none of the 20 logs can be assigned to it, section 2) or for the trained rebuild; no
source-level coverage or hot-function list without the matching `.gcno`.

## 8 The A/B of 2026-10-25: the profile-guided build against the release

Two fresh launches, compared. A = `switch-logs/pgo-logs/` (the profile-guided NRO, `34EB9925…`, image span
`0x1F42000`), B = `switch-logs/optimizar-release-logs/` (the release NRO, `28215e5c…`, span `0x1E30000`). Both are
one session each, ~8 minutes, no crash file, neither ends at a normal exit (B's log ends mid-line). Settings are the
same: `[ajustes]` byte-identical modulo timestamp, renderer `Sistema grafico nativo`, clocks 1020.0/460.8/2131.2 MHz,
core mask 0x7, guest 480/1286 MB. Same level (`moscow.ff`), same opening; the runs diverge after about frame 390.

The span cannot tell the final PGO NRO from the pre-fix one - both have `.text` ending at `0x1F41D98` and both NROs are
47,446,213 B - and no log carries the binary's hash. The PGO run is from that family; which of the two links it ran is
not established.

**The denominator is the presented-frame counter, not the `C6` lines.** `[presentador] adquisicion anticipada: N de M
fotogramas` counts presents exactly, every 600. The `C6 forma del fotograma` line is a *submission* report: it is
emitted on shape change and every 20 s (`app/src/cod2_nativo_dibujos.cpp`), and the renderer makes more than one
submission per rendered frame (`UsarRanura`, same file). Dividing by `C6` lines inflates the rate by that factor -
that is why a `C6`-based reading gives ~28-30 FPS where the counter gives ~20. The `[tiron] fotograma de` line is
emitted from `Presentar()` (`app/src/cod2_nativo_destinos.cpp`), so it *is* a per-presented-frame census and belongs
on the same denominator.

Both runs also present a frozen image for a while at 60 Hz - the game stopped, not slowed: B for **50.7 s** between
frames 1405 and 4405, with the app's own watchdog reporting it (`[vigilante] 5 s sin que se mueva ni un registro …
esto no es lentitud: esta parado`, `[error]`, and recovery `despues de 25 s parado`), and A for 10.0 s. Those windows
are removed below; counting them as 60 FPS would flatter whichever run froze longer.

| | A, profile-guided | B, release |
|---|---:|---:|
| presented frames (counter) | 9,600 in 447.8 s | 11,400 in 460.2 s |
| of those, frozen at 60 Hz | 600 in 10.0 s | 3,600 in 50.7 s |
| **gameplay** | **9,000 in 437.7 s = 20.56 FPS** | **7,800 in 400.1 s = 19.49 FPS** |
| frames over 60 ms (`[tiron]`) | 2,546 = **28.3 %** | 2,624 = **33.6 %** |
| slow-frame mean / median | 70.9 / 66.8 ms | 74.2 / 67.1 ms |
| profiler `juego` column, median | 21.30 FPS (46 reports) | 19.90 FPS (44 reports) |
| profiler `juego` column, mean | 21.38 | 20.28 |

**Result: the profile-guided build is faster by about 5 % - 20.56 against 19.49 FPS - and it produces fewer slow
frames, 28.3 % against 33.6 % of presented frames.** Three independent denominators agree on the direction: the
presented-frame counter (+1.07 FPS, +5.5 %), the profiler's own per-report `juego` column (+1.40 FPS on the median),
and a scene-shape-class comparison of the `C6` samples (-1.93 ms per frame, 95 % CI [-2.71, -0.42], 10 classes both
runs share at equal SoC temperature).

What the number is not: it is **one session per build**, no repeat, and the two runs are not the same playthrough -
they leave the same opening after ~frame 390 and only six short stretches (1,684 `C6` anchors, ~43 s) can be matched
frame to frame. Every content-matched stretch is pinned to the 60 Hz display cap (median 17.0 ms in both), so it
cannot discriminate anything; the whole paired analysis is silent by construction, and the 5 % comes from unpaired
denominators. A cannot be pinned to the final or the pre-fix link. B spent 50 s frozen and A 10 s. Treat 5 % as the
order of the effect, not a tenth of a decimal.

Reproduce with:

```powershell
python tools/comparar_consola.py switch-logs/pgo-logs switch-logs/optimizar-release-logs
python tools/comparar_consola.py --autotest
```

## 9 Reproducing the checks

```powershell
Get-FileHash app/out/optimizar-release/cod2.nro -Algorithm SHA256
C:/devkitPro/devkitA64/bin/aarch64-none-elf-readelf.exe -S -W app/out/optimizar-release/cod2 | Select-String '\.text\s+PROGBITS'
C:/devkitPro/devkitA64/bin/aarch64-none-elf-nm.exe -C --defined-only -n app/out/optimizar-release/cod2
C:/devkitPro/devkitA64/bin/aarch64-none-elf-objdump.exe -d --start-address=0x400 --stop-address=0x460 `
  app/out/optimizar-release/cod2
C:/devkitPro/devkitA64/bin/aarch64-none-elf-gcov-dump.exe -l pgo/cod2/<file>.gcda
```

Counting and intervals: `Select-String` for `[tiron] fotograma de`, `C6 forma del fotograma`, `C6 contadores: pases`,
`C6 etapas`, `C2: presentar`, `adquisicion anticipada` and `GPU real por Swap` in the `cod2_*.log` file named in each
table row. The 20 s frame count is the `(N)` of the `C2: presentar` line, not the `trabajos de GPU` count, which is
two per frame in some intervals (`cod2_018.log:3516` reports 370 works for 186 frames). For the A/B above, frames are
the `adquisicion anticipada` counter and slow frames the `[tiron]` census, both per presented frame.
