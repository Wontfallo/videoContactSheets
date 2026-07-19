$userPath = [Environment]::GetEnvironmentVariable("Path", "User") -split ";"
$userPath | ForEach-Object {
    if ($_) {
        $exists = Test-Path $_
        [PSCustomObject]@{
            Type   = "User"
            Path   = $_
            Exists = $exists
        }
    }
} | Format-Table -AutoSize | Out-File -FilePath "path_analysis.txt" -Encoding UTF8

$systemPath = [Environment]::GetEnvironmentVariable("Path", "Machine") -split ";"
$systemPath | ForEach-Object {
    if ($_) {
        $exists = Test-Path $_
        [PSCustomObject]@{
            Type   = "System"
            Path   = $_
            Exists = $exists
        }
    }
} | Format-Table -AutoSize | Out-File -FilePath "path_analysis.txt" -Append -Encoding UTF8
