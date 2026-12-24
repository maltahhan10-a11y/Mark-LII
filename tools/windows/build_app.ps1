# Builds dist\Jarvis-Setup.exe: the app, its own Python with every package, and an uninstaller.
# Needs Visual Studio's C++ tools and Inno Setup 6; .github/workflows/app.yml runs it.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$work = "$root\build\windows"; $app = "$work\Jarvis"; $rt = "$app\runtime"
$python = '3.12.10'

Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
New-Item $app -ItemType Directory -Force | Out-Null

# Python from its NuGet package: the full, relocatable one, unlike the "embeddable" zip.
Invoke-WebRequest "https://api.nuget.org/v3-flatcontainer/python/$python/python.$python.nupkg" -OutFile "$work\python.zip"
Expand-Archive "$work\python.zip" "$work\python"
Move-Item "$work\python\tools" $rt
& "$rt\python.exe" -m ensurepip --upgrade | Out-Null
& "$rt\python.exe" -m pip install --upgrade pip --quiet --disable-pip-version-check
& "$rt\python.exe" -m pip install -r "$root\requirements.txt" --quiet --disable-pip-version-check --no-warn-script-location
if ($LASTEXITCODE) { throw 'pip failed' }
# One ffmpeg next to the program, where every "ffmpeg" Jarvis starts is looked for first.
Get-ChildItem "$rt\Lib\site-packages\imageio_ffmpeg\binaries\ffmpeg-*.exe" | Select-Object -First 1 | Move-Item -Destination "$rt\ffmpeg.exe"
if (-not (Test-Path "$rt\ffmpeg.exe")) { throw 'no ffmpeg' }

# The program: what git tracks, without what only a Mac, a phone or a developer needs.
Push-Location $root
git ls-files | Where-Object {
    $_ -notmatch '^(tests|ios|\.github|tools/windows|brain/.+/)' -and $_ -notmatch '^(\.git|\.env)' -and
    $_ -notmatch '\.(sh|icns)$|^(install|start)\.bat$|^setup\.py$' -or $_ -eq 'tools/jarvis.icns'
} | ForEach-Object {
    $to = Join-Path $app $_
    New-Item (Split-Path $to) -ItemType Directory -Force | Out-Null
    Copy-Item -LiteralPath $_ $to
}
Pop-Location

# Compiled ahead of time, so the first start is as quick as the second.
& "$rt\python.exe" -m compileall -q -j 0 --invalidation-mode unchecked-hash "$rt\Lib" | Out-Null
& "$rt\python.exe" -m compileall -q -j 0 --invalidation-mode checked-hash -x 'runtime' $app | Out-Null

# Jarvis.exe
$vs = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -property installationPath
Push-Location $PSScriptRoot
cmd /c "`"$vs\VC\Auxiliary\Build\vcvars64.bat`" >nul && rc /nologo /fo `"$work\launcher.res`" launcher.rc && cl /nologo /O2 /MT /Fo`"$work\launcher.obj`" /Fe`"$rt\Jarvis.exe`" launcher.c `"$work\launcher.res`" /link /SUBSYSTEM:WINDOWS /MANIFEST:NO user32.lib shell32.lib"
Pop-Location
if ($LASTEXITCODE -or -not (Test-Path "$rt\Jarvis.exe")) { throw 'the launcher did not build' }

$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw 'Inno Setup 6 is not installed' }
& $iscc /Q "/DSource=$app" "/O$root\dist" "$PSScriptRoot\jarvis.iss"
if ($LASTEXITCODE) { throw 'the installer did not build' }
Get-Item "$root\dist\Jarvis-Setup.exe" | ForEach-Object { "{0}: {1:N0} MB" -f $_.Name, ($_.Length / 1MB) }
"Installed size: {0:N0} MB" -f ((Get-ChildItem $app -Recurse -File | Measure-Object Length -Sum).Sum / 1MB)
