# Speak a batch of English lines with the built-in Windows voice (used by make-prompts.py).
# Job file: one line per clip, "<output .wav path><TAB><text>", UTF-8.
param([Parameter(Mandatory = $true)][string]$Job)
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try { $s.SelectVoice('Microsoft Zira Desktop') } catch { }
$s.Rate = -1
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,
    [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
foreach ($line in Get-Content -Encoding UTF8 $Job) {
    $out, $text = $line -split "`t", 2
    if (-not $text) { continue }
    $s.SetOutputToWaveFile($out, $fmt)
    $s.Speak($text)
}
$s.SetOutputToNull()
$s.Dispose()
