# From a clean integration tree, build the portable Windows x64 worker runtime.
# Requires internet for the initial downloads only. The deployed python/ and
# once/ directories are independent of pip, system Python and these scripts.
param([switch]$KeepArchives)
$ErrorActionPreference = 'Stop'
$base = $PSScriptRoot
$dest = Join-Path $base 'python'
if (Test-Path -LiteralPath $dest) {
    throw "Use a clean build folder. Existing runtime left untouched: $dest"
}
Add-Type -AssemblyName System.IO.Compression.FileSystem

# CPython digest from https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.sigstore
# Wheel digests from https://pypi.org/pypi/{project}/{version}/json
$packages = @(
    @{
        Name = 'python'
        Uri = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip'
        Digest = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
    },
    @{
        Name = 'numpy'
        Uri = 'https://files.pythonhosted.org/packages/2d/57/8aeaf160312f7f489dea47ab61e430b5cb051f59a98ae68b7133ce8fa06a/numpy-2.3.5-cp312-cp312-win_amd64.whl'
        Digest = '86945f2ee6d10cdfd67bcb4069c1662dd711f7e2a4343db5cecec06b87cf31aa'
    },
    @{
        Name = 'pillow'
        Uri = 'https://files.pythonhosted.org/packages/ff/cd/73a79ecdc822076002eb24b5e1e4a530b0bb5310fcb6d239abbec877110b/pillow-13.0.0-cp312-cp312-win_amd64.whl'
        Digest = 'ff3fe9eb621fbb9db4c4be33ab946f6bac5f98ab50ca8d3260503653656c961b'
    }
)

foreach ($p in $packages) {
    $p.Path = Join-Path $base ("build-runtime." + $p.Name + ".zip")
    if (-not (Test-Path -LiteralPath $p.Path)) {
        & "$env:SystemRoot\System32\curl.exe" --proto '=https' --proto-redir '=https' --max-time 120 --retry 2 -fsSL $p.Uri --output $p.Path
        if ($LASTEXITCODE) { throw "Download failed for $($p.Name)" }
    }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $p.Path).Hash -ne $p.Digest) {
        throw "Wrong SHA-256 for $($p.Name)"
    }
    Write-Host "$($p.Name) SHA-256 OK"
}

# Keep complete wheel contents including .libs and redistribution notices.
foreach ($p in $packages) {
    $out = if ($p.Name -eq 'python') { $dest } else { Join-Path $dest 'Lib\site-packages' }
    [IO.Compression.ZipFile]::ExtractToDirectory($p.Path, $out)
}
foreach ($file in 'python.exe','pythonw.exe','python312.dll','python3.dll') {
    $sig = Get-AuthenticodeSignature -LiteralPath (Join-Path $dest $file)
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notlike 'CN=Python Software Foundation,*') {
        throw "Invalid Python Software Foundation signature on $file"
    }
    Write-Host "$file $($sig.Status) $($sig.SignerCertificate.Subject)"
}

# _pth entries are relative to the embedded executable, including for spawned
# interpreters. Never import site or add cwd, PYTHONPATH or per-user packages.
Set-Content -LiteralPath (Join-Path $dest 'python312._pth') -Encoding Ascii -Value @(
    'python312.zip', '.', 'Lib\site-packages', '..\once'
)
$packages | ForEach-Object {
    [pscustomobject]@{Name = $_.Name; Uri = $_.Uri; Digest = $_.Digest}
} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $dest 'SOURCES.json') -Encoding Ascii
& (Join-Path $dest 'python.exe') -I -B -X utf8 (Join-Path $base 'build-runtime.smoke.py')
if ($LASTEXITCODE) { throw 'Portable import / spawn check failed' }
if (-not $KeepArchives) {
    foreach ($p in $packages) { Remove-Item -LiteralPath $p.Path }
}
$files = Get-ChildItem -LiteralPath $dest -Recurse -File | Measure-Object -Property Length -Sum
Write-Host "Portable Python $($files.Count) files, $($files.Sum) bytes"
