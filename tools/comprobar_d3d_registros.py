# cod2 - compare register emission with CoD2's actual scalar dirty-mask writer.
# Run: python tools/comprobar_d3d_registros.py
import pathlib
import re
import shutil
import subprocess
import tempfile

repo = pathlib.Path(__file__).resolve().parents[1]
names = ('sub_820B8A78', '__savegprlr_26', '__restgprlr_26')
bodies = {}
for path in (repo/'app/generated/default').glob('cod2_recomp.*.cpp'):
    text = path.read_text(encoding='utf-8')
    for name in names:
        match = re.search(r'DEFINE_REX_FUNC\(' + name + r'\) \{\n(.*?)\n\}', text, re.S)
        if match:
            bodies[name] = match[1]
assert len(bodies) == 3, 'generate CoD2 first'
production = (repo/'app/src/cod2_d3d_registros_nativo.cpp').read_text(encoding='utf-8')
production = re.sub(r'^#include [<"](?:rex/[^>]+>|cod2_nativo_sistema.h").*\n', '', production, flags=re.M)
shim = r'''
#include <rex/ppc/context.h>
#include <cassert>
#include <vector>
#include <random>
#include <algorithm>
namespace rex::cvar { enum class Lifecycle { kInitOnly }; }
struct Cvar { Cvar& lifecycle(rex::cvar::Lifecycle) { return *this; } };
#define REXCVAR_DEFINE_BOOL(n,v,...) bool n=v; Cvar cv_##n=Cvar()
#define REXCVAR_GET(n) (n)
#define REXLOG_INFO(...) ((void)0)
#define REXLOG_ERROR(...) ((void)0)
#undef REX_EXTERN
#undef REX_HOOK_RAW
#undef REX_FUNC_PROLOGUE
#define REX_EXTERN(n) void n(PPCContext&, uint8_t*)
#define REX_HOOK_RAW(n) void n(PPCContext& ctx, uint8_t* base)
#define REX_FUNC_PROLOGUE() ((void)0)
template<class T> T load(uint8_t* p) { T v; std::memcpy(&v,p,sizeof v);
 if constexpr(sizeof(T)==8) return __builtin_bswap64(v); else return __builtin_bswap32(v); }
template<class T> void store(uint8_t* p,T v) {
 if constexpr(sizeof(T)==8) v=__builtin_bswap64(v); else v=__builtin_bswap32(v); std::memcpy(p,&v,sizeof v); }
#define REX_LOAD_U32(a) load<uint32_t>(base+uint32_t(a))
#define REX_LOAD_U64(a) load<uint64_t>(base+uint32_t(a))
#define REX_STORE_U32(a,v) store<uint32_t>(base+uint32_t(a),v)
#define REX_STORE_U64(a,v) store<uint64_t>(base+uint32_t(a),v)
void __savegprlr_26(PPCContext&,uint8_t*);
void __restgprlr_26(PPCContext&,uint8_t*);
void __imp__sub_820B89C0(PPCContext&,uint8_t*) { assert(false && "reference ring unexpectedly full"); }
'''
reference = '\n'.join('void ' + ('__imp__' if name.startswith('sub_') else '') + name +
                      '(PPCContext& ctx,uint8_t* base) {\n' + bodies[name] + '\n}' for name in names)
checks = r'''
int main() {
 std::mt19937_64 random(415607);
 for(unsigned test=0;test<10000;++test) {
  std::vector<uint8_t> a(65536),b;
  PPCContext ca{},cb{};
  ca.r1.u64=60000; ca.lr=0x82081234; ca.r3.u64=0x1000;
  ca.r4.u64=test==0 ? ~0ull : (test==1 ? 0xaaaaaaaaaaaaaaaaull : random()|1);
  ca.r5.u64=0x4000; ca.r6.u64=0x2000; ca.xer.so=1;
  for(unsigned i=0;i<64;++i) Guardar(a.data(),0x2000+i*4,uint32_t(random()));
  Guardar(a.data(),0x1000,0x8000); Guardar(a.data(),0x1004,0xc000);
  b=a; cb=ca;
  cod2_d3d_marcador=false; g_comprobadas.store(kComprobar); g_secuencia=1;
  __imp__sub_820B8A78(ca,a.data()); sub_820B8A78(cb,b.data());
  const auto end=Leer(a.data(),0x1000);
  assert(end==Leer(b.data(),0x1000));
  assert(std::equal(a.begin()+0x8000,a.begin()+end+4,b.begin()+0x8000));
  assert(ca.r3.u64==cb.r3.u64 && ca.r4.u64==cb.r4.u64 && ca.r5.u64==cb.r5.u64);
  assert(ca.r8.u64==cb.r8.u64 && ca.r9.u64==cb.r9.u64 && ca.r10.u64==cb.r10.u64);
  assert(ca.r11.u64==cb.r11.u64 && ca.r12.u64==cb.r12.u64 && ca.lr==cb.lr);
  assert(ca.cr0.raw()==cb.cr0.raw() && ca.cr6.raw()==cb.cr6.raw() && ca.xer.ca==cb.xer.ca);
  // Decode the real marker's segments and compare the register result with the reference packets.
  Guardar(b.data(),0x1000,0x8000); cb.r4.u64=test==0 ? ~0ull : 0xaaaaaaaaaaaaaaaaull;
  cb.r5.u64=0x4000; cb.r6.u64=0x2000;
  Volcado v; assert(Preparar(b.data(),cb,v));
  auto finish=Emitir(b.data(),v,0x8000,cod2::nativo::kMarcadorAplicar,17);
  auto header=Leer(b.data(),0x8004);
  assert(((header>>16)&0x3fff)+1==v.palabras+2);
  assert(Leer(b.data(),0x8008)==(cod2::nativo::kMarcadorMagia|1) && Leer(b.data(),0x800c)==17);
  unsigned cursor=0x8010;
  for(unsigned i=0;i<v.cantidad;++i) {
    auto h=Leer(b.data(),cursor); cursor+=4;
    assert((h>>16)==v.tramos[i].cuenta && (h&0xffff)==v.tramos[i].registro);
    assert(!std::memcmp(Ptr(b.data(),cursor),Ptr(b.data(),v.tramos[i].origen),v.tramos[i].cuenta*4));
    cursor+=v.tramos[i].cuenta*4;
  }
  assert(cursor==finish+4);
 }
 std::vector<uint8_t> mem(65536); PPCContext c{};
 c.r3.u64=0x1000; c.r4.u64=0; c.r5.u64=0x4000; c.r6.u64=0x2000;
 Guardar(mem.data(),0x1000,0x8000); Guardar(mem.data(),0x1004,0x8008);
 Volcado zero; assert(!Preparar(mem.data(),c,zero));
 c.r4.u64=~0ull; Volcado full; assert(!Preparar(mem.data(),c,full));
 c.r6.u64=0xdffffffcu; Volcado alias; assert(!Preparar(mem.data(),c,alias));
 // Production warm-up path must keep the original packets and accept the identical result.
 c.r4.u64=0xaaaaaaaaaaaaaaaaull; c.r6.u64=0x2000;
 Guardar(mem.data(),0x1004,0xc000); c.r1.u64=60000; c.lr=0x82081234;
 g_comprobadas.store(0); cod2_d3d_marcador=false; sub_820B8A78(c,mem.data());
 assert(g_comprobadas.load()==1 && !g_fallo.load());
 cod2::nativo::AnotarComprobacionMarcador(false,1,0x4000,1,2);
 assert(g_fallo_marcador.load());
}
'''
compiler = shutil.which('clang++') or shutil.which('g++')
assert compiler, 'a host C++ compiler is required'
with tempfile.TemporaryDirectory(prefix='cod2_d3d_') as folder:
    source = pathlib.Path(folder)/'check.cpp'
    exe = pathlib.Path(folder)/'check.exe'
    source.write_text(shim+production+reference+checks, encoding='utf-8')
    subprocess.run([compiler,'-std=c++23','-O2','-I'+str(repo/'app/src'),'-I'+str(repo/'sdk/include'),
                    '-I'+str(repo/'sdk/thirdparty/simde'),str(source),'-o',str(exe)],check=True)
    subprocess.run([str(exe)],check=True,timeout=20)
print('CoD2 register emitter: 10000 masks, guest bytes/cursor/ABI, marker format and failure guards: ok')
