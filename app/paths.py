"""Resolución canónica del directorio de datos de Bender.

Todas las aperturas de ``bender.db`` deben pasar por aquí: ninguna
función del código debería construir la ruta con ``Path(...)`` a mano
ni abrir SQLite con una ruta relativa.
"""
import os
from pathlib import Path

DEFAULT_DATA_DIR = "/data"


def resolve_data_dir(raw: str | Path | None = None, *, ensure: bool = False) -> Path:
    """Devuelve la ruta absoluta del directorio de datos.

    Si no se pasa ``raw`` se lee ``DATA_DIR`` y, como alternativa,
    ``BENDER_DATA_DIR``; si ninguna está definida o está vacía se usa
    ``/data``. La ruta se normaliza con ``expanduser().resolve()``.
    Con ``ensure=True`` se crea el directorio (``parents=True``).
    """
    if raw is None:
        raw = os.getenv("DATA_DIR") or os.getenv("BENDER_DATA_DIR")
    if raw is None or not str(raw).strip():
        raw = DEFAULT_DATA_DIR
    resolved = Path(str(raw)).expanduser().resolve()
    if ensure:
        resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def db_path(data_dir: str | Path | None = None) -> Path:
    """Ruta absoluta de ``bender.db``, creando el directorio si falta."""
    return resolve_data_dir(data_dir, ensure=True) / "bender.db"
