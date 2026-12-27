# Freefall Windows — fase 3

## Cambios
- **Plan:** un paso bloqueado se reabre con un método distinto (máx. 2 veces); «reintenta» del usuario desbloquea todo.
- **Aislamiento:** no se siguen enlaces ni junctions creados por el código; copias y perfil del navegador protegidos; `.git/hooks` y `.git/config` existentes se montan en solo lectura.
- **Fuentes:** cada cifra de un informe en `informes/` debe aparecer en el texto leído de una URL citada en su línea, o marcarse (inferencia), (estimación) o (no verificado).
- **Navegador (nuevo, `browser.py`):** controla Edge/Chrome por DevTools, sin dependencias nuevas. Abre, lee, rellena, selecciona y pulsa; conserva la sesión en su perfil (el usuario inicia sesión a mano). No escribe contraseñas ni tarjetas, no pulsa botones de pago/borrado/publicación, solo carga direcciones públicas y deniega descargas.
- **Memoria:** avisa al modelo de notas parecidas que podrían contradecirse.
- **Prueba heredada:** corregida una condición de carrera en `test_server.py` (consentimiento retirado).

## Pruebas ejecutadas (Linux)
- Suite completa (unas 9.300 pruebas, por bloques): 37 fallos. 35 fallan igual en la fase 2. Los otros 2 son de rendimiento y pasan ejecutados por separado. Después se corrigió uno de los 35 (quedan 34 conocidos).
- `tests/test_phase3.py`: incluye formularios con **Chromium real** contra un servidor local. La integración con el agente usa modelo y navegador simulados.
- El aislamiento usa un motor de contenedores falso: comprueba la orden generada, no el aislamiento.

## Fallos pendientes (34)
- Unos 20 (`test_site_facts`, `test_official_downloads`): el ZIP no trae `docs/`.
- Expectativas del flujo antiguo con confirmaciones (`test_gate_always_ask*`, `test_companion`, parte de `test_server`, `test_window_out_of_sight`): chocan con la política actual sin diálogos. No se han revisado una a una.
- `test_local_speech::test_no_brain_code_runs_an_installer`: rechaza que `workspace.py` mencione `pip` (instalación dentro del contenedor). Hay que decidir si se admite esa excepción.
- `test_v101` (campo extra anidado en `trust.json`): contradice la gramática plana de la 10.1.3.
- `test_doctor_data_folder` (aquí se ejecuta como root) y `test_pointer` (tipo de error de proxy): parecen propios del entorno, sin confirmar.

**Aviso:** el workflow `windows-msi` ejecuta toda la suite antes de compilar; mientras fallen pruebas, no generará el MSI.

## Pendiente de probar en Windows
- `python -m pytest tests/test_phase3.py` (usa Edge instalado).
- `run` con Docker Desktop real: escribir fuera de `/work` debe fallar.
- Control del escritorio, C#, Rust, `--permtest`, `--selftest`, MSI.

## Limitaciones
- El control del escritorio nativo no se ha modificado en esta fase.
- La comprobación de fuentes verifica que la cifra aparece, no que se interprete bien; no revisa afirmaciones sin cifras.
- Navegador: una pestaña; sin subida de archivos, iframes ni ventanas emergentes. El bloqueo de botones se basa en palabras (español/inglés) y puede no reconocer algún botón crítico.
- Las peticiones de la página solo se filtran mientras el agente actúa; no hay defensa contra DNS rebinding.
- La red del contenedor durante instalaciones puede alcanzar la red local.
