# Autonomía de ejecución y limpieza en Freefall

## Ejecución de código

- Las herramientas de proyecto `run` se ejecutan sin confirmaciones dentro de un contenedor Docker/Podman desechable y sin privilegios.
- El contenedor solo ve la carpeta del proyecto seleccionada; el directorio `.git` y rutas con secretos se enmascaran o montan de solo lectura.
- La red permanece desactivada salvo instalaciones de dependencias expresamente permitidas por el catálogo.
- Los comandos PowerShell del host se limitan a una gramática pequeña de consultas locales de solo lectura (por ejemplo, `Get-CimInstance`, `Get-Volume`, `Get-PSDrive`, `Get-ChildItem`, tuberías a `Select-Object` o `Measure-Object`).
- La terminal de Windows no ejecuta automáticamente scripts de proyecto arbitrarios: las consultas PowerShell del host son de solo lectura. El código de proyecto (Python, Node/npm, Rust/Cargo y .NET) se ejecuta mediante `run` en el contenedor aislado.

## Eliminación automática

- `clean_generated` elimina automáticamente solo carpetas regenerables conocidas dentro de un subproyecto del workspace: `node_modules`, `target`, `build`, `dist`, `bin`, `obj`, `.venv`, `__pycache__`, cachés de pruebas y equivalentes. No atraviesa enlaces ni entra en `.git`, credenciales o carpetas protegidas.
- `clean_temp` elimina archivos temporales reconocibles y antiguos (14 días por defecto) de la carpeta Temp del usuario actual. Conserva elementos recientes, ejecutables, archivos personales, credenciales y elementos bloqueados/en uso.
- En el Explorador, la tecla **Supr/Delete** normal puede eliminar automáticamente una selección explícita moviéndola a la Papelera. **Shift+Delete** y el vaciado permanente de la Papelera siguen bloqueados.
- No se permite el borrado masivo permanente de carpetas personales, carpetas del sistema, particiones ni archivos de otros usuarios.

## Interrupción y auditoría

Cada acción sigue pasando por la política local. Un destino no identificado se considera incierto; las acciones críticas siguen bloqueadas. `Detener` y la revocación del control del escritorio siguen disponibles. Las limpiezas informan de cantidad de elementos y bytes afectados.
