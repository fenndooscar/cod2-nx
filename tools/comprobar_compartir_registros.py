"""cod2 - check shared-register emission (compartir registros) without running codegen.

Run: python tools/comprobar_compartir_registros.py
Requires an existing clang++/g++ and the SDK's vendored fmt headers. Extracts the
production emitter/accessors and returning indirect builders, compiles a tiny
shim, then compiles and executes their output with the production dispatch macro.
This checks register handoff/copy-back and LR/CTR ordering, not CFG coverage,
local initialization, helper elision, setjmp/longjmp or whole-game correctness.
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILDERS = ROOT / "sdk/src/codegen/builders"
REGS = ["r14", "f14", "v14", "v64", *(f"cr{i}" for i in range(8)), "ctr", "xer"]


def function(source, signature):
    start = source.index(signature)
    return source[start:source.index("\n}\n", start) + 3]


def main():
    compiler = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++")
    assert compiler, "clang++ or g++ is required (or set CXX to its executable)"
    context = (BUILDERS / "context.cpp").read_text(encoding="utf-8")
    flow = (BUILDERS / "control_flow.cpp").read_text(encoding="utf-8")
    header = (BUILDERS / "builder_context.h").read_text(encoding="utf-8")
    start = header.index("struct RecompilerLocalVariables {")
    locals_type = header[start:header.index("\n};", start) + 3]
    methods = "\n".join(function(context, signature) for signature in [
        "bool BuilderContext::localizeNonVolatiles()",
        *(f"std::string BuilderContext::{name}(" for name in ["r", "f", "v", "cr"]),
        "const char* BuilderContext::ctr()", "const char* BuilderContext::xer()",
        "bool BuilderContext::localizesAnything()",
        "void BuilderContext::emit_call_sharing_registers(",
    ])
    methods += "\n" + "\n".join(function(flow, f"bool build_{name}(")
                               for name in ["blrl", "bctrl"])
    shim = r'''
#include <cassert>
#include <cstdint>
#include <iostream>
#include <string>
#include <vector>
#include <fmt/format.h>
struct Config {
  bool nonArgumentRegistersAsLocalVariables = false;
  bool nonVolatileRegistersAsLocalVariables = true;
  bool crRegistersAsLocalVariables = true, ctrAsLocalVariable = true, xerAsLocalVariable = true;
  bool skipLr = false;
};
struct Function {
  bool shared = false;
  bool sharesRegisters() const { return shared; }
};
enum class CSRState { Unknown, FPU, VMX };
''' + locals_type + r'''
struct BuilderContext {
  std::string out;
  Config cfg;
  Function fn;
  RecompilerLocalVariables locals;
  CSRState csrState = CSRState::FPU;
  uint32_t base = 0x1000;
  const Config& config() const { return cfg; }
  bool localizeNonVolatiles() const;
  bool localizesAnything() const;
  std::string r(size_t), f(size_t), v(size_t), cr(size_t);
  const char* ctr();
  const char* xer();
  void emit_call_sharing_registers(const std::string&, bool, const char*);
  template<class... Args>
  void println(fmt::format_string<Args...> format, Args&&... args) {
    out += fmt::format(format, std::forward<Args>(args)...);
    out += '\n';
  }
};
''' + methods + r'''
int main(int argc, char** argv) {
  assert(argc == 5);
  BuilderContext ctx;
  const bool local = argv[2][0] == '1';
  ctx.cfg.nonVolatileRegistersAsLocalVariables = local;
  ctx.cfg.crRegistersAsLocalVariables = local;
  ctx.cfg.ctrAsLocalVariable = local;
  ctx.cfg.xerAsLocalVariable = local;
  ctx.fn.shared = argv[3][0] == '1';
  ctx.cfg.skipLr = argv[4][0] == '1';
  ctx.r(14); ctx.f(14); ctx.v(14); ctx.v(64); ctx.ctr(); ctx.xer();
  for (size_t i = 0; i < 8; ++i) ctx.cr(i);
  const std::string mode = argv[1];
  if (mode == "blrl") build_blrl(ctx);
  else if (mode == "bctrl") build_bctrl(ctx);
  else ctx.emit_call_sharing_registers("shared(ctx, base);", mode == "return", "\t");
  if (mode == "blrl" || mode == "bctrl") assert(ctx.csrState == CSRState::Unknown);
  std::cout << ctx.out;
}
'''
    dispatch = (ROOT / "sdk/resources/templates/codegen/_indirect_call.inja").read_text()
    dispatch = dispatch[dispatch.index("#define REX_CALL_INDIRECT_FUNC(x)"):]
    runtime = "#include <cassert>\n#include <cstdint>\n"
    runtime += "union Register { uint64_t u64; uint32_t u32; };\nstruct PPCContext {\n"
    runtime += "".join(f"  Register {reg}{{}};\n" for reg in [*REGS, "r3"])
    runtime += "  uint64_t lr{}; uint32_t last_indirect_target{};\n};\n"
    runtime += "using PPCFunc = void(PPCContext&, uint8_t*);\n"
    runtime += f"uint64_t incoming[{len(REGS)}]{{}}, observed_lr; uint32_t target;\n"
    runtime += "void shared(PPCContext& ctx, uint8_t*) {\n"
    runtime += "".join(f"  assert(ctx.{reg}.u64 == incoming[{i}]); ctx.{reg}.u64 += 1000;\n"
                       for i, reg in enumerate(REGS))
    runtime += "  ctx.r3.u64 = 42; observed_lr = ctx.lr; ctx.lr = 0xDEAD;\n}\n"
    runtime += "namespace rex::runtime { PPCFunc* ResolveIndirectFunction(uint32_t address) {"
    runtime += " target = address; return shared; } }\n"
    runtime += "#define REX_PROFILE_INDIRECT_DISPATCH()\n#define REX_LOOKUP_FUNC(x, y) nullptr\n"
    runtime += "#define REX_CODE_BASE 0\n#define REX_CODE_SIZE 0\n#define REX_THUNK_RESERVE_SIZE 0\n"
    runtime += dispatch
    checks = []
    with tempfile.TemporaryDirectory(prefix="cod2_shared_regs_") as folder:
        folder = Path(folder)

        def compile_cpp(name, source):
            cpp, exe = folder / f"{name}.cpp", folder / (name + (".exe" if os.name == "nt" else ""))
            cpp.write_text(source, encoding="utf-8")
            subprocess.run([compiler, "-std=c++20", "-DFMT_HEADER_ONLY",
                            "-I", str(ROOT / "sdk/thirdparty/fmt/include"), str(cpp),
                            "-o", str(exe)], check=True)
            return exe

        emitter = compile_cpp("emitter", shim)
        for mode in ["return", "tail", "blrl", "bctrl"]:
            for local, sharing in [(True, False), (False, False), (True, True)]:
                for skip_lr in ([False, True] if mode in ["blrl", "bctrl"] else [False]):
                    snippet = subprocess.run([str(emitter), mode, str(int(local)), str(int(sharing)),
                                              str(int(skip_lr))], check=True, capture_output=True,
                                             text=True).stdout
                    sync = local and not sharing
                    name = f"check_{len(checks)}"
                    checks.append(name)
                    runtime += f"void {name}() {{\n  PPCContext ctx; uint8_t* base = nullptr;\n"
                    runtime += "  ctx.lr = 0x1234; target = 0;\n"
                    originals, values = {}, {}
                    for i, reg in enumerate(REGS):
                        originals[reg] = 0x9876 if reg == "ctr" else i + 10
                        values[reg] = 0x5678 if reg == "ctr" else i + 100
                        runtime += f"  ctx.{reg}.u64 = {originals[reg]}; Register {reg}{{{values[reg]}}};\n"
                        runtime += f"  incoming[{i}] = {values[reg] if sync else originals[reg]};\n"
                    runtime += snippet + "  assert(ctx.r3.u64 == 42);\n"
                    for reg in REGS:
                        expected_ctx = originals[reg] + (0 if sync else 1000)
                        expected_local = values[reg] + (1000 if sync and mode != "tail" else 0)
                        runtime += f"  assert(ctx.{reg}.u64 == {expected_ctx});\n"
                        runtime += f"  assert({reg}.u64 == {expected_local});\n"
                    if mode in ["blrl", "bctrl"]:
                        expected_target = 0x1234 if mode == "blrl" else (
                            values["ctr"] if sync else originals["ctr"])
                        runtime += f"  assert(target == {expected_target});\n"
                        runtime += f"  assert(observed_lr == {0x1234 if skip_lr else 0x1004});\n"
                    runtime += "}\n"
        runtime += "int main() { " + " ".join(f"{name}();" for name in checks) + " }\n"
        subprocess.run([str(compile_cpp("check", runtime))], check=True)
    print(f"shared register copy-back, context isolation, indirect targets and LR: {len(checks)} cases ok")


if __name__ == "__main__":
    main()
