# The forwarder, and core 3

The game runs with a CPU core mask of `0x7`: cores 0, 1 and 2. Core 3 belongs to the system, and no setting in the
NRO changes that, because the mask is decided before the program starts, from the NPDM of the process that starts it.
A HOME-menu [forwarder](glossary.md#forwarder) is the way around that: it is an installed title with its own NPDM, and
the homebrew it starts runs inside the forwarder's process. Give the forwarder an NPDM with `application_type` 1 and a
`kernel_flags` capability that allows CPU ids 0-3, and the game's process mask becomes `0xF`.

This document covers the two ways to get there, and why an NSP built on this PC is not one of them yet. The game stays
at `sdmc:/switch/cod2-nx/`; the forwarder is an additional installed title. Nothing here changes the NRO, the game
folder or `tools/build.ps1`.

## Where the mask comes from

- Horizon creates a process with a CPU mask built from the `kernel_flags` kernel-capability descriptor in its NPDM:
  `lowest_cpu_id`..`highest_cpu_id`. An ordinary application declares 0-2, which is `0x7`. A descriptor that allows
  0-3 gives `0xF`.
- `application_type` selects the process category. Value 1 is an application (application memory and resources);
  value 2 is an applet. A forwarder must be an application, not only for core 3 but for the game's memory: as an
  applet the same process gets a small fraction of it.
- A Sphaira forwarder's program is the homebrew loader (nx-hbloader). The loader maps the target NRO into its own
  process without creating another one, so the NRO's threads inherit the loader process's mask. The NRO does not
  need to be rebuilt or re-signed; the mask is a property of the process.
- Atmosphère's loader lets the ExeFS of any installed program be replaced from the SD card:
  `sdmc:/atmosphere/contents/<program id>/exefs/<file>`. A `main.npdm` there replaces the NPDM inside the installed
  forwarder's NSP, which is how this repository's file is installed without repacking the NSP.

The NPDM built here has, in both ACI0 and ACID:

| Descriptor | Value | Meaning |
|---|---|---|
| `kernel_flags` | `0x030073B7` | CPU ids 0-3, thread priorities 28..59 |
| `application_type` | `0x00005FFF` | value 1: application |
| `MmuFlags` | `0x07` | 39-bit address space, 64-bit |

## Route 1: make the forwarder with Sphaira (no PC step)

Sphaira ≥ 1.1.x can create a forwarder whose NPDM allows four cores, through the **CPU Cores** option (added in August
2026). This is the shortest route and needs nothing from this repository.

1. Put the game's NRO where the forwarder will look for it. The exact path matters: the forwarder's program id is a
   hash of it. The two names in use in this repository are `sdmc:/switch/cod2-nx/cod2.nro` (what `tools/build.ps1`
   produces) and `sdmc:/switch/cod2-nx/cod2-nx.nro` (what `tools/preparar_sd.ps1` copies to the card).
2. In Sphaira, choose **Install Forwarder** (or the forwarder entry for the NRO), set:
   - **Address Space**: **39-bit** (the game needs it);
   - **CPU Cores**: **4 (Advanced)**, then **Enable** in the warning box;
   - the name, icon and version you want.
3. Create/install the forwarder, start it from the HOME menu, and put the game's files in place as usual.

The warning Sphaira shows when core 3 is enabled is real: core 3 is shared with system services. The game does not
deliberately pin work to it yet (see [What this does and does not do](#what-this-does-and-does-not-do)), so it can help
by giving the scheduler one more core, but it can also put a busy thread next to a system service. A 3-core forwarder
remains the safe fallback.

## Route 2: give an existing forwarder this NPDM

Use this when the forwarder is already installed with a 0-2 NPDM: one made before the 4-core option existed, made
with Sphaira's default, or made by another tool. Only the forwarder's NPDM is replaced; the NSP, its icon and the
game files are untouched.

```powershell
# E:\ is the SD card. The default NroPath is sdmc:/switch/cod2-nx/cod2.nro.
powershell -ExecutionPolicy Bypass -File tools\switch\forwarder\build_forwarder.ps1 -SdRoot E:\

# If the card has cod2-nx.nro (what tools/preparar_sd.ps1 stages), or the forwarder was made for another path:
powershell -ExecutionPolicy Bypass -File tools\switch\forwarder\build_forwarder.ps1 `
    -NroPath sdmc:/switch/cod2-nx/cod2-nx.nro -SdRoot E:\
```

The script:

1. computes the forwarder's program id from the path (Sphaira hashes the path and its arguments; the arguments
   default to the path, so the path is hashed twice);
2. builds `main.npdm` from `tools/switch/forwarder/cod2_forwarder.npdm.json` with devkitPro's `npdmtool` and checks
   the bytes with `tools/switch/forwarder/check_npdm.py`;
3. copies it to `E:\atmosphere\contents\<program id>\exefs\main.npdm`.

Start the forwarder again. To undo, delete that `main.npdm` (the empty folders can stay); the next launch uses the
NPDM inside the NSP again. Nothing under `sdmc:/switch/cod2-nx/` is written.

If the forwarder was made with arguments, or its id is otherwise not the hash of the path, pass the id shown by a title
manager: `-TitleId 05XXXXXXXXXXX000`. A forwarder made for a different path has a different id, and the loader will
not apply the file to the title you launch.

The NPDM is unsigned, like every homebrew NPDM. It needs the same loader/ACID sigpatches that already let the Sphaira
forwarder itself run.

## Route 3: an NSP built on the PC (blocked)

Building a small chainloader NRO and an installable NSP whose NPDM has `application_type` 1, with only the tools
already installed, is **not possible on this machine**, and no NSP was produced. The exact missing pieces:

| Missing piece | Why it is needed | State here |
|---|---|---|
| **hacBrewPack v3.05** (or hacpack) | Writes the NCA files (Program: ExeFS with `main` + `main.npdm`, RomFS with `nextNroPath`/`nextArgv`; Control; Meta), the CNMT, the ticket and the cert, then the NSP container. | Not installed, not on `PATH`, and not part of devkitPro. devkitPro's `build_pfs0` only writes a PFS0 container: an NSP is a PFS0, but its entries must be those NCAs, a ticket and a cert, not arbitrary files. |
| **The console's `prod.keys`** | The NCA sections and the ticket are encrypted with keys derived from the console's own keys (`prod.keys` from Lockpick_RCM). hacBrewPack's README names the required ones: `header_key` and `key_area_key_application_xx`. | Not present. Not at `%USERPROFILE%\.switch\prod.keys`; a search of the user profile and `C:` found no `prod.keys`. Keys must never be committed. |
| **nx-hbloader v2.4.5** (Switchbrew, ISC) | The chainloader that becomes the NSP's `main` (an NSO) and loads `sdmc:/switch/cod2-nx/cod2.nro` from `romfs:/nextNroPath`. | Not installed and not vendored. Fetching it at build time would add a dependency, so it was not done. |
| `hactool` (optional) | Offline check of the NSP and its NCAs. | Not installed. |
| An icon | The HOME menu icon. `nacptool` can make `control.nacp`; the icon files are user-supplied. | No icon in this repository (it would be game art). Not the blocker. |

What was verified instead, with the installed devkitPro's `npdmtool.exe` and the scripts here:

```
C:\devkitPro\tools\bin\npdmtool.exe <patched cod2_forwarder.npdm.json> out\forwarder\<id>\main.npdm
python -I tools\switch\forwarder\check_npdm.py out\forwarder\<id>\main.npdm <id>
```

`npdmtool` exits 0 and writes a 1016-byte NPDM; the checker reads back the program id and ACID range, `MmuFlags`
39-bit/64-bit, the `kernel_flags` descriptor `0x030073B7` (CPUs 0-3) and the `application_type` descriptor
`0x00005FFF`, in identical ACI0 and ACID capability blocks. That is the whole of the NPDM route. The NSP and the ExeFS
PFS0 were not built, because the loader NSO, the NCA writer and the keys are absent.

## What this does and does not do

The launch path is the point of this document: after route 1 or 2 the process, and therefore the game, has core 3
available. The port does **not** yet put specific work on it:

- `libnx` gives each new thread the process's whole mask, so the game's threads may be scheduled on core 3 by
  Horizon. That is automatic, not a decision by the port.
- `cod2_nativo_anillo_nucleo` only accepts `-1..2` (`app/src/cod2_nativo_sistema.cpp:1770`), so the port cannot name
  core 3 explicitly. Moving audio, the shader worker or the guest threads to core 3 is separate work in the port, not
  part of the launch.

Expect no frame-rate change by itself. The reason to do this now is that the process can use the core; a later change
can decide what to put there.

## Checking it on the console

The port does not print the process core mask. The native renderer's periodic report does print the ring thread's
core (`nucleo N con … migraciones/s`, from `app/src/cod2_nativo_sistema.cpp`), and the startup line for that thread
says which core it is on. If either ever says `3`, the process mask includes core 3. With a 3-core forwarder it never
will, and `svcSetThreadCoreMask` for core 3 fails.

The definitive check, if you want one, is a small homebrew that prints
`svcGetInfo(InfoType_CoreMask, CUR_PROCESS_HANDLE)`, started by the same forwarder; nothing in this repository does
that today.

## Files

- `tools/switch/forwarder/cod2_forwarder.npdm.json`: the descriptor.
- `tools/switch/forwarder/build_forwarder.ps1`: builds, checks and stages the NPDM.
- `tools/switch/forwarder/forwarder_id.py`: the Sphaira program id of a path.
- `tools/switch/forwarder/check_npdm.py`: reads back the descriptors.
- `tools/switch/forwarder/README.md`: the tool reference.

The capability values follow nx-hbloader's `hbl.json` (Switchbrew, ISC), the loader a Sphaira forwarder already
contains. No loader source or binary is included.
