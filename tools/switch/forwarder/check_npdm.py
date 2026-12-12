#!/usr/bin/env python3
"""Checks a forwarder NPDM built by npdmtool.

The NPDM is the only piece of a HOME-menu forwarder that can be built on a PC
with devkitPro alone (see docs/forwarder.md). npdmtool exits 0 even for some
things it merely ignores, and the bytes that matter are buried in kernel
capability descriptors, so this script reads them back and fails loudly:

  * META/ACI0/ACID magic and the ACI0/ACID ranges;
  * the ACI0 program id (and the ACID range, when a title id is given);
  * address space 39-bit and 64-bit (MmuFlags, 0x7);
  * the kernel-flags descriptor: CPU ids 0-3, priorities 28..59;
  * the application-type descriptor: 1 (application, not applet);
  * the ACI0 and ACID capability blocks are identical.

    python tools/switch/forwarder/check_npdm.py main.npdm [TITLE_ID]

Exit code 1 on the first failed check. Standard library only.
"""

import struct
import sys

META_SIZE = 0x80
ACI0_KAC = 0x30      # offset of kac_offset/kac_size inside ACI0
ACID_KAC = 0x230     # offset of kac_offset/kac_size inside ACID
APP_TYPE_1 = 0x00005FFF  # (1 << 14) | 0x1FFF


def read_u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def read_u64(data, offset):
    return struct.unpack_from("<Q", data, offset)[0]


def capabilities(data, base, aci0):
    kac_offset_offset = ACI0_KAC if aci0 else ACID_KAC
    offset = base + kac_offset_offset
    kac_offset = read_u32(data, offset)
    kac_size = read_u32(data, offset + 4)
    if kac_size % 4 != 0:
        raise ValueError(f"capability block at 0x{base + kac_offset:X} has size 0x{kac_size:X}, not a multiple of 4")
    return [read_u32(data, base + kac_offset + i) for i in range(0, kac_size, 4)]


def find(caps, predicate, what):
    found = [cap for cap in caps if predicate(cap)]
    if len(found) != 1:
        raise ValueError(f"expected exactly one {what} descriptor, found {len(found)}")
    return found[0]


def check(path, title_id=None):
    with open(path, "rb") as f:
        data = f.read()

    line = lambda text: print(f"ok   {text}")

    if len(data) < META_SIZE or data[0:4] != b"META":
        raise ValueError("not an NPDM: no META magic")
    aci0_offset, aci0_size, acid_offset, acid_size = struct.unpack_from("<IIII", data, 0x70)
    if aci0_offset + aci0_size != len(data):
        raise ValueError(f"NPDM is {len(data)} bytes but ACI0 ends at 0x{aci0_offset + aci0_size:X}")
    if acid_offset + acid_size > aci0_offset:
        raise ValueError("ACID overlaps ACI0")
    line(f"META, ACI0 at 0x{aci0_offset:X} (0x{aci0_size:X} bytes), ACID at 0x{acid_offset:X}")

    if data[aci0_offset:aci0_offset + 4] != b"ACI0":
        raise ValueError("no ACI0 magic at the offset META points to")
    if data[acid_offset + 0x200:acid_offset + 0x204] != b"ACID":
        raise ValueError("no ACID magic at the offset META points to")

    program_id = read_u64(data, aci0_offset + 0x10)
    range_min = read_u64(data, acid_offset + 0x210)
    range_max = read_u64(data, acid_offset + 0x218)
    if not (range_min <= program_id <= range_max):
        raise ValueError(f"program id 0x{program_id:016X} is outside the ACID range "
                         f"0x{range_min:016X}..0x{range_max:016X}")
    if title_id is not None:
        if program_id != title_id:
            raise ValueError(f"program id 0x{program_id:016X}, expected 0x{title_id:016X}")
        if range_min != title_id or range_max != title_id:
            raise ValueError(f"ACID range 0x{range_min:016X}..0x{range_max:016X}, "
                             f"expected only 0x{title_id:016X}")
    line(f"program id 0x{program_id:016X}, ACID range 0x{range_min:016X}..0x{range_max:016X}")

    mmu = data[0xC]
    address_space = (mmu >> 1) & 3
    if address_space != 3:
        raise ValueError(f"address space type {address_space}, expected 3 (39-bit)")
    if not (mmu & 1):
        raise ValueError("not marked 64-bit")
    line(f"MmuFlags 0x{mmu:02X}: 39-bit address space, 64-bit")

    aci0_caps = capabilities(data, aci0_offset, True)
    acid_caps = capabilities(data, acid_offset, False)
    if aci0_caps != acid_caps:
        raise ValueError("the ACI0 and ACID capability blocks differ")
    line(f"{len(aci0_caps)} kernel capability descriptors, identical in ACI0 and ACID")

    kernel_flags = find(aci0_caps, lambda cap: cap & 0xF == 0x7, "kernel_flags")
    highest_cpu = (kernel_flags >> 24) & 0xFF
    lowest_cpu = (kernel_flags >> 16) & 0xFF
    highest_priority = (kernel_flags >> 10) & 0x3F
    lowest_priority = (kernel_flags >> 4) & 0x3F
    if (lowest_cpu, highest_cpu) != (0, 3):
        raise ValueError(f"CPU ids {lowest_cpu}..{highest_cpu}, expected 0..3")
    if highest_priority != 28 or lowest_priority != 59:
        raise ValueError(f"thread priorities {highest_priority}..{lowest_priority}, expected 28..59")
    line(f"kernel_flags 0x{kernel_flags:08X}: CPUs {lowest_cpu}..{highest_cpu}, priorities "
         f"{highest_priority}..{lowest_priority}")

    application_type = find(aci0_caps, lambda cap: cap == APP_TYPE_1, "application_type")
    if (application_type >> 14) & 7 != 1:
        raise ValueError("application_type is not 1")
    line(f"application_type 1 (application): 0x{application_type:08X}")

    print(f"NPDM ok: {path}")


def parse_title_id(text):
    text = text.strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    if len(text) != 16:
        raise SystemExit(f"title id must be 16 hex digits: {text}")
    return int(text, 16)


def main():
    if len(sys.argv) not in (2, 3):
        raise SystemExit("usage: check_npdm.py NPDM [TITLE_ID]")
    try:
        check(sys.argv[1], parse_title_id(sys.argv[2]) if len(sys.argv) == 3 else None)
    except (OSError, ValueError, struct.error) as error:
        raise SystemExit(f"FAIL {error}")


if __name__ == "__main__":
    main()
