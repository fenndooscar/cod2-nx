# cod2 - verify shader extraction merges runtime containers without losing stage, provenance or validation.
# Run: python tools/comprobar_shaders_dinamicos.py
import pathlib
import struct
import subprocess
import sys
import tempfile
import zlib

from extraer_shaders import contenedores


def probar():
    with tempfile.TemporaryDirectory(prefix="cod2_shaders_") as carpeta:
        raiz = pathlib.Path(carpeta)
        juego, capturas = raiz / "game", raiz / "captures"
        juego.mkdir()
        capturas.mkdir()
        pixel = struct.pack(">6I", 0x102A0E00, 48, 12, 0, 24, 24) + bytes(36)
        vertex = struct.pack(">6I", 0x102A0E01, 48, 12, 0, 24, 24) + bytes(36)
        (juego / "test.ff").write_bytes(struct.pack(">5I", 0x68, len(pixel), 0, 0, 0) + zlib.compress(pixel))
        (capturas / "p_duplicate.bin").write_bytes(pixel)
        (capturas / "v_runtime.bin").write_bytes(vertex)
        comando = [sys.executable, str(pathlib.Path(__file__).with_name("extraer_shaders.py")),
                   str(raiz / "out"), "--game-root", str(juego), "--dinamicos", str(capturas)]
        subprocess.run(comando, check=True, capture_output=True)
        archivos = sorted((raiz / "out").glob("*.bin"))
        assert {p.read_bytes() for p in archivos} == {pixel, vertex}
        assert len(archivos) == 2, "runtime duplicates were not removed"
        for p in archivos:
            datos = p.read_bytes()
            assert p.name[0] == "pv"[datos[3] & 1]
            assert list(contenedores(datos)) == [(0, 48, 12)]
        indice = (raiz / "out" / "procedencia.tsv").read_text()
        assert "v_runtime.bin\t0\tv_" in indice, "runtime provenance missing"
        (capturas / "v_runtime.bin").write_bytes(vertex[:-1])
        comando[2] = str(raiz / "bad")
        fallo = subprocess.run(comando, capture_output=True)
        assert fallo.returncode != 0 and b"invalid runtime shader container" in fallo.stderr
    print("runtime shader merge, stages, deduplication, provenance and truncation: ok")

    repo = pathlib.Path(__file__).resolve().parents[1]
    generados = repo / "app/generated/default"
    textos = [p.read_text(encoding="utf-8") for p in generados.glob("cod2_recomp.*.cpp")]
    if textos:
        assert sum(t.count("\n\tsub_820A6908(ctx, base);") for t in textos) == 2, "BeginVertices hook bypassed"
        assert not any("__imp__sub_820A6908(ctx, base);" in t for t in textos)
    capturados = sorted((repo / "assets/shaders_dinamicos").glob("*.bin"))
    biblioteca = repo / "app/out/sw8/cod2_shaders.nfsp"
    if capturados and biblioteca.is_file():
        from comprobar_biblioteca_shaders import leer_biblioteca
        entradas, _ = leer_biblioteca(biblioteca.read_bytes())
        originales = {original for original, _, _ in entradas}
        assert all(p.read_bytes() in originales for p in capturados), "runtime shader missing from library"
        print("%d captured shaders found in library; BeginVertices callers use the hook: ok" % len(capturados))


if __name__ == "__main__":
    probar()
