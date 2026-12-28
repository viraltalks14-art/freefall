# Freefall — rediseño visual de Windows (base 10.1.5)

## Alcance

Esta entrega cambia la presentación de la aplicación Windows. Parte del ZIP original `Freefall-Windows-10_1_6` y conserva el código Python del agente, el protocolo y las pruebas de esa base. No incorpora las modificaciones experimentales de lógica que aparecieron en el ZIP de rediseño anterior.

## Interfaz

- Ventana principal de 1120 × 720 con navegación lateral y paneles para conversación, instrucciones, estado y acciones rápidas.
- Cápsula flotante independiente, siempre encima de las demás ventanas, con estado real, último mensaje, entrada rápida, detener, abrir el centro de control y reducirse a esfera.
- Esfera con color según el estado y animación solo mientras el agente trabaja.
- Selección de zona de pantalla restaurada mediante el botón «Señalar zona».
- La ventana principal no se mantiene encima de las aplicaciones mientras el agente actúa; la cápsula sigue siendo flotante. Esto evita que el panel principal tape la aplicación que Freefall necesita controlar.

## Funciones conservadas

- Envío de instrucciones por texto.
- Voz y atajo global F9; conversación y respuesta hablada.
- Detención mediante botón y Ctrl+Alt+Q.
- Historial, actividad, deshacer última acción e interruptor de control.
- Marcador visual en pantalla y exclusión de las ventanas de Freefall de las capturas.

No se han añadido paneles funcionales de proyectos, memoria ni configuración avanzada: la base original no expone esas secciones como pantallas independientes. No se muestran como botones ficticios.

## Archivos de código modificados

- `clients/windows/packaging/Freefall.cs`
- `clients/windows/packaging/Ui.cs`
- `clients/windows/packaging/Capsule.cs`

También se incluye este informe. No se modifican Python, Rust, el protocolo, las reglas de riesgo ni las pruebas del agente.

## Versión y compilación

Se conserva la versión interna `10.1.5` que declara la base del proyecto. El nombre del ZIP identifica la entrega visual; no se ha cambiado parcialmente la versión del producto.

## Verificación realizada

- `python -m compileall -q src/freefall tests`: correcto.
- Pruebas de empaquetado estáticas disponibles en este entorno: **23 passed, 1 skipped, 1 deselected**. La prueba omitida por selección importa `mcp`, que no está instalado aquí; la prueba omitida por plataforma requiere `cmd.exe`.
- Auditoría de diferencias: únicamente los tres archivos C# anteriores y este informe difieren del ZIP original.

## Limitaciones pendientes

- No hay compilador C# de Windows, WiX ni runtime Windows en este entorno. Por tanto, `Freefall.exe`, el MSI, el escalado/DPI, los clics y las animaciones **no están compilados ni probados en Windows**.
- La suite Python completa y el workflow `windows-msi` no se han certificado en esta entrega. El run #9 sobre la rama anterior falló en `All Python tests` (223 failed); ese resultado no verifica esta copia UI-only, que restaura la base Python original. Antes de instalarla hay que volver a ejecutar el workflow y revisar su resultado.
