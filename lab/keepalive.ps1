param([switch]$Stop)

$ErrorActionPreference = "Stop"
$distro = "Ubuntu-24.04"

if ($Stop) {
    wsl.exe -d $distro -- pkill -f "sleep infinity" 2>$null
    Write-Host "Stopped the WSL keeper (if it was running)."
    exit 0
}

$running = wsl.exe -d $distro -- pgrep -f "sleep infinity" 2>$null
if ($running) {
    Write-Host "WSL keeper already running."
    exit 0
}

Start-Process -FilePath "wsl.exe" `
    -ArgumentList "-d", $distro, "--", "sleep", "infinity" `
    -WindowStyle Hidden
Write-Host "Started the WSL keeper. The lab stays up while this process lives."
