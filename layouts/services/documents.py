"""
A RERA project's layout PDFs on disk: settings.LAYOUT_PDF_DIR/<project id>/Layout Approval/<file>.pdf,
e.g. P49500000001/Layout Approval/LAY OUT PLAN.PDF. Only PDFs in that folder are listed or served; the
project's other folders (Building Plan Approval, Registration Certificate) and other files stay hidden.
"""
import re
from pathlib import Path
from urllib.parse import quote

from django.conf import settings

from common.exceptions import ApiError

PROJECT_ID = re.compile(r"P\d{11}")  # MahaRERA registration number, e.g. P52100004822
FOLDER = "Layout Approval"


def layout_dir(project_id: str) -> Path:
    if not PROJECT_ID.fullmatch(project_id):
        raise ApiError(400, "Invalid project id. Expected a RERA registration number like P52100004822.")
    return settings.LAYOUT_PDF_DIR / project_id / FOLDER


def is_pdf(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() == ".pdf"


def file_url(project_id: str, relative: Path) -> str:
    return f"/api/layouts/{project_id}/documents/" + "/".join(quote(part) for part in relative.parts)


def files(project_id: str, folder: Path) -> list[dict]:
    pdfs = sorted((f for f in folder.rglob("*") if is_pdf(f)), key=lambda f: str(f).lower()) if folder.is_dir() else []
    return [{
        "name": f.name,
        "size_bytes": f.stat().st_size,
        "url": file_url(project_id, f.relative_to(folder)),
    } for f in pdfs]


def list_documents(project_id: str) -> dict:
    """The project's layout PDFs; empty when it has none"""
    found = files(project_id, layout_dir(project_id))
    return {"project_id": project_id, "folder": FOLDER, "documents_found": len(found), "files": found}


def documents_of(project_id: str | None) -> list[dict]:
    """The same files for the nearby list; [] for older registration numbers that cannot have a folder"""
    if not project_id or not PROJECT_ID.fullmatch(project_id):
        return []
    return files(project_id, layout_dir(project_id))


def find_document(project_id: str, relative: str) -> Path:
    """The PDF at <project>/Layout Approval/<relative>; never anything outside that folder"""
    folder = layout_dir(project_id).resolve()
    path = (folder / relative).resolve()
    if not path.is_relative_to(folder) or not is_pdf(path):
        raise ApiError(404, "Document not found")
    return path
