# Freefall — versión 10.1.4 (entrega técnica consolidada)

La entrega vigente es la versión **10.1.4**. Consulta `INFORME_FASE3_1.md` para conocer las mejoras incorporadas, el conjunto exacto de pruebas ejecutadas y las limitaciones que siguen pendientes. El contenido histórico de versiones anteriores se conserva a continuación como referencia; no describe el estado actual.

- Pruebas focalizadas de la entrega vigente: **405 pasadas, 0 fallidas, 1 omitida y 1 excluida**.
- Se conserva la interfaz existente; no se ha desarrollado voz ni se ha realizado un rediseño visual.
- No se ha compilado ni validado el MSI o el cliente nativo de Windows en este entorno.

---

# Freefall Windows — V10.1.3 (PARCIAL, no es la entrega final)

## Hecho
- `trust.json`: `trust.py` y `Freefall.cs` usan la misma gramática (objeto JSON plano, valores escalares,
  máx. 64 KiB, UTF-8 con un BOM opcional, `version` 0..2147483647 entero o texto de dígitos ASCII).
  Errores de lectura o formato = revocado; archivo ausente = activo.
- `Freefall.cs`: el arranque ya no sobrescribe un `trust.json` ilegible.
- Casos compartidos `tests/fixtures/trust_cases.tsv`, para `tests/test_trust_parity.py` y `--permtest`
  (variable `FREEFALL_TRUST_CASES`, añadida al workflow `windows-msi`).
- Versión 10.1.3.

## Verificado realmente
- 27 casos contra `trust.py` con un script directo (0 fallos), incluida revocación y reactivación. No es pytest.

## NO hecho ni verificado
- Suite pytest: no ejecutada (sin pytest, msgpack, pydantic ni mcp, y sin red).
- Los 74 fallos de V10.1.2 siguen sin corregir: 54 heredados y 20 por `docs/` y `scripts/public/`,
  que no están en el ZIP recibido y no se han inventado.
- Los 12 escenarios de permisos y la auditoría completa de confirmaciones.
- C#, Rust, Swift, MSI, `--permtest`, `--selftest` y GitHub Actions.
- El workflow `windows-msi` ejecuta toda la suite antes de compilar: con esos 74 fallos no generará el MSI.

## Para terminar
Aportar `docs/` y `scripts/public/` del repositorio original y un entorno con dependencias
(`pip install -e ".[dev]"`).

---
Historial (informe de V10.1.2):

# Freefall Windows — V10.1.2 (entrega final)

Versión **10.1.2** en `pyproject.toml`, `src/freefall/__init__.py`,
`clients/Cargo.toml`, `clients/Cargo.lock`, `app/Resources/Freefall-Info.plist`,
`app/Sources/FreefallCore/Protocol.swift`, `build-msi.ps1` y `check-msi.ps1`.

Base: V10.1.1. No se reconstruyó el proyecto ni se añadieron funciones nuevas.

## Correcciones de los cuatro problemas señalados

1. **`src/freefall/agent.py` — validación de `search`/`read` y resultados de `decide_research()`**
   - `search` y `read` se validan antes de ejecutarse.
   - `decide_research()` devuelve también su resultado explícito; `_run`/`research()`
     tratan `ERROR` (aviso `error`, resultado `bad`) y `BLOCK` (aviso `blocked`,
     con `blocked_reason`) sin ejecutar la herramienta.
   - Pruebas nuevas en `tests/test_v101.py` para investigación privada en la
     tarea, `ERROR` de research y agente que no ejecuta fetch inválido/privado.

2. **`src/freefall/policy.py` — `research_leak()`**
   - Un dato privado o correo que aparezca en la instrucción del usuario ya no
     autoriza a enviarlo a un buscador externo: se bloquea igualmente.
   - Se mantiene el bloqueo de URL con datos privados/`tainted` y `?`.

3. **`src/freefall/risk.py` — clics por coordenadas sin destino identificado**
   - Un clic por coordenadas cuyo destino no está identificado (target vacío o sin
     `name`/`help`/`id`) devuelve `Risk(MEDIUM, "clic por coordenadas sin destino
     identificado", uncertain=True)`. También el clic derecho sin destino.
   - La rama `research` ya no convierte un target vacío en `LOW`; `tainted` no
     convierte `uncertain` en `HIGH` seguro. El destino incierto queda `uncertain`.

4. **`clients/windows/packaging/Freefall.cs` — validación de `trust.json` unificada con `trust.py`**
   - `Revoked()` replica la validación de `trust.py`: `version` entero o texto
     (rechaza bool, float, lista y negativos; ausente = 1), `granted_at`/`revoked_at`
     texto o null, JSON objeto, BOM UTF-8 estricto, cualquier error => revocado.
   - `WriteTrust` escribe `granted_at=""` al revocar.
   - `--permtest` se amplió con casos de versión y campos/JSON inválidos; la
     paridad estática también está cubierta en `tests/test_v101.py`.

## Cambios en pruebas (sin eliminar pruebas ni reducir cobertura)

Se adaptaron expectativas de pruebas heredadas a la semántica real de V10.1
(bloqueo no modal, sin callback ni `confirm.request`), conservando todas las
funciones y parametrizaciones:

- `tests/test_repeat_sends.py` (277 passed), `tests/test_stop_before_send.py`
  (40 passed), `tests/test_cli_refocus.py` (108 passed, 3 skipped por Windows),
  `tests/test_cli_stops_on_refusal.py` (35 passed).
- Ajustes en `test_gate_typed_line`, `test_gate_focus_holds`, `test_gate_round5`,
  `test_gate_self_launch`, `test_gate_parity_fixture` (solo expectativa del
  fixture antiguo), `test_windows_policy`, `test_elements`, `test_point_decline`,
  `test_planner_chat_return`, `test_companion`, `test_frame_hold_recovery`,
  `test_safety_tasks_capture`, `test_typed_text_not_stored`,
  `test_unacknowledged_never_resends`, `test_confirm_typeahead`,
  `test_drive_signature_and_stroke_limit` y `test_e2e_suite`.

## Resultados reales de la suite completa (V10.1.2)

Comando ejecutado en el proyecto:

```
PYTHONPATH=src .venv/bin/python -m pytest -p no:cacheprovider -o addopts='' -q tests --tb=no
```

Resultado real (`full3.log`, 18m08s):

- **9181 passed**
- **74 failed**
- **58 skipped**
- total ~9313 pruebas

Entorno: Linux sandbox, Python 3.12, `.venv` con dependencias reales instaladas
(`msgpack==1.2.4`, `python-socks==3.2.2` y resto de dependencias del proyecto);
`.pth` de desarrollo para que los subprocesos importen `src`.

### Pruebas que pasaron (áreas pedidas)

- Versión y V10.1.2: `test_version.py` y `test_v101.py` (50 passed).
- Brain/Agent/revocación/interrupciones: `test_agent.py`, `test_v10_no_prompts.py`,
  `test_permissions.py`, `test_brain*.py`, `test_stop_before_send.py`,
  `test_cli_stops_on_refusal.py`, `test_trust*`, `test_v101.py`.
- Gate y política: grupos `test_gate_*`, `test_elements.py`, `test_policy*`,
  `test_risk*`, `test_safety_tasks_capture.py` (salvo los 2 casos adaptados).
- Cliente Windows (parte Python/estática): `test_windows_policy.py`,
  `test_cli_refocus.py` (Windows refocus), paridad estática de `trust.json`,
  `clients/windows/packaging/Freefall.cs` revisado estáticamente.
- Suite completa anterior intermedia: 426 failed / 8829 passed; tras adaptar,
  la ejecución final real es la de arriba (74 failed / 9181 passed).

### Fallos reales restantes (74) y causa

No se han eliminado ni ocultado; se documentan:

1. **20 fallos de datos del sitio (`test_site_facts.py` 15,
   `test_official_downloads.py` 5)**: el árbol extraído no trae `docs/` ni
   `scripts/public/`, por lo que fallan con `FileNotFoundError` en
   `docs/llms.txt`/`docs/index.html`. No se pudieron ejecutar realmente por
   falta de esos artefactos fuente; no hay contenido del sitio en el paquete.

2. **54 fallos de pruebas heredadas que aún esperan el flujo antiguo de
   confirmación o comportamientos previos de V10.1** (sin borrar pruebas):
   - `test_secure_field_retry.py` 11
   - `test_routines.py` 11
   - `test_routine_replay_asks_again.py` 9
   - `test_server.py` 5 (esperan `confirm.request`/aprobación)
   - `test_refused_retry_asks_again.py` 4
   - `test_launcher_repeat.py` 4 (el foco desconocido bloquea el `Return`)
   - `test_live.py` 3 (esperan `confirm.request`)
   - `tests/bench/everyday_requests/test_everyday_requests.py` 2
   - `tests/test_bench_speed.py` 2 (`KeyError: 'listening_ms'`)
   - `tests/test_window_out_of_sight.py` 2 (esperan confirmación para `type`
     con tabulador/salto de línea)
   - `tests/test_gate_parity_fixture.py` 1 (el fixture `pending_rust.json`
     espera el comportamiento antiguo de `confirmations off`; hay que
     regenerarlo en el repo de desarrollo con `make parity-fixtures`).
   - `tests/bench/everyday_requests`: `type-hello-world` bloqueado por foco
     desconocido y `RECORDED`/score desactualizado.

## Limitaciones de entorno (no ejecutado)

- **Windows / C# / MSI**: no hay `dotnet`, `csc`, Windows ni `gh`/remoto en el
  sandbox Linux. No se compiló ni se ejecutó `Freefall.cs`, `build-msi.ps1`,
  `check-msi.ps1` ni `--permtest`. La validación de `trust.json` se revisó de
  forma estática y con pruebas de paridad en Python.
- **Rust**: no hay `cargo`; no se compilaron los crates ni sus pruebas.
- **Swift/macOS**: no hay `swift`; no se compiló la app Mac ni sus pruebas.
- No se ejecutaron pruebas de GitHub Actions, firma de instalador ni pruebas en
  una máquina Windows real.

## Revisión adicional del paquete V10.1.3 (27 Dec 2026)

Esta sección documenta cambios de revisión local posteriores al paquete V10.1.3 parcial. No representa una compilación Windows ni una ejecución completa de la suite.

### Cambios locales de revisión

- `src/freefall/brain/loop.py`: el foco en un campo seguro bloquea Return/Space y la escritura posterior sin reintentar ni solicitar confirmación. Se registra un evento no modal y se restaura de forma segura la línea de entrada.
- `tests/test_secure_field_policy_v10.py`: nuevas pruebas de bloqueo en campos sensibles y de que esperas normales siguen permitidas.
- `tests/test_routines.py`, `tests/test_routine_replay_asks_again.py`, `tests/test_secure_field_retry.py`, `tests/test_refused_retry_asks_again.py`, `tests/test_live.py`, `tests/test_launcher_repeat.py`, `tests/test_window_out_of_sight.py`: expectativas adaptadas a bloqueos no modales V10; no se aprueba automáticamente ninguna acción crítica.
- `tests/test_gate_preview.py`, `tests/test_pointer.py`, `tests/test_typed_text_not_stored.py`, `tests/bench/everyday_requests/test_everyday_requests.py`: los harnesses ya no responden automáticamente `confirm.reply`; cualquier `confirm.request` residual en esas rutas provoca un fallo explícito del test.

### Verificación local disponible

- `python -m compileall -q src tests`: correcto.
- Grupo focal de pruebas (versión, permisos, Agent, protocolo, rutinas, Live, lanzador, confianza, política Windows y puntero): **849 passed, 13 deselected**. Las 13 exclusiones corresponden a pruebas que requieren dependencias ausentes en este sandbox (`mcp`, `python-socks`, `mss`) o a una prueba dependiente de la plataforma.
- `tests/test_pointer.py::test_background_point_goes_through_session_brain_and_wire_sink`: **1 passed**.
- `tests/test_permissions.py` + `tests/test_agent.py` + confianza/política Windows: **548 passed, 1 deselected** (la prueba omitida requiere `mss`).
- `tests/test_routines.py` + `tests/test_routine_replay_asks_again.py` + `tests/test_live.py` + `tests/test_launcher_repeat.py` + política de campo seguro: **129 passed, 11 deselected** en la ejecución focal de ese grupo.

No se pudo ejecutar la suite completa en este sandbox: faltan `mcp`, `python-socks` y `mss`, y la red no permite instalarlos (`pip` falló por resolución DNS). Una ejecución selectiva con todos los archivos que importan `mcp` tampoco puede recopilarse; no se han usado módulos sustitutos para declarar resultados.

### Limitaciones que siguen abiertas

- Suite completa `pytest tests`: **no verificada**.
- `tests/bench/everyday_requests` y `tests/test_gate_preview.py`: cambios de harness revisados sintácticamente, no ejecutados porque requieren `mcp`.
- C# / `Freefall.cs`, `--permtest`, `--selftest`, MSI y pruebas reales en Windows: **no ejecutados**.
- Rust/Cargo y Swift: **no compilados**.
- El archivo fuente original no incluía `docs/` ni `scripts/public/`. Al superponer este paquete sobre el checkout existente, usar copia recursiva sin espejo (`robocopy /E`, nunca `/MIR`) para conservar esos directorios del repositorio local.

Este paquete es una **revisión de código y pruebas**, no una entrega final certificada ni un MSI listo para instalar.

## Revisión local adicional del paquete V10.1.3 (27 Dec 2026)

Esta sección registra comprobaciones complementarias realizadas sobre la copia de trabajo extraída del ZIP. No equivale a una certificación de la suite completa ni a una compilación del instalador.

### Ajustes de revisión

- `src/freefall/brain/loop.py`: Return/Space sobre un campo seguro se bloquea sin diálogo ni reintento; se redacta el texto sensible y se mantiene el control del plan.
- `src/freefall/safety/gate.py`: comentarios y ruta de veredicto autónomo revisados; se conserva el comportamiento `confirmations=False` para veredictos de riesgo no críticos/no inciertos, necesario para mantener la paridad del fixture. Los veredictos críticos, inciertos y de cierre permanecen protegidos.
- `clients/brain/gate/src/rules.rs`: el catálogo de combinaciones Windows incluye tanto `Shift+Delete` como `Shift+ForwardDelete`; sus casos están añadidos a la prueba unitaria de combinaciones. No se pudo compilar Rust por falta de Cargo.
- Tests de rutinas, repetición, campo seguro, Live, launcher y harnesses: los casos de seguridad ya no responden automáticamente `confirm.reply`; las rutas probadas bloquean de forma no modal y no ejecutan acciones críticas.
- `tests/test_secure_field_policy_v10.py`: mantiene comprobaciones de campos seguros y de espera normal.

### Verificación adicional ejecutada en este entorno

- `python -m compileall -q src tests`: correcto.
- Selección focal de versión, permisos, Agent, protocolo, rutinas, repetición, Live, launcher, campo seguro, confianza y política Windows: **468 passed, 12 deselected**. Las exclusiones explícitas corresponden a tests que requieren dependencias ausentes en este entorno (`python_socks`, `mcp`, `mss`).
- Paridad Python del gate y pruebas de línea/campo seguro: **43 passed**.
- `tests/test_risk_words_hinglish.py`: **286 passed**.
- Una selección más amplia que incluía módulos de backtracking/floor superó el límite de tiempo del contenedor y no produjo un resultado válido; no se cuenta como prueba superada.

### Límites pendientes

- La suite completa de `pytest tests` no se ejecutó aquí. No se afirma que haya cero fallos globales.
- La recopilación de módulos MCP falla porque `mcp` no está instalado; las pruebas SOCKS y multi-monitor requieren `python_socks` y `mss`. No hay acceso de red para instalar dependencias en este entorno.
- C# / `Freefall.cs`, `--permtest`, `--selftest`, MSI y Windows real no se ejecutaron.
- Rust/Cargo y Swift no se compilaron.
- El ZIP de origen no contiene `docs/` ni `scripts/public/`. Al superponerlo en el checkout existente, usar `robocopy /E` y no `/MIR` para conservar los directorios ya presentes y `.git`.

Este paquete sigue siendo una **revisión local de código**, no una entrega final certificada ni un MSI listo para instalar.
