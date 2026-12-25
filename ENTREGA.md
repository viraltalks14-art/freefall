# Informe de entrega (revisión 2)

**Drive y el MSI NO están demostrados en Windows.** No se ha compilado Rust ni ejecutado nada en Windows.

## Cambios
- `win_trust.py`: comprueba ejecutable, su carpeta y toda la cadena superior. En carpetas superiores se
  permite crear entradas nuevas (como en `C:\`), no borrar, renombrar ni cambiar permisos o propietario.
  Rechaza junctions/enlaces, rutas de red y scripts `.cmd`/`.bat`. Fail-closed.
  Consecuencia: instalaciones de npm detrás de un enlace (p. ej. nvm-windows) se rechazan.
- Drive: exige `--private APP`; la pantalla completa se rechaza. Menú: `N` = solo Bloc de notas;
  `DRIVE` por tarea y doble ESC se mantienen. Corregido el menú anterior, que con Enter vacío
  probablemente habría roto el script.
- Codex: detección de las rutas reales de npm (`vendor\...\bin\codex.exe` y la antigua).
- `windows-msi.yml`: ACL y Codex reales, pytest completo, clippy, pruebas Rust, e2e y, solo si todo
  pasa, MSI, instalación/desinstalación y artefacto. Codex fijado en 0.177.3.

## Pruebas ejecutadas (Linux)
- OK: análisis SDDL, detección de las dos rutas npm, 12 pruebas del instalador (pytest simulado),
  sintaxis YAML.
- Falló: 1 prueba del instalador por faltar el paquete `mcp` aquí.
- Sin ejecutar: ACL reales, `codex app-server`, Rust, pytest completo, MSI, Drive.

## Qué hacer
1. Actions > windows-msi > Run workflow. Si falla, envíame el log del primer paso en rojo.
2. La autenticación con ChatGPT no se prueba en CI (no subas credenciales). En tu PC:
   `codex login`, después, desde la carpeta del proyecto, `python -m pip install -e .` y
   `python scripts/check_codex_windows.py` (consume una petición de tu plan).
3. Drive: Bloc de notas vacío, menú `N`, comprueba que escribe y que doble ESC lo detiene.
