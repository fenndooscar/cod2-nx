# Console A/B: what to build, what to run, how to read it

The console is the only place the renderer and codegen gains can be measured. This page is the protocol; the
comparison itself is `tools/comparar_consola.py`, whose `--autotest` passes 57 checks and which produced the
descriptive comparison in `docs/console-runs.md`.

## 1. The four codegen builds

Two changes are in the release shape and have to be isolated: `skip_msr` and plain guest memory. `tools/ab_codegen.ps1`
builds one variant at a time, writes `app/out/ab-<variant>/cod2.nro`, and restores `app/overrides.toml` and the
generated code in a `finally` block:

| Variant | `skip_msr` | guest memory | Isolates |
|---|---|---|---|
| `base` | false | volatile | the reference |
| `sin-msr` | false | plain + barriers | plain memory alone |
| `sin-plain` | true | volatile | `skip_msr` alone |
| `actual` | true | plain + barriers | the release shape |

```powershell
powershell -ExecutionPolicy Bypass -File tools\ab_codegen.ps1 -Variante base `
  -MesaSdk C:\mesa-sdk\opt\devkitpro\portlibs\switch
# then sin-msr, sin-plain, actual
```

`-DryRun` prints the commands without changing anything. Each variant is a full NRO; keep the four files named by
variant. The renderer cache needs no build: `cod2_nativo_cache_vertices` and `cod2_nativo_cache_indices` are runtime
cvars (init-only, so restart after changing them).

## 2. The run

- One scene and one save per comparison, the same route and the same settings. Outdoor combat is the target load;
  the display cap hides CPU cost in light scenes.
- Set the same clock profile on every run (sys-clk or the port's own setting) and note it.
- Three launches per variant, at least three minutes each. Record the SD logs: `cod2_*.log` and `rex/rex_perfil.log`
  in separate folders under `switch-logs/`.
- Do not compare a run with a different route as if it were the same content. The tool reports content-aligned
  blocks separately from the whole-run medians for this reason.

## 3. The comparison

```powershell
python tools/comparar_consola.py switch-logs/ab-base switch-logs/ab-actual
```

Read the `SUMMARY`: the whole-run medians are descriptive when the routes differ; the content-aligned blocks (same
scene fingerprint) are the evidence, and they are often pinned at the display cap. The per-scene-shape block
(unpaired, uncapped) is the one that shows a CPU difference; its bootstrap CI is in the report. A result whose CI
crosses zero is not a win.

The existing `pgo-logs` vs `optimizar-release-logs` comparison in `docs/console-runs.md` was produced this way and is
descriptive: one session per build, different content windows, and the C6 series is sampled. A new A/B must be run on
the console; it has not been run here.

## 4. After the winner

- Choose the variant, keep its `app/overrides.toml` setting, and regenerate.
- Retrain PGO against that binary (`tools/pgo_generar.ps1`, `pgo/README.md`): the current `pgo/cod2` set predates the
  generated code and `tools/comprobar_pgo.py` correctly refuses it.
- For the geometry cache, watch `[nativo] cache de geometria (10 s)` and the guard warnings; a range that keeps
  failing the guard is copied every draw and needs its writer stamped, not a cache tweak.
