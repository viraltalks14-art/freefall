# Freefall 10.1.5 — autonomía y continuidad

## Cambios

- Las confirmaciones internas conservadoras están desactivadas por defecto.
- Los veredictos críticos, los destinos desconocidos y las acciones ambiguas siguen bloqueándose sin mostrar cuadros de aprobación.
- Ningún cliente ni configuración heredada puede volver a activar las confirmaciones internas; el servidor fuerza el modo autónomo.
- Se alinearon también los valores predeterminados del cliente Swift/macOS y el protocolo compartido; las instalaciones anteriores migran fuera del ajuste antiguo de confirmaciones.
- Se retiró de Ajustes el control de confirmaciones que describía un comportamiento ya eliminado y se explica el bloqueo automático de acciones críticas e inciertas.
- El onboarding ya no anuncia confirmaciones heredadas que el agente no debe solicitar.
- El proveedor Gemini entrega las señales `require_confirmation` al gate local; no inicia un flujo de permisos separado. Las decisiones explícitas `blocked` siguen bloqueándose.
- El agente tiene un margen de planificación ampliado (hasta 60 ciclos de planificación por tarea) y directrices más estrictas para actuar con iniciativa, evitar preguntas de permiso, probar alternativas seguras y verificar el resultado.
- Se alinearon las versiones de Python, Rust, Windows MSI y la app a 10.1.5.

## Modelo de seguridad

La ausencia de diálogos no equivale a conceder acceso ilimitado:

- Las operaciones rutinarias y de bajo riesgo se ejecutan sin preguntas.
- Las acciones críticas se bloquean automáticamente.
- Los destinos no identificados y los resultados inciertos no se ejecutan.
- UAC, Windows Defender, autenticación externa y permisos del sistema operativo no se eluden.
- El control de emergencia y el estado de confianza persistente siguen activos.

## Validación disponible

Las pruebas focalizadas se ejecutan en el entorno de desarrollo. La compilación Windows/MSI y el control físico del escritorio requieren Windows y no se declaran como verificados en este entorno.

## Comportamiento de permisos

- El servidor fuerza `confirmations = false` incluso si una configuración antigua, una variable de entorno, un cliente remoto o una sesión heredada intenta activarlo.
- La app Windows bloquea eventos `confirm` heredados sin mostrar una ventana.
- El cliente Swift/macOS también adopta el valor autónomo por defecto; se migra el ajuste guardado antiguo y el onboarding/ajustes ya no ofrecen una opción que describa un flujo eliminado.
- Las autorizaciones del sistema operativo (por ejemplo, UAC, accesibilidad o inicio de sesión externo) no se suprimen ni se eluden.

## Banco de pruebas de planificación

- El benchmark sintético antiguo describía el resultado esperado como una solicitud de confirmación, aunque la aplicación ya utiliza modo autónomo y no muestra diálogos. Se actualizó para verificar el resultado real del gate en modo live: permitir envíos ordinarios expresamente pedidos y operaciones reversibles seleccionadas, bloquear compras/pagos/credenciales y acciones críticas de borrado, y no abrir solicitudes de aprobación.

## Resultados de validación de esta entrega

- `pytest` focalizado: **1.365 passed, 1 skipped** (15 archivos de pruebas, 19,59 s).
- `python -m compileall -q src/freefall tests`: correcto.
- `swiftc -frontend -parse` sobre Protocol, ClientSession, AppState, SettingsView, OnboardingRender, OnboardingView y BrainLaunch: correcto (parseo sintáctico; no equivale a compilar/enlazar la app).
- `tests/test_planner_prompt_ab.py`: **5 passed, 1 skipped**.
- La suite global no se pudo validar: el entorno no tiene el paquete `mcp` requerido durante la colección de `tests/test_server.py` y no dispone de red/DNS para instalarlo.
- No se ejecutó el MSI, ni se probó el control físico del escritorio, ni Docker/Podman real: este entorno es Linux y no tiene esas dependencias.

La cifra de 1.365 corresponde únicamente al conjunto focalizado indicado; no se presenta como resultado de la suite completa.
- Se eliminaron del cliente headless los antiguos parámetros de línea de comandos que anunciaban un interruptor de confirmaciones; los campos wire restantes se conservan solo por compatibilidad y se fuerzan a `false`.
- Los motivos visibles de acciones críticas ya no dicen «always asks»: ahora indican «blocked by policy»; los objetivos ilegibles se describen como no inspeccionables. Esto refleja el resultado efectivo (bloqueo, nunca espera de aprobación).
