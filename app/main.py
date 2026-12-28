import os
from fastapi import FastAPI
from .config import get_settings
app = FastAPI(title='Bender')
# Nota: este fichero fue reemplazado por la versión completa local; el endpoint /api/mcp-info devuelve transport, port, url, token_set y stdio_command.
