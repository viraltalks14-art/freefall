# Autonomía de ejecución y limpieza en Freefall 10.1.6

## Ejecución nativa en Windows

- En Windows, `run` usa PowerShell nativo (`pwsh` o Windows PowerShell 5.1) en el contexto de la cuenta que inició Freefall. No requiere Docker ni Podman.
- `folder` acepta rutas relativas al workspace o rutas absolutas en cualquier unidad accesible para esa cuenta.
- Puede ejecutar diagnósticos, scripts, herramientas de desarrollo, instalaciones y modificaciones solicitadas por el usuario. La salida, el tiempo, el tamaño de salida y la parada se controlan.
- No usa `cmd.exe` como intermediario ni construye una línea de shell del sistema: PowerShell recibe el script como un único argumento de proceso.
- No eleva privilegios automáticamente, no omite UAC, no cambia la política de ejecución de Windows y no desactiva Defender o Firewall. Los permisos efectivos son los de la cuenta de Windows; las operaciones que requieran elevación siguen el flujo UAC normal.
- En sistemas no Windows se conserva Docker/Podman como backend aislado. `FREEFALL_EXECUTION_MODE=container` fuerza ese modo en Windows; `FREEFALL_EXECUTION_MODE=disabled` desactiva la ejecución.

## Política de comandos

- La sintaxis de PowerShell (variables, asignaciones, tuberías, scripts y cmdlets) no es motivo de bloqueo por sí misma.
- Los comandos nativos deben estar vinculados a una tarea solicitada por el usuario y el control local debe estar activo. El contenido externo detectado como hostil sigue impidiendo ejecución.
- La eliminación de archivos requiere intención explícita de limpiar/eliminar en la petición del usuario y no puede apuntar a Windows o Program Files. Vaciar la Papelera requiere que el usuario mencione expresamente la Papelera.
- La gestión de procesos, servicios, tareas programadas y valores del Registro se permite cuando la petición del usuario nombra expresamente ese objetivo y la operación.
- Formateo, particionado, cambios de cuentas o seguridad, desactivación de protecciones, ejecución codificada/descargada y otras operaciones críticas del sistema siguen bloqueadas. Los permisos UAC y ACL de Windows nunca se eluden.

## Herramientas de archivos y limpieza

- `read_file` y `write_file` permanecen confinadas al workspace de Freefall Projects; para otros directorios el agente usa PowerShell nativo con rutas absolutas. Las sobreescrituras en el workspace conservan copia de seguridad.
- `clean_generated` elimina solo directorios regenerables conocidos dentro de un subproyecto y no atraviesa enlaces ni junctions.
- `clean_temp` elimina archivos temporales reconocibles y antiguos (14 días por defecto) de la carpeta Temp del usuario actual; conserva elementos recientes, ejecutables, archivos personales y elementos en uso.
- En Explorer, Delete normal mueve la selección explícita a la Papelera. Shift+Delete y el vaciado permanente de la Papelera permanecen protegidos.

## Interrupción y auditoría

Cada ejecución conserva timeout, límite de salida y parada de emergencia. La política no afirma que una acción haya terminado si el proceso no devuelve un resultado satisfactorio.
