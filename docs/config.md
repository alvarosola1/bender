# Configuración de Bender

Toda la configuración vive en un esquema único: `app/config_schema.py`
(definición tipada, defaults, rangos/enums, descripción en español y flag
`secret`) y se carga con precedencia en `app/config_loader.py`.

## Precedencia

De menor a mayor prioridad:

1. **Defaults** del esquema.
2. **Archivo de configuración** JSON o YAML (`BENDER_CONFIG_FILE` si está
   definido; si no, `config.json`/`config.yaml`/`config.yml` en el directorio
   actual o en `DATA_DIR`).
3. **Variables de entorno**.
4. **Overrides de la UI**, persistidos en la tabla `settings` de SQLite
   (clave = nombre de la variable de entorno).

Un valor inválido en un nivel se ignora y se usa el siguiente nivel: la
aplicación no falla al arrancar por una variable mal formada.

## API

Con sesión válida:

- `GET /config` — devuelve el esquema completo con el valor efectivo de cada
  clave, su origen (`default`, `file`, `env` o `ui`), si es secreto y si
  requiere reinicio. Los secretos se devuelven como `***` (o `""` si no están
  definidos).
- `PUT /config` — acepta `{"values": {"CLAVE": valor, ...}}` (o un objeto
  plano con las claves). Valida todos los valores antes de guardar; si hay
  errores devuelve `400` con la lista por campo y no guarda nada. Los
  cambios se aplican en caliente (se leen de SQLite en cada llamada a
  `get_settings()`), excepto las marcadas con `requires_restart: true`
  (p. ej. `PORT`, `DATA_DIR`).

## Inventario

Ver `app/config_schema.py` para la tabla completa y actualizada.
