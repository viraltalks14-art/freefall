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

## Trabajos en segundo plano

- `job_start` lanza un comando largo (compilación, instalación, copia, análisis) sin bloquear el turno. Devuelve un identificador al instante y usa el mismo ejecutor y la misma política que `run`.
- `job_status`, `job_output`, `job_wait` y `job_list` permiten observar el progreso, leer la salida nueva por tramos y esperar como máximo 60 segundos por llamada. `job_wait` espera en tramos cortos y reenvía los avisos de progreso mientras espera, en lugar de bloquear el turno en silencio. `job_cancel` detiene el proceso y su árbol completo; no responde hasta confirmar que el proceso terminó, o avisa de que no pudo confirmarlo. Mientras un trabajo sigue vivo, el agente recibe avisos de progreso periódicos con la última línea de salida; si pasa demasiado tiempo sin salida nueva, recibe un aviso de estancamiento para que compruebe o cancele el trabajo.
- La verificación final recibe el estado de cada trabajo y el final real de su salida, no solo el código de salida. La evidencia se limita al objetivo actual: los trabajos terminados de una petición anterior no pueden demostrar que esta petición se completó. Un trabajo terminado con código 0 sigue sin ser prueba suficiente por sí solo: el verificador debe leer la salida y el estado real que debía cambiar.
- Cada trabajo tiene un límite de tiempo (1 a 3600 segundos), salida acotada y un tope de trabajos simultáneos. Si la salida desborda el límite, el trabajo se detiene y se marca como fallido en lugar de consumir memoria sin control.
- `job_retry` inicia un intento nuevo de un trabajo interrumpido, fallido o agotado, con el mismo comando y carpeta. La política vuelve a clasificar el comando guardado, el intento queda enlazado a su padre (`parent_id`, `attempt`, máximo tres) y el agente debe leer el fallo real antes de reintentar; si la causa es el comando o el entorno, cambia de método en lugar de repetirlo.
- El estado se guarda en `jobs.json`, junto al historial. Al arrancar, un trabajo que había quedado en ejecución se marca como interrumpido, conserva su salida parcial, emite un aviso de recuperación y no se presenta como terminado. Un trabajo interrumpido se puede retomar con `job_retry` sin perder su linaje ni su evidencia anterior.
- El agente no puede declarar el objetivo cumplido mientras haya un trabajo en ejecución. La verificación final recibe únicamente la evidencia del objetivo actual, y debe comprobar el resultado real: un código de salida 0 no demuestra por sí solo que el objetivo se haya logrado.
- Revocar el control del escritorio, cerrar Freefall, pedir una aclaración o detener la tarea cancela los trabajos supervisados; la cancelación espera la confirmación de que el proceso terminó y, si no puede confirmarlo, lo marca como fallido en lugar de fingir que se detuvo. El cierre del proceso principal también termina sus procesos hijos.

## Plan, criterios y cuaderno de ejecución

- El plan persistente se vincula al objetivo que lo creó (`tasks.json`, esquema v2). Una petición distinta no hereda los pasos ni la evidencia de una tarea anterior; una continuación explícita ("continúa", "sigue", "reintenta") conserva el plan pendiente.
- Un plan puede declarar criterios de éxito medibles. Se guardan con el plan, se muestran en cada turno y se incluyen en la verificación final; el verificador debe comprobar cada criterio y no puede dar por bueno un objetivo parcial.
- El cuaderno (`journal.json`) guarda, por objetivo, las acciones intentadas, su resultado, el detalle observado y qué resultados son evidencia. Distingue `attempted` (se va a ejecutar), `executed`, `failed`, `blocked` y `verified` (la comprobación final lo confirmó). Está acotado, redacta credenciales y valores escritos, y archiva el objetivo anterior al empezar uno nuevo para que su salida no demuestre el nuevo objetivo. Un registro antiguo con un campo `phase` dañado se degrada a `executed` en lugar de cuarentenar el cuaderno completo.
- Al arrancar, un cuaderno que había quedado activo se marca como interrumpido. El agente puede ver qué se intentó, qué falló y qué quedó pendiente antes de decidir si retoma o empieza de nuevo.
- El cuaderno es auxiliar: un fallo al guardarlo no impide ejecutar ni oculta el resultado real de la tarea.

## Recuperación de errores del modelo

- Una acción desconocida, un JSON mal formado o una llamada con argumentos inválidos no se ejecuta y no termina la tarea inmediatamente. El agente recibe el error real, un límite de tres turnos para corregirlo y puede elegir otra herramienta o cambiar de estrategia.
- Una respuesta vacía del modelo se reintenta con una instrucción explícita para devolver una acción JSON. Un turno vacío mientras hay un trabajo supervisado en ejecución no mata el trabajo.
- El agente no acepta `done` como éxito si antes hubo una acción inválida que ningún trabajo real corrigió; la tarea termina como error técnico, no como completada.

## Interrupción y auditoría

Cada ejecución conserva timeout, límite de salida y parada de emergencia. La política no afirma que una acción haya terminado si el proceso no devuelve un resultado satisfactorio.
