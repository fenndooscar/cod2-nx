# cod2 - reproduce a texture refresh while its first upload still awaits image binding.
# Run: python tools/comprobar_enlaces_texturas.py. Compiles the actual production methods.
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
text = (root/'app/src/cod2_nativo_dibujos.cpp').read_text(encoding='utf-8')

def method(signature):
    start = text.index('  '+signature)
    return text[start:text.index('\n  }\n', start)+5]

source = r'''
#include <cassert>
#include <cstring>
#include <cstdint>
#include <vector>
#include <fmt/format.h>
using VkDeviceSize=uint64_t;
using VkCommandBuffer=uint64_t;
constexpr uint64_t VK_NULL_HANDLE=0, kTrabajoHuellaPublicado=~uint64_t(0);
struct Imagen { uint64_t imagen=1; bool preparada=false; };
struct Textura { Imagen imagen; bool subir=true; uint32_t en_vuelo=0,capas=1;
 uint64_t huella_trabajo=0; std::vector<uint8_t> datos{5,6,7,8}; };
struct Vuelo { Textura* textura=nullptr; bool copia=false; VkDeviceSize copia_offset=0;
 uint64_t copia_epoca=0; VkCommandBuffer copia_comandos=0; };
using TexturaEnVuelo=Vuelo;
struct Contexto { VkCommandBuffer comandos=1; VkCommandBuffer ComandosSubida(){return comandos;} };
struct Renderer {
 Contexto contexto; Contexto* contexto_=&contexto;
 std::vector<Vuelo> en_vuelo_;
 uint8_t almacen[128]={1,2,3,4}; uint8_t* subida_datos_=almacen;
 std::vector<uint8_t> temporal_,grabado;
 uint64_t epoca_subida_=1,subidas_textura_=0,copias_aplazadas_=0,copias_aplazadas_informe_=0;
 bool apagado=false,reserva_pendiente=false; unsigned recogidas=0,reservas=0;
 void ApagarEnlaces(const std::string&) { apagado=true; }
 void RecogerEnlaces(bool con_copias) {
   assert(con_copias); ++recogidas;
   for(auto& v:en_vuelo_) {
     if(v.copia) grabado.insert(grabado.end(),almacen+v.copia_offset,almacen+v.copia_offset+4);
     v.textura->en_vuelo=0;
   }
   en_vuelo_.clear();
 }
 void Reservar(size_t n,unsigned,VkDeviceSize& offset) {
   ++reservas; assert(n==4); offset=16;
   // Refreshes must finish the previous deferred upload BEFORE reserving new buffer space.
   for(auto& v:en_vuelo_) reserva_pendiente |= v.copia;
 }
 size_t BytesHuellaPlaneada(Textura& t) { return t.datos.size(); }
 void PublicarHuella(Textura& t,uint8_t* p,size_t n) { std::memcpy(p,t.datos.data(),n); }
 void Barrera(VkCommandBuffer,uint64_t,uint32_t) {}
 void GrabarCopiaTextura(VkCommandBuffer,Textura&,VkDeviceSize offset) {
   grabado.insert(grabado.end(),almacen+offset,almacen+offset+4);
 }
'''+method('bool AplazarCopia(')+'\n'+method('bool SubirTextura(')+r'''
};
int main() {
 // Exact guard shape seen on Switch: index 0 of 4, same texture, a copy already pending.
 Renderer r; Textura a,b,c,d;
 r.en_vuelo_={{&a,true,0,1,1},{&b},{&c},{&d}}; a.en_vuelo=1; b.en_vuelo=2;c.en_vuelo=3;d.en_vuelo=4;
 assert(r.SubirTextura(a));
 assert(!r.apagado && !r.reserva_pendiente && r.recogidas==1 && a.en_vuelo==0);
 assert((r.grabado==std::vector<uint8_t>{1,2,3,4,5,6,7,8}));
 assert(!a.subir && r.subidas_textura_==1);
 // A first upload remains deferred: it does not force the asynchronous worker to finish.
 Renderer first; Textura t; first.en_vuelo_={{&t}}; t.en_vuelo=1;
 assert(first.SubirTextura(t));
 assert(!first.apagado && !first.recogidas && first.en_vuelo_[0].copia);
 assert(first.en_vuelo_[0].copia_offset==16 && first.grabado.empty());
 // Actual index/pointer corruption still disables the path; the guard is not relaxed.
 Renderer bad; Textura x,y; bad.en_vuelo_={{&y}}; x.en_vuelo=1;
 assert(!bad.AplazarCopia(x,16,1) && bad.apagado);
 Renderer range; x.en_vuelo=9;
 assert(!range.AplazarCopia(x,16,1) && range.apagado);
 Renderer none; Textura z; z.subir=false;
 assert(none.SubirTextura(z) && !none.recogidas && !none.reservas);
 none.contexto.comandos=0; assert(!none.SubirTextura(z));
}
'''
compiler = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')
assert compiler, 'a host C++ compiler is required'
with tempfile.TemporaryDirectory(prefix='cod2_enlaces_') as folder:
    cpp=Path(folder)/'check.cpp'; exe=Path(folder)/'check.exe'
    cpp.write_text(source,encoding='utf-8')
    subprocess.run([compiler,'-std=c++23','-O2','-DFMT_HEADER_ONLY',
                    '-I'+str(root/'sdk/thirdparty/fmt/include'),str(cpp),'-o',str(exe)],check=True)
    subprocess.run([str(exe)],check=True)
print('texture binding: refresh preserves both uploads, first upload stays async, corruption still rejected: ok')
