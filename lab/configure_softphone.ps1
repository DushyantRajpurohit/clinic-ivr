#requires -Version 5.1
# Adds a second MicroSIP account for the local lab and makes it active.
# The lab Asterisk endpoint is no-auth, so the password is intentionally blank.
$ErrorActionPreference = 'Stop'

$ini = Join-Path $env:APPDATA 'MicroSIP\MicroSIP.ini'
if (-not (Test-Path -LiteralPath $ini)) {
    throw "MicroSIP.ini not found at $ini. Install MicroSIP first."
}
if (Get-Process MicroSIP -ErrorAction SilentlyContinue) {
    throw 'Close MicroSIP before running this script, or it may overwrite the change on exit.'
}

$wslIp = (& wsl.exe -d Ubuntu-24.04 -- hostname -I).Trim().Split()[0]
if (-not $wslIp) {
    throw 'Could not determine the WSL IP address.'
}

$backup = "$ini.before-clinic-lab"
if (-not (Test-Path -LiteralPath $backup)) {
    Copy-Item -LiteralPath $ini -Destination $backup
    Write-Host "Backed up original MicroSIP config to $backup"
}

$text = Get-Content -LiteralPath $ini -Raw
$block = @"
[Account2]
label=Clinic Lab
server=${wslIp}:5062
proxy=${wslIp}:5062
domain=$wslIp
username=1001
password=
authID=1001
displayName=Clinic Lab Caller
dialingPrefix=
dialPlan=
hideCID=
voicemailNumber=
transport=udp
publicAddr=
SRTP=
registerRefresh=300
keepAlive=15
publish=0
ICE=0
allowRewrite=0
disableSessionTimer=1
"@

$text = [regex]::Replace($text, '(?ms)^\[Account2\]\r?\n.*?(?=^\[|\z)', '')
$text = [regex]::Replace($text, '(?m)^accountId=\d+', 'accountId=2')
$text = [regex]::Replace($text, '(?m)^lastCallNumber=.*', 'lastCallNumber=1204567891')
$text = [regex]::Replace($text, '(?m)^lastCallHasVideo=.*', 'lastCallHasVideo=0')
$text = [regex]::Replace($text, '(?m)^DTMFMethod=.*', 'DTMFMethod=2')

if ($text -match '(?m)^\[Dialed\]') {
    $text = [regex]::Replace($text, '(?m)^\[Dialed\]', $block + "`r`n[Dialed]")
} else {
    $text = $text.TrimEnd() + "`r`n`r`n" + $block
}

[IO.File]::WriteAllText($ini, $text, [Text.Encoding]::ASCII)
Write-Host "Configured MicroSIP account 2 for ${wslIp}:5062 (username 1001, no password)."
Write-Host 'Start MicroSIP and dial 1204567891 (Sunrise Clinic) .. 1204567895 (Hilltop Clinic).'
