# Installiert das .NET SDK 10 nur für dieses Benutzerkonto (keine Administratorrechte), damit build.ps1 die
# native Oberfläche (windows\ZeitspurUI) bauen kann. Ziel: %LOCALAPPDATA%\Microsoft\dotnet
# Nutzt Microsofts offizielles Installationsskript von https://dot.net/v1/dotnet-install.ps1
$ErrorActionPreference = 'Stop'
$ziel = Join-Path $env:LOCALAPPDATA 'Microsoft\dotnet'
$skript = Join-Path $env:TEMP 'dotnet-install.ps1'
Invoke-WebRequest -UseBasicParsing 'https://dot.net/v1/dotnet-install.ps1' -OutFile $skript
& $skript -Channel 10.0 -InstallDir $ziel -NoPath
Remove-Item $skript -ErrorAction SilentlyContinue
& (Join-Path $ziel 'dotnet.exe') --version
Write-Host "== .NET SDK liegt in $ziel (build.ps1 findet es dort)"
