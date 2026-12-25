"""Input checks, output validation and the plain-text parser (RAG-02.02; ADR 0014 K2)."""

from __future__ import annotations

import io
import json
import time
import tracemalloc
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from neuron_agent.knowledge import parsing
from neuron_agent.knowledge.chunking import chunk_document
from neuron_agent.knowledge.parsing import (
    CSV,
    DOCX,
    MARKDOWN,
    PDF,
    TEXT,
    XLSX,
    Block,
    CsvParser,
    Limits,
    ParsedDocument,
    ParseError,
    PlainTextParser,
    accepted_type,
    check_input,
    parse_document,
    validate_output,
)

pytestmark = pytest.mark.anyio

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NAN = float("nan")
_LIMITS = Limits(max_bytes=1_000_000, max_pages=10, max_page_chars=2_000)


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _types(*content_types: str) -> bytes:
    overrides = "".join(
        f'<Override PartName="/p{i}" ContentType="{t}"/>' for i, t in enumerate(content_types)
    )
    return f"<Types>{overrides}</Types>".encode()


_MAIN = DOCX + ".main+xml"
_DOCX = {"[Content_Types].xml": _types(_MAIN), "word/document.xml": b"<w:document/>"}


def _dupes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in _DOCX.items():
            archive.writestr(name, content)
        archive.writestr("Word/Document.xml", b"<w:document/>")
    return buffer.getvalue()


_VBA = "application/vnd.ms-office.vbaProject"
_DOCM = "application/vnd.ms-word.document.macroEnabled.main+xml"
_DOTX = "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml"


def _code(data: bytes, declared: str, limits: Limits = _LIMITS) -> str:
    with pytest.raises(ParseError) as caught:
        check_input(data, declared, limits)
    assert caught.value.retryable is False
    return caught.value.code


def test_supported_files_pass_as_the_type_their_content_shows() -> None:
    assert check_input(b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF", PDF, _LIMITS) == PDF
    assert check_input(_zip(_DOCX), DOCX, _LIMITS) == DOCX
    assert check_input("# Café\n".encode(), MARKDOWN, _LIMITS) == MARKDOWN
    assert check_input(b"plain", TEXT, _LIMITS) == TEXT


def _short(value: object) -> str | None:
    """Bytes ids by length: pytest puts the id in an environment variable, capped on Windows."""
    return f"{len(value)}-bytes" if isinstance(value, bytes) else None


@pytest.mark.parametrize(
    ("data", "declared", "code"),
    [
        (b"", TEXT, "empty_file"),
        (b"x" * 1_000_001, TEXT, "file_too_large"),
        (b"MZ\x90\x00", "application/x-msdownload", "unsupported_media_type"),
        # An encrypted PDF names its Encrypt dictionary in the trailer.
        (b"%PDF-1.7\ntrailer\n<< /Root 1 0 R /Encrypt 5 0 R >>\n%%EOF", PDF, "encrypted_pdf"),
        (b"%PDF-1.7\n%%EOF", TEXT, "media_type_mismatch"),
        (b"plain text", PDF, "media_type_mismatch"),
        (b"\xff\xfe\x00b\x00i\x00n", TEXT, "media_type_mismatch"),
        (_zip({"notes.txt": b"hello"}), TEXT, "archive_refused"),
        (_zip({"notes.txt": b"hello"}), DOCX, "archive_refused"),
        (b"PK\x03\x04 not really a zip", DOCX, "archive_refused"),
        (_zip({**_DOCX, "word/vbaProject.bin": b"\x00"}), DOCX, "macro_refused"),
        (
            _zip({"[Content_Types].xml": _types(XLSX + ".main+xml"), "xl/x.xml": b"<w/>"}),
            DOCX,
            "media_type_mismatch",
        ),
        # Macros are found by content type and part name, whatever the part is called.
        (
            _zip({**_DOCX, "[Content_Types].xml": _types(_MAIN, _VBA), "word/x.bin": b"\x00"}),
            DOCX,
            "macro_refused",
        ),
        (_zip({**_DOCX, "[Content_Types].xml": _types(_DOCM)}), DOCX, "macro_refused"),
        (_zip({**_DOCX, "word/activeX/activeX1.xml": b"<ax/>"}), DOCX, "macro_refused"),
        (_zip({**_DOCX, "word/vbaProjec%74.bin": b"\x00"}), DOCX, "macro_refused"),
        (_zip({**_DOCX, "[Content_Types].xml": _types(_DOTX)}), DOCX, "media_type_mismatch"),
        # Character references or UTF-16 could hide a content type from the byte checks.
        (
            _zip(
                {
                    **_DOCX,
                    "[Content_Types].xml": _types(_MAIN).replace(
                        b"<Types>",
                        b'<Types><Default Extension="bin" ContentType="&#x61;pplication/x"/>',
                    ),
                }
            ),
            DOCX,
            "archive_refused",
        ),
        (
            _zip({**_DOCX, "[Content_Types].xml": _types(_MAIN).decode().encode("utf-16")}),
            DOCX,
            "archive_refused",
        ),
        # Two names one reader may treat as one part.
        (_dupes(), DOCX, "archive_refused"),
        (b"%PDF-1.7\ntrailer\n<< /Encrypt\x005 0 R >>", PDF, "encrypted_pdf"),
        # PDF names may spell any character as #xx.
        (b"%PDF-1.7\ntrailer\n<< /#45ncrypt 5 0 R >>", PDF, "encrypted_pdf"),
        (b"%PDF-1.7\ntrailer\n<< /En#63rypt 5 0 R >>", PDF, "encrypted_pdf"),
    ],
    ids=_short,
)
def test_unsafe_or_mislabelled_files_are_refused_before_parsing(
    data: bytes, declared: str, code: str
) -> None:
    assert _code(data, declared) == code


def test_a_zip_bomb_is_refused_by_its_inflated_size() -> None:
    # 10 MB of zeros deflates to about 10 KB: far past the 100:1 ratio.
    bomb = _zip({**_DOCX, "word/media/zeros.bin": bytes(10_000_000)})
    assert len(bomb) < 100_000
    assert _code(bomb, DOCX, Limits(max_bytes=200_000, max_pages=10, max_page_chars=2_000)) == (
        "decompression_limit"
    )


def test_a_zip_bomb_split_across_members_is_refused_by_its_total() -> None:
    # Each member is under the per-member cap; only the total and the ratio give it away.
    parts = {f"word/media/zeros{n}.bin": bytes(190_000) for n in range(5)}
    bomb = _zip({**_DOCX, **parts})
    assert _code(bomb, DOCX, Limits(max_bytes=200_000, max_pages=10, max_page_chars=2_000)) == (
        "decompression_limit"
    )


def test_zip_entries_are_counted_before_the_directory_is_read() -> None:
    many = _zip({**_DOCX, **{f"word/media/{i}.xml": b"" for i in range(10_001)}})
    assert _code(many, DOCX, Limits(10_000_000, 10, 2_000)) == "decompression_limit"


def test_unusual_compression_and_oversized_members_are_refused() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_BZIP2) as archive:
        for name, content in _DOCX.items():
            archive.writestr(name, content)
    assert _code(buffer.getvalue(), DOCX) == "archive_refused"
    big = _zip({**_DOCX, "word/document.xml": b"<w/>" * 300_000})  # 1.2 MB inflated
    assert _code(big, DOCX) == "decompression_limit"


def test_errors_carry_only_a_code() -> None:
    secret = b"%PDF-1.7 confidential-salary-table /Encrypt"
    with pytest.raises(ParseError) as caught:
        check_input(secret, PDF, _LIMITS)
    assert str(caught.value) == "encrypted_pdf"


def _doc(*blocks: dict[str, Any], page_count: int | None = None) -> dict[str, Any]:
    return {"parser_version": "test/1", "page_count": page_count, "blocks": list(blocks)}


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ({"parser_version": "x", "blocks": []}, "parser_output_invalid"),
        (_doc({"kind": "image", "text": "x"}), "parser_output_invalid"),
        (_doc({"kind": "text", "text": "x", "page": 0}, page_count=1), "parser_output_invalid"),
        (_doc({"kind": "text", "text": "x", "script": "y"}), "parser_output_invalid"),
        (_doc({"kind": "text", "text": "x", "page": 3}, page_count=2), "parser_output_invalid"),
        ("not a document", "parser_output_invalid"),
        (_doc({"kind": "text", "text": "x", "page": 1}, page_count=11), "too_many_pages"),
        (_doc({"kind": "text", "text": "x" * 2_001, "page": 1}, page_count=1), "page_too_long"),
        (_doc({"kind": "text", "text": "x" * 20_001}), "page_too_long"),
        (_doc({"kind": "text", "text": "a\x00b"}), "parser_output_invalid"),
        (_doc({"kind": "text", "text": "x", "bbox": [0, 0, NAN, 1]}), "parser_output_invalid"),
        (_doc(*({"kind": "text", "text": "x"} for _ in range(2_001))), "too_many_blocks"),
    ],
)
def test_parser_output_is_validated_against_the_schema_and_caps(raw: Any, code: str) -> None:
    with pytest.raises(ParseError) as caught:
        validate_output(raw, _LIMITS)
    assert caught.value.code == code


async def test_form_feeds_give_text_its_pages() -> None:
    text = b"Intro line\n\nSecond paragraph\fPage two text\f\fLast page"
    parsed = await PlainTextParser().parse(text, TEXT, _LIMITS)
    assert parsed.page_count == 4
    assert [(b.page, b.text) for b in parsed.blocks] == [
        (1, "Intro line"),
        (1, "Second paragraph"),
        (2, "Page two text"),
        (4, "Last page"),
    ]
    assert parsed.parser_version == PlainTextParser.version


async def test_markdown_headings_but_not_fenced_code() -> None:
    text = b"# Title\n\nBody text\n\n```\n# not a heading\n```\n\n### Deep ###\nmore"
    parsed = await PlainTextParser().parse(text, MARKDOWN, _LIMITS)
    assert [(b.kind, b.text, b.level, b.page) for b in parsed.blocks] == [
        ("heading", "Title", 1, None),
        ("text", "Body text", None, None),
        ("code", "```\n# not a heading\n```", None, None),
        ("heading", "Deep", 3, None),
        ("text", "more", None, None),
    ]
    # In a .txt file a leading `#` is just text.
    plain = await PlainTextParser().parse(b"# Title", TEXT, _LIMITS)
    assert plain.blocks[0].kind == "text"


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"a\f" * 11, "too_many_pages"),  # counted before anything is built
        (b"a\n\n" * 2_001, "too_many_blocks"),  # 200 blocks per page
    ],
    ids=_short,
)
async def test_page_and_block_bombs_are_refused(data: bytes, code: str) -> None:
    parser = PlainTextParser()
    with pytest.raises(ParseError, match=code):
        await parser.parse(data, TEXT, _LIMITS)


async def test_a_hostile_heading_line_parses_in_linear_time() -> None:
    line = b"# a" + b" " * 200_000 + b"b"
    started = time.monotonic()
    parsed = await PlainTextParser().parse(line, MARKDOWN, Limits(1_000_000, 10, 300_000))
    assert time.monotonic() - started < 1
    assert parsed.blocks[0].kind == "heading"


async def test_a_byte_order_mark_does_not_hide_the_first_heading() -> None:
    parsed = await PlainTextParser().parse("\ufeff# Title".encode(), MARKDOWN, _LIMITS)
    assert (parsed.blocks[0].kind, parsed.blocks[0].text) == ("heading", "Title")


async def test_parse_document_checks_first_and_needs_a_parser_for_the_type() -> None:
    parsers = [PlainTextParser()]
    parsed = await parse_document(b"# Hi", MARKDOWN, _LIMITS, parsers)
    assert parsed.blocks[0].text == "Hi"
    with pytest.raises(ParseError, match="encrypted_pdf"):
        await parse_document(b"%PDF-1.7 /Encrypt", PDF, _LIMITS, parsers)
    # No PDF parser is configured: refused, not retried.
    with pytest.raises(ParseError, match="unsupported_media_type"):
        await parse_document(b"%PDF-1.7\n%%EOF", PDF, _LIMITS, parsers)


def _corpus() -> tuple[dict[str, Any], dict[str, Any]]:
    data = json.loads((_FIXTURES / "knowledge_cases.json").read_text("utf-8"))
    return {d["id"]: d for d in data["documents"]}, data


async def test_corpus_markdown_sections_are_headings() -> None:
    documents, data = _corpus()
    checked = 0
    for case in data["cases"]:
        for source in case.get("expected_sources", []):
            document = documents[source["document"]]
            path = document["source"].get("path")
            if document["media_type"] != MARKDOWN or path is None or "sections" not in source:
                continue
            raw = (_FIXTURES / path).read_bytes()
            assert check_input(raw, MARKDOWN, _LIMITS) == MARKDOWN
            parsed = await PlainTextParser().parse(raw, MARKDOWN, _LIMITS)
            headings = {b.text for b in parsed.blocks if b.kind == "heading"}
            assert set(source["sections"]) <= headings, case["id"]
            checked += 1
    assert checked >= 3


def test_limits_come_from_settings() -> None:
    from neuron_agent.config.settings import Settings

    limits = Limits.from_settings(Settings(env="test", knowledge_parse_max_pages=5))
    assert limits.max_pages == 5
    assert limits.max_bytes == 50_000_000
    assert parsing.SUPPORTED >= {PDF, DOCX, TEXT, MARKDOWN}


@pytest.mark.parametrize(
    ("data", "claimed", "expected"),
    [
        (b"%PDF-1.7\n%%EOF", TEXT, PDF),  # the content decides
        (b"%PDF-1.7\n%%EOF", "application/octet-stream", PDF),
        (_zip(_DOCX), "", DOCX),  # the Office type is found in the content
        (_zip(_DOCX), XLSX, DOCX),
        (b"<div align=center>logo</div>\n# Title\n", MARKDOWN, MARKDOWN),  # Markdown holds HTML
        (b"plain notes", "", TEXT),
        (b"a < b <p", TEXT, TEXT),
        (b"region,units\nNorth,3\n", CSV, CSV),  # RAG-11.01
        (b"region,units\nNorth,3\n", "application/vnd.ms-excel", CSV),  # Windows with Excel
        (b"region,units\nNorth,3\n", TEXT, TEXT),
        (b"%PDF-1.7\n%%EOF", CSV, PDF),
    ],
)
def test_an_uploads_type_comes_from_its_content(data: bytes, claimed: str, expected: str) -> None:
    assert accepted_type(data, claimed, _LIMITS) == expected


@pytest.mark.parametrize(
    ("data", "claimed", "code"),
    [
        (b"<!DOCTYPE html><html><script>x</script>", PDF, "unsupported_media_type"),
        (b"\xef\xbb\xbf \n<HTML>", TEXT, "unsupported_media_type"),
        (b" " * 5_000 + b"<html>", TEXT, "unsupported_media_type"),  # past the first 1,024 bytes
        (b"<script\tsrc=x>", TEXT, "unsupported_media_type"),  # any whitespace ends the name
        (b"<svg/onload=x>", TEXT, "unsupported_media_type"),
        (b"<p\nclass=x>", TEXT, "unsupported_media_type"),
        (b"<!DOCTYPE\thtml>", TEXT, "unsupported_media_type"),
        (b"<svg onload=x>", "image/svg+xml", "unsupported_media_type"),
        (b"<?xml version='1.0'?><a/>", TEXT, "unsupported_media_type"),
        (b"\x89PNG\r\n\x1a\n", "image/png", "unsupported_media_type"),
        (_zip({"a.txt": b"x"}), DOCX, "archive_refused"),
        (b"", TEXT, "empty_file"),
        (b"<html><table><tr><td>1</td></tr></table>", CSV, "unsupported_media_type"),
        (b"\x89PNG\r\n\x1a\n", "application/vnd.ms-excel", "unsupported_media_type"),
    ],
)
def test_an_upload_of_another_type_is_refused(data: bytes, claimed: str, code: str) -> None:
    with pytest.raises(ParseError) as caught:
        accepted_type(data, claimed, _LIMITS)
    assert caught.value.code == code


# RAG-10.02: a fetched web page (`text/html`), parsed in the worker.

_PAGE = b"""<!doctype html><html><head><title>Pump guide</title>
<script>var secret = "never in a chunk";</script></head><body>
<nav><a href="/">Home</a> | <a href="/about">About</a></nav>
<article><h1>Pump maintenance</h1>
<p>The pump must be inspected every six months by a qualified technician, who records
the pressure readings in the maintenance log before the unit is restarted.</p>
<h2>Seals</h2>
<p>Replace the shaft seals when the leak rate exceeds two drops a minute, and always use
the seal kit the manufacturer lists for the model on the rating plate.</p>
<table><tr><th>Part</th><th>Interval</th></tr><tr><td>Seal</td><td>12 months</td></tr></table>
</article><footer>Copyright footer text</footer></body></html>"""


async def test_a_web_page_keeps_its_main_text_headings_and_tables() -> None:
    document = await parsing.HtmlParser().parse(_PAGE, parsing.HTML, _LIMITS)
    text = "\n".join(block.text for block in document.blocks)
    headings = [(b.text, b.level) for b in document.blocks if b.kind == "heading"]
    assert headings == [("Pump maintenance", 1), ("Seals", 2)]
    assert "inspected every six months" in text
    assert "12 months" in text
    assert document.parser_version.startswith("trafilatura/")
    assert all(block.page is None for block in document.blocks)


async def test_a_web_page_drops_scripts_navigation_and_footers() -> None:
    document = await parsing.HtmlParser().parse(_PAGE, parsing.HTML, _LIMITS)
    text = "\n".join(block.text for block in document.blocks)
    for boilerplate in ("never in a chunk", "About", "Copyright footer"):
        assert boilerplate not in text


async def test_a_page_without_main_text_is_no_text() -> None:
    html_parser = parsing.HtmlParser()
    with pytest.raises(ParseError, match="no_text"):
        await html_parser.parse(
            b"<html><body><script>render()</script></body></html>", parsing.HTML, _LIMITS
        )


async def test_a_page_with_too_many_blocks_is_refused() -> None:
    paragraphs = b"".join(
        b"<p>Paragraph %d has enough words in it to be kept as article text by the extractor.</p>"
        % n
        for n in range(300)
    )
    page = b"<html><body><article>" + paragraphs + b"</article></body></html>"
    small = Limits(max_bytes=1_000_000, max_pages=1, max_page_chars=100_000)
    html_parser = parsing.HtmlParser()
    with pytest.raises(ParseError, match="too_many_blocks|page_too_long"):
        await html_parser.parse(page, parsing.HTML, small)


async def test_html_goes_to_the_html_parser_through_parse_document() -> None:
    parsers = (parsing.PlainTextParser(), parsing.HtmlParser())
    document = await parsing.parse_document(_PAGE, parsing.HTML, _LIMITS, parsers)
    assert document.parser_version.startswith("trafilatura/")


def test_an_upload_is_never_stored_as_html() -> None:
    """HTML is a type for fetched pages only: an upload claiming it is refused or plain text."""
    with pytest.raises(ParseError, match="unsupported_media_type"):
        parsing.accepted_type(_PAGE, parsing.HTML, _LIMITS)
    assert parsing.accepted_type(b"just words", parsing.HTML, _LIMITS) == parsing.TEXT


def test_a_page_that_is_not_utf8_is_refused_before_parsing() -> None:
    latin1 = "<p>café</p>".encode("latin-1")
    with pytest.raises(ParseError, match="media_type_mismatch"):
        parsing.check_input(latin1, parsing.HTML, _LIMITS)


# RAG-11.01: a CSV is one table, and a table block may carry its cell grid.


async def _csv(data: bytes) -> Block:
    (block,) = (await CsvParser().parse(data, CSV, _LIMITS)).blocks
    assert block.kind == "table"
    return block


async def test_a_csv_is_one_table_with_its_grid_and_its_text_for_search() -> None:
    block = await _csv(
        b'\xef\xbb\xbfregion,product,units\r\nNorth,"Lamp, desk",3\r\n\r\nWest,Chair,12\r\n'
    )
    assert block.rows == (
        ("region", "product", "units"),
        ("North", "Lamp, desk", "3"),
        ("West", "Chair", "12"),
    )
    assert block.text == "region | product | units\nNorth | Lamp, desk | 3\nWest | Chair | 12"


@pytest.mark.parametrize("delimiter", [";", "\t", "|"])
async def test_the_delimiter_is_the_one_the_header_holds_most_of(delimiter: str) -> None:
    data = delimiter.join(["region", "units"]) + "\nNorth" + delimiter + "3, more or less\n"
    block = await _csv(data.encode())
    assert block.rows == (("region", "units"), ("North", "3, more or less"))


async def test_short_rows_are_padded_to_the_widest() -> None:
    block = await _csv(b"a,b,c\n1\n2,3,4,5\n")
    assert block.rows == (("a", "b", "c", ""), ("1", "", "", ""), ("2", "3", "4", "5"))


async def test_a_table_past_the_caps_stays_text_only() -> None:
    wide = ",".join(f"c{i}" for i in range(parsing.MAX_TABLE_COLUMNS + 1)).encode()
    block = await _csv(wide + b"\n" + b"1," * parsing.MAX_TABLE_COLUMNS + b"1\n")
    assert block.rows is None
    assert block.text.startswith("c0 | c1")


async def test_short_rows_past_the_caps_are_not_padded() -> None:
    wide = ",".join(["c"] * 1000).encode()  # padding 1,000 rows to it would be a million cells
    block = await _csv(wide + b"\n" + b"1\n" * 1000)
    assert block.rows is None
    assert block.text == " | ".join(["c"] * 1000) + "\n1" * 1000


def _peak_mb(run: Callable[[], object]) -> float:
    tracemalloc.start()
    try:
        run()
        return tracemalloc.get_traced_memory()[1] / 1e6
    finally:
        tracemalloc.stop()


def test_a_file_of_tiny_rows_or_lines_does_not_take_many_times_its_size() -> None:
    """A list of every row, line or word is some 50 to 100 bytes for each two bytes of the file."""
    limits = Limits(max_bytes=10_000_000, max_pages=1_000, max_page_chars=10_000)
    table = b"a\n" * 1_000_000
    assert _peak_mb(lambda: CsvParser()._parse(table, limits)) < 40
    words = ParsedDocument(parser_version="t", blocks=(Block(kind="text", text="a " * 1_000_000),))
    assert _peak_mb(lambda: chunk_document(words, 400)) < 40


async def test_a_text_of_too_many_lines_is_refused_before_it_is_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(parsing, "_MAX_LINES", 10)
    assert (await PlainTextParser().parse(b"a\n" * 10, TEXT, _LIMITS)).blocks
    with pytest.raises(ParseError) as caught:
        await PlainTextParser().parse(b"a\n" * 11, TEXT, _LIMITS)
    assert caught.value.code == "too_many_blocks"


@pytest.mark.parametrize(
    ("data", "code"),
    [(b" , ,\n\n", "no_text"), (b"a,b\n\xff\xfe,1\n", "media_type_mismatch")],
)
async def test_an_empty_or_undecodable_csv_has_a_stable_code(data: bytes, code: str) -> None:
    with pytest.raises(ParseError) as caught:
        await CsvParser().parse(data, CSV, _LIMITS)
    assert caught.value.code == code


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "text", "text": "x", "rows": [["a"]]},  # a grid belongs to a table
        {"kind": "table", "text": "x", "rows": [["a", "b"], ["c"]]},  # every row as wide
        {"kind": "table", "text": "x", "rows": [[]]},
        {"kind": "table", "text": "x", "rows": [["a\x00"]]},
        {"kind": "table", "text": "x", "rows": [["a"] * (parsing.MAX_TABLE_COLUMNS + 1)]},
        {"kind": "table", "text": "x", "rows": [["a"]] * (parsing.MAX_TABLE_CELLS + 1)},
    ],
)
def test_a_grid_outside_the_rules_is_invalid_parser_output(fields: dict[str, Any]) -> None:
    with pytest.raises(ParseError) as caught:
        validate_output({"parser_version": "x", "blocks": [fields]}, _LIMITS)
    assert caught.value.code == "parser_output_invalid"
