# Freefall — actualización visual de Windows (base 10.1.5)

Esta entrega actualiza la presentación de escritorio sin cambiar el protocolo del agente ni la lógica de automatización.

## Cambios

- Ventana principal reorganizada en una composición oscura de escritorio: navegación lateral, conversación, compositor de instrucciones, estado del sistema y acciones rápidas.
- Jerarquía tipográfica, superficies, bordes, espaciado y colores unificados.
- Indicador de estado vinculado al estado real del agente (`Iniciando`, `Preparado`, `Trabajando`, `Error`, `Detenido`).
- Cápsula flotante rediseñada con esfera luminosa, estado, último mensaje, campo de instrucciones y accesos para detener, abrir el centro de control o reducir a esfera.
- Conservados los controles de voz, F9, Ctrl+Alt+Q, historial, actividad, deshacer y el interruptor de control.

## Archivos modificados

- `clients/windows/packaging/Freefall.cs`
- `clients/windows/packaging/Ui.cs`
- `clients/windows/packaging/Capsule.cs`

No se han modificado el agente Python, el cliente Rust, proveedores, permisos, política de riesgo, almacenamiento ni el workflow de compilación.

## Versión y compilación

Se conserva la versión interna `10.1.5` que ya declara el proyecto. El nombre de esta entrega identifica el rediseño visual, pero no se ha cambiado parcialmente la versión del producto porque eso exigiría alinear también manifiestos, protocolo y archivos de bloqueo.

Para crear el MSI, sube el contenido de `Freefall/` al repositorio y ejecuta el workflow existente **Actions → windows-msi → Run workflow**. El workflow compila el cliente, ejecuta las pruebas y genera el MSI como artefacto `freefall-msi` solo si todos los pasos obligatorios terminan correctamente.

## Verificación realizada en este entorno

- `python -m compileall -q src/freefall`: correcto.
- `tests/test_windows_msi_python.py` y `tests/test_windows_msi_installer.py`: 23 pruebas superadas y 1 omitida; se excluyó una prueba que requiere el paquete `mcp`, no instalado en este entorno.
- No se ha compilado `Freefall.exe` ni el MSI aquí: este entorno no dispone del compilador .NET de Windows ni de WiX. La compilación e instalación reales quedan para el workflow de Windows.
