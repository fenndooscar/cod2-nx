# cod2 - direct calls to game functions that have no hook.
#
# With GCC every recompiled function sub_X is a weak alias of __imp__sub_X (DEFINE_REX_FUNC, cod2_pch.h),
# so that one of our REX_HOOK_RAW(sub_X) replaces it at link time. The codegen always calls sub_X, and the
# compiler cannot inline a weak function into another (a hook could replace it): not within the same file
# and not with LTO. This step changes `sub_X(ctx, base);` into `__imp__sub_X(ctx, base);` when sub_X has no
# hook, which is exactly the same function, but can now be inlined.
#
# Any 82xxxxxx address that appears in the app or SDK sources or in the toml files counts as hooked (the
# D3D trace builds its hooks with sub_##addr). That is slightly more than needed and safe; it is also
# checked against the sub_ symbols the compiled objects really define (--comprobar-objetos).
#
# It does not touch cod2_init.cpp or cod2_register.cpp: the dispatch table for indirect calls still
# points to sub_X and sees the hooks. It has to be run again after every codegen.
#
# Usage: py tools/llamadas_directas.py [--deshacer] [--gen <generated folder>] [--enganchadas <list>]
#   --gen and --enganchadas: for the tree of another edition (tools/editions/crear_arbol.py), with the
#   list of hooked addresses of the Spanish edition already translated.
import os
import re
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEN = os.path.join(RAIZ, 'app', 'generated', 'default')
FUENTES = [os.path.join(RAIZ, 'app', 'src'), os.path.join(RAIZ, 'sdk', 'src'),
           os.path.join(RAIZ, 'sdk', 'include'), os.path.join(RAIZ, 'app', 'overrides.toml'),
           os.path.join(RAIZ, 'app', 'huecos.toml'), os.path.join(RAIZ, 'app', 'cod2_manifest.toml'),
           os.path.join(RAIZ, 'app', 'CMakeLists.txt')]


def enganchadas():
    nombres = set()
    for raiz in FUENTES:
        if os.path.isfile(raiz):
            rutas = [raiz]
        else:
            # app/src/aparcado holds the fork's hooks, which are not compiled (see its README): their
            # addresses are not hooks of this build and must not stop the direct-call rewrite.
            #
            # The test is on the directory's own path, not on `ds`, and that is the whole point: `ds` is
            # the list of subdirectories, so for app/src itself it *contains* 'aparcado' and the root was
            # skipped along with the folder. Every hook in a top-level app/src file was therefore
            # invisible here, its call stayed `__imp__sub_X`, and the hook was never called: a file that
            # logs the game's console printed nothing at all, with no error to say why.
            rutas = [os.path.join(d, f) for d, ds, fs in os.walk(raiz)
                     if 'aparcado' not in d
                     for f in fs
                     if not f.endswith(('.a', '.obj', '.o', '.png', '.jpg', '.bin'))]
        for ruta in rutas:
            try:
                texto = open(ruta, encoding='utf-8', errors='ignore').read()
            except OSError:
                continue
            for m in re.findall(r'(?<![0-9A-Fa-f])(82[0-9A-Fa-f]{6})(?![0-9A-Fa-f])', texto):
                nombres.add('sub_' + m.upper())
    return nombres


def main():
    deshacer = '--deshacer' in sys.argv
    gen = sys.argv[sys.argv.index('--gen') + 1] if '--gen' in sys.argv else GEN
    if '--enganchadas' in sys.argv:
        con_gancho = set(open(sys.argv[sys.argv.index('--enganchadas') + 1], encoding='utf-8').read().split())
    else:
        con_gancho = enganchadas()
    llamada = re.compile(r'(?<![\w])sub_([0-9A-F]{8})\(ctx, base\);')
    directa = re.compile(r'__imp__sub_([0-9A-F]{8})\(ctx, base\);')
    cambiadas = 0
    ficheros = 0
    for f in sorted(os.listdir(gen)):
        if not (f.startswith('cod2_recomp.') and f.endswith('.cpp')):
            continue
        ruta = os.path.join(gen, f)
        texto = open(ruta, encoding='utf-8').read()
        if deshacer:
            nuevo, n = directa.subn(lambda m: 'sub_%s(ctx, base);' % m.group(1), texto)
        else:
            # Repair existing direct calls too when a hook was added since the previous pass.
            nuevo = directa.sub(lambda m: 'sub_%s(ctx, base);' % m.group(1)
                                if 'sub_' + m.group(1) in con_gancho else m.group(0), texto)
            def cambiar(m):
                return m.group(0) if 'sub_' + m.group(1) in con_gancho else '__imp__sub_%s(ctx, base);' % m.group(1)
            nuevo = llamada.sub(cambiar, nuevo)
            n = sum(a != b for a, b in zip(texto.splitlines(), nuevo.splitlines()))
        if nuevo != texto:
            open(ruta, 'w', encoding='utf-8', newline='\n').write(nuevo)
            ficheros += 1
        cambiadas += n
    print('%s: %d llamadas en %d ficheros; %d direcciones con gancho respetadas' %
          ('deshecho' if deshacer else 'directas', cambiadas, ficheros, len(con_gancho)))


if __name__ == '__main__':
    main()
