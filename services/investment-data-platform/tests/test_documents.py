from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO

from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject, DictionaryObject, NameObject,
)
import pytest

from app.documents import DocumentError, DocumentService


def make_pdf(second="Operating cash flow"):
    doc = PdfWriter()
    for text in ("Net profit", second):
        page = doc.add_blank_page(400, 400)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 300 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = doc._add_object(stream)
    out = BytesIO()
    doc.write(out)
    return out.getvalue()


def make_xlsx():
    book = Workbook()
    sheet = book.active
    sheet.title = "资产负债表"
    sheet.append(["科目", "金额"])
    sheet.append(["租赁负债", 123.45])
    sheet.append([None, 0])
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def register(service, slug="report.pdf", **kwargs):
    return service.register(dict(title="测试报告", source="交易所", interface="stock_example",
                                 url=f"https://static.cninfo.com.cn/{slug}", **kwargs))["reference_id"]


def use_download(monkeypatch, service, data):
    calls = []
    def fetch(url, output):
        calls.append(url)
        output.write_bytes(data[0])
        return sha256(data[0]).hexdigest(), len(data[0])
    monkeypatch.setattr(service, "_fetch", fetch)
    return calls


def test_pdf_find_read_reference_and_content_dedup(tmp_path, monkeypatch):
    service = DocumentService(tmp_path)
    calls = use_download(monkeypatch, service, [make_pdf()])
    ref = register(service)
    with ThreadPoolExecutor(4) as pool:
        docs = list(pool.map(lambda _: service.download(ref), range(4)))
    assert len(calls) == 1
    assert sum(doc["cache_hit"] for doc in docs) == 3
    doc_id = docs[0]["document_id"]
    again = service.download(register(service, slug="alternate.pdf"))
    assert again["document_id"] != doc_id and again["file_sha256"] == docs[0]["file_sha256"]
    assert len(list((tmp_path / "documents").glob("*.pdf"))) == 1
    assert docs[0]["parse_status"] == "parsed"
    found = service.grep(doc_id, "cash flow")
    assert found["matches"][0]["page"] == 2
    assert found["result_type"] == "search_matches" and found["citation_eligible"] is False
    assert found["next_actions"] == [
        {"tool": "read_document", "arguments": {"document_id": doc_id, "start": 2, "end": 2}}
    ]
    assert "evidence_id" not in found and "evidence_id" not in found["matches"][0]
    excerpt = service.read(**found["next_actions"][0]["arguments"])["sections"][0]
    assert excerpt["page"] == 2 and "Operating cash flow" in excerpt["text"]
    assert DocumentService(tmp_path).read(doc_id, 2)["file_version"] == 1


def test_excel_read_sheet_row_and_zero(tmp_path, monkeypatch):
    service = DocumentService(tmp_path)
    use_download(monkeypatch, service, [make_xlsx()])
    doc = service.download(register(service, slug="latest.xlsx"))
    assert doc["format"] == "xlsx" and doc["parse_status"] == "parsed"
    assert service.grep(doc["document_id"], "租赁负债")["matches"][0]["row"] == 2
    selected = service.read(doc["document_id"], 2, 3)["sections"]
    assert selected[0]["sheet"] == "资产负债表"
    assert selected[0]["text"] == "租赁负债\t123.45"
    assert selected[1]["text"] == "\t0"


def test_refresh_and_preserves_previous_version(tmp_path, monkeypatch):
    service = DocumentService(tmp_path)
    data = [make_pdf()]
    calls = use_download(monkeypatch, service, data)
    ref = register(service)
    first = service.download(ref)
    data[0] = make_pdf("Replacement")
    assert service.download(ref)["document_id"] == first["document_id"]
    newer = service.download(ref, refresh=True)
    assert len(calls) == 2
    assert newer["file_version"] == 2
    assert newer["document_id"] != first["document_id"]
    assert "Operating cash flow" in service.read(first["document_id"], 2)["sections"][0]["text"]


@pytest.mark.parametrize("url", [
    "https://127.0.0.1/test", "http://100.100.100.200/test", "file:///config",
    "https://static.cninfo.com.cn@127.0.0.1/test",
    "https://static.cninfo.com.cn.attacker.invalid/test",
    "https://static.cninfo.com.cn:8443/test", "https://static.cninfo.com.cn\\test",
])
def test_untrusted_url_cannot_be_registered(tmp_path, url):
    service = DocumentService(tmp_path)
    with pytest.raises(DocumentError) as exc:
        service.register({"url": url, "interface": "stock_example"})
    assert exc.value.code == "DOCUMENT_HOST_DENIED"
    with pytest.raises(DocumentError, match="标识无效"):
        service.download(url)


def test_corrupt_content_not_stored_and_parse_failure_keeps_original(tmp_path, monkeypatch):
    service = DocumentService(tmp_path)
    data = [b"<html>upstream error</html>"]
    use_download(monkeypatch, service, data)
    ref = register(service)
    with pytest.raises(DocumentError) as exc:
        service.download(ref)
    assert exc.value.code == "DOCUMENT_TYPE_UNSUPPORTED"
    assert not list((tmp_path / "documents").iterdir())
    data[0] = b"%PDF-1.7\nmalformed document\n%%EOF"
    saved = service.download(ref)
    assert saved["parse_status"] == "failed"
    assert (tmp_path / "documents" / (saved["file_sha256"] + ".pdf")).read_bytes() == data[0]
    with pytest.raises(DocumentError) as exc:
        service.read(saved["document_id"])
    assert exc.value.code == "DOCUMENT_PARSE_FAILED"


def test_cache_expires_and_cached_lookup_does_not_hide_file_loss(tmp_path, monkeypatch):
    service = DocumentService(tmp_path, ttl_seconds=0)
    calls = use_download(monkeypatch, service, [make_pdf()])
    ref = register(service)
    first, second = service.download(ref), service.download(ref)
    assert len(calls) == 2 and first["document_id"] == second["document_id"]
    service.ttl_seconds = 86_400
    (tmp_path / "documents" / (first["file_sha256"] + ".pdf")).unlink()
    assert not service.download(ref)["cache_hit"] and len(calls) == 3
    assert service.download(ref)["cache_hit"] and len(calls) == 3


@pytest.mark.parametrize(("status", "headers", "content", "code"), [
    (302, {"Location": "https://invalid.example/doc.pdf"}, b"", "DOCUMENT_DOWNLOAD_FAILED"),
    (200, {}, b"A" * 200, "DOCUMENT_TOO_LARGE"),
    (200, {"Content-Encoding": "gzip"}, b"A", "DOCUMENT_DOWNLOAD_FAILED"),
])
def test_stream_checks_redirect_encoding_and_max_size(tmp_path, monkeypatch, status, headers, content, code):
    from contextlib import contextmanager
    from email.message import Message
    from app import documents

    service = DocumentService(tmp_path, max_bytes=100)
    seen = []

    @contextmanager
    def open_response(url, _deadline):
        seen.append(url)
        with BytesIO(content) as response:
            response.status = status
            response.headers = Message()
            for key, value in headers.items():
                response.headers.add_header(key, value)
            yield response

    monkeypatch.setattr(documents, "open_pinned_https", open_response)
    ref = register(service)
    with pytest.raises(DocumentError) as exc:
        service.download(ref)
    assert exc.value.code == code
    assert seen == ["https://static.cninfo.com.cn/report.pdf"]
    assert not list((tmp_path / "documents").iterdir())


def test_grep_read_hints_deduplicate_and_respect_returned_hits(tmp_path, monkeypatch):
    service = DocumentService(tmp_path)
    rows = [
        {"position": 1, "page": 1, "body": "target\ntarget"},
        {"position": 2, "page": 2, "body": "target"},
        {"position": 3, "page": 3, "body": "target"},
    ]
    monkeypatch.setattr(service, "_contents", lambda doc_id: ({"document_id": doc_id}, rows))
    result = service.grep("doc_fixture", "target", limit=3)
    assert result["total_matches"] == 4 and result["truncated"] is True
    assert [a["arguments"]["start"] for a in result["next_actions"]] == [1, 2]
    assert all(a["tool"] == "read_document" and a["arguments"]["start"] == a["arguments"]["end"]
               for a in result["next_actions"])
    empty = service.grep("doc_fixture", "not-present")
    assert empty["matches"] == [] and empty["next_actions"] == []
    assert empty["total_matches"] == 0 and empty["citation_eligible"] is False


def test_grep_read_xlsx_hints_use_document_position_not_sheet_row(tmp_path, monkeypatch):
    service = DocumentService(tmp_path)
    book = Workbook()
    book.active.append(["first sheet", 1])
    book.active.append(["another row", 2])
    book.create_sheet("second").append(["target", 3])
    out = BytesIO()
    book.save(out)
    use_download(monkeypatch, service, [out.getvalue()])
    doc = service.download(register(service, slug="positions.xlsx"))
    found = service.grep(doc["document_id"], "target")
    assert found["matches"][0]["row"] == 1
    assert found["matches"][0]["position"] == 3
    args = found["next_actions"][0]["arguments"]
    assert args["start"] == args["end"] == 3
    excerpt = service.read(**args)["sections"][0]
    assert excerpt["sheet"] == "second" and excerpt["row"] == 1
    assert "target" in excerpt["text"]
