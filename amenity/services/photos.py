"""Photos of amenity spaces: <AMENITY_PHOTO_DIR>/<feature id>/<file name>"""
import re
import shutil
from pathlib import Path

from django.conf import settings

from common.exceptions import ApiError
from documents.services.storage import base_name, check_size, extension

# FastAPI took any file under any name, so an upload could overwrite files anywhere on the server
PHOTO_TYPES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif")


def check(files: list) -> None:
    """Before anything is saved, so a wrong file does not leave a half-finished record"""
    for file in files:
        if extension(file.name) not in PHOTO_TYPES:
            raise ApiError(400, f"Photo '{file.name}' not allowed. Allowed: {', '.join(PHOTO_TYPES)}")
        check_size(file)


def safe_name(name: str) -> str:
    """Only the file's own name, without folders and characters Windows gives a meaning"""
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", base_name(name)).replace(" ", "_")
    return name[-150:]


def save(feature_id: str, files: list) -> list[str]:
    """Returns the paths as they are recorded in the table (uploaded_photos\\12\\a.jpg), unchanged from FastAPI"""
    recorded = []
    for file in files:
        name = safe_name(file.name)
        folder = settings.AMENITY_PHOTO_DIR / feature_id
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / name, "wb") as out:
            shutil.copyfileobj(file, out)
        recorded.append(str(Path("uploaded_photos") / feature_id / name))
    return recorded


def find(relative: str) -> Path | None:
    """The photo, or None when it does not exist or lies outside the photo folder"""
    root = settings.AMENITY_PHOTO_DIR.resolve()
    try:
        path = (root / relative.replace("\\", "/")).resolve()
        return path if path.is_relative_to(root) and path.is_file() else None
    except (OSError, ValueError):
        return None


def recorded_exists(recorded: str) -> bool:
    return find(recorded.replace("\\", "/").split("uploaded_photos/")[-1]) is not None
