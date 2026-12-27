# Freefall — revisión técnica de fase 3.1

Esta revisión parte de `Freefall-Windows-agente-fase3.zip`. El ZIP original no se modifica.

## Cambios realizados

1. **Privacidad del navegador:** los valores de campos sensibles o de identificación personal (contraseña, tarjeta, IBAN, correo, teléfono, dirección, documento, etc.) se ocultan antes de incluir la captura estructurada de la página en el contexto del agente. Los valores con números de tarjeta o secretos también se ocultan aunque el campo no esté bien etiquetado.
2. **Protección al enviar formularios:** el navegador inspecciona los campos del formulario asociado al botón de envío. Un formulario con campos de contraseña, tarjeta o datos bancarios se bloquea, aunque el botón solo diga «Enviar».
3. **Compatibilidad con formularios web modernos:** al rellenar campos se usa el setter nativo del elemento y se emiten los eventos `input` y `change`, mejorando la compatibilidad con frameworks que controlan los campos.
4. **Planes:** al cambiar el objetivo, los pasos completados de otro objetivo no se reutilizan como si ya estuvieran hechos. También se limpian las fuentes anteriores.
5. **URLs:** se rechazan direcciones HTTP(S) que incorporen usuario o contraseña en la propia URL.
6. **Diagnóstico del navegador:** los errores de navegación conservan el código real de Chromium, en lugar de ocultarlo detrás de un mensaje genérico.
7. **Pruebas:** se añadieron pruebas para los cambios anteriores. La prueba de navegador real reconoce y omite únicamente el caso de bloqueo explícito por política empresarial (`ERR_BLOCKED_BY_ADMINISTRATOR`); no desactiva ni modifica esa política.

## Validación ejecutada en este entorno

- `python -m compileall -q src/freefall tests/test_phase3.py`: correcto.
- Suite focalizada: **404 pasadas, 1 omitida, 12,15 s**.
- La prueba omitida es la navegación real con Chromium. El navegador del entorno tiene una política administrada `URLBlocklist: ["*"]`, que bloquea cualquier URL, incluida la página local de prueba. La protección no se ha desactivado.
- La suite completa no se pudo recoger: falta la dependencia fijada `mcp==1.30.0`. Se intentó instalar, pero este entorno no tiene resolución DNS ni acceso a PyPI. Los errores de importación no son fallos de ejecución de los tests.

## No validado

- Ejecución real con Docker/Podman.
- Control nativo del escritorio en Windows.
- Compilación C#/Rust y MSI.
- Suite completa de aproximadamente 9.300 pruebas.
- Navegación real en un Windows sin políticas empresariales restrictivas.

No se afirma que esos puntos estén probados. Esta entrega es una revisión y corrección de la fase 3, no una certificación de Freefall universal ni una compilación Windows verificada.
