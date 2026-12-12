# cod2 - a failed CMake must never pass because an old NRO exists.
# Run: pwsh -File tools/comprobar_build.ps1
$ErrorActionPreference = 'Stop'
$temporal = Join-Path ([System.IO.Path]::GetTempPath()) ('cod2_build_check_' + [guid]::NewGuid())
New-Item -ItemType Directory $temporal | Out-Null
try {
    $build = Join-Path $temporal 'build folder'
    New-Item -ItemType Directory $build | Out-Null
    Set-Content (Join-Path $build 'CMakeCache.txt') '# existing cache'
    Set-Content (Join-Path $build 'cod2.nro') 'old test artifact'
    $falso = Join-Path $temporal 'cmake-failed.cmd'
    Set-Content $falso "@echo off`r`necho expected compiler failure 1>&2`r`nexit /b 37" -Encoding ascii
    $rechazado = $false
    try {
        & (Join-Path $PSScriptRoot 'build.ps1') -MesaSdk $temporal -CMake $falso -BuildDirectory $build
    } catch {
        if ($_.Exception.Message -notmatch 'failed with 37') { throw }
        $rechazado = $true
    }
    if (-not $rechazado) { throw 'A failed compiler was reported as a successful build' }
    Write-Output 'CMake failure is reported even with an existing NRO: ok'
    $trace = Join-Path $temporal 'arguments.txt'
    $correcto = Join-Path $temporal 'cmake-ok.cmd'
    Set-Content $correcto "@echo off`r`necho %* >> `"$trace`"`r`nexit /b 0" -Encoding ascii
    Push-Location $temporal
    try {
        & (Join-Path $PSScriptRoot 'build.ps1') -MesaSdk $temporal -CMake $correcto -BuildDirectory 'build folder' -Pgo generar
    } finally { Pop-Location }
    $arguments = Get-Content -LiteralPath $trace
    if ($arguments.Count -ne 2 -or $arguments[0] -notmatch '-DCOD2_PGO=generar' -or
        $arguments[1] -notmatch '--build') { throw 'Cached build ignored the requested PGO mode' }
    Write-Output 'PGO mode is configured before rebuilding an existing cache: ok'
    $cmakeSource = Get-Content (Join-Path (Split-Path -Parent $PSScriptRoot) 'app/CMakeLists.txt') -Raw
    $guard = [regex]::Match($cmakeSource, '(?s)file\(GLOB COD2_PGO_DATOS.*?endif\(\)')
    if (-not $guard.Success) { throw 'PGO empty-profile guard not found' }
    $probe = Join-Path $temporal 'empty-profile.cmake'
    Set-Content $probe ('set(COD2_PGO_DIR "' + $temporal.Replace('\', '/') + '/empty")' + "`n" + $guard.Value)
    $ErrorActionPreference = 'Continue'
    $diagnostic = & (Join-Path $env:ProgramFiles 'CMake/bin/cmake.exe') -P $probe 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($code -ne 1 -or ($diagnostic -join "`n") -notmatch 'No CoD2 profiles') {
        throw 'An empty PGO profile folder was not rejected'
    }
    Write-Output 'Actual CMake guard rejects an empty CoD2 profile folder: ok'
} finally {
    if ($temporal -notlike ([System.IO.Path]::GetTempPath() + 'cod2_build_check_*')) {
        throw 'Unexpected check directory'
    }
    Remove-Item -LiteralPath $temporal -Recurse -Force
}
exit 0
