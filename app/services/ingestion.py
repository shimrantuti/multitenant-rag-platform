import io
from pypdf import PdfReader
from sentence_transformers import SentenceTransformer

# Load the 384-dim embedding model once at module startup
embedding_model = SentenceTransformer("all-MiniLM-L6-v2")


def extract_pages_from_file(filename: str, file_bytes: bytes) -> list[tuple[int | None, str]]:
    """Returns a list of (page_number, text) tuples."""
    if filename.lower().endswith(".pdf"):
        reader = PdfReader(io.BytesIO(file_bytes))
        pages = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append((idx, text))
        return pages
    elif filename.lower().endswith(".txt"):
        text = file_bytes.decode("utf-8", errors="ignore").strip()
        return [(1, text)] if text else []
    else:
        raise ValueError("Unsupported file type. Only .pdf and .txt are allowed.")


def chunk_pages(
    pages: list[tuple[int | None, str]], chunk_size: int = 500, overlap: int = 50
) -> list[tuple[int | None, str]]:
    """Splits page text into overlapping chunks while preserving page_number."""
    chunks_with_pages: list[tuple[int | None, str]] = []
    for page_num, text in pages:
        start = 0
        while start < len(text):
            end = start + chunk_size
            chunks_with_pages.append((page_num, text[start:end]))
            start += chunk_size - overlap
    return chunks_with_pages


def generate_embeddings(chunks: list[str]) -> list[list[float]]:
    if not chunks:
        return []
    vectors = embedding_model.encode(chunks, convert_to_numpy=True)
    return vectors.tolist()
