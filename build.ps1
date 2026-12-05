param([string]$Python = (Join-Path $PSScriptRoot '.venv/Scripts/python.exe'))
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if (!(Test-Path -LiteralPath $Python)) { throw 'Create .venv and install requirements.txt first, or pass -Python with your Python executable.' }
$patchHash = (Get-FileHash (Join-Path $root 'assets/patch-1.1.1.zip')).Hash.ToLowerInvariant()
if ($patchHash -ne '0697d5e30a3e6cb5b13a4971da5ff3de79338cdd85f8c9ce92c2670a9f2ebe55') { throw 'Bundled patch checksum mismatch' }
$bundleArgs = @('-m', 'PyInstaller', '--noconfirm', '--distpath', (Join-Path $root 'artifacts/python'), '--workpath', (Join-Path $root 'artifacts/build'), (Join-Path $root 'SeedomLauncher.spec'))
& $Python @bundleArgs
if ($LASTEXITCODE -ne 0) { throw 'Python launcher build failed' }
Get-Item (Join-Path $root 'artifacts/python/SeedomLauncher.exe') | Select-Object FullName,Length
