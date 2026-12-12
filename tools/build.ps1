# Builds the NRO of the default tree (app/) for the Switch: app/out/sw8/cod2.nro.
#
#   powershell -ExecutionPolicy Bypass -File tools\build.ps1 -MesaSdk C:\mesa-sdk\opt\devkitpro\portlibs\switch
#
# Needs devkitPro, CMake 3.25+, Ninja, the generated code (tools/codegen.sh) and the Mesa SDK (mesa/README.md).
# Each run configures the requested PGO mode, then builds. -BuildDirectory selects a separate output folder.
# Native output goes to configure.log/build.log
# and their .err files. Capture LASTEXITCODE directly: Start-Process -Wait -PassThru may expose a null
# ExitCode after a short-lived process, which previously reported a stale NRO as a successful build.
#
# -Pgo is empty by default: pgo/ has no profile for this game yet (pgo/README.md). Pass -Pgo usar only once you have
# recorded one, or -Pgo generar to record it.
param(
    [Parameter(Mandatory = $true)][string]$MesaSdk,
    [ValidateSet('usar', 'generar', '')][string]$Pgo = '',
    [int]$Jobs = 4,
    [string]$CMake = 'cmake',
    [string]$BuildDirectory = '',
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$root = (Split-Path -Parent $PSScriptRoot).Replace('\', '/')
$app = "$root/app"
$out = if ($BuildDirectory) { $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BuildDirectory).Replace('\', '/') } else { "$app/out/sw8" }
$MesaSdk = $MesaSdk.Replace('\', '/')

function Invoke-CMake([string]$name, [string[]]$arguments) {
    $program = (Get-Command $CMake -ErrorAction Stop).Source
    $ErrorActionPreference = 'Continue'
    & $program @arguments 1> "$out/$name.log" 2> "$out/$name.err"
    $code = $LASTEXITCODE
    if ($null -eq $code -or $code -ne 0) {
        throw "cmake ($name) failed with $code, see $out/$name.log and $name.err"
    }
}

New-Item -ItemType Directory -Force $out | Out-Null
# Plain guest loads and stores (src/cod2_memoria_invitado.h) need the barriers tools/codegen.sh writes.
# They are what makes the generated code's non-volatile accesses ordered; a tree regenerated without
# them is a data race the guest cannot see. Check before compiling, not after. COD2_GUEST_MEMORY_PLAIN=0
# in the environment builds the volatile form, for an A/B.
$plain = if ($env:COD2_GUEST_MEMORY_PLAIN -eq '0') { 'OFF' } else { 'ON' }
if (-not (Test-Path "$app/generated/default/cod2_recomp.0.cpp")) {
    throw "app/generated/default is missing; run tools/codegen.sh app first"
}
& $Python "$root/tools/barreras_invitado.py" --check --gen "$app/generated/default"
if ($LASTEXITCODE -ne 0) { throw "barreras_invitado --check failed; regenerate with tools/codegen.sh" }
# Reconfigure on every invocation: -Pgo must also take effect with an existing CMake cache.
Invoke-CMake 'configure' @('-S', $app, '-B', $out, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
    "-DCMAKE_TOOLCHAIN_FILE=$root/tools/switch/cmake/switch-devkitA64.cmake", "-DREXSDK_DIR=$root/sdk",
    "-DREXGLUE_SWITCH_NVK_SDK=$MesaSdk", "-DCOD2_PGO=$Pgo", "-DCOD2_GUEST_MEMORY_PLAIN=$plain",
    '-DCOD2_BUILD_LAUNCHER=OFF')
$start = Get-Date
# The NRO is not a ninja output: it is a POST_BUILD step of the `cod2` target, so `ninja` only regenerates it when it
# relinks. With the ELF already up to date, deleting cod2.nro and rebuilding did nothing, printed "Built ... in 0 min"
# and left no NRO. Removing the ELF makes ninja relink and run the step again.
if (-not (Test-Path "$out/cod2.nro")) {
    $elf = [System.IO.Path]::GetFullPath("$out/cod2")
    if ((Split-Path -Leaf $elf) -ne 'cod2' -or
        (Split-Path -Parent $elf) -ne [System.IO.Path]::GetFullPath($out)) { throw 'Unexpected ELF path' }
    Remove-Item -LiteralPath $elf -Force -ErrorAction SilentlyContinue
}
Invoke-CMake 'build' @('--build', $out, '-j', "$Jobs")
if (-not (Test-Path "$out/cod2.nro")) { throw "the build left no $out/cod2.nro" }
Write-Output "Built $out/cod2.nro in $([int]((Get-Date) - $start).TotalMinutes) min"
