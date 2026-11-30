import csv

from openpyxl import Workbook
import pytest

from my_agent.ingestion import SUPPORTED_EXTENSIONS, load_and_chunk_file


def test_load_and_chunk_csv_preserves_headers_and_rows(tmp_path):
    path = tmp_path / "records.csv"
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["name", "city"])
        writer.writerow(["Ada", "London"])

    [chunk] = load_and_chunk_file(path)

    assert "name: Ada" in chunk.page_content
    assert "city: London" in chunk.page_content
    assert chunk.metadata["source_filename"] == "records.csv"
    assert chunk.metadata["dl_meta"]["headings"] == ["records"]


def test_load_and_chunk_xlsx_preserves_sheet_name(tmp_path):
    path = tmp_path / "records.xlsx"
    workbook = Workbook()
    sheet = workbook.create_sheet("People")
    sheet.append(["name", "city"])
    sheet.append(["Ada", "London"])
    workbook.save(path)

    [chunk] = load_and_chunk_file(path)

    assert "name: Ada" in chunk.page_content
    assert chunk.metadata["dl_meta"]["headings"] == ["People"]


def test_load_and_chunk_markdown_reads_utf8_content(tmp_path):
    path = tmp_path / "notes.markdown"
    path.write_text("# Notes\n\nRAG content\n\n## Details\n\nMore context", encoding="utf-8")

    chunks = load_and_chunk_file(path)

    assert [chunk.metadata["dl_meta"]["headings"] for chunk in chunks] == [
        ["Notes"],
        ["Notes", "Details"],
    ]
    assert "RAG content" in chunks[0].page_content
    assert "More context" in chunks[1].page_content
    assert all(chunk.metadata["source_filename"] == "notes.markdown" for chunk in chunks)


def test_supported_extensions_include_requested_document_types():
    assert {".csv", ".docx", ".pdf", ".xlsx", ".xls", ".xlsm", ".md", ".markdown"} <= (
        SUPPORTED_EXTENSIONS
    )


def test_empty_csv_is_rejected(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("name,city\n", encoding="utf-8")

    with pytest.raises(ValueError, match="no extractable text"):
        load_and_chunk_file(path)
