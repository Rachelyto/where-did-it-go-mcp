# Adds the where-did-it-go server to Claude Desktop's config (claude_desktop_config.json).
#
# Run from the project folder:
#   powershell -ExecutionPolicy Bypass -File scripts\connect_claude_desktop.ps1
# Optional: -AllowedRoots "C:\Users\me\Documents;C:\Users\me\Downloads"
#
# Safe to run more than once. Each config file is backed up to claude_desktop_config.json.bak
# first, and only the "where-did-it-go" entry is added or replaced; other settings are kept.
# Both locations are updated when present: %APPDATA%\Claude (regular install) and the Windows
# Store (MSIX) copy under %LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude.

param(
    [string]$AllowedRoots = (Join-Path ([Environment]::GetFolderPath("Desktop")) "wdig-demo")
)

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
$python  = Join-Path $project ".venv\Scripts\python.exe"
$server  = Join-Path $project "server.py"

if (-not (Test-Path $python)) { throw "Not found: $python  (create the .venv first, see README)" }
if (-not (Test-Path $server)) { throw "Not found: $server" }

$entry = [pscustomobject]@{
    command = $python
    args    = @($server)
    env     = [pscustomobject]@{ WDIG_ALLOWED_ROOTS = $AllowedRoots }
}

$dirs = @(Join-Path $env:APPDATA "Claude")
$dirs += Get-ChildItem (Join-Path $env:LOCALAPPDATA "Packages") -Directory -Filter "Claude_*" `
            -ErrorAction SilentlyContinue |
         ForEach-Object { Join-Path $_.FullName "LocalCache\Roaming\Claude" }

$updated = 0
foreach ($dir in $dirs) {
    if (-not (Test-Path $dir)) { continue }
    $file = Join-Path $dir "claude_desktop_config.json"
    $cfg = [pscustomobject]@{}
    if (Test-Path $file) {
        Copy-Item $file "$file.bak" -Force
        $raw = [IO.File]::ReadAllText($file)
        if (-not [string]::IsNullOrWhiteSpace($raw)) {
            try { $cfg = $raw | ConvertFrom-Json }
            catch { throw "$file is not valid JSON. Fix or delete it, then run this again. (Backup: $file.bak)" }
        }
    }
    if (-not $cfg.PSObject.Properties["mcpServers"]) {
        $cfg | Add-Member -NotePropertyName "mcpServers" -NotePropertyValue ([pscustomobject]@{})
    }
    $cfg.mcpServers | Add-Member -NotePropertyName "where-did-it-go" -NotePropertyValue $entry -Force
    # UTF-8 without a byte-order mark: Claude Desktop cannot parse a file that starts with one.
    [IO.File]::WriteAllText($file, ($cfg | ConvertTo-Json -Depth 20), (New-Object Text.UTF8Encoding $false))
    Write-Host "Updated $file"
    $updated++
}

if ($updated -eq 0) {
    throw "No Claude Desktop settings folder found. Open Claude Desktop once, quit it, and run this again."
}
Write-Host ""
Write-Host "Allowed folders: $AllowedRoots"
Write-Host "Now fully quit Claude Desktop (including the tray icon) and open it again."
