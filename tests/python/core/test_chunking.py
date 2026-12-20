import pytest
from rag_repo.core.chunking import Chunk, expand_chunk_lines, split_file
from rag_repo.core.scanner import SourceFile


def test_overlap_and_line_ranges():
    chunks = split_file(SourceFile("example.md", "one\ntwo\nthree\nfour"), size=8, overlap=4)
    assert [(c.text, c.start_line, c.end_line) for c in chunks] == [
        ("one\ntwo\n", 1, 2),
        ("two\nthre", 2, 3),
        ("three\nfo", 3, 4),
        ("e\nfour", 3, 4),
    ]


def test_empty_and_invalid_settings():
    assert split_file(SourceFile("empty.md", "")) == []
    with pytest.raises(ValueError):
        split_file(SourceFile("x", "text"), size=2, overlap=2)


def test_expand_completes_edge_lines_from_adjacent_indexed_chunks():
    text = "first\n" + "A" * 1100 + "\n" + "B" * 1100 + "\nend"
    chunks = split_file(SourceFile("example.md", text))
    result = expand_chunk_lines(chunks[1], chunks)

    assert result.chunk.text == "A" * 1100 + "\n" + "B" * 1100 + "\n"
    assert (result.chunk.start_line, result.chunk.end_line) == (2, 3)
    assert not result.incomplete_lines


def test_expand_reports_lines_longer_than_available_adjacent_context():
    chunks = split_file(SourceFile("example.md", "X" * 5000))
    result = expand_chunk_lines(chunks[2], chunks)

    assert result.incomplete_lines
    assert len(result.chunk.text) <= 2600


def test_expand_does_not_cross_files_or_guess_ambiguous_neighbors():
    chunk = Chunk("first.md", 1, 1, "content")
    other = Chunk("second.md", 1, 1, "unrelated")
    assert expand_chunk_lines(chunk, [chunk, other]).chunk == chunk
    ambiguous = expand_chunk_lines(chunk, [chunk, chunk])
    assert ambiguous.chunk == chunk
    assert ambiguous.incomplete_lines
