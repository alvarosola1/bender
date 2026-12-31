"""Esquema único de configuración de Bender."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ConfigField:
    key: str
    field: str
    type: str
    default: object
    description: str
    group: str
    secret: bool = False
    requires_restart: bool = False
    enum: tuple[str, ...] | None = None
    min_value: float | None = None
    max_value: float | None = None
    max_length: int | None = None
    allow_empty: bool = False

SCHEMA: tuple[ConfigField, ...] = (
    ConfigField("ADMIN_USER", "admin_user", "string", "", "Usuario de acceso a la interfaz.", "acceso", max_length=64),
    ConfigField("ADMIN_PASSWORD", "admin_password", "string", "", "Contraseña de acceso a la interfaz.", "acceso", secret=True, max_length=256),
    ConfigField("BOT_DISPLAY_NAME", "bot_display_name", "string", "Bender", "Nombre que usa el bot al unirse a una reunión.", "bot", max_length=64),
    ConfigField("BOT_AVATAR_PATH", "bot_avatar_path", "path", "", "Ruta opcional de un avatar personalizado.", "bot", requires_restart=True, allow_empty=True),
    ConfigField("DATA_DIR", "data_dir", "path", "/data", "Directorio de datos persistente de Bender.", "sistema", requires_restart=True),
    ConfigField("PORT", "port", "int", 8000, "Puerto HTTP de la aplicación web.", "sistema", requires_restart=True, min_value=1, max_value=65535),
    ConfigField("TZ", "tz", "string", "Europe/Madrid", "Zona horaria usada para las marcas de tiempo.", "sistema", max_length=64),
    ConfigField("WHISPER_URL", "whisper_url", "url", "", "URL base del servicio Whisper remoto.", "transcripcion", max_length=512, allow_empty=True),
    ConfigField("WHISPER_MODEL", "whisper_model", "string", "", "Modelo de Whisper a utilizar.", "transcripcion", max_length=128, allow_empty=True),
    ConfigField("WHISPER_API_KEY", "whisper_api_key", "string", "", "Clave de API del servicio Whisper.", "transcripcion", secret=True, max_length=512, allow_empty=True),
    ConfigField("WHISPER_LANGUAGE", "whisper_language", "string", "auto", "Idioma forzado para la transcripción ('auto' detecta).", "transcripcion", max_length=16),
    ConfigField("WHISPER_CHUNK_SECONDS", "whisper_chunk_seconds", "int", 1500, "Tamaño máximo en segundos de los fragmentos enviados a Whisper.", "transcripcion", min_value=30, max_value=3600),
    ConfigField("STT_BACKEND", "stt_backend", "enum", "whisper", "Backend de transcripción: 'whisper' (servidor remoto OpenAI-compatible) o 'tinyasr' (embebido en el contenedor, sin red).", "transcripcion", enum=("whisper", "tinyasr")),
    ConfigField("TINYASR_CLI", "tinyasr_cli", "path", "/opt/bender/bin/tinyasr_cli", "Ruta del ejecutable tinyasr_cli (wrapper de la C API de TinyASR).", "transcripcion", max_length=512, allow_empty=True),
    ConfigField("TINYASR_MODELS_DIR", "tinyasr_models_dir", "path", "/opt/bender/models", "Directorio con los modelos TinyASR (*.tzf + silero_vad.onnx).", "transcripcion", max_length=512, allow_empty=True),
    ConfigField("TINYASR_LANGUAGE", "tinyasr_language", "string", "es", "Idioma que transcribe TinyASR (código del pack; tinyasr no autodetecta idioma).", "transcripcion", max_length=16),
    ConfigField("TINYASR_BEAM", "tinyasr_beam", "int", 4, "Beam width de TinyASR (1 = greedy, más rápido; 4 = precisión por defecto).", "transcripcion", min_value=1, max_value=16),
    ConfigField("TINYASR_THREADS", "tinyasr_threads", "int", 0, "Hilos de TinyASR (0 = los que decida la librería).", "transcripcion", min_value=0, max_value=16),
    ConfigField("TINYASR_PARA", "tinyasr_para", "bool", True, "Activa tinypar (puntuación y saltos de párrafo) en TinyASR.", "transcripcion"),
    ConfigField("TINYASR_TIMEOUT_SECONDS", "tinyasr_timeout_seconds", "int", 1800, "Timeout por fragmento de TinyASR, en segundos.", "transcripcion", min_value=60, max_value=14400),
    ConfigField("LLM_BASE_URL", "llm_base_url", "url", "", "URL base del servicio de lenguaje compatible con OpenAI.", "resumen", max_length=512, allow_empty=True),
    ConfigField("LLM_MODEL", "llm_model", "string", "", "Modelo de lenguaje usado para los resúmenes.", "resumen", max_length=128, allow_empty=True),
    ConfigField("LLM_API_KEY", "llm_api_key", "string", "", "Clave de API del servicio de lenguaje.", "resumen", secret=True, max_length=512, allow_empty=True),
    ConfigField("LLM_TEMPERATURE", "llm_temperature", "float", 0.2, "Temperatura de generación del resumen.", "resumen", min_value=0.0, max_value=2.0),
    ConfigField("LLM_MAX_TOKENS", "llm_max_tokens", "int", 1024, "Máximo de tokens permitidos en la respuesta del resumen.", "resumen", min_value=1, max_value=100000),
    ConfigField("AUDIO_RETENTION_DAYS", "audio_retention_days", "int", 7, "Días de retención del audio y las transcripciones crudas.", "retencion", min_value=1, max_value=365),
    ConfigField("MEET_ENABLED", "meet_enabled", "bool", True, "Permite o impide unirse a reuniones de Google Meet.", "reuniones"),
    ConfigField("TEAMS_ENABLED", "teams_enabled", "bool", True, "Permite o impide unirse a reuniones de Microsoft Teams.", "reuniones"),
    ConfigField("DEFAULT_PROVIDER", "default_provider", "enum", "meet", "Proveedor por defecto de reuniones.", "reuniones", enum=("meet", "teams")),
    ConfigField("MAX_MEETING_MINUTES", "max_meeting_minutes", "int", 240, "Duración máxima admitida para una reunión en minutos.", "reuniones", min_value=1, max_value=1440),
    ConfigField("MCP_SERVER_TRANSPORT", "mcp_transport", "enum", "stdio", "Transporte del servidor MCP.", "mcp", requires_restart=True, enum=("stdio", "http")),
    ConfigField("MCP_PORT", "mcp_port", "int", 8001, "Puerto del servidor MCP en transporte HTTP.", "mcp", requires_restart=True, min_value=1, max_value=65535),
    ConfigField("MCP_AUTH_TOKEN", "mcp_auth_token", "string", "", "Token de autenticación del servidor MCP.", "mcp", secret=True, requires_restart=True, max_length=256, allow_empty=True),
    ConfigField("MCP_HOST", "mcp_host", "string", "localhost", "Host usado para construir la URL pública del servidor MCP.", "mcp", requires_restart=True, max_length=256),
    ConfigField("RECORD_CHUNK_SECONDS", "record_chunk_seconds", "int", 60, "Duración en segundos de los tramos de grabación.", "grabacion", min_value=5, max_value=600),
    ConfigField("ENTRY_DELAY_SECONDS", "entry_delay_seconds", "int", 2, "Espera en segundos antes y después de localizar el campo de nombre al entrar.", "grabacion", min_value=0, max_value=10),
    ConfigField("END_CHECK_TIMEOUT_SECONDS", "end_check_timeout_seconds", "int", 30, "Segundos de tolerancia a fallos transitorios al comprobar el fin de la llamada antes de dar la reunión por terminada.", "grabacion", min_value=1, max_value=120),
    ConfigField("END_POLL_SECONDS", "end_poll_seconds", "int", 5, "Intervalo en segundos de comprobación del fin de la llamada.", "grabacion", min_value=1, max_value=30),
    ConfigField("AUDIO_SINK", "audio_sink", "string", "bender_sink.monitor", "Fuente de audio PulseAudio usada para la grabación.", "grabacion", max_length=256, requires_restart=True),
    ConfigField("MAX_AVATAR_BYTES", "max_avatar_bytes", "int", 1048576, "Tamaño máximo admitido para la subida de avatar en bytes.", "acceso", min_value=1, max_value=10000000),
    ConfigField("MIN_PASSWORD_LENGTH", "min_password_length", "int", 6, "Longitud mínima de la contraseña.", "acceso", min_value=1, max_value=64),
    ConfigField("BENDER_CONFIG_FILE", "bender_config_file", "path", "", "Ruta opcional a un archivo JSON/YAML de configuración.", "sistema", requires_restart=True, allow_empty=True),
)
FIELDS_BY_KEY: dict[str, ConfigField] = {f.key: f for f in SCHEMA}
