"""Text extraction from uploaded documents, and chunking for embedding."""

import io
import re

SUPPORTED_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class ExtractionError(Exception):
    pass


def file_extension(filename: str) -> str:
    dot = filename.rfind(".")
    return filename[dot:].lower() if dot != -1 else ""


def extract_text(filename: str, data: bytes) -> str:
    ext = file_extension(filename)
    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
        elif ext == ".docx":
            from docx import Document

            doc = Document(io.BytesIO(data))
            parts = [p.text for p in doc.paragraphs]
            for table in doc.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text for cell in row.cells))
            text = "\n".join(parts)
        elif ext in (".txt", ".md"):
            text = data.decode("utf-8", errors="replace")
        else:
            raise ExtractionError(f"Unsupported file type '{ext or filename}'.")
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(f"Could not read the file ({type(exc).__name__}).") from exc
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise ExtractionError("No text found in the file (scanned PDFs are not supported).")
    return text


def chunk_text(text: str, *, size: int = 1200, overlap: int = 200) -> list[str]:
    """Paragraph-aware chunks of about `size` characters with `overlap` characters of context."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    # Pieces leave room for the overlap carried into the next chunk, so no chunk exceeds `size`.
    limit = max(size - overlap - 2, size // 2)
    pieces: list[str] = []
    for p in paragraphs:
        while len(p) > limit:  # split very long paragraphs on sentence/space boundaries
            cut = max(p.rfind(". ", 0, limit), p.rfind(" ", 0, limit))
            cut = cut + 1 if cut > limit // 2 else limit
            pieces.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            pieces.append(p)

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + len(piece) + 2 > size:
            chunks.append(current)
            tail = current[-overlap:]
            space = tail.find(" ")
            current = (tail[space + 1 :] if space != -1 else tail) + "\n\n" + piece
        else:
            current = f"{current}\n\n{piece}" if current else piece
    if current:
        chunks.append(current)
    return chunks
