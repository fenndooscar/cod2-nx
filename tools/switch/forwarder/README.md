# Forwarder NPDM (core 3)

The game's NRO runs with three CPU cores (process mask `0x7`) under every usual launch. A HOME-menu
[forwarder](../../../docs/glossary.md#forwarder) can give it core 3: the forwarder is an installed NSP whose program is
a homebrew loader, the loader starts the NRO inside its own process, and the process's core mask comes from the
forwarder's NPDM. This directory builds that NPDM: `application_type` 1 (an application, not an applet) and a
`kernel_flags` capability that allows CPU ids 0-3.

The full explanation, the two working installation routes and the state of the installable NSP are in
[docs/forwarder.md](../../../docs/forwarder.md). Read that first; this file is the tool reference.

## Files

| File | What it is |
|---|---|
| `cod2_forwarder.npdm.json` | The NPDM descriptor: capabilities, services, filesystem access, `application_type` 1, CPU ids 0-3, 39-bit address space. The title id in the file is the one Sphaira gives a forwarder for `sdmc:/switch/cod2-nx/cod2.nro`; the script rewrites it. |
| `build_forwarder.ps1` | Builds the NPDM with `npdmtool`, checks the bytes, and copies it to a forwarder's `exefs/main.npdm` on an SD card or staging folder. |
| `forwarder_id.py` | Computes the program id of a Sphaira forwarder from the NRO path: the first 8 bytes of `SHA-256(path + argv)`, little-endian, masked, with the `05` homebrew prefix. Checked against a forwarder id recorded in the field. |
| `check_npdm.py` | Reads the NPDM back and asserts the descriptors that matter. `npdmtool` exits 0 for fields it ignores, so the build does not trust its exit code alone. |

## Build

```powershell
# Just build into out/forwarder/<title id>/.
powershell -ExecutionPolicy Bypass -File tools\switch\forwarder\build_forwarder.ps1

# Build and stage the override onto the SD card or a staging folder (E:\ is its root).
powershell -ExecutionPolicy Bypass -File tools\switch\forwarder\build_forwarder.ps1 -SdRoot E:\
```

Options:

| Option | Default | Meaning |
|---|---|---|
| `-NroPath` | `sdmc:/switch/cod2-nx/cod2.nro` | The exact path the forwarder was made for. Sphaira's program id is a hash of it. `tools/preparar_sd.ps1` stages the NRO as `cod2-nx.nro`, so pass `sdmc:/switch/cod2-nx/cod2-nx.nro` if that is your layout. |
| `-TitleId` | computed | Overrides the id, for a forwarder made with arguments or by another tool. 16 hex digits, with or without `0x`. |
| `-OutDir` | `out/forwarder` | Where the JSON copy, `main.npdm` and the `npdmtool` log go. Ignored by git. |
| `-SdRoot` | none | Copies `main.npdm` to `<root>\atmosphere\contents\<title id>\exefs\main.npdm`. Refuses a folder inside this repository. |
| `-DevkitPro` | `%DEVKITPRO%` or `C:\devkitPro` | The devkitPro root that contains `tools\bin\npdmtool.exe`. A `DEVKITPRO` pointing at the MSYS2 path `/opt/devkitpro` is ignored, as in the rest of the repository. |

The forwarder ids of the two paths in use, for reference:

| NRO path | Program id |
|---|---|
| `sdmc:/switch/cod2-nx/cod2.nro` | `050FFA9DD379A000` |
| `sdmc:/switch/cod2-nx/cod2-nx.nro` | `057EA3343AC76000` |

Check the function itself any time with `python tools/switch/forwarder/forwarder_id.py --self-check`.

## What it verifies

The build fails unless `check_npdm.py` finds, in both ACI0 and ACID:

- the ACI0 program id and the ACID range equal to the requested title id;
- `MmuFlags` with address space 3 (39-bit) and 64-bit;
- one `kernel_flags` descriptor with CPU ids 0-3 and thread priorities 28..59 (`0x030073B7`);
- one `application_type` descriptor with value 1 (`0x00005FFF`);
- identical capability blocks in ACI0 and ACID.

## What is not here

An installable NSP. devkitPro has `build_pfs0` (a PFS0 container writer), not a writer for the NCA, CNMT and ticket
entries an NSP needs, and it has no keys. The chainloader (nx-hbloader) is not vendored either. See
[docs/forwarder.md](../../../docs/forwarder.md#route-3-an-nsp-built-on-the-pc-blocked) for the exact missing pieces.
The script does not invent them; it ends by reporting which ones this machine has.

## Attribution

The capability values in `cod2_forwarder.npdm.json` follow nx-hbloader's `hbl.json` (Switchbrew, ISC licence,
<https://github.com/switchbrew/nx-hbloader>), which is the loader a Sphaira forwarder already contains. No
nx-hbloader source or binary is included in this directory.
