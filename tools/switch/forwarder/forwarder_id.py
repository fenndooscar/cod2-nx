#!/usr/bin/env python3
"""Program id of the Sphaira forwarder made for an NRO path.

Sphaira builds a forwarder's program id from the path and the arguments it passes
to the NRO (source/owo.cpp, forwarder_id):

    0x0500000000000000 | (first 8 bytes of SHA-256(nro_path + argv), little-endian,
                           & 0x00FFFFFFFFFFF000)

Sphaira normalises the arguments to the NRO path (no extra arguments) or to the
path, a space and the extra arguments, and hashes nro_path + argv, so the default
here hashes the path twice. The id is what the NPDM has to carry: Atmosphere's
loader uses the NPDM's ACI0 program id and ACID range when it replaces a
forwarder's main.npdm, and they must be the id the title is launched with.

    python tools/switch/forwarder/forwarder_id.py
    python tools/switch/forwarder/forwarder_id.py sdmc:/switch/foo/foo.nro
    python tools/switch/forwarder/forwarder_id.py --args=--windowed
    python tools/switch/forwarder/forwarder_id.py --self-check

Prints the id as 16 uppercase hex digits, without 0x. The implementation is
checked against the forwarder id of sdmc:/switch/renut-nx/renut-nx.nro that
renut-nx's docs/four-core-mode.md records as 059270E176E83000.
"""

import argparse
import hashlib

PREFIX = 0x0500000000000000
MASK = 0x00FFFFFFFFFFF000
DEFAULT_NRO = "sdmc:/switch/cod2-nx/cod2.nro"

# (path, expected id, where the pair comes from). The argv of both is the path.
KNOWN = [
    ("sdmc:/switch/renut-nx/renut-nx.nro", 0x059270E176E83000, "renut-nx docs/four-core-mode.md"),
    (DEFAULT_NRO, 0x050FFA9DD379A000, "this port's default forwarder path"),
]


def forwarder_id(nro_path, args=""):
    """The id of the forwarder Sphaira would make for this path and extra arguments."""
    argv = nro_path if not args else nro_path + " " + args
    digest = hashlib.sha256((nro_path + argv).encode("utf-8")).digest()
    return PREFIX | (int.from_bytes(digest[:8], "little") & MASK)


def main():
    parser = argparse.ArgumentParser(description="Sphaira forwarder program id of an NRO path.")
    parser.add_argument("nro_path", nargs="?", default=DEFAULT_NRO)
    parser.add_argument("--args", default="",
                        help="extra arguments typed in Sphaira's forwarder editor (default: none)")
    parser.add_argument("--self-check", action="store_true",
                        help="check the function against the ids recorded elsewhere")
    args = parser.parse_args()

    if args.self_check:
        for path, expected, source in KNOWN:
            got = forwarder_id(path)
            if got != expected:
                raise SystemExit(f"FAIL {path}: 0x{got:016X}, expected 0x{expected:016X} ({source})")
            print(f"ok   0x{got:016X}  {path}  ({source})")
        return

    if not args.nro_path:
        raise SystemExit("the NRO path is empty")
    print(f"{forwarder_id(args.nro_path, args.args):016X}")


if __name__ == "__main__":
    main()
