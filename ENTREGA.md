# Informe de entrega (revisión 5: agente de escritorio)

**Nada de esto se ha ejecutado en Windows.** El MSI se genera con Actions > windows-msi > Run workflow.

## Cambios
- `Freefall.exe`: chat, historial, permisos persistentes (control y envío a ChatGPT, por separado y revocables),
  captura de pantalla completa, UI Automation, ratón, teclado, portapapeles, ventanas, abrir apps, Detener y Ctrl+Alt+Q.
- `freefall.agent`: planifica con `chatgpt:default`, pide confirmación en acciones de riesgo y solo marca
  «Completado y verificado» tras una segunda comprobación con captura nueva (la hace el modelo: puede equivocarse).

## Seguridad: diferencias importantes
- La ventana ya no usa `freefall-windows.exe` ni el filtro de seguridad del Brain; usa sus propias reglas
  (`risk.py`): bajo = automático; medio = automático, registrado y, si la app lo admite, «Deshacer» (Ctrl+Z);
  alto = confirmación. Mira el elemento real justo antes de actuar. No detectan todos los casos: un botón
  dibujado sin accesibilidad fuera del navegador, o un icono con nombre neutro, puede pasar como medio o bajo.
- El permiso de compartir es por proveedor; tras actualizar se vuelve a pedir una vez.
- El modelo ve el texto de la pantalla; una web maliciosa podría intentar engañarlo. Vigila las tareas en webs ajenas.
- No controla ventanas de administrador ni UAC. El servidor Brain sigue disponible con `freefall-brain.cmd`.

## Pruebas
- Ejecutadas (Linux): `tests/test_agent.py` con modelo y escritorio simulados; `--permtest` con Mono; compilación de `Freefall.cs`
  con Mono (UI Automation sustituida por declaraciones vacías).
- Pendientes en CI (`Freefall.exe --selftest`): Bloc de notas, escritura verificada, Chrome, cambio de ventana,
  captura, inspección de elementos, Detener y permisos.
- Solo en tu PC (requiere `codex login`): lenguaje natural con faltas, tareas entre apps, confirmaciones.

## Revisión 5: menos confirmaciones
Buscar, navegar y preguntar a ChatGPT ya no piden confirmación. Los mensajes que tú pidas enviar salen solos
si no llevan datos privados ni adjuntos. En consola solo pasan solas órdenes de consulta o creación
(`cd`, `dir`, `mkdir`, `git status`...); ejecutar código sigue preguntando.

## Voz
- Botón «Mantén (F9)», modo «Conversación», respuesta hablada, interrupción hablando o con Detener / Ctrl+Alt+Q.
- Reconocimiento y voz de Windows (System.Speech), en tu PC y sin coste. Requiere la voz en español instalada.
- **No compilado ni probado en Windows** (sin compilador C# aquí). Solo se probó el agente; `--voicetest` corre en CI.
- La precisión del dictado de Windows es modesta con habla coloquial. Con altavoces puede haber eco: mejor auriculares.
