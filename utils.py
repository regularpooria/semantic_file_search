from __future__ import annotations

import gc
import os
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, Set, Iterable, Union, Any, Optional
import sqlite3
import sqlite_vec
from tqdm import tqdm
import numpy as np


from docx import Document
import PyPDF2
import pptx
from odf import text as odf_text
from odf import teletype
from odf.opendocument import load as odt_load
from PIL import Image


if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer


AUDIO_EXTENSIONS: Set[str] = {
    ".aac",
    ".aiff",
    ".alac",
    ".amr",
    ".flac",
    ".m4a",
    ".mid",
    ".midi",
    ".mp3",
    ".ogg",
    ".opus",
    ".wav",
    ".wma",
}

IMAGE_EXTENSIONS: Set[str] = {
    ".avif",
    ".bmp",
    ".gif",
    ".heic",
    ".jpeg",
    ".jpg",
    ".png",
    ".raw",
    ".svg",
    ".tif",
    ".tiff",
    ".webp",
}

VIDEO_EXTENSIONS: Set[str] = {
    ".3gp",
    ".avi",
    ".flv",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".mts",
    ".m2ts",
    ".webm",
    ".wmv",
}

DOCUMENT_EXTENSIONS: Set[str] = {
    ".doc",
    ".docx",
    ".epub",
    ".md",
    ".odt",
    ".pdf",
    ".ppt",
    ".pptx",
    ".rtf",
    ".tex",
}
SPECIAL_EXTENSIONS = {".docx", ".pdf", ".pptx", ".odt", ".epub"}


DB_PATH = Path(__file__).with_name("files.db")

# Global model handles requested by the user.
text_model: "SentenceTransformer | None" = None
image_model: "SentenceTransformer | None" = None
database: "sqlite3.Connection | None" = None
cursor: "sqlite3.Cursor | None" = None


def _sentence_transformer_cls() -> "type[SentenceTransformer]":
    try:
        from sentence_transformers import SentenceTransformer as sentence_transformer
    except ImportError as exc:
        raise RuntimeError(
            "sentence-transformers is required. Install it with: pip install sentence-transformers"
        ) from exc
    return sentence_transformer


def load_text_model() -> "SentenceTransformer":
    global text_model
    if text_model is not None:
        return text_model

    sentence_transformer = _sentence_transformer_cls()

    try:
        text_model = sentence_transformer(
            "intfloat/e5-small-v2",
            backend="openvino",
            model_kwargs={
                "file_name": "openvino/openvino_model_qint8_quantized.xml",
                "device": "GPU",
            },
        )
        return text_model
    except Exception:
        text_model = sentence_transformer("intfloat/e5-small-v2")
        return text_model


def load_image_model() -> "SentenceTransformer":
    global image_model
    if image_model is not None:
        return image_model

    sentence_transformer = _sentence_transformer_cls()

    try:
        image_model = sentence_transformer(
            "clip-ViT-B-32",
            backend="openvino",
            model_kwargs={"device": "GPU"},
        )
        return image_model
    except Exception:
        image_model = sentence_transformer("clip-ViT-B-32")
        return image_model


def embed_text(query_text: str) -> Dict[str, np.ndarray]:
    if not isinstance(query_text, str) or not query_text.strip():
        raise ValueError("query_text must be a non-empty string")

    tm = load_text_model()
    im = load_image_model()

    text_vec = tm.encode(
        [f"query: {query_text}"],
        normalize_embeddings=True,
        show_progress_bar=False,
    )[0]
    image_vec = im.encode(
        [query_text],
        normalize_embeddings=True,
        show_progress_bar=False,
    )[0]

    return {
        "text_embedding": np.asarray(text_vec, dtype=np.float32),
        "image_embedding": np.asarray(image_vec, dtype=np.float32),
    }


def _embedding_payload_to_blobs(embedded_text: Any) -> tuple[bytes, bytes]:
    if isinstance(embedded_text, dict):
        text_emb = embedded_text.get("text_embedding")
        image_emb = embedded_text.get("image_embedding")
    elif isinstance(embedded_text, (tuple, list)) and len(embedded_text) == 2:
        text_emb, image_emb = embedded_text
    else:
        raise ValueError(
            "embedded_text must be a dict with text_embedding/image_embedding or a 2-item tuple/list"
        )

    if text_emb is None or image_emb is None:
        raise ValueError("Both text and image embeddings are required")

    text_blob = np.asarray(text_emb, dtype=np.float32).tobytes()
    image_blob = np.asarray(image_emb, dtype=np.float32).tobytes()
    return text_blob, image_blob


def search(embedded_text: Any, k: int, end_result_k: int) -> List[Dict[str, Any]]:
    if k <= 0:
        raise ValueError("k must be > 0")
    if end_result_k <= 0:
        raise ValueError("end_result_k must be > 0")

    text_blob, image_blob = _embedding_payload_to_blobs(embedded_text)

    if not DB_PATH.exists():
        raise FileNotFoundError(f"Could not find DB at: {DB_PATH}")

    con = sqlite3.connect(str(DB_PATH))
    try:
        con.enable_load_extension(True)
        sqlite_vec.load(con)
        cur = con.cursor()

        doc_rows = cur.execute(
            """
            SELECT f.id, f.uri, f.type, e.distance
            FROM embeddings e
            JOIN files f ON f.id = e.file_id
            WHERE e.embedding MATCH ? AND k = ?
            ORDER BY e.distance ASC
            """,
            (text_blob, k),
        ).fetchall()

        image_rows = cur.execute(
            """
            SELECT f.id, f.uri, f.type, i.distance
            FROM image_embeddings i
            JOIN files f ON f.id = i.file_id
            WHERE i.embedding MATCH ? AND k = ?
            ORDER BY i.distance ASC
            """,
            (image_blob, k),
        ).fetchall()
    finally:
        con.close()

    deduped: Dict[int, Dict[str, Any]] = {}

    for file_id, path, file_type, distance in doc_rows:
        entry = {
            "id": int(file_id),
            "uri": str(path),
            "type": str(file_type),
            "distance": float(distance),
            "source": "text",
        }
        prev = deduped.get(int(file_id))
        if prev is None or entry["distance"] < prev["distance"]:
            deduped[int(file_id)] = entry

    for file_id, path, file_type, distance in image_rows:
        entry = {
            "id": int(file_id),
            "uri": str(path),
            "type": str(file_type),
            "distance": float(distance),
            "source": "image",
        }
        prev = deduped.get(int(file_id))
        if prev is None or entry["distance"] < prev["distance"]:
            deduped[int(file_id)] = entry

    final_results = sorted(deduped.values(), key=lambda row: row["distance"])
    return final_results[:end_result_k]


def unload_text_model() -> None:
    global text_model
    if text_model is None:
        return
    text_model = None
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def unload_image_model() -> None:
    global image_model
    if image_model is None:
        return
    image_model = None
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def classify_file(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in DOCUMENT_EXTENSIONS:
        return "document"
    return None


def scan_files(
    roots: Iterable[Union[str, Path]], include_hidden: bool = False
) -> Dict[str, List[str]]:

    results: Dict[str, List[str]] = {
        "audio": [],
        "image": [],
        "video": [],
        "document": [],
    }

    for root in roots:
        root = Path(root)

        walker = os.walk(root)
        for current_root, dirs, files in tqdm(
            walker, desc=f"Scanning {root}", unit="dir", leave=False
        ):
            if not include_hidden:
                dirs[:] = [d for d in dirs if not d.startswith(".")]

            for filename in files:
                if not include_hidden and filename.startswith("."):
                    continue

                full_path = Path(current_root) / filename
                category = classify_file(full_path)

                if category is not None:
                    results[category].append(str(full_path))

    for key in results:
        results[key].sort()

    return results


def build_flat_list(results: Dict[str, List[str]]) -> List[str]:
    flat: List[str] = []
    for category in ("audio", "image", "video", "document"):
        flat.extend(results[category])
    return flat


def open_database_connection():
    return connect_database()


def connect_database(db_path: Union[str, Path, None] = None) -> sqlite3.Connection:
    global database, cursor

    resolved = Path(db_path) if db_path is not None else DB_PATH
    database = sqlite3.connect(str(resolved))
    database.enable_load_extension(True)
    sqlite_vec.load(database)
    cursor = database.cursor()
    return database


def close_database_connection() -> None:
    global database, cursor
    if cursor is not None:
        cursor.close()
    if database is not None:
        database.close()
    cursor = None
    database = None


def ensure_database_schema(con: sqlite3.Connection | None = None) -> None:
    owns_connection = con is None
    if con is None:
        con = connect_database()

    try:
        cur = con.cursor()
        cur.execute(
            """CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uri TEXT NOT NULL,
            embedded BOOLEAN NOT NULL DEFAULT 0,
            type TEXT NOT NULL CHECK(type IN ('document', 'image', 'video', 'audio', 'other'))
        );"""
        )
        cur.execute(
            """CREATE VIRTUAL TABLE IF NOT EXISTS embeddings USING vec0(
            id INTEGER PRIMARY KEY,
            file_id INTEGER,
            embedding FLOAT[384]
        );"""
        )
        cur.execute(
            """CREATE VIRTUAL TABLE IF NOT EXISTS image_embeddings USING vec0(
            id INTEGER PRIMARY KEY,
            file_id INTEGER,
            embedding FLOAT[512]
        );"""
        )
        cur.execute(
            """CREATE TABLE IF NOT EXISTS search_locations (
            id INTEGER PRIMARY KEY,
            path TEXT NOT NULL UNIQUE
        );"""
        )
        con.commit()
    finally:
        if owns_connection:
            close_database_connection()


def reset_database(db_path: Union[str, Path, None] = None) -> None:
    close_database_connection()
    resolved = Path(db_path) if db_path is not None else DB_PATH
    if resolved.exists():
        os.remove(resolved)
    con = connect_database(resolved)
    try:
        ensure_database_schema(con)
    finally:
        close_database_connection()


def fetch_search_locations() -> List[str]:
    con = connect_database()
    try:
        ensure_database_schema(con)
        rows = con.execute(
            "SELECT path FROM search_locations ORDER BY path COLLATE NOCASE"
        ).fetchall()
        return [str(row[0]) for row in rows]
    finally:
        close_database_connection()


def has_search_locations() -> bool:
    con = connect_database()
    try:
        ensure_database_schema(con)
        row = con.execute("SELECT COUNT(*) FROM search_locations").fetchone()
        return bool(row and int(row[0]) > 0)
    finally:
        close_database_connection()


def add_search_location(path: str) -> bool:
    if not path:
        return False

    con = connect_database()
    try:
        ensure_database_schema(con)
        before = con.total_changes
        con.execute("INSERT OR IGNORE INTO search_locations (path) VALUES (?)", (path,))
        con.commit()
        return con.total_changes > before
    finally:
        close_database_connection()


def remove_search_location(path: str) -> bool:
    if not path:
        return False

    con = connect_database()
    try:
        ensure_database_schema(con)
        before = con.total_changes
        con.execute("DELETE FROM search_locations WHERE path = ?", (path,))
        con.commit()
        return con.total_changes > before
    finally:
        close_database_connection()


def search_and_insert_new_files(
    roots: Iterable[Union[str, Path]], include_hidden: bool = False
) -> Dict[str, int]:
    results = scan_files(roots=roots, include_hidden=include_hidden)
    total_found = sum(len(paths) for paths in results.values())

    inserted = 0
    duplicates = 0
    chunk_size = 400

    con = connect_database()
    try:
        ensure_database_schema(con)
        cur = con.cursor()

        for category, files in results.items():
            if not files:
                continue

            for i in range(0, len(files), chunk_size):
                chunk = files[i : i + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                existing_rows = cur.execute(
                    f"SELECT uri FROM files WHERE uri IN ({placeholders})",
                    chunk,
                ).fetchall()
                existing = {str(row[0]) for row in existing_rows}

                to_insert = [
                    (path, False, category) for path in chunk if path not in existing
                ]
                duplicates += len(chunk) - len(to_insert)

                if to_insert:
                    cur.executemany(
                        "INSERT INTO files (uri, embedded, type) VALUES (?, ?, ?)",
                        to_insert,
                    )
                    inserted += len(to_insert)

        con.commit()
    finally:
        close_database_connection()

    return {
        "total_found": total_found,
        "inserted": inserted,
        "duplicates": duplicates,
    }


def chunk_text(text, chunk_size=512, overlap=128):
    """
    Chunk text into pieces of approximately `chunk_size` characters with optional overlap.

    Args:
        text (str): The raw text input.
        chunk_size (int): Approximate number of characters per chunk.
        overlap (int): Number of characters to overlap between chunks.

    Returns:
        List[str]: List of text chunks.
    """
    if not text:
        return []

    chunks = []
    start = 0
    text_len = len(text)

    while start < text_len:
        end = min(start + chunk_size, text_len)
        chunk = text[start:end]
        chunks.append(chunk)
        start += chunk_size - overlap  # advance start with overlap

    return chunks


def get_all_files():
    files = cursor.execute("SELECT * FROM files").fetchall()


def read_document(uri: str) -> Optional[str]:
    """
    Reads a document and extracts text.

    Special handling: .docx, .pdf, .pptx, .odt, .epub
    For other supported extensions: read raw text

    Args:
        uri (str): Path to the document.

    Returns:
        str: Extracted text or None if unsupported or failed.
    """
    ext = os.path.splitext(uri)[1].lower()
    if ext not in DOCUMENT_EXTENSIONS:
        print(f"Unsupported file extension: {ext}")
        return None

    with open(uri, "r", encoding="utf-8", errors="ignore") as f:
        text = f.read()

    if len(text) > 537074:
        return None

    try:
        # Special formats
        if ext == ".docx":
            doc = Document(uri)
            return "\n".join([p.text for p in doc.paragraphs])

        elif ext == ".pdf":
            text = []
            with open(uri, "rb") as f:
                reader = PyPDF2.PdfReader(f)
                for page in reader.pages:
                    page_text = page.extract_text()
                    if page_text:
                        text.append(page_text)
            return "\n".join(text)

        elif ext == ".pptx":
            prs = pptx.Presentation(uri)
            text = []
            for slide in prs.slides:
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text:
                        text.append(shape.text)
            return "\n".join(text)

        elif ext == ".odt":
            doc = odt_load(uri)
            paras = doc.getElementsByType(odf_text.P)
            return "\n".join([teletype.extractText(p) for p in paras])

        # Other supported extensions: raw text
        else:
            return text

    except Exception as e:
        print(f"Failed to read {uri}: {e}")
        return None


def embed_document(file_id, path) -> bool:
    text = read_document(path)
    if not text:
        return False

    chunks = chunk_text(text, chunk_size=512, overlap=128)
    if not chunks:
        return False

    prefixed = ["passage: " + c for c in chunks]

    try:
        embeddings_np = text_model.encode(
            prefixed,
            batch_size=32,
            normalize_embeddings=True,
            show_progress_bar=False,
        )

        cursor.executemany(
            "INSERT INTO embeddings (file_id, embedding) VALUES (?, ?)",
            [(file_id, emb.tobytes()) for emb in embeddings_np],
        )
        cursor.execute("UPDATE files SET embedded = 1 WHERE id = ?", (file_id,))
        database.commit()
        return True
    except Exception:
        return False


def embed_image(file_id, path) -> bool:
    f = False
    for m in [".png", ".jpeg", ".jpg"]:
        if m in path:
            f = True
            break

    if not f:
        return False

    try:
        img = Image.open(path).convert("RGB")
    except Exception:
        return False

    try:
        embedding = image_model.encode(img, normalize_embeddings=True)
        cursor.execute(
            "INSERT INTO image_embeddings (file_id, embedding) VALUES (?, ?)",
            (file_id, embedding.tobytes()),
        )
        cursor.execute("UPDATE files SET embedded = 1 WHERE id = ?", (file_id,))
        database.commit()
        return True
    except Exception:
        return False


def embed_files(
    limit: int | None = None,
    progress_callback: Any | None = None,
) -> Dict[str, int]:
    def _progress(message: str) -> None:
        if progress_callback is None:
            return
        try:
            progress_callback(message)
        except Exception:
            pass

    con = connect_database()
    try:
        ensure_database_schema(con)
        _progress("Connected to database")

        if limit is None:
            rows = cursor.execute(
                "SELECT id, uri, type FROM files WHERE embedded = 0"
            ).fetchall()
        else:
            rows = cursor.execute(
                "SELECT id, uri, type FROM files WHERE embedded = 0 LIMIT ?",
                (int(limit),),
            ).fetchall()

        _progress(f"Found {len(rows)} unembedded files")

        needs_text = any(str(file_type) == "document" for _, _, file_type in rows)
        needs_image = any(str(file_type) == "image" for _, _, file_type in rows)

        if needs_text:
            _progress("Loading text model")
            load_text_model()
        if needs_image:
            _progress("Loading image model")
            load_image_model()

        summary = {
            "total_unembedded": len(rows),
            "embedded_documents": 0,
            "embedded_images": 0,
            "skipped": 0,
            "failed": 0,
        }

        total = len(rows)
        for idx, (file_id, path, file_type) in enumerate(rows, start=1):
            ft = str(file_type)
            success = False
            file_name = os.path.basename(str(path)) or str(path)

            if ft == "document":
                _progress(f"[{idx}/{total}] Embedding text: {file_name}")
                success = embed_document(file_id, str(path))
                if success:
                    summary["embedded_documents"] += 1
                else:
                    summary["failed"] += 1
            elif ft == "image":
                _progress(f"[{idx}/{total}] Embedding image: {file_name}")
                success = embed_image(file_id, str(path))
                if success:
                    summary["embedded_images"] += 1
                else:
                    summary["failed"] += 1
            else:
                _progress(f"[{idx}/{total}] Skipping unsupported type: {file_name}")
                summary["skipped"] += 1

        _progress("Embedding completed")
        return summary
    finally:
        close_database_connection()
