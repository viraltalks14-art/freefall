# Freefall Windows — versión 10.1.4 (consolidación técnica)

## Alcance

Esta entrega parte de `Freefall-Windows-fase3.1-corregido.zip`. Se han aplicado mejoras al núcleo Python, al ejecutor aislado, al navegador de control y a la planificación persistente. Se han conservado los clientes nativos y la interfaz existente. No se ha desarrollado voz ni se ha rediseñado la interfaz.

## Mejoras incorporadas

### Ejecución de proyectos y aislamiento

- La ejecución de código sigue siendo exclusivamente mediante Docker/Podman: no existe fallback para ejecutar comandos directamente en el host.
- El contenedor elimina capacidades, activa `no-new-privileges`, usa raíz de solo lectura y limita memoria, CPU, procesos, descriptores y `/tmp`.
- Los comandos ordinarios se ejecutan sin red. Las instalaciones de dependencias usan red del contenedor y restricciones adicionales por gestor.
- El repositorio `.git` se monta en solo lectura; la configuración y los hooks se ocultan dentro del contenedor. Se neutralizan el fsmonitor, los paginadores y los diff externos para que las operaciones Git de inspección no ejecuten helpers locales.
- Antes de ejecutar, los almacenes de credenciales detectables (`.env`, `.npmrc`, `.pypirc`, `.netrc`, claves privadas, `.ssh`, `.aws`, `.azure`, `.kube`, `.docker`, tokens, secretos y estado/perfil de Freefall) se sustituyen por montajes vacíos de solo lectura. Los enlaces a rutas protegidas bloquean la ejecución.
- La salida del proceso se recoge en memoria con un límite de tamaño; se detiene el contenedor si se supera el máximo, evitando que una salida hostil llene el disco mediante un archivo temporal.
- Se respetan motores desactivados explícitamente: pasar `engine=[]` ya no reactiva silenciosamente Docker/Podman del host.
- Las descargas tienen límite de tamaño, no sobrescriben archivos existentes y se publican de forma atómica.
- Se endurecen las rutas multiplataforma: traversal, enlaces, junctions, ADS, nombres reservados de Windows, caracteres no permitidos, puntos/espacios finales y carpetas/archivos de secretos.

### Navegación e investigación

- Se ocultan datos personales de contacto y secretos evidentes en el texto extraído, los resultados de búsqueda, los títulos y los valores de controles antes de incluirlos en el contexto del agente.
- Se rechazan URLs con credenciales, puertos no estándar y direcciones IP privadas/locales en la investigación HTTP.
- Se mantienen los límites de tamaño, redirecciones y validación de destinos de la capa HTTP.
- El navegador controlado bloquea operaciones sensibles y formularios que incluyen campos personales; las contraseñas y datos de pago no se devuelven al modelo.
- Los fallos de conexión del navegador se convierten en errores recuperables de herramienta, en lugar de derribar la ejecución de la tarea.

### Planificación y memoria

- Los planes persisten entre sesiones, validan esquemas, dependencias, ciclos y versiones futuras, y conservan un registro de eventos limitado.
- Los pasos completados se invalidan cuando cambian sus dependencias o sus condiciones.
- Los orígenes guardados se filtran para impedir credenciales, hosts locales y puertos no estándar.
- Los textos persistidos eliminan datos de contacto directos y secretos detectables.
- Un fallo de lectura de memoria ya no impide que el agente continúe con una tarea; el estado dañado se conserva y no se sobrescribe silenciosamente.

### Fiabilidad del agente

- Las entradas inválidas o incompletas del historial se ignoran sin impedir nuevas tareas.
- Si el historial no puede escribirse por un error de disco o permisos, se conserva y devuelve el resultado ya conseguido, avisando de que no pudo persistirse.
- Los errores de WebSocket/CDP y timeout se reportan como fallos recuperables de herramienta.
- Se acotan argumentos sensibles de acciones y se exige que los identificadores de ventana sean enteros positivos dentro del rango de un identificador de 64 bits.
- El inventario de proyectos ya no propone comandos de Go/Maven/Gradle que el ejecutor aislado no soporta actualmente.

### Versionado

Versión alineada a `10.1.4` en Python, workspace Rust, entradas de Cargo.lock, scripts de empaquetado MSI, plist y protocolo de la aplicación.

## Pruebas ejecutadas en este entorno

Comando de pruebas focalizadas sobre planificación, herramientas locales, agente, navegador, seguridad, validación de acciones, políticas Windows y versionado:

```bash
PYTHONPATH=src python -m pytest -o addopts='' -q -ra tests/test_phase3.py tests/test_local_tools.py tests/test_agent.py tests/test_advanced_capabilities.py tests/test_action_bounds.py tests/test_secure_field_policy_v10.py tests/test_windows_policy.py tests/test_local_decider.py tests/test_local_decider_word_forms.py tests/test_version.py -k 'not cli_dry_run_on_secondary_monitor'
```


- **405 pasadas**.
- **0 fallidas**.
- **1 omitida**: prueba de Chromium real; una política administrada de este entorno bloquea todas las URL (`URLBlocklist: *`).
- **1 excluida**: prueba de monitor secundario; falta el paquete `mss` en el entorno.
- `python -m compileall -q src tests`: correcto.
- Las pruebas incluyen validación de endpoints DevTools: acepta únicamente WebSocket de loopback y el puerto efímero del navegador; rechaza hosts remotos, puertos distintos, credenciales, rutas inesperadas, query y fragmentos.

Estas cifras corresponden únicamente al conjunto focalizado indicado; no representan la suite completa.

## Limitaciones verificadas y pendientes

- No hay Docker ni Podman disponibles: el aislamiento real no se ha ejecutado. Las pruebas verifican la construcción y las restricciones del comando del contenedor mediante motores simulados.
- El entorno no tiene Windows, PowerShell, .NET SDK ni Cargo; no se ha compilado el cliente nativo ni el MSI y no se ha validado control real de ratón/teclado/UI Automation.
- La prueba de Chromium real está bloqueada por la política del entorno; no se ha desactivado esa política.
- La suite global no se pudo recolectar completamente porque falta `mcp==1.30.0`; además falta `mss==10.2.0`. El entorno no tiene DNS/conectividad para instalar las dependencias fijadas.
- La carpeta `docs/` que esperan algunas pruebas heredadas no estaba en el ZIP de entrada. No se ha inventado ni sustituido documentación original para forzar esos tests.
- La fase 3 documentaba 34 fallos heredados. No se afirma que estén resueltos ni que la suite completa esté verde.
- La instalación de dependencias requiere red dentro del contenedor (`bridge`); esta entrega no implementa una política de salida por dominio. No debe describirse como aislamiento de red total.
- La ocultación cubre almacenes de credenciales conocidos y existentes al iniciar la ejecución; no es un sistema DLP universal ni identifica secretos arbitrarios dentro de archivos con nombres ordinarios.
- La verificación de informes comprueba que las cifras/unidades de una línea aparecen en el texto de una fuente citada; no demuestra que la fuente respalde semánticamente la interpretación completa ni comprueba todas las afirmaciones no numéricas.
- El navegador controlado continúa orientado a una página/pestaña activa; los flujos complejos con iframes, múltiples pestañas, cargas de archivos o descargas del navegador no están completamente implementados.

## Conclusión

La versión 10.1.4 consolida y endurece la base funcional disponible, con 405 pruebas focalizadas superadas. Es una mejora del proyecto, no una certificación de la aplicación Windows ni una validación de producción. Las partes que requieren Windows, un motor de contenedores real y las dependencias ausentes siguen pendientes de validación en sus entornos correspondientes.
