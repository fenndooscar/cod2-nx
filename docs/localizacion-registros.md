# Register localization: the gate

The four *"as local"* flags of the code generator — `cr_as_local`, `non_volatile_as_local`, `xer_as_local`,
`ctr_as_local` — are **off, and stay off until this gate passes on Call of Duty 2 itself**. They are the biggest
codegen win in the fork (the condition register, XER, CTR and r14-r31 become C++ variables instead of fields of the
context), and they are also the change that fails *silently*: a function that reads a register before writing it, or
a tail chunk that a split function jumps into, receives **zero** instead of the value the 360 code had.

This page records what is measured today, what still blocks each flag, and how to run the checks. The mechanism
itself is in [toolchain.md](toolchain.md#registers-as-c-locals); the measured claims are in
[optimizing-cod2.md](optimizing-cod2.md#register-localization-is-still-gated).

Two files are part of this gate and neither is enabled: [`app/compartir_registros.toml`](../app/compartir_registros.toml)
(the candidate `share_registers` list) and [`tools/setjmp_locales.py`](../tools/setjmp_locales.py) (the
setjmp/longjmp check and fix). `app/overrides.toml` is untouched.

## What the flags need

| Flag | What becomes a local | What has to be true before it can be on |
|---|---|---|
| `cr_as_local` | `cr0`-`cr7` | no function reads a condition-register field before writing it; no setjmp/longjmp site loses its `cr` locals |
| `non_volatile_as_local` | `r14`-`r31`, `f14`-`f31`, `v64`-`v127` | every piece of a split function that is *entered with registers set* is marked `share_registers`; every setjmp site is protected |
| `xer_as_local`, `ctr_as_local` | `xer`, `ctr` | the same two checks, plus `skip_lr` must stay off (the game reads `ctx.lr`) |

`share_registers` makes a function keep its registers in `ctx`, and makes whoever branches to it write the locals it
has declared into `ctx` first and read them back afterwards (`emit_call_sharing_registers`, in
`sdk/src/codegen/builders/context.cpp` and `control_flow.cpp`). It is a per-address mark under `[functions]`.

## The checks, and what each one can and cannot say

| Command | Answers | Does not answer |
|---|---|---|
| `python -B tools/setjmp_locales.py` | per setjmp site, the register locals a longjmp could clobber (liveness + "a call can still follow") | whether the *callee* of a call sees the right values |
| `python -B tools/setjmp_locales.py --verify` | are all sites in functions with register locals protected? exits 1 if not | nothing else; with the flags off it is trivially ok |
| `python -B tools/comprobar_flujo_cr.py` | per-bit CR dataflow over the reachable CFG, direct-call summaries, liveness | calls it cannot resolve (11,183 functions here), indirect targets, native overrides |
| `python tools/lee_antes.py app/generated/default` | lexical read-before-write candidates, bare and `ctx.*` | no CFG: zero candidates proves nothing |
| `python -B tools/comprobar_compartir_registros.py` | compiles the SDK's own emitter output: copy-back, context isolation, indirect target and LR order | the generated game code; it does not model whole-program flow or setjmp |

## Where the code is today

Measured on `app/generated/default` (66 `cod2_recomp.*.cpp`, 21,017 functions) on 2026-12-12:

- 19 `ppc_setjmp(` sites in 11 files (the 20th occurrence of the string is the macro in `cod2_pch.h`).
- 15 functions declare `PPCContext env{}` (the `env = ctx; … ctx = env;` snapshot around each site).
- **0** functions declare a register local: `grep -c 'PPCCRRegister cr[0-7]{};' cod2_recomp.*.cpp` and the same for
  `PPCRegister r14`-`r31` both print 0. That is what "the flags are off" looks like in the generated code, and it is
  the quickest way to confirm a flag did *not* take effect after a regeneration.

## The setjmp / longjmp gate

The generator turns `bl 0x8229F930` (the `setjmp_address` root key in `app/overrides.toml`) into

```c++
env = ctx;
temp.s64 = ppc_setjmp(ctx.r3.u32);
if (temp.s64 != 0) ctx = env;
```

so a longjmp puts back the *context* as it was at the site. The game's own pair is at `0x8229F930` (setjmp) and
`0x8229BF80` (longjmp), and the buffer it maintains is:

| Offset | Contents |
|---:|---|
| 0-136 | `f14`-`f31` |
| 144 | `r1` |
| 152 | `r13` |
| 160-296 | `r14`-`r31` |
| 304 | the 32 condition bits, packed by one `mfcr` |
| 308 | LR |
| 312 | a validity flag (non-zero means "call `RtlUnwind` instead of restoring") |

Read out of this game's generated code: `cod2_recomp.4.cpp:19041` writes exactly those fields and returns 0;
`cod2_recomp.43.cpp:18907` loads them back and ends with an `mtcr` that writes `ctx.cr0`-`ctx.cr7` field by field.
No VMX register and no CTR/XER is part of it.

With the flags on, those are C++ locals and `ctx = env` does not carry them. The local keeps an indeterminate value
across the longjmp (C11 7.13.2.1), and in the MW2 builds GCC left it at whatever it held when the longjmp happened.
`--fix` copies the setjmp-time values into `sj_*` variables before the call and puts them back on the error path,
with an `asm volatile("" : "+m"(sj_*))` so the compiler cannot coalesce the copy with the register local itself (in
the MW2 build it did exactly that and the recovery path read `table[r26 + i*4]` with `r26 = 0x9002`).

`python -B tools/setjmp_locales.py` on today's tree prints 19 lines. Four of them are sites where a register is both
live after the site and written after it on a path where a call (a possible longjmp) can still follow:

| Function | Site | Register |
|---|---|---|
| `sub_82316FC0` | `cod2_recomp.10.cpp:22722` | `r28` |
| `sub_82403320` | `cod2_recomp.18.cpp:32850` | `r30` |
| `sub_82374B38` | `cod2_recomp.8.cpp:28797` | `r29`, `r31` |
| `sub_8222B560` | `cod2_recomp.9.cpp:14037` | `r27` |

Of the other 15, three have no register live after the site at all (sites 6, 9 and 14), and twelve have registers
live after it but none of them written again before it is read. Those four sites are what would corrupt after a
`Com_Error` longjmp the moment `non_volatile_as_local` (or `cr_as_local`, for a `cr` local) is on and `--fix` has not
run. With the flags off, nothing is clobbered: every register is in `ctx` and `ctx = env` restores it, which is why
`--verify` passes today and why its pass means nothing yet.

`--fix` only rewrites sites inside a function that declares register locals, so on today's tree it is a no-op (it
reports `0 sites rewritten`). It is idempotent, and it has to run by hand after every code generation, like
`tools/lee_antes.py`: `tools/codegen.sh` does not call it.

```
$ python -B tools/setjmp_locales.py --self-test
setjmp_locales --self-test: statement model, liveness, ctx/local forms, fix and idempotence: ok

$ python -B tools/setjmp_locales.py --verify
setjmp_locales --verify: ok (19 sites in 11 files; none in a function with register locals, so nothing to protect while the flags are off)

$ python -B tools/setjmp_locales.py
sub_82316FC0 cod2_recomp.10.cpp:22722 site 1: live after setjmp r28; also written after it: r28
...
sub_8222B560 cod2_recomp.9.cpp:14037 site 19: live after setjmp r27; also written after it: r27
setjmp_locales: 19 setjmp sites in 11 files, 4 unprotected with locals that a longjmp may not restore
```

## What still blocks `cr_as_local`

1. **The counterexample at `0x820EF8F8`.** The jump table sends case 21 (`cod2_recomp.20.cpp:3740`) to
   `loc_820EF984` and from there to `loc_820EF98C`, which is `bltlr cr6` — and no statement of the function writes
   `cr6` on that path (the `cmplwi cr6` calls exist only on the case 13/14 paths). On the 360 it reads the caller's
   CR6. With `cr_as_local` it reads a zero-initialised local. Nothing in the generated C++ calls the function, so it
   can only be entered indirectly; that is why it cannot be dismissed as dead, and it is the one site
   `comprobar_flujo_cr.py` reports as `CONTEXT_INPUT_CANDIDATE`. Marking `0x820EF8F8` `share_registers` is the static
   fix: the function keeps `cr` in `ctx`, so the read is whatever the caller synced.

2. **The 28 incoming `mfcr` bit reads, all in `0x8229F930`.** They are the 4 bits of `cr1`-`cr7` (cr0's four are
   preceded by the `cmpwi` that defines cr0) of the packed `mfcr` the setjmp stores at buffer+304, and of course it
   reads them before writing: a setjmp exists to capture the registers it was handed. The function has **no call
   site** in the generated code — every direct `bl 0x8229F930` became `ppc_setjmp` — so today its translated body is
   unreachable, and with `cr_as_local` it would store zeros into the buffer that `ppc_longjmp` never reads (the port
   jumps through the host's `jmp_buf` map instead). It is not a live bug, it is a piece that must never be localized.
   Its longjmp counterpart (`0x8229BF80`) is the same story: every call site is emitted as `ppc_longjmp`, and the
   translated body restores `ctx.cr0`-`ctx.cr7` field by field, which no caller would read either.

3. **The 38 `env = ctx` / `ctx = env` statements in 15 functions.** They snapshot the context, not the locals. This is
   a mechanism gap, closed by `tools/setjmp_locales.py --fix` on the 19 sites, not by an address list.

4. **The gate itself does not pass, and cannot pass on this code.** `python -B tools/comprobar_flujo_cr.py` takes
   about a minute and ends with `GATE=BLOCKED blocking-sites=45374`: 11,183 of 21,017 functions are unresolved to it,
   and those sites are in eight categories — `UNRESOLVED_CALLEE` 39,137/9,972, `UNRESOLVED_INDIRECT` 3,851/1,673,
   `UNRESOLVED_EXTERNAL` 1,719/756 (the CRT: `RtlEnterCriticalSection` and friends), `UNRESOLVED_CONTEXT_EFFECT`
   541/278 (`ppc_trap`), `UNRESOLVED_NONLOCAL` 44/34 (the setjmp/longjmp sites), `UNRESOLVED_SNAPSHOT` 38/15,
   `UNRESOLVED_LOOP` 16/3 (a `for` loop it does not model), and the single `CONTEXT_INPUT_CANDIDATE` at
   `sub_820EF8F8`. Those counts are **not** a count of CR bugs (the tool says so itself: `PASS applies only to
   modeled supplied C++`), but they are the reason "`cr_as_local` is safe" cannot be asserted from static analysis
   here.

## What still blocks `non_volatile_as_local`

The same question for r14-r31 / f14-f31 / v64-v127 has no per-bit gate, so the list comes from the read-before-write
dataflow of the inherited `read_before_write.py` run over this tree with the `ctx.` prefix stripped (see the recipe
below). It reports **72** functions that read a register before writing it; 4,436 more only save it to the frame
first, which is harmless. `tools/lee_antes.py`, which is lexical only, reports 84.

The 72 split into:

| How it is entered | Count | Markable now? |
|---|---:|---|
| conditional branch, jump-table case, or `b` from the parent (the registers arrive from the parent) | 16 | yes |
| `bl`, and the caller primes the register (fragments of split functions, mostly `0x8229Bxxx`-`0x822Bxxxx`) | 31 | yes |
| no call site and no branch to it anywhere in the generated code, no `__save`/`__rest` call | 1 | yes (marking is a no-op today, but that is the only safe choice if it is ever reached) |
| `bl`, **and** calls `__savegprlr` / `__restgprlr` | 11 | **no** |
| no call site, **and** calls `__savegprlr` / `__restgprlr` | 11 | **no** |
| the two CR pieces above (`0x820EF8F8`, `0x8229F930`) | 2 | yes: a `cr` read is the whole point of one, and the setjmp body must never be localized at all |

The 22 that cannot be marked are the residue: `share_registers` makes the caller copy the function's registers back
out of `ctx` after the call, and the generator elides `__savegprlr`/`__restgprlr` when `non_volatile_as_local` is on
— on purpose, because the helper bodies are generated as ordinary functions and would then have locals of their own
and scribble zeros into the caller's frame (`sdk/src/codegen/builders/context.cpp:228-236`). The copy-back would then
take the function's own last values as if they were the restored ones. Fixing that is a codegen change (the helpers
have to keep working for a `share_registers` caller), not a longer address list.

There is a second, structural limit: `emit_call_sharing_registers` hands over the locals the emitter has *declared so
far at that call site* — an emission-order set, not a liveness analysis. A register first used after the call, or on
a later back edge, is absent from the handoff. A runtime A/B is therefore the only real check, and it is why the
candidate list is a list and not a fix.

## The candidate list

[`app/compartir_registros.toml`](../app/compartir_registros.toml) holds the 72 addresses with the evidence for each:
the register that is read before it is written, the first statement that reads it, and how the function is entered.
50 are active, 22 are commented out with the reason (the `__save`/`__rest` group above). It is **not** in
`app/cod2_manifest.toml` and **not** merged into `app/overrides.toml`, so nothing reads it.

Two things to know before merging it:

- **Precedence.** The manifest includes `overrides.toml` and then `huecos.toml`, and a later `[functions]`
  declaration *replaces* the earlier one whole (`insert_or_assign` in `sdk/src/codegen/config.cpp`; it does not merge
  fields). **17** of the 50 active addresses — the 16 branch-reached pieces plus `0x82482C14` — and one blocked one
  (`0x822E6F68`) are already declared in `app/huecos.toml`, with `{}`. A `share_registers` line added for them in
  `overrides.toml` would be silently dropped. They need a final overlay included *after* `huecos.toml`, or the mark
  on the `huecos.toml` line — and that file is generated by `tools/huecos.py`, so the mark there is lost on the next
  regeneration. The other 33 can go straight into `overrides.toml` under `[functions]`.
- **The root keys.** Uncommenting `cr_as_local` anywhere below `[functions]` puts it inside that table: the codegen
  does not read it and does not complain (the warning at the top of `overrides.toml`). Confirm the flag took effect
  by looking for `PPCCRRegister cr6{};` in the generated code, not by reading the config.

## How to run the gate

From the repository root, with the generated tree in place:

```sh
python -B tools/setjmp_locales.py --self-test          # the tool's own asserts
python -B tools/setjmp_locales.py --verify             # must print ok; must be re-run after every codegen
python -B tools/setjmp_locales.py                      # the per-site forecast
python -B tools/comprobar_flujo_cr.py                  # ~60 s, exits 1 and prints GATE=BLOCKED today
python tools/lee_antes.py app/generated/default        # 84 lexical candidates today
python -B tools/comprobar_compartir_registros.py       # needs a host C++ toolchain with a standard library
```

`comprobar_compartir_registros.py` compiles and runs the SDK's emitter output; on this machine the plain `clang++`
on `PATH` has no C++ standard library, so it was run from an MSVC environment:

```sh
cmd.exe /c "call \"C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat\" && python -B tools\comprobar_compartir_registros.py"
# shared register copy-back, context isolation, indirect targets and LR: 18 cases ok
```

To re-derive the non-volatile list (the inherited tool only sees bare register names, which today's code does not
have), run it over a copy of the tree with the `ctx.` prefix removed from the registers the flags would localize and
with `__imp__` removed from the call sites `tools/llamadas_directas.py` rewrote. Nothing is written inside the
repository:

```sh
python - <<'EOF'
import re, pathlib
src, dst = pathlib.Path("app/generated/default"), pathlib.Path("../cod2-norm")
dst.mkdir(exist_ok=True)
REG = r"(?:r(?:1[4-9]|2\d|3[01])|f(?:1[4-9]|2\d|3[01])|v(?:0|1[4-9]|[2-5]\d|6\d|[7-9]\d|1[01]\d|12[0-7])|cr[0-7]|ctr|xer)"
pat = re.compile(r"ctx\.(" + REG + r")\b")
for p in src.glob("cod2_recomp.*.cpp"):
    t = p.read_text(encoding="utf-8", errors="surrogateescape")
    (dst / p.name).write_text(pat.sub(r"\1", t).replace("__imp__sub_", "sub_"),
                              encoding="utf-8", errors="surrogateescape")
EOF
python ../mw2nx/tools/read_before_write.py --gen ../cod2-norm   # the mw2nx checkout, outside this repo
```

That prints one line per function with the registers, how it is reached (`bl` / `b` / `cond` / `jt` / `indirect
only`) and the first read, and ends with `TOTAL 72 functions read registers before writing them`. Its `KNOWN` table
is Need for Speed's; ignore it.

## How to turn a flag on, and back off

In this order, one at a time, with a console run in between (the order is the one `app/overrides.toml` suggests):

1. `cr_as_local = true` at the **root** of `app/overrides.toml`, plus the two `cr` entries of the candidate list.
   Regenerate; confirm `PPCCRRegister cr6{};` appears; `python -B tools/setjmp_locales.py --verify`; run
   `comprobar_flujo_cr.py` and read its output by hand; boot.
2. `non_volatile_as_local = true` with the candidate list merged (respecting the precedence note), then
   `python -B tools/setjmp_locales.py --fix` **after** the codegen and `--verify`. A longjmp without the fix restores
   the context only.
3. `xer_as_local`, then `ctr_as_local`. `skip_lr` stays off: the game reads `ctx.lr`.

To turn one off: comment the root key and regenerate. Nothing in the generated tree has to be undone — but a tree
that was generated with the flags on and then edited by `--fix` must not be reused after the flags are off: the
`sj_*` copies then read registers that no longer exist as locals and the generated code will not compile.

## What was not verified

- Nothing in this file has run on the console. There is no A/B for any of the flags, and no build was made with them.
- The candidate list is derived from static analysis of one generation. It was not executed, and 22 of its addresses
  cannot be marked at all with the current emitter.
- Reachability is static: the two CR pieces and the 12 fragments with no call site can only be reached through a
  pointer whose value is in guest data, which this analysis cannot see. They are marked "no direct call site", not
  "dead".
- `comprobar_flujo_cr.py` is `BLOCKED`, so this page claims no CR safety; it records one counterexample, one
  classification and the reason no proof is available.
