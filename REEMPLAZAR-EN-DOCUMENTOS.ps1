$ErrorActionPreference = 'Stop'

$SourceRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path.TrimEnd('\')
$DestinationRoot = Join-Path $env:USERPROFILE 'Documents\Freefall'
$DestinationRoot = [System.IO.Path]::GetFullPath($DestinationRoot).TrimEnd('\')

if ($SourceRoot -ieq $DestinationRoot) {
  throw 'Extrae este ZIP fuera de Documents\Freefall antes de ejecutar el reemplazo.'
}

$SourceWorkflow = Join-Path $SourceRoot '.github\workflows\windows-msi-diagnostic.yml'
$SourceCapsule = Join-Path $SourceRoot 'clients\windows\packaging\Capsule.cs'
$DestinationGit = Join-Path $DestinationRoot '.git'

if (-not (Test-Path -LiteralPath $SourceWorkflow -PathType Leaf)) {
  throw "Falta el workflow diagnóstico en el ZIP: $SourceWorkflow"
}
if (-not (Test-Path -LiteralPath $SourceCapsule -PathType Leaf)) {
  throw "Falta Capsule.cs en el ZIP: $SourceCapsule"
}
if (-not (Test-Path -LiteralPath $DestinationGit -PathType Container)) {
  throw "No encuentro el repositorio Git en $DestinationRoot. No se ha copiado nada."
}

Write-Host 'Origen:' $SourceRoot
Write-Host 'Destino:' $DestinationRoot
Write-Host 'Copiando todos los archivos, incluidos .github y sus workflows...'
Write-Host 'Se conserva .git y no se borran archivos ajenos al ZIP.'

& robocopy.exe $SourceRoot $DestinationRoot /E /COPY:DAT /DCOPY:DAT /R:2 /W:1 /XD '.git' /XF '.env'
$CopyExitCode = $LASTEXITCODE
if ($CopyExitCode -ge 8) {
  throw "Robocopy ha fallado con código $CopyExitCode. Revisa la salida anterior."
}

if (-not (Test-Path -LiteralPath (Join-Path $DestinationRoot '.git') -PathType Container)) {
  throw 'La carpeta .git no aparece después de copiar. Detengo el proceso.'
}
if (-not (Test-Path -LiteralPath (Join-Path $DestinationRoot '.github\workflows\windows-msi-diagnostic.yml') -PathType Leaf)) {
  throw 'No se ha copiado el workflow diagnóstico; no continúes con Git.'
}
if (-not (Test-Path -LiteralPath (Join-Path $DestinationRoot 'clients\windows\packaging\Capsule.cs') -PathType Leaf)) {
  throw 'No se ha copiado Capsule.cs; no continúes con Git.'
}

Write-Host ''
Write-Host 'REEMPLAZO COMPLETADO.' -ForegroundColor Green
Write-Host 'Repositorio conservado:' $DestinationGit
Write-Host 'Workflow disponible:' (Join-Path $DestinationRoot '.github\workflows\windows-msi-diagnostic.yml')
Write-Host ''
Write-Host 'Cambios detectados por Git:'
git -C $DestinationRoot status --short
if ($LASTEXITCODE -ne 0) { throw 'Git no pudo mostrar el estado del repositorio.' }
