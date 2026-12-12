#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Checks that the functions listed in app/orden_funciones.ld really were placed at the start of .text.

The problem
-----------
The linker script places functions by *section* name (`*(.text.__imp__sub_823800D8)`), and a pattern that matches
no section is not an error: the linker finds nothing, places nothing, and says nothing. The file then looks like
it is doing its job while every entry in it is inert — which is what happened to this fork, which inherited 555
of Need for Speed: Most Wanted's addresses and kept them for months (README.md, trap 1).

There is a second way to get it wrong, and it is why this check exists rather than a note in a comment. Every
recompiled function has two symbols, `sub_X` and `__imp__sub_X`, and which of the two owns the section is not
fixed: a function nothing hooks has its body under `__imp__sub_X` with `sub_X` as an alias of it, while a function
a hook in app/src replaces has a real `sub_X` of its own. The first regeneration of this list for Call of Duty 2
named only `sub_X` and got 66 of its 1015 functions wrong — every one of them a function the codegen had emitted,
which is to say the game's own code.

How it checks
-------------
Against the link map, which is the only place where the section names the ordering file asks for and the ones the
link actually produced can be compared. The build writes it next to the ELF (`app/CMakeLists.txt` passes
`-Wl,-Map`), so no extra link is needed.

A listed section that the map does not mention was not placed. That is only a failure if *neither* of a function's
two names was placed, so consecutive entries that differ by the `__imp__` prefix are read as one function.

A third way to get it wrong, found on the first profile-guided build (2026-10-25): with profile feedback GCC
applies `-freorder-functions` and puts the code of the profile-hot functions in `.text.hot.<symbol>` sections
instead of `.text.<symbol>`. The ordering script then matched nothing for **303 of its 1015 functions** - the
hottest ones, by definition - and the linker said nothing; they landed after the ordered block. The check reads
the `hot.`, `unlikely.` and `cold.` prefixes as the same function, and tools/calientes.py now writes the
`*(.text.hot.<symbol>)` pattern next to each `*(.text.<symbol>)`, so the entries do place.

A placed section is not necessarily a section *in its place*: the same build had those 303 sections present,
contiguously, after the whole ordered block. A presence-only check passed. So the check also reads the map's
input sections in placement order and requires them to follow the order the script asks for; a section that
matches but lands elsewhere fails with "FALLO DE ORDEN".

Usage:
    python tools\\comprobar_orden.py
    python tools\\comprobar_orden.py --map app/out/sw8/cod2.map --orden app/orden_funciones.ld

Exit code 1 when a listed function was placed nowhere, or when the requested sections are not placed in the
requested order.
"""

import argparse
import os
import re
import sys

RE_PATRON = re.compile(r'^\s*\*\(\.text\.([^()]+)\)\s*$', re.M)
RE_COLOCADA = re.compile(r'^ \.text\.([A-Za-z0-9_.$]+)(?:\s+0x[0-9a-fA-F]+\s+0x[0-9a-fA-F]+.*)?$')
# Section-name prefixes GCC gives to the same function: hot and cold parts from -freorder-functions and
# -freorder-blocks-and-partition. `.text.hot.sub_X` holds sub_X's hot code, so for this check it is sub_X.
RE_PREFIJOS = ('hot.', 'unlikely.', 'cold.')


def sin_prefijo(nombre):
    """`hot.__imp__sub_X` -> `__imp__sub_X`; a name without a prefix is returned as it is."""
    for prefijo in RE_PREFIJOS:
        if nombre.startswith(prefijo):
            return nombre[len(prefijo):]
    return nombre


def leer_patrones(ruta):
    """The symbols whose sections the linker script asks for, in the order it asks for them.

    Each symbol is asked for twice, plain and `.text.hot.`; both become the same name here, and consecutive
    duplicates are dropped, so the list is the one function order the script means.
    """
    nombres = [sin_prefijo(n) for n in RE_PATRON.findall(open(ruta, encoding='utf-8').read())]
    unicos = []
    for n in nombres:
        if not unicos or unicos[-1] != n:
            unicos.append(n)
    return unicos


def leer_colocadas(ruta):
    """The `.text` sections the map says went into the output section, by symbol name."""
    colocadas = set()
    for linea in open(ruta, encoding='utf-8', errors='replace'):
        m = RE_COLOCADA.match(linea.rstrip('\n'))
        if m:
            colocadas.add(sin_prefijo(m.group(1)))
    return colocadas


def agrupar(nombres):
    """[(the function's names)] — `sub_X` and `__imp__sub_X` are one function, not two."""
    grupos = []
    for n in nombres:
        if grupos:
            anterior = grupos[-1][-1]
            if n == '__imp__' + anterior or anterior == '__imp__' + n:
                grupos[-1].append(n)
                continue
        grupos.append([n])
    return grupos


RE_SECCION = re.compile(r'^ (\.text\.[A-Za-z0-9_.$]+)\s*$')
RE_LITERAL = re.compile(r'^\s*\*\((\.text\.[^()]+)\)\s*$', re.M)


def leer_literales(ruta):
    """The section names the script asks for, verbatim, in order (`*(.text.hot.sub_X)` -> `.text.hot.sub_X`)."""
    pedidas = []
    for n in RE_LITERAL.findall(open(ruta, encoding='utf-8').read()):
        if not pedidas or pedidas[-1] != n:
            pedidas.append(n)
    return pedidas


def leer_secuencia(ruta):
    """The input sections of the output `.text`, in the order the map shows them being placed.

    Only the `Linker script and memory map` half of the file counts: the `Discarded input sections` block at
    the top lists sections in object order, with addresses, and reading it mixes objects that were dropped by
    --gc-sections into the placement order.
    """
    secuencia = []
    dentro = False
    for linea in open(ruta, encoding='utf-8', errors='replace'):
        linea = linea.rstrip('\n')
        if not dentro:
            if linea.startswith('Linker script and memory map'):
                dentro = True
            continue
        m = RE_SECCION.match(linea)
        if m:
            secuencia.append(m.group(1))
    return secuencia


def comprobar_orden(pedidas, secuencia):
    """The requested sections must appear in the map in the order the script asks for them.

    This is what catches a section that is *placed but not where the list says*: with profile feedback GCC
    files the profile-hot functions under `.text.hot.<symbol>`, and before 2026-10-25 the script asked only
    for `.text.<symbol>`, so 303 hot functions were placed, contiguously, after the whole ordered block. They
    existed, so a presence-only check passed; their order did not match, which is what this compares.

    Returns the offending positions, empty when the order holds.
    """
    conjunto = set(pedidas)
    en_mapa = []
    for s in secuencia:
        if s in conjunto and (not en_mapa or en_mapa[-1] != s):
            # One pattern can match the same section name in two objects (two `decode_frame` functions);
            # they are placed together, so for the order they are one entry.
            en_mapa.append(s)
    esperado = [s for s in pedidas if s in set(en_mapa)]
    fallos = []
    for i, (esperada, vista) in enumerate(zip(esperado, en_mapa)):
        if esperada != vista:
            fallos.append((i, esperada, vista))
    if len(en_mapa) != len(esperado):
        fallos.append((len(esperado), "fin de la lista", "quedan %d secciones" % (len(en_mapa) - len(esperado))))
    return fallos


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    p.add_argument("--map", default="app/out/sw8/cod2.map",
                   help="the link map the build writes next to the ELF")
    p.add_argument("--orden", default="app/orden_funciones.ld")
    p.add_argument("--tolerancia", type=float, default=0.02,
                   help="fraction of the listed functions allowed to be unplaced. A few always are: symbols whose "
                        "section the compiler renames (.localalias, startup code) and libnx's own entry points. A "
                        "list of another binary's addresses fails almost all of them, not a few")
    args = p.parse_args()

    if not os.path.exists(args.map):
        raise SystemExit("No existe %s. Lo escribe el enlace (app/CMakeLists.txt pasa -Wl,-Map): vuelve a "
                         "construir el NRO." % args.map)

    nombres = leer_patrones(args.orden)
    colocadas = leer_colocadas(args.map)
    if not nombres:
        raise SystemExit("%s no pide ninguna seccion: no hay nada que comprobar." % args.orden)
    if not colocadas:
        raise SystemExit("No he leido ni una seccion en %s: el mapa no tiene el formato esperado." % args.map)

    grupos = agrupar(nombres)
    sin_sitio = [g for g in grupos if not any(n in colocadas for n in g)]
    en_el_elf = sum(1 for g in grupos if any(n in colocadas for n in g))
    print("Entradas: %d   funciones: %d   colocadas: %d   sin colocar: %d"
          % (len(nombres), len(grupos), en_el_elf, len(sin_sitio)))

    if sin_sitio:
        print()
        print("Estas funciones no se han colocado en ninguna parte: el enlazador ha ignorado sus entradas en")
        print("silencio. O el nombre no es el que posee la seccion, o la lista es de otro binario.")
        for g in sin_sitio[:20]:
            print("  %s" % " / ".join(g))
        if len(sin_sitio) > 20:
            print("  ... y %d mas" % (len(sin_sitio) - 20))

    fallos_orden = comprobar_orden(leer_literales(args.orden), leer_secuencia(args.map))
    if fallos_orden:
        print()
        print("FALLO DE ORDEN: las secciones que pide %s no aparecen en %s en ese orden. Estan colocadas,"
              % (args.orden, args.map))
        print("pero no donde la lista dice - que es lo mismo que no estarlo para la cache de instrucciones.")
        for i, esperada, vista in fallos_orden[:10]:
            print("  posicion %d: la lista pide %s; el mapa tiene %s" % (i, esperada, vista))

    if len(sin_sitio) > args.tolerancia * len(grupos):
        print()
        print("FALLO: %d de %d funciones de %s no ocupan el sitio que la lista les da."
              % (len(sin_sitio), len(grupos), args.orden))
        return 1
    if fallos_orden:
        return 1

    print()
    print("Las %d de %d funciones de %s ocupan el sitio que la lista les da, en el orden que pide."
          % (len(grupos) - len(sin_sitio), len(grupos), args.orden))
    return 0


if __name__ == '__main__':
    sys.exit(main())
