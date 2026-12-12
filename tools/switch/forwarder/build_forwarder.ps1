# Builds the forwarder NPDM and stages it: the one piece of a HOME-menu forwarder that devkitPro alone can build.
#
# Why it exists: the game's NRO runs with three cores (process mask 0x7) under every usual launch. A forwarder's
# NPDM can grant core 3 (kernel_flags 0..3) and the application memory (application_type 1); Atmosphere's loader
# reads that NPDM even when it is a loose main.npdm on the SD card. This script builds exactly that file, checks the
# bytes npdmtool wrote, and copies it to the forwarder's title folder. It does not touch sdmc:/switch/cod2-nx/.
#
# It does not build an installable NSP: devkitPro has no NCA/CNMT/ticket writer, and an NSP needs the console's own
# prod.keys to encrypt its contents. See docs/forwarder.md for what is missing and for the two working routes.
#
#   powershell -ExecutionPolicy Bypass -File tools\switch\forwarder\build_forwarder.ps1
#   powershell -ExecutionPolicy Bypass -File tools\switch\forwarder\build_forwarder.ps1 -SdRoot E:\
#   powershell -ExecutionPolicy Bypass -File tools\switch\forwarder\build_forwarder.ps1 -NroPath sdmc:/switch/cod2-nx/cod2-nx.nro
#
# -NroPath is the path Sphaira was given when the forwarder was made: its program id is a hash of that path (and the
# arguments, which default to the path). The default is sdmc:/switch/cod2-nx/cod2.nro. The repository's
# tools/preparar_sd.ps1 stages the NRO as cod2-nx.nro instead, so pass that path if that is the one on your SD card.
# -TitleId overrides the computed id for a forwarder made some other way.
param(
    [string]$NroPath = 'sdmc:/switch/cod2-nx/cod2.nro',
    [string]$TitleId = '',
    [string]$OutDir = '',
    [string]$SdRoot = '',
    [string]$DevkitPro = '',
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$raiz = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path

function Ruta-Completa([string]$ruta) {
    return [System.IO.Path]::GetFullPath($ruta)
}

# devkitPro: the registry variable may point at /opt/devkitpro (AGENTS.md trap 7), which does not exist here.
if (-not $DevkitPro) {
    if ($env:DEVKITPRO -and (Test-Path (Join-Path $env:DEVKITPRO 'tools\bin\npdmtool.exe'))) {
        $DevkitPro = $env:DEVKITPRO
    } elseif (Test-Path 'C:\devkitPro\tools\bin\npdmtool.exe') {
        $DevkitPro = 'C:\devkitPro'
    } else {
        throw 'devkitPro not found: pass -DevkitPro <path> or set DEVKITPRO'
    }
}
$npdmtool = Join-Path $DevkitPro 'tools\bin\npdmtool.exe'
if (-not (Test-Path $npdmtool)) { throw "npdmtool not found: $npdmtool" }

# The forwarder id: Sphaira hashes the NRO path and the arguments (the path by default). See forwarder_id.py.
if ($TitleId) {
    $tid = $TitleId.Trim()
    if ($tid.StartsWith('0x') -or $tid.StartsWith('0X')) { $tid = $tid.Substring(2) }
    if ($tid -notmatch '^[0-9A-Fa-f]{16}$') { throw "-TitleId must be 16 hex digits: $TitleId" }
    $tid = $tid.ToUpperInvariant()
} else {
    $tid = (& $Python -I (Join-Path $PSScriptRoot 'forwarder_id.py') $NroPath).Trim()
    if ($LASTEXITCODE -ne 0 -or $tid -notmatch '^[0-9A-Fa-f]{16}$') {
        throw "forwarder_id.py did not return a title id for '$NroPath'"
    }
    $tid = $tid.ToUpperInvariant()
}
Write-Output "forwarder  $NroPath"
Write-Output "title id   $tid"

if (-not $OutDir) { $OutDir = Join-Path $raiz 'out\forwarder' }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path -LiteralPath $OutDir).Path
$destino = Join-Path $OutDir $tid
New-Item -ItemType Directory -Force -Path $destino | Out-Null

# Write the descriptor with this forwarder's id, then let npdmtool produce the binary.
$plantilla = Get-Content -Raw (Join-Path $PSScriptRoot 'cod2_forwarder.npdm.json') | ConvertFrom-Json
$plantilla.title_id = "0x$tid"
$plantilla.title_id_range_min = "0x$tid"
$plantilla.title_id_range_max = "0x$tid"
$json = Join-Path $destino 'cod2_forwarder.npdm.json'
$texto = $plantilla | ConvertTo-Json -Depth 100
[System.IO.File]::WriteAllText($json, $texto + "`n", [System.Text.UTF8Encoding]::new($false))

$npdm = Join-Path $destino 'main.npdm'
$log = Join-Path $destino 'npdmtool.log'
# npdmtool reports optional fields it did not find on stderr even when it succeeds; with EAP=Stop that would abort
# the script, so run it with Continue and look only at the exit code and the output file.
$ErrorActionPreference = 'Continue'
& $npdmtool $json $npdm 1> $log 2>&1
$codigo = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
if ($codigo -ne 0) {
    Get-Content $log
    throw "npdmtool failed with exit code $codigo"
}
if (-not (Test-Path $npdm)) { throw "npdmtool left no $npdm" }
Write-Output "npdmtool   $(Get-Item $npdm | Select-Object -ExpandProperty Length) bytes -> $npdm"

# npdmtool exits 0 for fields it ignores. Read the descriptors back instead of trusting the exit code.
& $Python -I (Join-Path $PSScriptRoot 'check_npdm.py') $npdm $tid
if ($LASTEXITCODE -ne 0) { throw 'the NPDM does not have the four-core application descriptors' }

if ($SdRoot) {
    New-Item -ItemType Directory -Force -Path $SdRoot | Out-Null
    $sd = (Resolve-Path -LiteralPath $SdRoot).Path
    if ($sd.StartsWith($raiz, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "refusing to stage inside the repository: $sd"
    }
    $carpeta = Join-Path $sd "atmosphere\contents\$tid\exefs"
    New-Item -ItemType Directory -Force -Path $carpeta | Out-Null
    Copy-Item -Force $npdm (Join-Path $carpeta 'main.npdm')
    Write-Output "staged     $(Join-Path $carpeta 'main.npdm')"
}

# Report the packaging pieces this machine has, without pretending to use them.
$falta = @()
if (-not (Get-Command hacbrewpack -ErrorAction SilentlyContinue)) { $falta += 'hacBrewPack (NCA/CNMT/ticket writer) is not on PATH' }
if (-not (Get-Command hactool -ErrorAction SilentlyContinue)) { $falta += 'hactool (optional offline NSP check) is not on PATH' }
$claves = Join-Path $env:USERPROFILE '.switch\prod.keys'
if (-not (Test-Path $claves)) { $falta += "the console's prod.keys is not at $claves" }
Write-Output ''
Write-Output 'Installable NSP: not built by this script.'
if ($falta.Count) { foreach ($linea in $falta) { Write-Output "  missing: $linea" } }
Write-Output '  Also needs the chainloader (patched nx-hbloader, as main NSO and main.npdm); devkitPro does not provide it.'
Write-Output '  See docs/forwarder.md.'
