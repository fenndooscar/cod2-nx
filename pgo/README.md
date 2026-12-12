# Profiles for profile guided optimization

`pgo/cod2/` holds the Call of Duty 2 profile recorded on 2026-10-25. It is game-derived: a `.gcda` counts how often
each recompiled function ran, and every recompiled function is named after its [guest](../docs/glossary.md#guest)
address. The profile stays ignored and must never be committed (AGENTS.md rule 1 and trap 3); `.gitignore` covers
`pgo/*/*.gcda` and `pgo/*/volcados.txt`, and those rules must stay. This README is the only tracked file under
`pgo/`; the profile folders exist on the build machine and are not committed.

The GCC profiles deleted from the NFSMW fork do not describe CoD2 and must never be restored: a profile matches a
function by a fingerprint of its name, so a profile recorded for one game is worthless for another. The main game
tree uses `pgo/cod2/`.

The [checked optimization report](../docs/optimizing-cod2.md) describes the source changes and the profile-guided
build. An instrumented NRO is a training executable, not a trained release and not evidence of an FPS gain.

## The CoD2 profile that exists now

- **Origin.** 89 `.gcda` files, 1.95 MB, flat names with `#`, copied from `switch-logs/pgo/`. They were recorded on
  the console from the training NRO `app/out/optimizar-pgo/cod2.nro` (53,569,733 B, SHA-256 `f87e4d57…`).
- **Coverage.** The console copy's `volcados.txt` reports two completed dumps, 17,591 ms and 13,491 ms. The
  dumper's period is 180 s, so the recording covers at least about six minutes of play. `gcov-dump` reads 27,266
  instrumented function records, of which 6,517 (23.9 %) executed at least one arc. The native paths were
  exercised: `cod2_nativo_dibujos` 74.3e9 hits, `cod2_crt_nativo` 186.9e6, `cod2_d3d_registros_nativo` 74.1e6,
  `cod2_espera_anillo` 581,703 and `cod2_video_bink_nativo` 1.14e6.
- **They match this tree.** The newest source compiled into the training ELF was written at 19:43 on 2026-10-17 and
  the ELF at 20:28, and the line-number checksums stored in the `.gcda` match the current generated sources for
  all 20,944 generated guest records (the other 6,322 of the 27,266 are not generated guest functions). Changing
  the training binary, the source, the compiler or the build folder invalidates the set: keep a separate set per
  binary.
- **They are ignored.** `git check-ignore` confirms that `pgo/*/*.gcda` matches `pgo/cod2/`, and `git status` does
  not show the files. Do not remove that rule and do not commit them.

`tools/pgo_generar.ps1` wraps step 1 and prints the collection steps. The console protocol that compares the trained
build against the release is [docs/ab-testing.md](../docs/ab-testing.md).

Two verification commands, from the repository root (use the build folder and map of your own build; the paths below
are the ones this tree used):

```powershell
python tools/comprobar_pgo.py --build app/out/pgo-usar --pgo pgo/cod2
python tools/comprobar_orden.py --map app/out/optimizar-pgo-usado/cod2.map
```

The first proves that a `COD2_PGO=usar` build is set up to consume this profile: the compile flags of all 90 target
objects, the link flags, the `.gcda` inventory and a nonzero counter total. It fails when the cache says PGO is off
or when `-fprofile-prefix-path` is written with forward slashes; `--muestra` recompiles one translation unit with
and without the profile and shows the code differs. The second reads the link map: the functions the script names
that were placed are in the requested order, including the `.text.hot.<symbol>` sections of a profile-guided build;
it passes with 1006 of 1015 functions placed and the 9 known exceptions.

The trained NRO from that run is `app/out/optimizar-pgo-usado/cod2.nro`, 47,446,213 B. No console log measures it
yet; the next step is a matched-scene console comparison against the release NRO. Do not present it as a measured
speed-up.

## Build and collect a CoD2 profile

1. Preserve a normal release NRO. Build the instrumented executable with native Windows CMake:

   ```powershell
   & tools/build.ps1 -MesaSdk C:\path\to\mesa-sdk\opt\devkitpro\portlibs\switch `
     -CMake 'C:\Program Files\CMake\bin\cmake.exe' -Pgo generar
   ```

   [The build script](../tools/build.ps1) reconfigures even when its cache already exists. `-BuildDirectory` can
   select a separate output folder; the first build there also builds its dependencies. Keep the matching source,
   build path, compiler and graphics settings while training and consuming the profile.

2. Put the training NRO in place of the program in the existing SD installation. Keep the same shader library,
   game data, settings and save layout. No SD layout change is required. Play for at least **six minutes** across
   representative scenes: a busy outdoor area, interiors, action, and a load/resume. Skip long intro movies if
   possible so gameplay dominates the counters. Instrumentation can make this build slower than the release.

3. The existing [profile dumper](../app/src/cod2_pgo.cpp) writes to `sdmc:/switch/cod2-nx/pgo/` every three minutes.
   Confirm that this folder contains nonempty `.gcda` files and that `volcados.txt` reports a completed dump before
   ending the run. HOME can terminate the app without normal exit, so do not rely on exit-time dumping. Multiple
   completed dumps/runs with the **same training binary** accumulate counters. When changing that binary, keep
   the previous SD profile set separately and start a fresh matching set; a relink can change GCC's profile stamps.
   Source or compiler changes also require new matching data.

4. Copy the `.gcda` files from that SD folder into `pgo/cod2/` on the build machine. Preserve the flat filenames,
   including `#` separators. A name is the object's path relative to the build folder, with `#` instead of `/`.

5. Rebuild with the recorded data:

   ```powershell
   & tools/build.ps1 -MesaSdk C:\path\to\mesa-sdk\opt\devkitpro\portlibs\switch `
     -CMake 'C:\Program Files\CMake\bin\cmake.exe' -Pgo usar
   ```

   An empty profile folder now stops configuration instead of silently producing an untrained build. Compare the
   resulting release against the untrained release in the same scene, clocks and settings. Do not compare release
   FPS against the instrumented training build.

6. Omit `-Pgo` to return to a normal build without profiles. This now clears an earlier cached PGO mode too.

Compiling on the PC creates no console dump. The SD write path and the coverage above are proven by the 2026-10-25
set; what is not measured is the benefit of the trained executable on the console. The codegen
register-localization flags remain off in both current variants until their independent safety gates are resolved.

Build details and GCC path/fingerprint caveats are in [building](../docs/building.md#the-pgo-profile),
[the console evidence](../docs/console-runs.md) and [toolchain notes](../docs/toolchain.md).
