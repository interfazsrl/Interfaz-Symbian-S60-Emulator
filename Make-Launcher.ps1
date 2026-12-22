param([switch]$NoShortcut)
$ErrorActionPreference = 'Stop'
$name = 'Interfaz Symbian S60 Emulator'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$exe = Join-Path $PSScriptRoot "$name.exe"
$icon = Join-Path $PSScriptRoot 'studio.ico'
$source = Join-Path $PSScriptRoot 'Launcher.cs'
& $compiler /nologo /target:winexe /reference:System.Windows.Forms.dll "/win32icon:$icon" "/out:$exe" $source
if ($LASTEXITCODE) {throw 'Launcher build failed'}
if ($NoShortcut) { return }
$python = (Get-Command pythonw.exe -ErrorAction Stop).Source
New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot '.local') | Out-Null
[System.IO.File]::WriteAllText((Join-Path $PSScriptRoot '.local\pythonw.path'), $python)
$link = Join-Path ([Environment]::GetFolderPath('Desktop')) "$name.lnk"
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
if ($shortcut.TargetPath -and ($shortcut.TargetPath -ne $exe)) {throw 'A different shortcut already uses this name.'}
$shortcut.TargetPath = $exe
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.IconLocation = "$exe,0"
$shortcut.Description = $name
$shortcut.Save()
Get-Item -LiteralPath $exe,$link | Select-Object FullName,Length
