# Freefall Windows — estado de la entrega

La entrega más reciente es **Freefall 10.1.4**, una consolidación técnica del proyecto existente.

- Informe de cambios, pruebas y limitaciones: [`INFORME_FASE3_1.md`](INFORME_FASE3_1.md).
- Se conserva la interfaz existente. No se ha añadido voz ni se ha realizado un rediseño visual.
- Las pruebas focalizadas ejecutadas en el entorno de desarrollo: **405 pasadas, 0 fallidas, 1 omitida y 1 excluida**.
- No se ha podido validar Windows, Docker/Podman real, Chromium real ni compilar el MSI en este entorno.
- La suite global no se ha validado por dependencias ausentes y por la carpeta `docs/` ausente en el ZIP de entrada.

No tratar esta entrega como un MSI validado ni como una versión de producción para Windows.
