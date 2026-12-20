"""Split source text into overlapping chunks with line-number provenance."""

from dataclasses import asdict, dataclass

from rag_repo.core.scanner import SourceFile

DEFAULT_CHUNK_OVERLAP = 200


@dataclass(frozen=True)
class Chunk:
    path: str
    start_line: int
    end_line: int
    text: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ExpandedChunk:
    chunk: Chunk
    incomplete_lines: bool


def expand_chunk_lines(chunk: Chunk, indexed_chunks: list[Chunk]) -> ExpandedChunk:
    """Complete edge lines using only verified adjacent chunks from this index."""
    matches = [index for index, candidate in enumerate(indexed_chunks) if candidate == chunk]
    if len(matches) != 1:
        return ExpandedChunk(chunk, True)
    index = matches[0]
    previous = indexed_chunks[index - 1] if index else None
    following = indexed_chunks[index + 1] if index + 1 < len(indexed_chunks) else None
    previous_same_file = previous is not None and previous.path == chunk.path
    following_same_file = following is not None and following.path == chunk.path
    prefix = ""
    suffix = ""
    start_complete = not previous_same_file
    end_complete = not following_same_file or chunk.text.endswith("\n")

    if previous_same_file and previous is not None:
        overlap = DEFAULT_CHUNK_OVERLAP
        if len(chunk.text) >= overlap and previous.text[-overlap:] == chunk.text[:overlap]:
            before = previous.text[:-overlap]
            boundary = before.rfind("\n")
            prefix = before[boundary + 1 :]
            previous_is_first = index == 1 or indexed_chunks[index - 2].path != chunk.path
            start_complete = boundary >= 0 or previous_is_first

    if following_same_file and following is not None and not end_complete:
        overlap = DEFAULT_CHUNK_OVERLAP
        if len(following.text) >= overlap and chunk.text[-overlap:] == following.text[:overlap]:
            after = following.text[overlap:]
            boundary = after.find("\n")
            suffix = after[: boundary + 1] if boundary >= 0 else after
            following_is_last = (
                index + 2 == len(indexed_chunks) or indexed_chunks[index + 2].path != chunk.path
            )
            end_complete = boundary >= 0 or following_is_last

    expanded = Chunk(chunk.path, chunk.start_line, chunk.end_line, prefix + chunk.text + suffix)
    return ExpandedChunk(expanded, not (start_complete and end_complete))


def split_file(
    source: SourceFile, size: int = 1000, overlap: int = DEFAULT_CHUNK_OVERLAP
) -> list[Chunk]:
    if size <= 0 or overlap < 0 or overlap >= size:
        raise ValueError("Chunk size must be positive and overlap must be smaller than size.")
    text = source.text
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        value = text[start:end]
        start_line = text.count("\n", 0, start) + 1
        end_line = start_line + value.rstrip("\n").count("\n")
        chunks.append(Chunk(source.path, start_line, end_line, value))
        if end == len(text):
            break
        start = end - overlap
    return chunks
