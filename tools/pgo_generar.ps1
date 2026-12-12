# cod2 - build the instrumented NRO for a PGO training run and print the collection steps.
#
#   powershell -ExecutionPolicy Bypass -File tools\pgo_generar.ps1 `
#     -MesaSdk C:\mesa-sdk\opt\devkitpro\portlibs\switch
#
# The training NRO is a measuring instrument, not a release: it is slower and its FPS is not evidence. It writes
# sdmc:/switch/cod2-nx/pgo/ every three minutes (app/src/cod2_pgo.cpp). Full procedure: pgo/README.md.
param(
    [Parameter(Mandatory = $true)][string]$MesaSdk,
    [string]$BuildDirectory = '',
    [string]$CMake = 'C:\Program Files\CMake\bin\cmake.exe',
    [int]$Jobs = 4
)
$ErrorActionPreference = 'Stop'
$root = (Split-Path -Parent $PSScriptRoot).Replace('\', '/')
$out = if ($BuildDirectory) {
    $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BuildDirectory).Replace('\', '/')
} else {
    "$root/app/out/pgo-entrenar"
}
& "$root/tools/build.ps1" -MesaSdk $MesaSdk -Pgo generar -Jobs $Jobs -CMake $CMake -BuildDirectory $out
if ($LASTEXITCODE -ne 0) {
    throw "tools/build.ps1 -Pgo generar failed with $LASTEXITCODE"
}
$nro = "$out/cod2.nro"
if (-not (Test-Path $nro)) {
    throw "no training NRO at $nro"
}
Write-Host ""
Write-Host "Training NRO: $nro ($((Get-Item $nro).Length) bytes)"
Write-Host "1. Back up the release NRO, then put this one at sdmc:/switch/cod2-nx/cod2.nro."
Write-Host "2. Play at least six minutes across a busy outdoor area, interiors, action and a load/resume."
Write-Host "3. Confirm sdmc:/switch/cod2-nx/pgo/volcados.txt reports a completed dump."
Write-Host "4. Copy every .gcda and volcados.txt from sdmc:/switch/cod2-nx/pgo/ into pgo/cod2/ (flat names)."
Write-Host "5. Build with -Pgo usar, then: python tools/comprobar_pgo.py --build <dir> --pgo pgo/cod2"
Write-Host "6. Compare on the console with docs/ab-testing.md; the profile is stale until this run is complete."
