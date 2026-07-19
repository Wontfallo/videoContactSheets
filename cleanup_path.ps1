$ErrorActionPreference = "Stop"

function Normalize-Path {
    param ([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $null }
    try {
        $Path = [Environment]::ExpandEnvironmentVariables($Path)
        # Remove trailing slash unless it's a root drive like C:\
        if ($Path.Length -gt 3 -and $Path.EndsWith("\")) {
            $Path = $Path.Substring(0, $Path.Length - 1)
        }
        return $Path.ToLower() 
    }
    catch {
        return $null
    }
}

# 1. Backup
$rawUserPath = [Environment]::GetEnvironmentVariable("Path", "User")
$rawSystemPath = [Environment]::GetEnvironmentVariable("Path", "Machine")

$backupContent = @"
Backup Timestamp: $(Get-Date)
User Path:
$rawUserPath

System Path:
$rawSystemPath
"@
$backupContent | Out-File -FilePath "path_backup_$(Get-Date -Format 'yyyyMMdd_HHmmss').txt" -Encoding UTF8

Write-Host "Backup created."

# 2. Process System Path first (so we can check User path against it)
$sysParts = $rawSystemPath -split ";"
$cleanSysParts = @()
$seenSys = @{}

Write-Host "`nProcessing System PATH..."
foreach ($p in $sysParts) {
    if ([string]::IsNullOrWhiteSpace($p)) { continue }
    $norm = Normalize-Path $p
    if (-not $norm) { continue }
    
    if ($seenSys.ContainsKey($norm)) {
        Write-Host "Removing duplicate system path: $p"
        continue
    }
    
    if (-not (Test-Path $p)) {
        # Keep some standard windows paths even if they verify false for some reason, just in case
        if ($p -notmatch "WindowsApps") {
            Write-Host "Removing invalid system path: $p"
            continue
        }
    }
    
    $seenSys[$norm] = $true
    $cleanSysParts += $p
}

# 3. Process User Path
$userParts = $rawUserPath -split ";"
$cleanUserParts = @()
$seenUser = @{}

Write-Host "`nProcessing User PATH..."
foreach ($p in $userParts) {
    if ([string]::IsNullOrWhiteSpace($p)) { continue }
    $norm = Normalize-Path $p
    if (-not $norm) { continue }
    
    # Check if in system path
    if ($seenSys.ContainsKey($norm)) {
        Write-Host "Removing user path (already in system): $p"
        continue
    }
    
    # Check duplicates in user path
    if ($seenUser.ContainsKey($norm)) {
        Write-Host "Removing duplicate user path: $p"
        continue
    }
    
    if (-not (Test-Path $p)) {
        Write-Host "Removing invalid user path: $p"
        continue
    }
    
    $seenUser[$norm] = $true
    
    # Shorten to %USERPROFILE% if applicable
    $userProfile = [Environment]::GetEnvironmentVariable("USERPROFILE")
    if ($p.StartsWith($userProfile)) {
        $p = "%USERPROFILE%" + $p.Substring($userProfile.Length)
    }
    
    $cleanUserParts += $p
}

# 4. Construct new PATH strings
$newSystemPath = $cleanSysParts -join ";"
$newUserPath = $cleanUserParts -join ";"

Write-Host "`n--------------------------------"
Write-Host "Old User Path Length: $($rawUserPath.Length)"
Write-Host "New User Path Length: $($newUserPath.Length)"
Write-Host "Old System Path Length: $($rawSystemPath.Length)"
Write-Host "New System Path Length: $($newSystemPath.Length)"
Write-Host "--------------------------------"

# 5. Apply Changes
# User Path (Always safe to set)
Write-Host "Setting New User PATH..."
[Environment]::SetEnvironmentVariable("Path", $newUserPath, "User")

# System Path (Requires elevation)
try {
    Write-Host "Setting New System PATH..."
    [Environment]::SetEnvironmentVariable("Path", $newSystemPath, "Machine")
    Write-Host "System PATH updated successfully."
}
catch {
    Write-Warning "Could not update System PATH. Run this script as Administrator to update System PATH."
    Write-Warning "Proposed System PATH: $newSystemPath"
}

Write-Host "`nDone. Please restart your terminal/IDE for changes to take effect."
