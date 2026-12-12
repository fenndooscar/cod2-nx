# cod2 - build one codegen A/B variant of the NRO and leave the tree as it was.
#
# The four variants isolate the two codegen changes:
#   base       skip_msr = false, volatile guest memory
#   sin-msr    skip_msr = false, plain guest memory + barriers
#   sin-plain  skip_msr = true,  volatile guest memory
#   actual     skip_msr = true,  plain guest memory + barriers (the release shape)
#
#   powershell -ExecutionPolicy Bypass -File tools\ab_codegen.ps1 -Variante base `
#     -MesaSdk C:\mesa-sdk\opt\devkitpro\portlibs\switch
#
# Each run writes app/out/ab-<variant>/cod2.nro. The overrides file and the generated code are restored in a
# finally block, so the next invocation starts from the tree you had. -DryRun prints the matrix and the commands
# without touching anything. Console procedure: docs/ab-testing.md.
param(
    [Parameter(Mandatory = $true)][ValidateSet('base', 'sin-msr', 'sin-plain', 'actual')][string]$Variante,
    [Parameter(Mandatory = $true)][string]$MesaSdk,
    [string]$CMake = 'C:\Program Files\CMake\bin\cmake.exe',
    [string]$GitBash = 'C:\Program Files\Git\bin\bash.exe',
    [string]$BuildDirectory = '',
    [int]$Jobs = 4,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$root = (Split-Path -Parent $PSScriptRoot).Replace('\', '/')
$overrides = "$root/app/overrides.toml"
$tempCodegen = "$root/tools/codegen-ab-lf.sh"
$out = if ($BuildDirectory) {
    $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BuildDirectory).Replace('\', '/')
} else {
    "$root/app/out/ab-$Variante"
}
$MesaSdk = $MesaSdk.Replace('\', '/')

$skipMsr = $Variante -in @('sin-plain', 'actual')
$plain = $Variante -in @('sin-msr', 'actual')

function Set-SkipMsr([bool]$on) {
    $text = [System.IO.File]::ReadAllText($overrides)
    $value = if ($on) { 'true' } else { 'false' }
    $patron = '(?m)^skip_msr[ \t]*=[ \t]*(true|false)[ \t]*$'
    if (-not [regex]::IsMatch($text, $patron)) {
        throw "no root 'skip_msr = true|false' line in $overrides"
    }
    $nuevo = [regex]::Replace($text, $patron, "skip_msr = $value")
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($overrides, $nuevo, $utf8)
}

function Invoke-Codegen {
    # codegen.sh derives the repository root from its own path, so the LF copy lives next to it.
    $texto = [System.IO.File]::ReadAllText("$root/tools/codegen.sh") -replace "`r`n", "`n"
    [System.IO.File]::WriteAllText($tempCodegen, $texto, (New-Object System.Text.UTF8Encoding($false)))
    $env:REXGLUE = "$root/sdk/out/win-amd64/rexglue.exe"
    & $GitBash $tempCodegen 'app'
    if ($LASTEXITCODE -ne 0) {
        throw "tools/codegen.sh failed with $LASTEXITCODE"
    }
}

Write-Host "variant ${Variante}: skip_msr=$skipMsr plain_memory=$plain -> $out"
if ($DryRun) {
    Write-Host "  would set skip_msr = $($skipMsr.ToString().ToLower()) in app/overrides.toml"
    Write-Host "  would run: REXGLUE=$root/sdk/out/win-amd64/rexglue.exe $GitBash tools/codegen.sh app"
    Write-Host "  would set COD2_GUEST_MEMORY_PLAIN=$(if ($plain) { '1' } else { '0' }) and run tools/build.ps1 -BuildDirectory $out"
    return
}

$original = [System.IO.File]::ReadAllText($overrides)
try {
    Set-SkipMsr $skipMsr
    Invoke-Codegen
    $env:COD2_GUEST_MEMORY_PLAIN = if ($plain) { '1' } else { '0' }
    & "$root/tools/build.ps1" -MesaSdk $MesaSdk -Pgo '' -Jobs $Jobs -CMake $CMake -BuildDirectory $out
    if ($LASTEXITCODE -ne 0) {
        throw "tools/build.ps1 failed with $LASTEXITCODE"
    }
    $nro = "$out/cod2.nro"
    if (-not (Test-Path $nro)) {
        throw "no NRO at $nro"
    }
    $sha = (Get-FileHash -Algorithm SHA256 $nro).Hash.ToLower().Substring(0, 16)
    Write-Host "NRO: $nro ($((Get-Item $nro).Length) bytes, sha256 $sha...)"
} finally {
    [System.IO.File]::WriteAllText($overrides, $original, (New-Object System.Text.UTF8Encoding($false)))
    Remove-Item $tempCodegen -ErrorAction SilentlyContinue
    # Put the generated code back to the tree's own overrides, so the next variant starts clean.
    try {
        Invoke-Codegen
    } catch {
        Write-Warning "could not regenerate after restoring overrides: $_"
    }
    Remove-Item Env:COD2_GUEST_MEMORY_PLAIN -ErrorAction SilentlyContinue
}
