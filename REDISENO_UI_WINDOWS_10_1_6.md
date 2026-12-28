# Freefall 10.1.6 — interfaz Windows y autonomía controlada

## Interfaz Windows

- Ventana principal de 1120 × 720 con navegación lateral y paneles para conversación, instrucciones, estado y acciones rápidas.
- Cápsula flotante independiente, siempre encima de las demás ventanas, con estado real, último mensaje, entrada rápida, detener, abrir el centro de control y reducirse a esfera.
- Esfera con color según el estado y animación solo mientras el agente trabaja.
- Selección de zona de pantalla mediante «Señalar zona».
- La ventana principal no se mantiene encima de las aplicaciones mientras el agente actúa; la cápsula sigue siendo flotante.

## Autonomía añadida

- Las consultas PowerShell de solo lectura reconocidas (incluidas asignaciones simples y tuberías a cmdlets de lectura como `Select-Object` y `Measure-Object`) pueden ejecutarse automáticamente cuando el control de escritorio está autorizado.
- Las operaciones PowerShell desconocidas, scripts arbitrarios en el host, comandos destructivos y cambios administrativos siguen bloqueados.
- La ejecución de código de proyectos se realiza con la acción `run` en Docker/Podman: contenedor desechable y sin privilegios, carpeta de proyecto limitada, `.git` y credenciales protegidos, red desactivada salvo instalaciones permitidas.
- `clean_generated` elimina automáticamente solo carpetas regenerables conocidas dentro de un subproyecto de `Freefall Projects`.
- `clean_temp` elimina archivos/carpetas temporales reconocibles de la carpeta Temp del usuario actual que superen el umbral (14 días por defecto), conservando elementos recientes, personales, ejecutables, protegidos o bloqueados.
- La tecla Delete normal de Explorer puede mover una selección explícita a la Papelera sin confirmaciones rutinarias. Shift+Delete, borrado permanente de sistema y formato de discos siguen bloqueados.
- La política central continúa bloqueando operaciones críticas, objetivos inciertos, pagos, envío de datos privados, cambios de seguridad y acciones administrativas peligrosas.

## Archivos de esta entrega

Interfaz Windows: `clients/windows/packaging/Freefall.cs`, `Ui.cs`, `Capsule.cs`.

Autonomía y limpieza: `src/freefall/risk.py`, `actions.py`, `policy.py`, `agent.py`, `workspace.py`.

Pruebas: `tests/test_risk_shell_autonomy.py`, `tests/test_workspace_cleanup.py`, y ajustes a `tests/test_permissions.py` para que las pruebas no exijan ejecutar código arbitrario en el shell del host.

Workflow: `.github/workflows/windows-msi-diagnostic.yml` ejecuta pruebas focalizadas de autonomía, terminal y limpieza antes de construir el MSI de diagnóstico.

## Versión

La versión se alinea a `10.1.6` en Python, Rust/Cargo, Swift, el manifiesto de macOS y el nombre MSI predeterminado de Windows.

## Verificación realizada en este entorno

- `python -m compileall` sobre el código Python y las nuevas pruebas: correcto.
- Pruebas focalizadas de riesgo, terminal, limpieza, permisos, herramientas locales y agente: **todas superadas** en este entorno.
- El YAML del workflow se puede parsear y contiene el paso de pruebas focalizadas.
- La consulta PowerShell de almacenamiento que motivó este cambio se clasifica como lectura local de bajo riesgo.
- `Remove-Item`, `Clear-RecycleBin`, `format c:`, apagado y cambios de Defender siguen bloqueados.

## Limitaciones

- La suite Python completa no se ha certificado en esta entrega; la ejecución anterior `windows-msi #9` falló en pruebas antiguas y discrepancias de política. El workflow diagnóstico ejecuta pruebas focalizadas, no sustituye la certificación completa.
- Este entorno no dispone de Windows, WiX ni compilador C# de Windows. La compilación de `Freefall.exe`, el MSI y las pruebas Windows reales deben verificarse en el workflow de GitHub Actions.
- Para ejecutar proyectos automáticamente mediante `run`, el equipo debe tener Docker Desktop o Podman instalado. Si no hay motor de contenedores, Freefall no ejecuta código de proyecto en el host.
