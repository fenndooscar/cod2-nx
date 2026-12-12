# cod2 - compare native CRT hooks with the actual generated CoD2 leaf bodies.
# Run: python tools/comprobar_crt_nativo.py
import pathlib
import re
import shutil
import subprocess
import tempfile

repo = pathlib.Path(__file__).resolve().parents[1]
names = ('sub_8229DD00', 'sub_8229E570')
bodies = {}
for path in (repo / 'app/generated/default').glob('cod2_recomp.*.cpp'):
    text = path.read_text(encoding='utf-8')
    for name in names:
        match = re.search(r'DEFINE_REX_FUNC\(' + name + r'\) \{\n(.*?)\n\}', text, re.S)
        if match:
            bodies[name] = match[1]
assert len(bodies) == 2, 'generate CoD2 before running the reference check'
production = (repo / 'app/src/cod2_crt_nativo.cpp').read_text(encoding='utf-8')
production = re.sub(r'^#include <rex/[^>]+>\n', '', production, flags=re.M)
shim = r'''
#include <rex/ppc/context.h>
#include <cassert>
#include <vector>
#include <algorithm>
namespace rex::cvar { enum class Lifecycle { kInitOnly }; }
struct Cvar { Cvar& lifecycle(rex::cvar::Lifecycle) { return *this; } };
#define REXCVAR_DEFINE_BOOL(n,v,...) bool n=v; Cvar cv_##n=Cvar()
#define REXCVAR_GET(n) (n)
#undef REX_EXTERN
#undef REX_HOOK_RAW
#undef REX_FUNC_PROLOGUE
#define REX_EXTERN(n) void n(PPCContext&, uint8_t*)
#define REX_HOOK_RAW(n) void n(PPCContext& ctx, uint8_t* base)
#define REX_FUNC_PROLOGUE() ((void)0)
template<class T> T load(uint8_t* p) { T v; std::memcpy(&v,p,sizeof v);
  if constexpr(sizeof(T)==8) return __builtin_bswap64(v);
  if constexpr(sizeof(T)==4) return __builtin_bswap32(v);
  if constexpr(sizeof(T)==2) return __builtin_bswap16(v);
  return v; }
template<class T> void store(uint8_t* p,T v) {
  if constexpr(sizeof(T)==8) v=__builtin_bswap64(v);
  if constexpr(sizeof(T)==4) v=__builtin_bswap32(v);
  if constexpr(sizeof(T)==2) v=__builtin_bswap16(v);
  std::memcpy(p,&v,sizeof v); }
#define REX_LOAD_U8(a) load<uint8_t>(base+uint32_t(a))
#define REX_LOAD_U32(a) load<uint32_t>(base+uint32_t(a))
#define REX_LOAD_U64(a) load<uint64_t>(base+uint32_t(a))
#define REX_STORE_U8(a,v) store<uint8_t>(base+uint32_t(a),v)
#define REX_STORE_U32(a,v) store<uint32_t>(base+uint32_t(a),v)
#define REX_STORE_U64(a,v) store<uint64_t>(base+uint32_t(a),v)
'''
reference = '\n'.join('void __imp__' + name + '(PPCContext& ctx,uint8_t* base) {\n' + bodies[name] + '\n}'
                      for name in names)
checks = r'''
int main(int argc,char**) {
  if (argc>1) {
    cod2_crt_nativo=false; std::vector<uint8_t> bytes(65536); PPCContext c{};
    c.r1.u64=60000; c.r3.u64=4096; c.r4.u64=33; c.r5.u64=8;
    sub_8229E570(c,bytes.data());
    assert(bytes[4096]==33 && bytes[4103]==33 && c.r4.u32==0x21212121u);
    return 0;
  }
  std::vector<uint8_t> input(65536);
  for (size_t i=0;i<input.size();++i) input[i]=uint8_t((i*73)^(i>>4));
  const uint32_t counts[]={0,1,2,3,4,7,8,9,15,16,17,31,32,63,64,65,127,128,129,255,256,257,1023,1024,4096};
  for (unsigned kind=0;kind<2;++kind) for (unsigned da=0;da<16;++da)
    for (unsigned sa=0;sa<16;++sa) for (auto n:counts) for (unsigned overlap=0;overlap<3;++overlap) {
      auto a=input,b=input;
      PPCContext ca{},cb{};
      ca.r1.u64=60000; ca.r3.u64=0x1234567800001000ull+da;
      ca.r4.u64=kind ? 0xabcdef71u+sa : (overlap==0 ? 0x4000+sa : (overlap==1 ? 0x1000+16+sa : 0x1000-da));
      ca.r5.u64=n; cb=ca;
      if (kind) { __imp__sub_8229E570(ca,a.data()); sub_8229E570(cb,b.data()); }
      else { __imp__sub_8229DD00(ca,a.data()); sub_8229DD00(cb,b.data()); }
      // Forward-copy CRT's sole extra write is its ABI scratch slot, never a caller-owned local.
      std::copy(a.begin()+59992,a.begin()+60000,b.begin()+59992);
      assert(a==b && ca.r3.u64==cb.r3.u64);
    }
  assert(TramoCrt(0xffffffffu,1));
  assert(!TramoCrt(0xffffffffu,2));
  if (DesplazamientoCrt(0xe0000000u)) assert(!TramoCrt(0xdfffffffu,2));
  PPCContext c{}; c.r3.u64=0xabcdef01e0000000ull; c.r4.u64=0; c.r5.u64=0;
  sub_8229DD00(c,input.data()); assert(c.r3.u64==0xabcdef01e0000000ull);
  sub_8229E570(c,input.data()); assert(c.r3.u64==0xabcdef01e0000000ull);
}
'''
compiler = shutil.which('clang++') or shutil.which('g++')
assert compiler, 'a host C++ compiler is required'
with tempfile.TemporaryDirectory(prefix='cod2_crt_') as folder:
    source = pathlib.Path(folder) / 'check.cpp'
    exe = pathlib.Path(folder) / 'check.exe'
    source.write_text(shim + production + reference + checks, encoding='utf-8')
    subprocess.run([compiler, '-std=c++23', '-O2', '-I'+str(repo/'sdk/include'),
                    '-I'+str(repo/'sdk/thirdparty/simde'), str(source), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True, timeout=30)
    subprocess.run([str(exe), 'desactivado'], check=True, timeout=30)
print('actual CoD2 CRT equivalence: alignment, block/tail sizes, overlaps, zero, full r3 and range guards: ok')
