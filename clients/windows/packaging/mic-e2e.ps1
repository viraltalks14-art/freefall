# Real Windows microphone -> on-device speech recognition.
# Run this in an interactive Windows session, speak when it starts, then read
# the report. CI runners have no microphone, so the normal Windows workflow
# only runs the synthesized --voicetest and reports this one as not run.
param(
  [Parameter(Mandatory = $true)][string]$Exe,
  [string]$Report = "$env:RUNNER_TEMP\freefall-mic-test.txt"
)
$ErrorActionPreference = "Stop"
$p = Start-Process $Exe -ArgumentList "--mictest `"$Report`"" -PassThru
if (-not $p.WaitForExit(60000)) { $p.Kill(); throw "microphone test timed out" }
if (Test-Path $Report) { Get-Content $Report }
if ($p.ExitCode -eq 2) {
  Write-Host "::warning::microphone test skipped: no interactive microphone or Spanish recognizer"
  exit 0
}
if ($p.ExitCode -ne 0) { throw "microphone test failed" }
