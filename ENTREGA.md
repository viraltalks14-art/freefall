# Revisión 8: velocidad

**No compilado ni ejecutado en Windows.** Pruebas de Python con modelo y escritorio simulados.

- Lotes: las acciones de una respuesta se ejecutan seguidas, cada una inspeccionada y clasificada como antes. El lote se corta
  si algo falla, cambia la ventana o hay coordenadas anteriores a un cambio de pantalla.
- Se procesa cada acción según llega. Con `chatgpt:default`, Codex entrega las órdenes al cerrar la llamada a la herramienta, así que ahí se gana poco.
- Modo rápido sin modelo (`fast.py`): abrir apps conocidas y atajos, solo con frases exactas.
- Clic por nombre y `wait_for`; UI Automation con `CacheRequest`; esperas fijas recortadas; varias búsquedas web en paralelo.
- En riesgo bajo ya no se repite la inspección completa: solo se comprueba la ventana (excepto clic y abrir).
- Medición: `python -m freefall.timings %LOCALAPPDATA%\Freefall\app.log` da P50/P95.

Simulación (`scripts/bench_agent.py`, modelo 1,5 s, ventana 50 ms; NO es una medida real):

| Orden | Antes | Ahora |
|---|---|---|
| abre chrome | 3 llamadas, 5,06 s | 0 llamadas, 0,10 s |
| abre chrome y busca… | 3 llamadas, 5,06 s | 2 llamadas, 3,51 s |

No hecho: CDP/Playwright (exige dependencias nuevas y Chrome con puerto de depuración y otro perfil), capturas parciales.
El objetivo de 100-300 ms no está medido en Windows.

# Revisión 7: barra flotante e investigación web

**No compilado ni probado en Windows.** Aquí: 20 pruebas de Python pasan (modelo, escritorio y buscador simulados; sin red).

- `Ui.cs`: barra flotante oscura, movible y desplegable; anillo que señala dónde va a actuar; «Señalar zona».
- Instrucciones escritas en cola mientras trabaja; Detener suelta teclas y botones; si mueves el ratón, no hace ese clic ni sigue escribiendo.
- `web.py`: acciones `search` (DuckDuckGo) y `read`, solo direcciones públicas; datos privados piden confirmación.
  Las consultas salen a DuckDuckGo y a las páginas leídas.
- La ventana respeta `FREEFALL_PROVIDER` (antes lo sobrescribía). El permiso es por proveedor.
- Pendiente: flechas y resaltado libre, pausa automática completa al intervenir, voz con modelo local más preciso.

# Informe de entrega (revisión 6: correcciones)

**La app de escritorio no se ha compilado ni probado en Windows.** Aquí no hay compilador de C# ni Windows.
El MSI se genera con Actions > windows-msi > Run workflow, o en cada pull request que toque los archivos de Windows.

## Cómo obtener el instalador
1. Sube el proyecto a un repositorio de GitHub.
2. Abre Actions > windows-msi > Run workflow (rama main).
3. Descarga el artefacto `freefall-msi` (archivo `Freefall-0.3.1-x64.msi`).
4. Instálalo en Windows 10/11 x64 con `msiexec /i Freefall-0.3.1-x64.msi`.

El flujo hace estas pruebas antes de publicar el artefacto: tests de Python, Rust y e2e de Windows,
compilación del MSI, `--selftest`, `--permtest`, `--voicetest` y arranque del Brain («Brain conectado»).
El flujo ahora también corre en pull requests que tocan `clients/windows/**`, `agent.py`, `risk.py`,
el lock de Windows o el propio flujo.

## Qué hace la app
- `Freefall.exe`: chat, historial, permisos persistentes (control y envío a ChatGPT, por separado y revocables),
  captura de pantalla completa, UI Automation, ratón, teclado, portapapeles, ventanas, abrir apps, Detener y Ctrl+Alt+Q.
- `freefall.agent`: planifica con el proveedor elegido (`FREEFALL_PROVIDER`, por defecto `chatgpt:default`),
  pide confirmación en acciones de riesgo y solo marca «Completado y verificado» tras una segunda comprobación
  con captura nueva (la hace el modelo: puede equivocarse).

## Correcciones de esta revisión
### Voz
- **F9 ahora es un atajo global** (`RegisterHotKey`). El dictado funciona aunque otra ventana tenga el foco.
  Al soltar F9 se detecta con `GetAsyncKeyState`. Si el atajo no se puede registrar, sigue funcionando
  con la ventana de Freefall en primer plano o con el botón «Mantén (F9)».
- **Primer F9 arreglado**: antes, tras aceptar el permiso del micrófono, había que pulsar F9 otra vez.
  Ahora el micrófono abre en el mismo intento. Si la tecla o el botón ya se soltaron durante el diálogo,
  el dictado se cierra solo y envía lo capturado.
- `--voicetest` devuelve código 2 cuando no hay voz o reconocedor en español (antes devolvía 0, así que CI
  no distinguía «pass» de «no probado»). El flujo muestra un aviso claro en ese caso y no cuenta como pass.

### Seguridad
- **Gestores de contraseñas**: las ventanas de KeePass, KeePassXC, 1Password, Bitwarden, LastPass, Dashlane,
  Enpass, Keeper, Proton Pass, RoboForm y NordPass se pintan de negro en la captura.
  No aparecen en la lista de ventanas y `risk.py` bloquea cualquier acción sobre ellos.
- **«Deshacer» solo en apps compatibles**: antes enviaba Ctrl+Z a cualquier ventana. Ahora solo actúa en
  editores conocidos (Bloc de notas, Word, VS Code, Excel, Powerpoint, Explorador, etc.) y si la ventana sigue abierta.
- **Confirmación cancelable**: la ventana de confirmación ya no es un `MessageBox` bloqueado.
  Si pulsas Detener o Ctrl+Alt+Q mientras está abierta, se cierra y la tarea para.
- **Agente**: si Detener llega durante la confirmación, el estado es «Detenido» (antes decía «Detenido por seguridad»).
- `alt+f4` pide confirmación (riesgo medio) en `risk.py`.

### Selección de proveedor
- `agent.py` ya no ignora `FREEFALL_PROVIDER`. Usa ese valor (por defecto `chatgpt:default`) y lo pasa a
  `load_config(app_provider=...)`. Se quitó la variable `FREEFALL_DECIDER` del lanzador: no se usaba.

### Pruebas
- `--selftest`: la comprobación de Chrome espera hasta 10 s en vez de un `Thread.Sleep` fijo.
- Nuevas pruebas en `tests/test_agent.py`: gestores de contraseñas bloqueados y Detener durante la confirmación.
- Ejecutado aquí (Linux): `tests/test_agent.py` y `tests/test_windows_msi_python.py` pasan; `py_compile` pasa.
- La sintaxis de `Freefall.cs` y `Voice.cs` se revisó a mano y el balance de llaves es correcto.
  **Falta compilar ambos archivos con `csc.exe` en Windows**: lo hace `build-msi.ps1` en CI.

## Seguridad: límites que siguen igual
- Las reglas de `risk.py` son propias y no igualan el filtro del Brain (`safety/gate.py`).
  Bajo = automático; medio = automático, registrado y con «Deshacer» si la app lo admite; alto = confirmación.
  Un botón dibujado sin accesibilidad fuera del navegador, o un icono con nombre neutro, puede pasar como medio o bajo.
- El modelo ve la pantalla (salvo los gestores de contraseñas). Una web maliciosa podría intentar engañarlo.
- El historial (`%LOCALAPPDATA%\Freefall\history.jsonl`), `app.log` y `permissions.txt` se guardan en texto plano
  en la carpeta local del usuario. `permissions.txt` no tiene firma: otro proceso con tus permisos puede editarlo.
- No controla ventanas de administrador ni UAC. No es compatible con monitores con distinto DPI a la vez.
- El MSI y `Freefall.exe` no están firmados. Smart App Control los juzga por reputación.
- No hay actualización automática en Windows.

## Pruebas que siguen pendientes en Windows
- `Freefall.exe --selftest` en CI: Bloc de notas, escritura verificada, Chrome, cambio de ventana,
  captura, inspección de elementos y Detener.
- `--voicetest`: en el runner de GitHub no hay voz en español; el flujo lo marca como omitido.
  Para probarlo de verdad, ejecútalo en un Windows con la voz española instalada.
- Solo en tu PC (requiere `codex login`): lenguaje natural con faltas, tareas entre apps, confirmaciones,
  F9 global mientras otra ventana tiene el foco.

## Voz (resumen)
- Botón «Mantén (F9)», modo «Conversación», respuesta hablada, interrupción hablando o con Detener / Ctrl+Alt+Q.
- Reconocimiento y voz de Windows (System.Speech), en tu PC y sin coste. Requiere la voz en español instalada.
- La precisión del dictado de Windows es modesta con habla coloquial. Con altavoces puede haber eco: mejor auriculares.
