"""Compiler barriers at the generated code's labels and ordering instructions.

Adapted from mw2nx's tools/guest_barriers.py (GPL-3.0); see THIRD_PARTY_NOTICES.md.

Two pieces make plain guest loads and stores safe (app/src/cod2_memoria_invitado.h):
COD2_GUEST_MEMORY_PLAIN (CMake option, on by default in tools/build.ps1) and one line of
    REX_GUEST_BARRIER();
after every label (`loc_XXXXXXXX:`, every branch target, so every loop's back edge lands on one) and
after every sync, lwsync, eieio, isync and db16cyc (which the code generator writes as a comment
only). Without the option the macro is empty and the code is the same as without these lines.

This tool only adds or removes those lines, in cod2_recomp.*.cpp, and is idempotent. It runs after
every code generation (tools/codegen.sh does) and after llamadas_directas.py in any order: it does
not look at those lines. tools/build.ps1 runs --check, which fails when the tree was generated
without them, because plain guest memory without them is a data race the guest cannot see.

usage: python tools/barreras_invitado.py [--gen DIR] [--undo | --check]
"""
import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEN = os.path.join(ROOT, "app", "generated", "default")
BARRIER = "\tREX_GUEST_BARRIER();"
LABEL = re.compile(r"^loc_[0-9A-F]+:\s*$")
ORDERING = re.compile(r"^\s*// (sync|lwsync|eieio|isync|db16cyc)\b")


def recomp_files(gen):
    return sorted(os.path.join(gen, f) for f in os.listdir(gen)
                  if re.fullmatch(r"cod2_recomp\.\d+\.cpp", f))


def rewrite(path, undo):
    lines = open(path, encoding="utf-8").read().split("\n")
    out = []
    labels = orderings = 0
    i = 0
    while i < len(lines):
        line = lines[i]
        if line == BARRIER:  # ours: dropped here, put back below where it belongs
            i += 1
            continue
        out.append(line)
        if not undo:
            if LABEL.match(line):
                out.append(BARRIER)
                labels += 1
            elif ORDERING.match(line):
                out.append(BARRIER)
                orderings += 1
        i += 1
    return "\n".join(out), labels, orderings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", default=GEN)
    ap.add_argument("--undo", action="store_true", help="remove every barrier line")
    ap.add_argument("--check", action="store_true", help="change nothing; fail if a file is not as this tool leaves it")
    a = ap.parse_args()
    labels = orderings = changed = 0
    stale = []
    for path in recomp_files(a.gen):
        text = open(path, encoding="utf-8").read()
        new, n_labels, n_orderings = rewrite(path, a.undo)
        labels += n_labels
        orderings += n_orderings
        if new != text:
            if a.check:
                stale.append(os.path.basename(path))
            else:
                open(path, "w", encoding="utf-8", newline="\n").write(new)
                changed += 1
    if a.check:
        if stale:
            print(f"barreras_invitado --check: {len(stale)} files without their barriers (first: {stale[0]}); "
                  f"fix: python tools/barreras_invitado.py --gen {a.gen}", file=sys.stderr)
            sys.exit(1)
        print(f"barreras_invitado --check: ok ({labels} labels, {orderings} ordering instructions)")
        return
    verb = "removed" if a.undo else "placed"
    print(f"barreras_invitado: {verb}: {labels} after labels, {orderings} after ordering instructions; "
          f"{changed} files changed")


if __name__ == "__main__":
    main()
