"""Load supported document formats and split them into searchable chunks."""

import csv
import re
from pathlib import Path
from typing import Any

import xlrd
from langchain_core.documents import Document
from openpyxl import load_workbook

from my_agent.chunker import chunk_docx, chunk_documents, chunk_pdf

SUPPORTED_EXTENSIONS = {
    ".csv",
    ".docx",
    ".md",
    ".markdown",
    ".pdf",
    ".xls",
    ".xlsm",
    ".xlsx",
}


def _cell_text(value: Any) -> str:
    """Convert spreadsheet and CSV cell values into readable text.

    Args:
        value: The cell value to convert.

    Returns:
        A string representation of the cell value, stripped of leading and trailing whitespace.
    """
    if value is None:
        return ""
    return str(value).strip()


def _column_names(values: list[Any]) -> list[str]:
    return [
        _cell_text(value) or f"column_{index + 1}"
        for index, value in enumerate(values)
    ]


def _table_document(
    headers: list[str],
    rows: list[list[Any]],
    *,
    filename: str,
    section: str,
) -> Document | None:
    """Create a Document object from a table with headers and rows.

    Args:
        headers: The list of column headers.
        rows: The list of rows, where each row is a list of cell values.
        filename: The name of the source file.
        section: The section or sheet name within the file.

    Returns:
        A Document object containing the table content, or None if the table is empty.
    """
    lines = [f"Columns: {' | '.join(headers)}"]
    for row_number, row in enumerate(rows, start=2):
        fields = [
            f"{headers[index]}: {_cell_text(value)}"
            for index, value in enumerate(row[: len(headers)])
            if _cell_text(value)
        ]
        if fields:
            lines.append(f"Row {row_number}: {' | '.join(fields)}")

    if len(lines) == 1:
        return None

    return Document(
        page_content="\n".join(lines),
        metadata={
            "source_filename": filename,
            "dl_meta": {
                "origin": {"filename": filename},
                "headings": [section],
            },
        },
    )


def _load_csv(path: Path) -> list[Document]:
    """Load a CSV file and convert it into a list of Document objects.

    Args:
        path: The path to the CSV file.

    Returns:
        A list of Document objects representing the content of the CSV file.
    """
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        rows = list(csv.reader(source))
    if len(rows) < 2:
        return []

    document = _table_document(
        _column_names(rows[0]),
        rows[1:],
        filename=path.name,
        section=path.stem,
    )
    return [document] if document else []


def _load_xlsx(path: Path) -> list[Document]:
    """Load an XLSX file and convert it into a list of Document objects.

    Args:
        path: The path to the XLSX file.

    Returns:
        A list of Document objects representing the content of the XLSX file.
    """
    workbook = load_workbook(str(path), read_only=True, data_only=True)
    documents: list[Document] = []
    try:
        for sheet in workbook.worksheets:
            rows = [list(row) for row in sheet.iter_rows(values_only=True)]
            while rows and not any(value is not None for value in rows[-1]):
                rows.pop()
            if len(rows) < 2:
                continue
            document = _table_document(
                _column_names(rows[0]),
                rows[1:],
                filename=path.name,
                section=sheet.title,
            )
            if document:
                documents.append(document)
    finally:
        workbook.close()
    return documents


def _load_xls(path: Path) -> list[Document]:
    """Load an XLS file and convert it into a list of Document objects.

    Args:
        path: The path to the XLS file.

    Returns:
        A list of Document objects representing the content of the XLS file.
    """
    workbook = xlrd.open_workbook(str(path), on_demand=True)
    documents: list[Document] = []
    try:
        for sheet in workbook.sheets():
            rows = [
                [sheet.cell_value(row_index, col_index) for col_index in range(sheet.ncols)]
                for row_index in range(sheet.nrows)
            ]
            while rows and not any(value not in ("", None) for value in rows[-1]):
                rows.pop()
            if len(rows) < 2:
                continue
            document = _table_document(
                _column_names(rows[0]),
                rows[1:],
                filename=path.name,
                section=sheet.name,
            )
            if document:
                documents.append(document)
    finally:
        workbook.release_resources()
    return documents


def _load_markdown(path: Path) -> list[Document]:
    """Load a Markdown file and convert it into a list of Document objects.

    Args:
        path: The path to the Markdown file.

    Returns:
        A list of Document objects representing the content of the Markdown file.
    """
    documents: list[Document] = []
    headings: list[str] = []
    content_lines: list[str] = []

    def append_section() -> None:
        if content_lines and any(line.strip() for line in content_lines):
            documents.append(
                Document(
                    page_content="\n".join(content_lines),
                    metadata={
                        "source_filename": path.name,
                        "dl_meta": {
                            "origin": {"filename": path.name},
                            "headings": headings.copy(),
                        },
                    },
                )
            )
        content_lines.clear()

    for line in path.read_text(encoding="utf-8-sig").splitlines():
        match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if match:
            append_section()
            level = len(match.group(1))
            headings = headings[: level - 1]
            headings.append(match.group(2).strip())
        content_lines.append(line)
    append_section()
    return documents


def load_and_chunk_file(path: str | Path) -> list[Document]:
    """Load and chunk one supported file, preserving source and section metadata.

    Args:
        path: The path to the file to be loaded and chunked.

    Returns:
        A list of Document objects representing the chunked content of the file.
    """
    path = Path(path)
    extension = path.suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported document type: {extension or 'no extension'}")

    if extension == ".pdf":
        chunks = chunk_pdf(path)
    elif extension == ".docx":
        chunks = chunk_docx(path)
    elif extension == ".csv":
        chunks = chunk_documents(_load_csv(path))
    elif extension in {".xlsx", ".xlsm"}:
        chunks = chunk_documents(_load_xlsx(path))
    elif extension == ".xls":
        chunks = chunk_documents(_load_xls(path))
    elif extension in {".md", ".markdown"}:
        chunks = chunk_documents(_load_markdown(path))
    else:
        raise ValueError(f"Unsupported document type: {extension or 'no extension'}")

    if not chunks:
        raise ValueError("The uploaded file contains no extractable text or table rows")
    return chunks
