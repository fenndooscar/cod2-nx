"""cod2 - register locals across the game's setjmp/longjmp: report, verify, and fix the generated code.

The generator turns `bl 0x8229F930` (setjmp_address in app/overrides.toml) into
    env = ctx;
    temp.s64 = ppc_setjmp(ctx.r3.u32);
    if (temp.s64 != 0) ctx = env;
so a longjmp restores `ctx` as it was at the setjmp site. The game's own setjmp (0x8229F930, read out of
app/generated/default/cod2_recomp.4.cpp) writes exactly this to the buffer in r3:

    0..136    f14-f31
    144       r1
    152       r13
    160..296  r14-r31
    304       CR, packed from the 32 condition bits (one mfcr)
    308       LR (mflr)
    312       a validity flag, cleared to 0

and its longjmp (0x8229BF80) restores those same fields, which is why app/overrides.toml declares the pair.
No VMX register is saved: unlike the MW2 tool this one is ported from, the buffer has no v64-v127. ctr and xer
are not part of a PowerPC setjmp buffer either.

With cr_as_local / non_volatile_as_local those saved registers are C++ locals of each function instead of fields
of `ctx`, and `ctx = env` no longer carries them: after the host longjmp a local changed since the setjmp holds an
indeterminate value (C11 7.13.2.1), and in the MW2 builds GCC left it at the value it had at the longjmp. The 360
code relies on getting the setjmp-time value back, so a site whose function keeps such a register in a local needs
the copy below. `--verify` fails while any such site is unmarked; run it by hand after every code generation
(tools/codegen.sh does not run it).

--fix wraps every site of a function that declares register locals:
    env = ctx;
    {  // setjmp_locales.py: the locals the game's setjmp saves, as they were at the setjmp
    auto sj_cr6 = cr6; asm volatile("" : "+m"(sj_cr6)); ...
    temp.s64 = ppc_setjmp(ctx.r3.u32);
    if (temp.s64 != 0) { ctx = env; cr6 = sj_cr6; ... }
    }
The `asm volatile` is not decoration: in the MW2 build GCC coalesced a plain `const auto sj_r26 = r26;` with r26
itself, dropped the restore as a no-op, and the recovery path read table[r26 + i*4] with r26 = 0x9002 (the value the
normal path had left there) - an access violation on the Server thread. The asm makes the copy opaque, so it keeps
its own stack slot. --fix is idempotent and also upgrades sites written in the older `const auto` form.

With the flags off (their state in app/overrides.toml) no function declares register locals, so nothing can be
clobbered yet and --verify is trivially ok. The default mode still reports, per site, the registers a longjmp could
clobber if the flags were turned on: it reads both the localized `r15` and the `ctx.r15` form, which is why the
forecast works on today's code. Read that report before enabling anything; see docs/localizacion-registros.md.

usage: python tools/setjmp_locales.py [--gen DIR] [--fix | --verify | --self-test]
  --verify     change nothing; exit 1 if a setjmp site in a function with register locals is not protected
  --fix        rewrite the unprotected sites in place (do not commit app/generated: it is ignored on purpose)
  --self-test  assert the statement model, the liveness check and the fix on a synthetic function; no files
"""
import argparse
import contextlib
import io
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "app" / "generated" / "default"
FILES = "cod2_recomp.*.cpp"

SITE = re.compile(r"ppc_setjmp\(")
CALL = re.compile(r"\(ctx, base\);|REX_CALL_INDIRECT_FUNC\(")
MARK = "// setjmp_locales.py: the locals the game's setjmp saves, as they were at the setjmp"
UNFIXED = re.compile(r"^(\t+)env = ctx;\n"
                     r"\1temp\.s64 = ppc_setjmp\(((?:ctx\.)?r3\.u32)\);\n"
                     r"\1if \(temp\.s64 != 0\) ctx = env;\n", re.M)
# The copy, opaque to GCC so it cannot share storage with the register local (see the docstring).
OPAQUE = 'auto sj_{r} = {r}; asm volatile("" : "+m"(sj_{r}));'
OLD_SAVE = re.compile(r"^(\t+)const auto sj_(\w+) = \2;$", re.M)  # the older form, coalesced by GCC
# The registers this game's setjmp saves, as the generator declares them once the flags are on. v is absent on
# purpose: 0x8229F930 saves no VMX register, so there is nothing for a longjmp to put back.
DECL = re.compile(r"^\tPPCRegister (r(?:1[4-9]|2\d|3[01])|f(?:1[4-9]|2\d|3[01]))\{\};$"
                  r"|^\tPPCCRRegister (cr[0-7])\{\};$", re.M)

FN = re.compile(r"^DEFINE_REX_FUNC\((\w+)\)", re.M)
LOCAL = r"r(?:1[4-9]|2\d|3[01])|f(?:1[4-9]|2\d|3[01])|cr[0-7]"
# `ctx.r15` and a localized `r15` are the same register; strip the prefix so one effect() reads both.
PREFIX = re.compile(r"(?<![\w.])ctx\.(?=" + LOCAL + r"\b)")
REG = re.compile(r"(?<![.\w])(" + LOCAL + r")\b")
ASSIGN = re.compile(r"^([A-Za-z_]\w*)(?:\.[\w\[\]]+)*\s*=(?!=)")
STORE_TO_STACK = re.compile(r"^REX_STORE_U(?:8|16|32|64)\(\s*(?:ctx\.r1\.u32|ctx\.r12\.u32|ea)\b[^,]*,\s*"
                            r"((?:r|f)\d+)\.(?:u8|u16|u32|u64|f64|s32|s64)\s*\);$")
COMPARE = re.compile(r"^(cr[0-7])\.(?:compare|setFromMask)\b")  # methods that write the whole field
SELF_MOVE = re.compile(r"^(\w+)\.u64 = \1\.u64;$")  # mr rN,rN (a no-op)
LABEL = re.compile(r"^(loc_[0-9A-F]+):$")
GOTO = re.compile(r"\bgoto (loc_[0-9A-F]+);")


def strip_so(s):
    s = re.sub(r",\s*xer\)", ")", s) if ".compare" in s else s
    return re.sub(r"cr\d\.so = xer\.so;", "", s)


def effect(s):
    """(reads, writes, is_save) of one statement, for the registers the guest setjmp saves.

    is_save marks a store of the register to the frame: the prologue saves r14-r31 before using them, and the
    epilogue reloads them into a local that dies at the return, so those reads are harmless."""
    s = PREFIX.sub("", s)
    if s.startswith(("PPC", "uint", "REX_FUNC_PROLOGUE", "const auto s_")) or SELF_MOVE.match(s):
        return set(), set(), False
    ms = STORE_TO_STACK.match(s)
    if ms and REG.fullmatch(ms.group(1)):
        return {ms.group(1)}, set(), True
    s2 = strip_so(s)
    mc = COMPARE.match(s2)
    if mc:
        return set(REG.findall(s2[len(mc.group(1)):])), {mc.group(1)}, False
    ma = ASSIGN.match(s2)
    lhs, rhs = (ma.group(1), s2[ma.end():]) if ma else (None, s2)
    return set(REG.findall(rhs)), ({lhs} if lhs and REG.fullmatch(lhs) else set()), False


def statements(body):
    """[(text, reads, writes, succs)] with statement-level successors."""
    out, labels = [], {}
    for raw in body:
        s = raw.strip()
        if not s or s.startswith("//"):
            continue
        ml = LABEL.match(s)
        if ml:
            labels[ml.group(1)] = len(out)
            continue
        r, w, _ = effect(s)
        top = raw.startswith("\t") and not raw.startswith("\t\t")
        ends = top and (s.startswith("goto ") or s == "return;" or s.startswith("__builtin_trap"))
        out.append([s, r, w, GOTO.findall(s), ends])
    n = len(out)
    res = []
    for i, (s, r, w, gotos, ends) in enumerate(out):
        succ = {labels[g] for g in gotos if g in labels}
        if not ends and i + 1 < n:
            succ.add(i + 1)
        res.append((s, r, w, succ))
    return res


def check(st, site):
    """(registers written after the site where a call can still follow and live after it, live after the site)."""
    n = len(st)
    # can a call still follow statement i?
    call_after = [False] * n
    changed = True
    while changed:
        changed = False
        for i in range(n - 1, -1, -1):
            v = any(CALL.search(st[j][0]) or call_after[j] for j in st[i][3])
            if v != call_after[i]:
                call_after[i] = v
                changed = True
    # registers written on some path after the site, where a call (a possible longjmp) can still follow
    seen, work, written = set(), [site], set()
    while work:
        i = work.pop()
        if i in seen:
            continue
        seen.add(i)
        if call_after[i]:
            written |= st[i][2]
        work.extend(st[i][3])
    # registers live right after the site (read before written on some path from it): backward liveness
    live = [set() for _ in range(n)]
    changed = True
    while changed:
        changed = False
        for i in range(n - 1, -1, -1):
            out = set().union(*[live[j] for j in st[i][3]]) if st[i][3] else set()
            new = st[i][1] | (out - st[i][2])
            if new != live[i]:
                live[i] = new
                changed = True
    after = set().union(*[live[j] for j in st[site][3]]) if st[site][3] else set()
    return sorted(written & after), sorted(after)


def declarations(text):
    return [next(g for g in m.groups() if g) for m in DECL.finditer(text)]


def fix_function(text):
    """Rewrites the unfixed setjmp sites of one function's text. Returns (text, sites rewritten)."""
    regs = declarations(text)
    if not regs:
        return text, 0

    def rewrite(m):
        tab, r3 = m.group(1), m.group(2)
        save = "".join(f"{tab}{OPAQUE.format(r=r)}\n" for r in regs)
        back = " ".join(f"{r} = sj_{r};" for r in regs)
        return (f"{tab}env = ctx;\n{tab}{{  {MARK}\n{save}"
                f"{tab}temp.s64 = ppc_setjmp({r3});\n"
                f"{tab}if (temp.s64 != 0) {{ ctx = env; {back} }}\n{tab}}}\n")

    text, n_old = OLD_SAVE.subn(lambda m: f"{m.group(1)}{OPAQUE.format(r=m.group(2))}", text)
    text, n = UNFIXED.subn(rewrite, text)
    return text, n + (1 if n_old else 0)


def functions(text):
    """(name, start, end, body, line number of each site) for every DEFINE_REX_FUNC in one generated file."""
    starts = [(m.group(1), m.start()) for m in FN.finditer(text)]
    bounds = [a for _, a in starts] + [len(text)]
    for (name, a), b in zip(starts, bounds[1:]):
        body = text[a:b]
        lines = [body.count("\n", 0, m.start()) + text.count("\n", 0, a) + 1
                 for m in SITE.finditer(body)]
        yield name, a, b, body, lines


def unprotected(gen):
    """Sites in functions with register locals that --fix has not rewritten yet.

    Returns (unprotected, total_sites, sites_in_functions_with_locals, files). Code generated with the flags off has
    no such functions: nothing to protect, and the total is still worth reporting."""
    n = total = local_sites = files = 0
    for path in sorted(gen.glob(FILES)):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "ppc_setjmp(" not in text:
            continue
        files += 1
        total += text.count("ppc_setjmp(")
        for _, _, _, body, _ in functions(text):
            sites = body.count("ppc_setjmp(")
            if not sites or not declarations(body):
                continue
            local_sites += sites
            n += sites - body.count(MARK) + (1 if OLD_SAVE.search(body) else 0)
    return n, total, local_sites, files


def fix(gen):
    files = sites = 0
    for path in sorted(gen.glob(FILES)):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "ppc_setjmp(" not in text:
            continue
        parts, n_file, cut = [], 0, 0
        for _, a, b, _, _ in functions(text):
            new, n = fix_function(text[a:b])
            parts += [text[cut:a], new]
            cut = b
            n_file += n
        parts.append(text[cut:])
        if n_file:
            path.write_text("".join(parts), encoding="utf-8", newline="\n")
            files += 1
            sites += n_file
    left, total, local_sites, _ = unprotected(gen)
    if local_sites:
        print(f"setjmp_locales: {sites} sites rewritten in {files} files; "
              f"{local_sites - left} of {local_sites} sites in functions with register locals are protected "
              f"({total} sites in the tree)")
    else:
        print(f"setjmp_locales: {sites} sites rewritten in {files} files; no function declares register locals "
              f"(the as-local flags are off), nothing to protect ({total} sites in the tree)")
    if left:
        sys.exit("setjmp_locales: some setjmp sites do not have the expected shape; look at them by hand")


def self_test():
    """Asserts on the statement model, the liveness check and the fix. There is no test framework in this repo."""
    assert effect("r15.s64 = 1;") == (set(), {"r15"}, False), "a localized write"
    assert effect("ctx.r15.s64 = 1;") == (set(), {"r15"}, False), "the same write through ctx"
    assert effect("ctx.r3.u64 = ctx.r15.u64;") == ({"r15"}, set(), False), "a read through ctx"
    assert effect("REX_STORE_U64(ctx.r1.u32 + -8, r31.u64);") == ({"r31"}, set(), True), "a prologue save"
    assert effect("REX_STORE_U32(ctx.r31.u32 + 8, ctx.r3.u32);") == ({"r31"}, set(), False), "a store through r31"
    assert effect("ctx.cr6.compare<int32_t>(ctx.r15.s32, 0, ctx.xer);") == ({"r15"}, {"cr6"}, False), "a compare"
    # the summary-overflow copy writes one bit, not the field: it is dropped, not counted as a definition
    assert effect("cr6.so = xer.so;") == (set(), set(), False), "the summary-overflow copy"
    prologue = ["\tREX_FUNC_PROLOGUE();", "\tPPCContext env{};", "\tPPCRegister temp{};", "\tPPCRegister r15{};"]
    # r15 is written before the site and read after it, and never written again: nothing to put back
    straight = prologue + ["\t// li r15,1", "\tr15.s64 = 1;", "\t// bl 0x8229f930", "\tenv = ctx;",
                           "\ttemp.s64 = ppc_setjmp(ctx.r3.u32);", "\tif (temp.s64 != 0) ctx = env;",
                           "\t// bl 0x82000100", "\t__imp__sub_82000100(ctx, base);",
                           "\t// mr r3,r15", "\tctx.r3.u64 = r15.u64;", "\treturn;"]
    # the normal path reuses r15 and calls something; the error path reads r15 wanting the setjmp-time value
    branchy = prologue + ["\t// li r15,5", "\tr15.s64 = 5;", "\t// bl 0x8229f930", "\tenv = ctx;",
                          "\ttemp.s64 = ppc_setjmp(ctx.r3.u32);", "\tif (temp.s64 != 0) ctx = env;",
                          "\tctx.cr0.compare<int32_t>(temp.s32, 0, ctx.xer);",
                          "\tif (!ctx.cr0.eq) goto loc_82000040;",
                          "\t// li r15,1", "\tr15.s64 = 1;", "\t// bl 0x82000100",
                          "\t__imp__sub_82000100(ctx, base);", "\treturn;",
                          "loc_82000040:", "\tREX_GUEST_BARRIER();", "\t// mr r3,r15",
                          "\tctx.r3.u64 = r15.u64;", "\treturn;"]
    for body, expected in ((straight, ([], ["r15"])), (branchy, (["r15"], ["r15"]))):
        st = statements(body)
        site = next(i for i, x in enumerate(st) if SITE.search(x[0]))
        assert check(st, site) == expected, f"setjmp risk {check(st, site)} != {expected}"
    text = "DEFINE_REX_FUNC(sub_82000000) {\n" + "\n".join(branchy) + "\n}\n"
    assert declarations(text) == ["r15"], "only the registers this game's setjmp saves are copied"
    fixed, n = fix_function(text)
    assert n == 1 and MARK in fixed and "r15 = sj_r15;" in fixed, "the site is rewritten"
    assert fix_function(fixed)[1] == 0, "the fix is idempotent"
    assert fix_function("\n".join(straight).replace("\tPPCRegister r15{};", ""))[1] == 0, \
        "a function without register locals is left alone"
    with tempfile.TemporaryDirectory(prefix="cod2_setjmp_") as folder:
        (Path(folder) / "cod2_recomp.0.cpp").write_text(text, encoding="utf-8")
        assert unprotected(Path(folder)) == (1, 1, 1, 1), "one unprotected site in one function"
        with contextlib.redirect_stdout(io.StringIO()):  # fix() reports; the self-test prints one line
            fix(Path(folder))
        assert unprotected(Path(folder)) == (0, 1, 1, 1), "the fix protects it"
    print("setjmp_locales --self-test: statement model, liveness, ctx/local forms, fix and idempotence: ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", type=Path, default=GEN)
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return
    if not a.gen.is_dir():
        sys.exit(f"setjmp_locales: no generated code in {a.gen}")
    if a.fix and a.verify:
        sys.exit("setjmp_locales: --fix and --verify are exclusive")
    if a.verify:
        n, total, local_sites, files = unprotected(a.gen)
        if not total:
            sys.exit(f"setjmp_locales --verify: no ppc_setjmp site in {a.gen}: stale tree, or setjmp_address "
                     f"is gone from app/overrides.toml")
        if n:
            sys.exit(f"setjmp_locales --verify: {n} of {local_sites} setjmp sites sit in a function with register "
                     f"locals but have no longjmp fix: regenerate and run --fix (nothing is committed from "
                     f"app/generated)")
        where = (f"{local_sites} of them in functions with register locals, all protected" if local_sites
                 else "none in a function with register locals, so nothing to protect while the flags are off")
        print(f"setjmp_locales --verify: ok ({total} sites in {files} files; {where})")
        return
    if a.fix:
        fix(a.gen)
        return
    risky_total = sites = files = 0
    for path in sorted(a.gen.glob(FILES)):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "ppc_setjmp(" not in text:
            continue
        files += 1
        for cur, _, _, body, lines in functions(text):
            if not SITE.search(body):
                continue
            protected = MARK in body
            st = statements(body.splitlines())
            seen = 0
            for i, (s, *_rest) in enumerate(st):
                if not SITE.search(s):
                    continue
                risky, live = check(st, i)
                sites += 1
                risky_total += bool(risky) and not protected
                print(f"{cur} {path.name}:{lines[seen]} site {sites}: "
                      f"live after setjmp {' '.join(live) or '-'}; "
                      f"also written after it: {' '.join(risky) or 'none'}"
                      f"{' (protected)' if protected else ''}")
                seen += 1
    print(f"setjmp_locales: {sites} setjmp sites in {files} files, {risky_total} unprotected with locals that a "
          f"longjmp may not restore", file=sys.stderr)


if __name__ == "__main__":
    main()
