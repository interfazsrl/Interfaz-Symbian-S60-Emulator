param(
    [switch]$NoShortcut
)

$ErrorActionPreference = 'Stop'
$applicationName = 'Interfaz Symbian S60 Emulator'
$compilerPath = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$launcherPath = Join-Path $PSScriptRoot "$applicationName.exe"
$iconPath = Join-Path $PSScriptRoot 'studio.ico'
$sourcePath = Join-Path $PSScriptRoot 'Launcher.cs'

$compilerArguments = @(
    '/nologo'
    '/target:winexe'
    '/reference:System.Windows.Forms.dll'
    "/win32icon:$iconPath"
    "/out:$launcherPath"
    $sourcePath
)
& $compilerPath @compilerArguments
if ($LASTEXITCODE -ne 0)
{
    throw 'Launcher build failed'
}

if ($NoShortcut)
{
    return
}

$pythonExecutable = (Get-Command pythonw.exe -ErrorAction Stop).Source
$localDirectory = Join-Path $PSScriptRoot '.local'
$interpreterPathFile = Join-Path $localDirectory 'pythonw.path'
New-Item -ItemType Directory -Force -Path $localDirectory | Out-Null
[System.IO.File]::WriteAllText($interpreterPathFile, $pythonExecutable)

$desktopDirectory = [Environment]::GetFolderPath('Desktop')
$shortcutPath = Join-Path $desktopDirectory "$applicationName.lnk"
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcutPath)
if ($shortcut.TargetPath -and ($shortcut.TargetPath -ne $launcherPath))
{
    throw 'A different shortcut already uses this name.'
}

$shortcut.TargetPath = $launcherPath
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.IconLocation = "$launcherPath,0"
$shortcut.Description = $applicationName
$shortcut.Save()

Get-Item -LiteralPath $launcherPath, $shortcutPath | Select-Object FullName, Length
