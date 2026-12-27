# Freefall 10.1.5 — mejoras de autonomía

## Cambios principales

- El modo de trabajo ya no muestra confirmaciones internas repetitivas para operaciones rutinarias.
- La configuración antigua, las variables de entorno y las opciones de clientes remotos no pueden volver a activar el flujo interno de confirmación.
- Las acciones críticas, los objetivos inciertos, las solicitudes mal formadas y las acciones no admitidas siguen bloqueándose sin ventana de aprobación.
- Se alinearon los valores predeterminados y la migración de preferencias del cliente Swift/macOS.
- Se retiró de Ajustes el antiguo control de confirmaciones y se actualizó el texto de onboarding.
- Se corrigió el banco sintético de planificación, que esperaba el antiguo resultado `confirm`, para comprobar la política autónoma actual: acciones rutinarias explícitas permitidas, compras/pagos/credenciales y operaciones destructivas críticas bloqueadas.
- Se reforzaron las instrucciones del agente para agrupar acciones previsibles, actuar con iniciativa, intentar alternativas seguras y verificar el resultado antes de declarar una tarea completada.
- Versión alineada a 10.1.5 en Python, Rust, protocolo y manifiesto de la aplicación.

## Permisos: comportamiento efectivo

| Tipo de operación | Comportamiento |
|---|---|
| Buscar, leer, navegar, abrir aplicaciones y trabajar con documentos/proyectos | Automático, sin confirmación interna repetitiva |
| Clics, teclado y acciones rutinarias con objetivo identificable | Automático, sujeto al control de riesgo |
| Objetivo no identificado o resultado ambiguo | Bloqueo automático y registro |
| Pagos, transferencias, compras, credenciales y acciones críticas/irreversibles | Bloqueo automático y registro |
| Acción desconocida o parámetros inválidos | Error técnico; no se ejecuta |

No se desactivan ni eluden UAC, Windows Defender, los permisos del sistema operativo ni las autenticaciones de terceros. Estos controles externos no son ventanas de permiso internas de Freefall.

## Validación efectuada

- Pruebas focalizadas: **1.365 passed, 1 skipped** en 19,59 s.
- Prueba específica del benchmark de planificación: **5 passed, 1 skipped**.
- `python -m compileall -q src/freefall tests`: correcto.
- Parseo sintáctico Swift de los archivos principales afectados: correcto.

## Limitaciones verificadas

- La suite completa no se pudo recoger porque falta `mcp`, importado por `tests/test_server.py`; el entorno no dispone de conexión DNS para instalarlo.
- No se pudo compilar el MSI ni probar la aplicación en Windows.
- No se pudo probar Docker/Podman real ni la automatización física del escritorio en Windows.
- El parseo de Swift no sustituye una compilación y enlace en macOS.

Los 1.365 tests son pruebas focalizadas; no equivalen a que la suite completa esté libre de fallos. La voz y el rediseño visual siguen fuera del alcance de esta versión.
- Se eliminaron los últimos textos visibles que describían bloqueos como «always asks»; ahora el registro indica que la política bloquea la acción. El cliente headless ignora los antiguos interruptores de confirmación y el protocolo envía siempre `false`.
