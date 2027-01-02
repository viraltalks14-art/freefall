# Run the installed Freefall.exe through the real brain with a scripted model.
# This exercises the whole desktop path (Agent -> safety policy -> window ->
# UI Automation) without a model key. It is intentionally hardware/desktop
# dependent: run it only on a Windows machine with an interactive desktop.
param(
  [Parameter(Mandatory = $true)][string]$Exe,
  [string]$Report = "$env:RUNNER_TEMP\freefall-agent-e2e.txt"
)
$ErrorActionPreference = "Stop"
$work = Join-Path $env:RUNNER_TEMP "freefall-agent-e2e"
$scriptFile = Join-Path $work "script.txt"
$history = Join-Path $work "history.jsonl"
New-Item -ItemType Directory -Force $work | Out-Null

# One reply per planning turn. The last reply is the verifier's verdict.
$script = @'
{"action":"open","target":"bloc de notas"}
---
{"action":"type","text":"hola desde el agente"}
---
{"action":"done","summary":"texto escrito en el Bloc de notas"}
---
{"action":"verdict","status":"verified","evidence":"la ventana del Bloc de notas muestra hola desde el agente"}
'@
[IO.File]::WriteAllText($scriptFile, $script.Replace("`r`n", "`n"), (New-Object System.Text.UTF8Encoding -ArgumentList $false))

$old = @{}
foreach ($name in "FREEFALL_PROVIDER", "FREEFALL_FAKE_SCRIPT_FILE", "FREEFALL_RECOVERY_PROVIDER", "FREEFALL_WORKSPACE", "FREEFALL_HISTORY") {
  $old[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
}
try {
  $env:FREEFALL_PROVIDER = "fake:scripted"
  $env:FREEFALL_FAKE_SCRIPT_FILE = $scriptFile
  $env:FREEFALL_RECOVERY_PROVIDER = "off"
  $env:FREEFALL_WORKSPACE = $work
  $env:FREEFALL_HISTORY = $history
  $p = Start-Process $Exe -ArgumentList "--agenttest `"$Report`"" -PassThru
  if (-not $p.WaitForExit(180000)) {
    $p.Kill()
    throw "full agent E2E timed out"
  }
  if (Test-Path $Report) { Get-Content $Report }
  if ($p.ExitCode -ne 0) { throw "full agent E2E failed (exit $($p.ExitCode))" }
}
finally {
  foreach ($name in $old.Keys) {
    [Environment]::SetEnvironmentVariable($name, $old[$name], "Process")
  }
}
