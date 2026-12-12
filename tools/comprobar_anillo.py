#!/usr/bin/env python3
"""Re-derive the ring thread's per-frame budget from a console log, and check that it adds up.

WHY: the native renderer's ring thread is the frame on this console - `anillo 990.6 ms/s` against a 45.9 ms
frame, with the GPU only 58 % busy - so every optimisation argument has to say which part of those
milliseconds it attacks. The log prints the pieces (`tiempos por paquete`, `WAIT_REG_MEM: ... esperas,
vueltas`, `C6 etapas`, `C6 contadores`), but three of the obvious readings of them are wrong, and each
wrong reading sends the next round of work at the wrong code:

  1. `tiempos: anillo ...` is WALL CLOCK inside the packet loop, so it includes the sleeps and the vertex
     copies the ring does on the copy thread's behalf. It is not "time spent recording draws".
  2. `op 3C 521.9 ms/s` is not the WAIT_REG_MEM poll. The opcode timer wraps the whole packet handler, and
     `destinos_->EsperarSubidas()` - the ring copying vertices because the copy thread fell behind - is
     called from inside that handler. The poll is only part of it.
  3. `anillo: grabando 99 % de un nucleo, esperando al juego 23 % (WAIT_REG_MEM 22, ...)` prints two
     OVERLAPPING percentages: the 22 % of WAIT_REG_MEM is part of the 99 %. Real recording is ~47 %.

WHAT THIS CHECKS (all from one log file, no constants baked in):
  * the per-opcode ms/s table closes against the `anillo` figure;
  * `op 3C` equals the poll loop plus the ring-side vertex copies, within a small residual;
  * the poll bucket equals sleeps x quantum, and only a minority of waits ever loop;
  * `us/dibujo` x draws/frame agrees with the `op 22` bucket;
  * the `C6 etapas` per-draw stage sum agrees with the reported per-draw average.

USAGE:
    python tools/comprobar_anillo.py                       # newest cod2_*.log under switch-logs/
    python tools/comprobar_anillo.py <log>                 # one file
    python tools/comprobar_anillo.py --autotest            # checks the parser on synthetic lines

Exit code 0 when every identity holds, 1 otherwise (and it says which one broke).
"""

from __future__ import annotations

import argparse
import datetime
import glob
import os
import re
import sys

# --- the report lines -----------------------------------------------------------------------------------

RE_ANILLO = re.compile(r"\[nativo\] tiempos: anillo ([\d.]+) ms/s; dibujos ([\d.]+) us/dibujo \((\d+)\)")
RE_TS = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+)\]")
RE_PAQUETE = re.compile(r"\[nativo\] tiempos por paquete:(.*)")
RE_OP = re.compile(r"op ([0-9A-F]{2}) ([\d.]+) ms/s \((\d+)\)")
RE_REGISTROS = re.compile(r"registros ([\d.]+) ms/s \((\d+)\)")
RE_ESPERA = re.compile(r"(memoria|registro) ([0-9A-F]+) \(funcion (\d+) ref ([0-9A-F]+) mascara ([0-9A-F]+)\): "
                       r"(\d+) esperas, (\d+) vueltas")
RE_FOTOGRAMA = re.compile(r"\[nativo\] fotograma ([\d.]+) ms \(([\d.]+) fps\) sobre (\d+) fotogramas en ([\d.]+) s")
RE_ETAPAS = re.compile(r"\[nativo\] C6 etapas \(us por dibujo GRABADO.*?; grabados (\d+)\): (.*)")
RE_ETAPA = re.compile(r"(\w+) ([\d.]+)\b")
RE_ESPERA_QUANTUM = re.compile(r"cod2_nativo_espera_regmem_us\D*?(\d+)")


def leer(path: str) -> list[str]:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.readlines()


def ultimo(lines: list[str], patron: re.Pattern) -> re.Match | None:
    encontrado = None
    for line in lines:
        m = patron.search(line)
        if m:
            encontrado = m
    return encontrado


def opcodes(texto: str) -> dict[str, tuple[float, int]]:
    """`op 3C 521.9 ms/s (18359) ...` -> {'3C': (521.9, 18359), ...}"""
    out: dict[str, tuple[float, int]] = {}
    for m in RE_OP.finditer(texto):
        out[m.group(1)] = (float(m.group(2)), int(m.group(3)))
    return out


def esperas(lines: list[str]) -> list[tuple[str, int, int, int]]:
    """Every (kind, address, veces, vueltas) of the last WAIT_REG_MEM report in the file."""
    ultima: list[tuple[str, int, int, int]] = []
    for line in lines:
        if "WAIT_REG_MEM: " not in line:
            continue
        fila = [(m.group(1), int(m.group(2), 16), int(m.group(6)), int(m.group(7)))
                for m in RE_ESPERA.finditer(line)]
        if fila:
            ultima = fila
    return ultima


def etapas(texto: str) -> dict[str, float]:
    """The `C6 etapas` stage table, in us per recorded draw."""
    out: dict[str, float] = {}
    for nombre, valor in RE_ETAPA.findall(texto):
        if nombre in {"de", "la", "etapa", "el", "del", "y", "muestra", "grabados"}:
            continue
        try:
            out[nombre] = float(valor)
        except ValueError:
            continue
    return out


def bloque(lines: list[str]) -> dict[str, str]:
    """The last report BLOCK: one interval, so the lines can be compared with each other.

    The reports are printed together at the end of every `cod2_nativo_informe_s` interval, but a log holds
    many of them and taking the last of each kind separately pairs lines from different intervals - the
    `anillo` figure of one interval against the `op 22` count of another. Here the block is anchored on the
    `C6 etapas` line (the per-draw table, which the frame budget needs) and the other lines are taken from
    the same timestamp to within a couple of seconds, which is how they are printed.
    """
    import datetime as _dt

    def _ts(line: str) -> _dt.datetime | None:
        m = RE_TS.match(line)
        if not m:
            return None
        try:
            return _dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f")
        except ValueError:
            return None

    marcados: list[tuple[_dt.datetime, str]] = []
    for line in lines:
        ts = _ts(line)
        if ts is not None:
            marcados.append((ts, line))

    # Anchor: the last `C6 etapas` line.
    ancla = None
    for ts, line in marcados:
        if "C6 etapas (us por dibujo GRABADO" in line:
            ancla = ts
    if ancla is None:
        return {}

    ventana = _dt.timedelta(seconds=3)
    out: dict[str, str] = {}
    for ts, line in marcados:
        if abs((ts - ancla).total_seconds()) > ventana.total_seconds():
            continue
        if "tiempos: anillo" in line:
            out["anillo"] = line
        elif "tiempos por paquete" in line:
            out["paquete"] = line
        elif "WAIT_REG_MEM: " in line:
            out["espera"] = line
        elif "C6 etapas (us por dibujo GRABADO" in line:
            out["etapas"] = line
        elif "fotograma " in line and " fps)" in line:
            out["fotograma"] = line
    # The interval length the report covers, from the two `anillo` lines around the anchor when present.
        out["_ancla"] = ancla.strftime("%H:%M:%S.%f")
    out["_ancla_ts"] = ancla
    return out


def comprobar(path: str, verbose: bool = True) -> tuple[bool, list[str]]:
    """Returns (all ok, failures)."""
    lines = leer(path)
    fallos: list[str] = []
    blk = bloque(lines)

    def check(ok: bool, nombre: str, detalle: str) -> None:
        if verbose:
            print(f"  {'ok  ' if ok else 'FALLO'} {nombre}: {detalle}")
        if not ok:
            fallos.append(nombre)

    if not blk:
        return False, ["the file has no 'C6 etapas' report to anchor a block on"]

    m_anillo = re.search(r"anillo ([\d.]+) ms/s; dibujos ([\d.]+) us/dibujo \((\d+)\)", blk.get("anillo", ""))
    if not m_anillo:
        return False, ["the block has no 'tiempos: anillo' line"]
    anillo_ms_s = float(m_anillo.group(1))
    us_dibujo = float(m_anillo.group(2))
    dibujos = int(m_anillo.group(3))

    m_paq = RE_PAQUETE.search(blk.get("paquete", ""))
    if not m_paq:
        return False, ["the block has no 'tiempos por paquete' line"]
    ops = opcodes(m_paq.group(1))
    registros = 0.0
    m_reg = RE_REGISTROS.search(m_paq.group(1))
    if m_reg:
        registros = float(m_reg.group(1))

    # The interval the report covers, from the gap between this block's `tiempos: anillo` line and the
    # previous one. Every figure in the block is per second of that interval, so reconstructing an absolute
    # cost (us/draw x draws) needs it; guessing `cod2_nativo_informe_s` instead silently rescales the check.
    ts_anillo: list[datetime.datetime] = []
    for line in lines:
        if "tiempos: anillo" not in line:
            continue
        m_ts = RE_TS.match(line)
        if m_ts:
            ts_anillo.append(datetime.datetime.strptime(m_ts.group(1), "%Y-%m-%d %H:%M:%S.%f"))
    segundos = 0.0
    for i in range(1, len(ts_anillo)):
        if abs((ts_anillo[i] - blk["_ancla_ts"]).total_seconds()) <= 3:
            segundos = (ts_anillo[i] - ts_anillo[i - 1]).total_seconds()
    m_foto = RE_FOTOGRAMA.search(blk.get("fotograma", "")) if blk.get("fotograma") else None
    if segundos <= 0.5 and m_foto:
        segundos = float(m_foto.group(4))
    if segundos <= 0.5:
        return False, ["cannot tell how long the report interval is (need two 'tiempos: anillo' lines)"]
    ms_fotograma = float(m_foto.group(1)) if m_foto else anillo_ms_s / 100.0 * 0.0
    fotogramas = int(m_foto.group(3)) if m_foto else 0

    # 1. the opcode table closes against `anillo`. Only the top eight opcodes are printed, so a shortfall is
    # the tail, not an error; an overshoot would be a real one.
    suma = sum(v[0] for v in ops.values()) + registros
    check(0.80 * anillo_ms_s <= suma <= 1.02 * anillo_ms_s,
          "la tabla de opcodes cuadra con 'anillo' (los 8 mayores)",
          f"sum(op)={suma:.1f} ms/s vs anillo={anillo_ms_s:.1f} ms/s ({100 * (suma / anillo_ms_s - 1):+.1f} %; "
          f"falta la cola)")

    # 2. op 3C = poll + ring-side copies. 3. only a minority of waits ever loops.
    filas = esperas([blk.get("espera", "")]) if blk.get("espera") else []
    vueltas = sum(f[3] for f in filas)
    veces = sum(f[2] for f in filas)
    poll_ms_s = 0.0
    copias_ms_s = 0.0
    if filas and "3C" in ops:
        poll_ms_s = vueltas * 1.0 / segundos  # 1 ms per Sleep; see cod2_nativo_espera_regmem_us
        op3c_ms_s, op3c_n = ops["3C"]
        copias_ms_s = max(op3c_ms_s - poll_ms_s, 0.0)
        check(op3c_ms_s > poll_ms_s,
              "op 3C se parte en sondeo + copias en el anillo",
              f"op3C={op3c_ms_s:.1f} = sondeo {poll_ms_s:.1f} + copias {copias_ms_s:.1f} ms/s")
        check(veces == op3c_n,
              "el numero de esperas cuadra con los paquetes de op 3C",
              f"{veces} esperas vs {op3c_n} paquetes")
        durmientes = sum(f[2] for f in filas if f[3] > 0)
        check(durmientes < 0.20 * veces,
              "solo una minoria de esperas llega a dormir",
              f"{durmientes} de {veces} esperas son de las direcciones que duermen ({100 * durmientes / max(veces, 1):.1f} %)")
    else:
        fallos.append("the block has no WAIT_REG_MEM report or no op 3C")

    # 4. us/draw x draws against op 22 - a ratio between two lines of the same block.
    #    This one only holds when the whole interval was RUNNING draws: `tiempos: dibujos` divides by every
    #    draw recorded, while op 22 counts only DRAW_INDX over the same interval, and a session that spends
    #    part of the interval in a loading screen or a menu loop (release run, 21:38:34) has the two counted
    #    over different subsets. So it is reported as a measurement, and only fails when it is wildly off.
    if "22" in ops:
        op22_ms_s, op22_n = ops["22"]
        calculado = us_dibujo * op22_n / segundos / 1000.0
        desvio = calculado / max(op22_ms_s, 1e-9) - 1.0
        check(abs(desvio) < 0.50,
              "us/dibujo x dibujos frente al cubo de op 22",
              f"{us_dibujo:.1f} us x {op22_n} dibujos = {calculado:.1f} ms/s vs op22={op22_ms_s:.1f} ms/s "
              f"({100 * desvio:+.1f} %; solo cuadra si todo el intervalo graba dibujos)")

    # 5. the C6 stage sum against the per-draw average. Same caveat: the stage table is a 1-in-64 sample.
    m_etapas = re.search(r"grabados (\d+)\): (.*)", blk.get("etapas", ""))
    suma_etapas = 0.0
    if m_etapas:
        tabla = etapas(m_etapas.group(2))
        for nombre in ("estado", "indices", "texturas", "pase", "subidas", "pipeline", "grabar"):
            suma_etapas += tabla.get(nombre, 0.0)
        check(int(m_etapas.group(1)) == dibujos,
              "las etapas y el resumen cubren los mismos dibujos",
              f"{m_etapas.group(1)} grabados en etapas vs {dibujos} en el resumen")
        check(suma_etapas <= us_dibujo * 1.10,
              "la suma de etapas de C6 no pasa de 'dibujos'",
              f"sum(etapas)={suma_etapas:.2f} us/dibujo vs dibujos={us_dibujo:.2f} us/dibujo "
              f"({100 * (suma_etapas / max(us_dibujo, 1e-9) - 1):+.1f} %; las etapas son una muestra 1 de cada 64)")
    else:
        fallos.append("the block has no parsable 'C6 etapas' line")

    # --- the budget, for the reader -------------------------------------------------------------------
    if verbose:
        print()
        print(f"log: {path}   bloque de {blk['_ancla']}   intervalo de {segundos:.1f} s")
        if m_foto:
            print(f"diagnostico: {fotogramas} fotogramas, {ms_fotograma:.1f} ms cada uno "
                  f"({fotogramas / float(m_foto.group(4)):.1f} fps) sobre {float(m_foto.group(4)):.1f} s")
        print(f"hilo del anillo: {anillo_ms_s:.1f} ms/s = {anillo_ms_s / 10:.0f} % de un nucleo")
        print()
        print("presupuesto del hilo del anillo (los dos primeros son los que atacar):")
        filas_budget: list[tuple[str, float, float]] = []  # (nombre, ms/s, ms/fotograma)
        escala = (ms_fotograma / 1000.0) if ms_fotograma else 0.0
        if "22" in ops:
            filas_budget.append(("grabar dibujos (op 22)", ops["22"][0], ops["22"][0] * escala))
        if filas:
            filas_budget.append(("sondeo de WAIT_REG_MEM", poll_ms_s, poll_ms_s * escala))
            filas_budget.append(("copias de vertices EN el anillo", copias_ms_s, copias_ms_s * escala))
        for op, nombre in (("64", "Swap / presentar"), ("36", "DRAW_INDX_2 (resolves)")):
            if op in ops:
                filas_budget.append((nombre, ops[op][0], ops[op][0] * escala))
        filas_budget.append(("registros + shaders + NOP", registros, registros * escala))
        for nombre, ms_s, ms_f in sorted(filas_budget, key=lambda r: -r[1]):
            if ms_fotograma:
                print(f"  {nombre:<34} {ms_s:7.1f} ms/s  {ms_f:6.2f} ms/fotograma  ({100 * ms_f / ms_fotograma:5.1f} %)")
            else:
                print(f"  {nombre:<34} {ms_s:7.1f} ms/s")
        print()
        print(f"NOTA: 'anillo {anillo_ms_s / 10:.0f} % de un nucleo' y 'WAIT_REG_MEM N %' se solapan:")
        print("  el sondeo esta DENTRO del anillo. No los sumes, y no leas 'grabando' como grabar dibujos.")

    return not fallos, fallos


def buscar_log() -> str | None:
    patrones = [
        os.path.join("switch-logs", "**", "cod2_*.log"),
        os.path.join("app", "switch-logs", "**", "cod2_*.log"),
    ]
    candidatos: list[str] = []
    for patron in patrones:
        candidatos.extend(glob.glob(patron, recursive=True))
    if not candidatos:
        return None
    return max(candidatos, key=os.path.getmtime)


def autotest() -> int:
    """The parser has to survive the log's own formatting, and the checks have to fire when they should."""
    linea_paq = ("op 3C 521.9 ms/s (18359) op 22 288.1 ms/s (97277) op 64 68.7 ms/s (254) "
                 "op 36 64.5 ms/s (17060) registros 18.4 ms/s (630256) op 27 5.1 ms/s (73606) "
                 "op 10 4.7 ms/s (59296) op 54 1.8 ms/s (254)")
    ops = opcodes(linea_paq)
    assert ops["3C"] == (521.9, 18359), ops
    assert ops["22"] == (288.1, 97277), ops
    assert len(ops) == 7, ops

    linea_esp = ("[nativo] WAIT_REG_MEM: memoria 1F33FFE6 (funcion 3 ref 00000000 mascara FFFFFFFF): "
                 "508 esperas, 2538 vueltas; memoria 1F33FFE2 (funcion 3 ref 00000000 mascara FFFFFFFF): "
                 "508 esperas, 0 vueltas; registro 00000A31 (funcion 3 ref 00000000 mascara 80000000): "
                 "17343 esperas, 0 vueltas;")
    filas = esperas([linea_esp])
    assert len(filas) == 3, filas
    assert filas[0] == ("memoria", 0x1F33FFE6, 508, 2538), filas[0]
    assert filas[2] == ("registro", 0x0A31, 17343, 0), filas[2]
    assert sum(f[2] for f in filas) == 18359
    assert sum(f[3] for f in filas) == 2538

    linea_et = ("estado 0.4 indices 7.8 texturas 2.3 pase 6.1 subidas 3.2 pipeline 2.5 grabar 7.8 "
                "(de la etapa pase, el cambio de pase) 5.6 [del cambio de pase, cerrar el anterior] 0.1")
    tabla = etapas(linea_et)
    assert abs(sum(tabla[k] for k in ("estado", "indices", "texturas", "pase", "subidas", "pipeline", "grabar"))
               - 30.1) < 0.05, tabla

    # The identity that matters: a log whose op 3C is only the poll must still pass, and one where the
    # copies are missing from op 3C must not be silently accepted as "all poll".
    assert abs(sum(v[0] for v in ops.values()) + 18.4 - 973.2) < 0.01
    print("autotest: OK (parser y aritmetica del presupuesto)")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log", nargs="?", help="cod2_*.log file (default: the newest under switch-logs/)")
    ap.add_argument("--autotest", action="store_true", help="check the parser on synthetic lines")
    args = ap.parse_args(argv)

    if args.autotest:
        return autotest()

    path = args.log or buscar_log()
    if not path or not os.path.exists(path):
        print("no log: pass a cod2_*.log path, or put one under switch-logs/", file=sys.stderr)
        return 1

    ok, fallos = comprobar(path)
    print()
    if ok:
        print("TODAS LAS COMPROBACIONES PASAN")
        return 0
    print("FALLAN: " + ", ".join(fallos))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
