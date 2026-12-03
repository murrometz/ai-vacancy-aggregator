import io
import uuid
import zipfile

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from kreuzberg import KreuzbergError, detect_mime_type, extract_bytes
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from kreuzberg import (
    KreuzbergError,
    ExtractionConfig,
    OcrConfig,
    detect_mime_type,
    extract_bytes,
)

from src.services.auth import get_current_user
from src.db import get_db
from src.models import CoverLetterTemplate, Resume, User

router = APIRouter(prefix="/api/resume", tags=["resume"])

MAX_FILE_SIZE = 5 * 1024 * 1024  # 5 МБ
MAX_UNCOMPRESSED = 20 * 1024 * 1024  # суммарный размер docx после распаковки
MAX_TEXT_LENGTH = 50000

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ALLOWED_MIMES = {"application/pdf", DOCX_MIME, "application/msword", "text/plain"}
# OCR: русский + английский. Конфиг задаётся один раз на уровне модуля;
# для born-digital документов (PDF с текстовым слоем, docx, doc) OCR не
# запускается — конфиг вступает в силу только там, где он реально нужен.
OCR_CONFIG = ExtractionConfig(
    ocr=OcrConfig(backend="tesseract", language="rus+eng"),
)

def _valid_docx(data: bytes) -> bool:
    """Структурная проверка docx: валидный zip с обязательными членами OOXML.

    Заодно защита от zip bomb: проверяем размер после распаковки, а не
    только размер сжатого файла. Никаких перечней разрешённых членов —
    формат может меняться, ломаться от этого ничего не должно.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names or "[Content_Types].xml" not in names:
                return False
            return sum(info.file_size for info in zf.infolist()) <= MAX_UNCOMPRESSED
    except (zipfile.BadZipFile, RuntimeError):
        return False



def sniff_mime(data: bytes) -> str:
    """MIME по содержимому файла (file signature), не по имени.

    Нюансы: docx — это zip, детектор может отдать application/zip;
    обычный текст размечается разнообразно (text/x-python, text/html...),
    для резюме любой text/ — это txt.
    """
    mime = detect_mime_type(data)
    if mime in ("application/zip", DOCX_MIME):
        return DOCX_MIME if _valid_docx(data) else ""
    if mime == "application/x-ole-storage":
        # CDF-контейнер: Word (.doc) / Excel (.xls) / PowerPoint (.ppt).
        # Различить точно можно только по CLSID внутри потока, для резюме
        # считаем doc-веткой — парсер вернёт пусто, отсечётся проверкой длины
        return "application/msword"
    if mime.startswith("text/"):
        return "text/plain"
    return mime


async def extract_text(data: bytes, mime: str) -> str:
    if mime == "text/plain":
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("cp1251", errors="ignore")
    try:
        result = await extract_bytes(data, mime, config=OCR_CONFIG)
        return result.content
    except KreuzbergError:
        # не смогли распарсить — fail-open: файл не роняет пайплайн,
        # отсечётся проверкой на минимальную длину текста
        return ""


@router.post("/upload")
async def upload_resume(
        file: UploadFile = File(...),
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    data = await file.read()
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Файл пустой")
    if len(data) > MAX_FILE_SIZE:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Файл больше 5 МБ")

    mime = sniff_mime(data)
    if mime not in ALLOWED_MIMES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Поддерживаются PDF, DOCX, DOC и TXT — тип проверяется по содержимому файла",
        )

    text = await extract_text(data, mime)
    if len(text.strip()) < 100:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Не удалось извлечь текст из файла — возможно, это скан без текстового слоя",
        )

    filename = file.filename or "Резюме"
    resume = (await db.execute(
        select(Resume).where(Resume.user_id == user.id)
    )).scalar_one_or_none()
    if resume:
        resume.title = filename
        resume.content = text[:MAX_TEXT_LENGTH]
    else:
        resume = Resume(user_id=user.id, title=filename, content=text[:MAX_TEXT_LENGTH])
        db.add(resume)
    await db.commit()

    return {
        "id": resume.id,
        "chars": len(resume.content),
        "preview": resume.content[:200],
    }


@router.get("/current")
async def get_current_resume(
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    resume = (await db.execute(
        select(Resume).where(Resume.user_id == user.id)
    )).scalar_one_or_none()
    if not resume:
        return {"id": None, "chars": 0, "preview": "", "content": ""}
    return {"id": resume.id, "chars": len(resume.content), "preview": resume.content[:200], "content": resume.content}


# --- CRUD резюме (страница «Настройки») ---

class ResumeIn(BaseModel):
    title: str
    content: str


class ResumeOut(ResumeIn):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


@router.get("", response_model=list[ResumeOut])
async def list_resumes(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Resume).where(Resume.user_id == user.id).order_by(Resume.created_at))
    return result.scalars().all()


@router.post("", response_model=ResumeOut)
async def create_resume(body: ResumeIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    resume = Resume(user_id=user.id, title=body.title, content=body.content[:MAX_TEXT_LENGTH])
    db.add(resume)
    await db.commit()
    await db.refresh(resume)
    return resume


@router.get("/{resume_id}", response_model=ResumeOut)
async def get_resume(resume_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    resume = await db.scalar(select(Resume).where(Resume.id == resume_id, Resume.user_id == user.id))
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found")
    return resume


# --- шаблоны сопроводительных писем ---

router_cover = APIRouter(prefix="/api/cover-letters", tags=["cover-letters"])


class CoverLetterIn(BaseModel):
    title: str
    template_text: str
    auto_adapt: bool = False


class CoverLetterUpdate(BaseModel):
    title: str | None = None
    template_text: str | None = None
    auto_adapt: bool | None = None


class CoverLetterOut(CoverLetterIn):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


@router_cover.get("", response_model=list[CoverLetterOut])
async def list_templates(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(CoverLetterTemplate).where(CoverLetterTemplate.user_id == user.id).order_by(CoverLetterTemplate.id)
    )
    return result.scalars().all()


@router_cover.post("", response_model=CoverLetterOut)
async def create_template(body: CoverLetterIn, user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    tpl = CoverLetterTemplate(user_id=user.id, **body.model_dump())
    db.add(tpl)
    await db.commit()
    await db.refresh(tpl)
    return tpl


@router_cover.patch("/{template_id}", response_model=CoverLetterOut)
async def update_template(
        template_id: uuid.UUID,
        body: CoverLetterUpdate,
        user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
):
    tpl = await db.scalar(
        select(CoverLetterTemplate).where(CoverLetterTemplate.id == template_id, CoverLetterTemplate.user_id == user.id)
    )
    if not tpl:
        raise HTTPException(status_code=404, detail="Cover letter template not found")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(tpl, field, value)
    await db.commit()
    await db.refresh(tpl)
    return tpl


@router_cover.delete("/{template_id}")
async def delete_template(template_id: uuid.UUID, user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    tpl = await db.scalar(
        select(CoverLetterTemplate).where(CoverLetterTemplate.id == template_id, CoverLetterTemplate.user_id == user.id)
    )
    if not tpl:
        raise HTTPException(status_code=404, detail="Cover letter template not found")
    await db.delete(tpl)
    await db.commit()
    return {"ok": True}
