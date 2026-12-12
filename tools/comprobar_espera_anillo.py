# cod2 - compile the production D3D wait code with a tiny SDK shim and exercise its progress handshake.
# Run: python tools/comprobar_espera_anillo.py
import pathlib
import re
import shutil
import subprocess
import tempfile


def probar():
    repo = pathlib.Path(__file__).resolve().parents[1]
    code = (repo / 'app/src/cod2_espera_anillo.cpp').read_text(encoding='utf-8')
    # Keep the actual implementation; replace only the SDK boundary for a standalone host check.
    code = re.sub(r'^#include [<"](?:rex/[^>]+>|cod2_[^"]+").*\n', '', code, flags=re.M)
    shim = r'''
#include <cassert>
#include <thread>
#include <vector>
#include <cstring>
#include <chrono>
namespace rex::cvar { enum class Lifecycle { kInitOnly }; }
struct Cvar { Cvar& lifecycle(rex::cvar::Lifecycle) { return *this; }
              Cvar& range(int,int) { return *this; } };
#define REXCVAR_DEFINE_BOOL(n,v,...) bool n=v; Cvar cv_##n=Cvar()
#define REXCVAR_DEFINE_INT32(n,v,...) int n=v; Cvar cv_##n=Cvar()
#define REXCVAR_GET(n) (n)
#define REXLOG_INFO(...) ((void)0)
#define REX_PLATFORM_WIN32 0
#define REX_PLATFORM_MAC 0
#define REX_ARCH_ARM64 0
struct PPCContext { struct { unsigned u32=0; } r3; unsigned lr=0; };
#define REX_EXTERN(n) void n(PPCContext&, unsigned char*)
#define REX_HOOK_RAW(n) void n(PPCContext& ctx, unsigned char* base)
namespace cod2::nativo { bool active=true; bool Activo() { return active; } }
'''
    checks = r'''
unsigned original_calls=0;
void __imp__sub_820B43A0(PPCContext& c, unsigned char*) {
  assert(c.r3.u32==0x100 && c.lr==0x55); ++original_calls; c.r3.u32=99;
}
void __imp__sub_820A58E0(PPCContext&, unsigned char*) {}
int main() {
  using namespace std::chrono_literals;
  auto seen=cod2::nativo::ProgresoAnillo();
  cod2::nativo::AvisarProgresoAnillo();
  assert(cod2::nativo::EsperarProgresoAnillo(seen, 100ms)); // notification before wait
  seen=cod2::nativo::ProgresoAnillo();
  assert(!cod2::nativo::EsperarProgresoAnillo(seen, 1ms)); // bounded timeout
  std::thread signal([] {
    while (!cod2::nativo::g_esperando.load()) std::this_thread::yield();
    cod2::nativo::AvisarProgresoAnillo();
  });
  assert(cod2::nativo::EsperarProgresoAnillo(seen, 1s)); // notification during wait
  signal.join();
  std::vector<unsigned char> memory(65536);
  auto put=[&](unsigned a,unsigned v) { v=__builtin_bswap32(v); std::memcpy(memory.data()+a,&v,4); };
  put(0x100,0x1000); put(0x108,7); put(0x1000+10384,0x8000); put(0x8000,7);
  auto invoke=[&] { PPCContext c; c.r3.u32=0x100; c.lr=0x55;
    sub_820B43A0(c,memory.data()); assert(c.r3.u32==99); };
  auto waits=g_esperas.load();
  cod2_espera_anillo_bloqueante=false; invoke(); assert(g_esperas.load()==waits);
  cod2_espera_anillo_bloqueante=true;
  cod2::nativo::active=false; invoke(); assert(g_esperas.load()==waits);
  cod2::nativo::active=true;
  memory[0x1000+10433]=4; invoke(); assert(g_esperas.load()==waits);
  memory[0x1000+10433]=0;
  put(0x8000,8); invoke(); assert(g_esperas.load()==waits); // pointer advanced
  put(0x8000,7); invoke(); assert(g_esperas.load()==waits+1);
  assert(original_calls==5); // original poll always runs, with input ABI untouched
}
'''
    compiler = shutil.which('clang++') or shutil.which('g++')
    assert compiler, 'a host C++ compiler is required'
    with tempfile.TemporaryDirectory(prefix='cod2_wait_') as folder:
        source = pathlib.Path(folder) / 'check.cpp'
        exe = pathlib.Path(folder) / 'check.exe'
        source.write_text(shim + code + checks, encoding='utf-8')
        subprocess.run([compiler, '-std=c++20', '-O2', str(source), '-o', str(exe)], check=True)
        subprocess.run([str(exe)], check=True, timeout=5)
    texts = [p.read_text(encoding='utf-8') for p in (repo / 'app/generated/default').glob('cod2_recomp.*.cpp')]
    if texts:
        assert sum(t.count('\n\tsub_820B43A0(ctx, base);') for t in texts) == 8, 'common poll hook bypassed'
        assert not any('__imp__sub_820B43A0(ctx, base);' in t for t in texts), 'common poll hook bypassed'
    print('D3D wait: timeout, both notification races, bypasses, original ABI and 8 callers: ok')


if __name__ == '__main__':
    probar()
