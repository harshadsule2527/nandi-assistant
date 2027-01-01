"""Read one approved local file. Never open attachments, follow links or expand an archive to disk."""

from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import unicodedata
from xml.etree import ElementTree
from zipfile import ZipFile

from ..redact import has_secret, redact
from . import document_ocr


MAX_BYTES = 8 * 1024 * 1024
MAX_TEXT = 500_000
EXTENSIONS = {".txt", ".md", ".rst", ".pdf", ".docx", ".csv", ".json", ".toml", ".py", ".js", ".ts",
              *document_ocr.IMAGE_TYPES}
_CHANGED = "File missing or changed. Approve the current file again with 'index document' and its filename."


class DocumentError(Exception):
    """Only fixed, safe messages may be presented to users."""


def figures(text):
    """Keep signs, currency and percent symbols attached when checking a generated quote."""
    return {re.sub(r"\s+", "", token).replace("\N{MINUS SIGN}", "-") for token in re.findall(
        r"(?:[+\-\N{MINUS SIGN}]\s*)?(?:[$£€₹]\s*)?\d+(?:[.:,]\d+)*(?:\s*%)?", text)}


def _plain(info):
    return not (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) &
                (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE))


def _identity(info):
    if not _plain(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise DocumentError("Use a regular local file without links or cloud placeholders.")
    if not 0 < info.st_size <= MAX_BYTES:
        raise DocumentError("Use a nonempty file up to 8 MiB.")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def inspect_file(root: Path, name: str):
    """Inspect metadata before consent. Reject drive names, streams, links and traversal."""
    win = PureWindowsPath(name)
    if (len(name) > 160 or not name.isprintable() or name.startswith(".") or win.name != name
            or any(c in name for c in '/\\:*?"<>|') or win.is_reserved()
            or win.suffix.lower() not in EXTENSIONS or has_secret(name)):
        raise DocumentError("Give just a supported filename from data/documents, such as notes.md or guide.pdf.")
    if str(root).replace("\\", "/").startswith("//"):
        raise DocumentError("The document folder must be local.")
    try:
        for parent in (root.parent, root):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or not _plain(info):
                raise DocumentError("The document folder must be a regular local directory.")
        return _identity((root / name).lstat())
    except OSError:
        raise DocumentError(_CHANGED) from None


def read_file(root: Path, name: str, record):
    expected = record["identity"]
    if inspect_file(root, name) != expected:
        raise DocumentError(_CHANGED)
    try:
        with (root / name).open("rb") as source:
            # On Windows fstat can report change time where lstat reports creation time.
            # Compare that fifth field on the path only, before and after reading.
            if _identity(os.fstat(source.fileno()))[:4] != expected[:4]:
                raise DocumentError(_CHANGED)
            data = source.read(MAX_BYTES + 1)
        if len(data) != expected[2] or inspect_file(root, name) != expected:
            raise DocumentError(_CHANGED)
    except OSError:
        raise DocumentError(_CHANGED) from None
    digest = hashlib.sha256(data).hexdigest()
    if record.get("digest", digest) != digest:
        raise DocumentError(_CHANGED)
    return data, digest


def _word(data):
    with ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > MAX_BYTES or info.flag_bits & 1:
            raise DocumentError("The Word document is encrypted or too large.")
        xml = archive.read(info).decode("utf-8-sig")
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml or "\0" in xml:
        raise DocumentError("Unsupported Word document structure.")
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    tree = ElementTree.fromstring(xml)
    for i, p in enumerate(tree.iter(ns + "p"), 1):
        yield f"paragraph {i}", "".join((node.text or "") if node.tag == ns + "t" else " "
                                        for node in p.iter() if node.tag in {ns + "t", ns + "tab", ns + "br"})


def _pdf(data, ocr, notices):
    try:
        from pypdf import PdfReader
    except ImportError:
        raise DocumentError("PDF support requires the local documents extra.") from None
    pdf = PdfReader(io.BytesIO(data), strict=True)
    if pdf.is_encrypted:
        raise DocumentError("Encrypted PDFs cannot be indexed.")
    if len(pdf.pages) > 100:
        raise DocumentError("Choose a PDF with at most 100 pages.")
    native = {}
    scans = []
    size = 0
    for i, page in enumerate(pdf.pages, 1):
        text = page.extract_text() or ""
        size += len(text)
        if size > MAX_TEXT:
            raise DocumentError("Use a shorter document of up to 500,000 characters.")
        if text.strip():
            native[i] = text
        elif ocr and "/Contents" in page:
            scans.append(i)
    recognized = {}
    if scans:
        try:
            recognized = document_ocr.recognize(data, tuple(scans))
        except document_ocr.OcrError as exc:
            if not native:
                raise
            notices.append(f"Skipped scanned pages. {exc}")
        if recognized and any(not any(line.strip() for line in lines) for lines in recognized.values()):
            notices.append("OCR found no text on one or more pages.")
    for i in range(1, len(pdf.pages) + 1):
        if i in native:
            yield f"page {i}", native[i]
        else:
            for j, line in enumerate(recognized.get(i, ()), 1):
                yield f"page {i}, OCR line {j}", line


def passages(name, data, *, ocr=False, notices=None):
    """Build bounded, redacted passages tied to an original page, paragraph or line."""
    ext = Path(name).suffix.lower()
    try:
        if ext == ".pdf":
            units = _pdf(data, ocr, notices if notices is not None else [])
        elif ext in document_ocr.IMAGE_TYPES:
            if not ocr:
                raise DocumentError("Reindex the image to approve local OCR.")
            if not data.startswith(document_ocr.IMAGE_TYPES[ext]):
                raise DocumentError("The image format does not match its filename.")
            lines = document_ocr.recognize(data)[0]
            units = ((f"OCR line {i}", line) for i, line in enumerate(lines, 1))
        elif ext == ".docx":
            units = _word(data)
        else:
            text = data.decode("utf-8-sig")
            if "\0" in text:
                raise DocumentError("Use a UTF-8 text file.")
            if len(text) > MAX_TEXT:
                raise DocumentError("Use a shorter document of up to 500,000 characters.")
            units = ((f"line {i}", line) for i, line in enumerate(text.splitlines(), 1))
        size = 0
        result = []
        for location, raw in units:
            size += len(raw)
            if size > MAX_TEXT:
                raise DocumentError("Use a shorter document of up to 500,000 characters.")
            text = " ".join(unicodedata.normalize("NFC", raw).split())
            if not text:
                continue
            if "PRIVATE KEY-----" in text:
                raise DocumentError("Remove private key material before indexing.")
            text = redact(text)
            while text:
                if len(result) >= 10_000:
                    raise DocumentError("Choose a document with fewer passages.")
                end = len(text)
                if end > 420:
                    end = text.rfind(". ", 200, 420) + 1 or text.rfind(" ", 200, 420)
                    if end < 1:
                        end = 420
                result.append((location, text[:end]))
                text = text[end:].lstrip()
        if not result:
            if ocr:
                raise DocumentError("OCR found no readable text. Try a clearer scan in an installed language.")
            raise DocumentError("No readable text. Scanned pages need offline OCR before indexing.")
        return result
    except document_ocr.OcrError as exc:
        raise DocumentError(str(exc)) from None
    except DocumentError:
        raise
    except Exception:
        # Parser errors can contain document contents.
        raise DocumentError("I couldn't read that file. Check its format and try an unencrypted copy.") from None


_STOP = set("a an the what when how where which who why is are was were be been on at to from by for in of with "
            "i my me we you your do did does can could should would will it this that these and or as about "
            "tell give show find please document documents plan step goal".split())


def _terms(text):
    # Preserve vowel signs and combining marks in Hindi rather than matching isolated consonants.
    tokens = re.findall(r"(?:[^\W_]|[\u0900-\u0963])+",
                        unicodedata.normalize("NFKC", text).casefold())
    return {w for w in tokens if w not in _STOP and (len(w) > 1 or w.isdigit())}


def rank(query, sources, limit=3, *, semantic=None):
    """Prefer complete keyword coverage, then strong BGE matches, then partial keywords."""
    terms = _terms(query)
    if not terms:
        return []
    semantic = semantic or {}
    numbers = {w for w in terms if w.isdigit()}
    hits = []
    for name, units in sources:
        for location, text in units:
            common = terms & _terms(text)
            similarity = semantic.get(text, 0.0)
            # Unrelated BGE-small-en passages can score around 0.60. Don't infer
            # a missing numeric identifier from a similar topic.
            related = similarity >= 0.67 and numbers <= common
            if not common and not related:
                continue
            phrase = query.casefold() in text.casefold()
            score = (common == terms, phrase, related, similarity if related else 0,
                     len(common), -len(text))
            hits.append((score, (name, location, text)))
    hits.sort(key=lambda item: item[0], reverse=True)
    selected = []
    seen = set()
    for _, hit in hits:
        if hit[2] in seen:
            continue
        seen.add(hit[2])
        selected.append(hit)
        if len(selected) == limit:
            break
    return selected
