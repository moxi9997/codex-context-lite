# Codex Context Lite — One-line installer with mandatory SHA-256 verification (Windows PowerShell)
$ErrorActionPreference = "Stop"

$Repo = "moxi9997/codex-context-lite"
$ManifestUrl = "https://github.com/$Repo/releases/latest/download/manifest.json"
$InstallRoot = if ($env:CODEX_CONTEXT_INSTALL_DIR) { $env:CODEX_CONTEXT_INSTALL_DIR } else { Join-Path $env:USERPROFILE ".codex-context-lite" }
$TmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("cclite-install-" + [System.Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $TmpDir | Out-Null

try {
  Write-Host "==> Fetching latest manifest from $Repo..."
  $Manifest = Invoke-RestMethod -Uri $ManifestUrl -UseBasicParsing
  $Version = $Manifest.version
  $ZipUrl = $Manifest.windows_zip_url
  $ExpectedSha = $Manifest.windows_zip_sha256.ToLowerInvariant()
  if (-not $ZipUrl -or -not $ExpectedSha) {
    throw "manifest.json is missing windows_zip_url or windows_zip_sha256"
  }

  $ZipPath = Join-Path $TmpDir "plugin.zip"
  Write-Host "==> Downloading v$Version..."
  Invoke-WebRequest -Uri $ZipUrl -OutFile $ZipPath -UseBasicParsing

  $ActualSha = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
  if ($ActualSha -ne $ExpectedSha) {
    throw "SHA-256 mismatch! expected=$ExpectedSha actual=$ActualSha"
  }
  Write-Host "==> SHA-256 verified ($($ActualSha.Substring(0, 16))...)"

  $Stage = Join-Path $TmpDir "stage"
  Expand-Archive -Path $ZipPath -DestinationPath $Stage -Force
  New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
  $Target = Join-Path $InstallRoot "codex-context-lite-marketplace"
  if (Test-Path $Target) { Remove-Item -Recurse -Force $Target }
  Move-Item -Path (Join-Path $Stage "codex-context-lite-marketplace") -Destination $Target
  Write-Host "==> Installed marketplace to $Target"

  if (Get-Command codex -ErrorAction SilentlyContinue) {
    Write-Host "==> Registering plugin with codex CLI..."
    try { codex plugin marketplace add $Target | Out-Null } catch {}
    codex plugin add codex-context-lite@codex-context-lite-local
    Write-Host "==> Done! Restart Codex desktop app to load v$Version."
  } else {
    Write-Host "==> codex CLI not found in PATH. Run manually:"
    Write-Host "    codex plugin marketplace add `"$Target`""
    Write-Host "    codex plugin add codex-context-lite@codex-context-lite-local"
  }
} finally {
  if (Test-Path $TmpDir) { Remove-Item -Recurse -Force $TmpDir -ErrorAction SilentlyContinue }
}
