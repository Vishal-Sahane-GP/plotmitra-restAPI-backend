"""Uploaded files on the server's disk (settings.UPLOAD_DIR, the same folder FastAPI used)"""
import logging
import shutil
import uuid
from pathlib import Path, PureWindowsPath

from django.conf import settings

from common.exceptions import ApiError

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = (".pdf", ".dwg", ".dxf", ".cad")
MAX_SIZE = 50 * 1024 * 1024


def base_name(path: str) -> str:
    """File name without any folder; understands both / and \\ """
    return PureWindowsPath(path).name


def extension(name: str) -> str:
    return Path(name).suffix.lower()


def check_size(file) -> None:
    if file.size > MAX_SIZE:
        raise ApiError(400, f"File '{file.name}' too large (max 50MB)")


def save(file, mobile: str) -> Path:
    """Stores it as <mobile>_<6 characters>_<original name>"""
    name = base_name(file.name)
    # Long names are shortened so the path fits its database column; the extension stays
    name = name[: 150 - len(extension(name))] + extension(name) if len(name) > 150 else name
    settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    path = settings.UPLOAD_DIR / f"{mobile}_{uuid.uuid4().hex[:6]}_{name}"
    try:
        with open(path, "xb") as out:
            shutil.copyfileobj(file, out)
    except OSError:
        logger.exception("Upload could not be saved")
        raise ApiError(500, f"File '{file.name}' could not be saved. Please try again in a few minutes.")
    return path


def stored_file(recorded_path: str) -> Path | None:
    """The file on this server; only its name is used, so moving the folder keeps old rows working"""
    path = settings.UPLOAD_DIR / base_name(recorded_path)
    return path if path.is_file() else None
