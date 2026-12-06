import io

import pytest

from app.knowledge.chunking import chunk_sections
from app.knowledge.embeddings import HashingEmbedder
from app.knowledge.parsing import Section, UploadRejected, detect_type, faq_sections, parse_document
from app.models.enums import DocumentType
from tests.helpers import add_member, signup

RETURNS_MD = b"""# Returns policy

## Return window
Items can be returned within 30 days of delivery. Smart home devices have a 14 day return window.

## International returns
International return shipping costs are paid by the customer unless the item arrived damaged.

## Refund timing
Refunds are issued to the original payment method within 5-7 business days after we receive the item.
"""


def make_pdf(text: str) -> bytes:
    """A minimal valid single-page PDF with extractable text."""
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def make_docx() -> bytes:
    import docx

    d = docx.Document()
    d.add_heading("Warranty", level=1)
    d.add_paragraph("All lamps carry a two year warranty against manufacturing defects.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------------------------------- units


def test_validation_rejects_spoofed_and_unsupported_files():
    limit = 1024 * 1024
    with pytest.raises(UploadRejected, match="not a PDF"):
        detect_type("policy.pdf", b"hello", limit)
    with pytest.raises(UploadRejected, match="Unsupported"):
        detect_type("run.exe", b"MZ", limit)
    with pytest.raises(UploadRejected, match="binary"):
        detect_type("notes.txt", b"abc\x00def", limit)
    with pytest.raises(UploadRejected, match="larger"):
        detect_type("big.txt", b"x" * (limit + 1), limit)
    assert detect_type("a.PDF", make_pdf("hi"), limit) == DocumentType.PDF
    assert detect_type("w.docx", make_docx(), limit) == DocumentType.DOCX


def test_parsers_produce_heading_aware_sections():
    md = parse_document(DocumentType.MARKDOWN, RETURNS_MD, "Returns")
    assert [s.heading_path for s in md] == [
        "Returns > Returns policy > Return window",
        "Returns > Returns policy > International returns",
        "Returns > Returns policy > Refund timing",
    ]
    html = parse_document(
        DocumentType.HTML,
        b"<html><head><script>x=1</script></head><body><h2>Shipping</h2><p>We ship in 2 days.</p></body></html>",
        "Ship",
    )
    assert html[0].heading_path == "Ship > Shipping" and "x=1" not in html[0].text
    csv_ = parse_document(DocumentType.CSV, b"plan,price\nBasic,4.99\nPlus,9.99\n", "Plans")
    assert "plan: Basic; price: 4.99" in csv_[0].text
    pdf = parse_document(DocumentType.PDF, make_pdf("Lamps ship within two days"), "Shipping")
    assert "Lamps ship within two days" in pdf[0].text and pdf[0].heading_path == "Shipping > Page 1"
    docx_ = parse_document(DocumentType.DOCX, make_docx(), "Warranty doc")
    assert docx_[0].heading_path == "Warranty doc > Warranty" and "two year warranty" in docx_[0].text
    faq = faq_sections("Q: Do you ship abroad?\nA: Yes, to 30 countries.\nQ: Gift wrap?\nA: Yes, $3.", "FAQ")
    assert len(faq) == 2 and faq[0].text.startswith("Q: Do you ship abroad?")


def test_chunking_respects_sections_and_overlaps():
    long = " ".join(f"Sentence number {i} about the refund policy." for i in range(120))
    chunks = chunk_sections([Section("A", long), Section("B", "Short section.")], target=100, overlap=20)
    assert all(c.token_count <= 130 for c in chunks)
    assert chunks[-1].heading_path == "B" and chunks[-1].content == "Short section."
    a_chunks = [c for c in chunks if c.heading_path == "A"]
    assert len(a_chunks) > 3
    first_tail = a_chunks[0].content.split(". ")[-1]
    assert first_tail.split(" ")[2] in a_chunks[1].content  # overlap carried forward


def test_hashing_embedder_is_deterministic_and_normalized():
    e = HashingEmbedder()
    a, b = e.embed_one("international return shipping"), e.embed_one("international return shipping")
    assert a == b and abs(sum(x * x for x in a) - 1) < 1e-6 and len(a) == 768
    sim = lambda x, y: sum(i * j for i, j in zip(x, y, strict=True))  # noqa: E731
    assert sim(a, e.embed_one("who pays for return shipping internationally")) > sim(
        a, e.embed_one("reset my password")
    )


# ------------------------------------------------------------------------------------------- API


async def upload(client, acc, name, data, **form):
    from app.services.ai_dispatch import drain

    r = await client.post("/api/knowledge/documents", files={"file": (name, data)}, data=form, headers=acc.headers)
    await drain()
    return r


async def test_upload_index_and_hybrid_search(client):
    acc = await signup(client)
    r = await upload(client, acc, "returns.md", RETURNS_MD, category="returns", tags="policy,returns")
    assert r.status_code == 201, r.text
    doc = (await client.get(f"/api/knowledge/documents/{r.json()['id']}", headers=acc.headers)).json()
    assert doc["status"] == "indexed" and doc["chunk_count"] == 3 and doc["tags"] == ["policy", "returns"]
    for name, data in [
        ("warranty.docx", make_docx()),
        ("shipping.pdf", make_pdf("Orders ship within two business days")),
        ("plans.csv", b"plan,price\nBasic,4.99\n"),
    ]:
        assert (await upload(client, acc, name, data)).status_code == 201

    res = (
        await client.post(
            "/api/knowledge/search", json={"query": "who pays international return shipping?"}, headers=acc.headers
        )
    ).json()
    top = res["results"][0]
    assert top["heading_path"].endswith("International returns") and top["relevant"]
    assert top["semantic"] > 0 and top["keyword"] > 0
    res = (await client.post("/api/knowledge/search", json={"query": "warranty on lamps"}, headers=acc.headers)).json()
    assert res["results"][0]["document_title"] == "warranty"
    res = (
        await client.post(
            "/api/knowledge/search",
            json={"query": "how long do refunds take", "category": "returns"},
            headers=acc.headers,
        )
    ).json()
    assert res["results"][0]["heading_path"].endswith("Refund timing")
    stats = (await client.get("/api/knowledge/stats", headers=acc.headers)).json()
    assert stats["chunks"] >= 6 and stats["documents_by_status"]["indexed"] == 4 and stats["semantic"] is False


async def test_invalid_and_duplicate_uploads(client):
    acc = await signup(client)
    r = await upload(client, acc, "fake.pdf", b"not a pdf")
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_file"
    assert (await upload(client, acc, "a.md", RETURNS_MD)).status_code == 201
    r = await upload(client, acc, "copy.md", RETURNS_MD)
    assert r.status_code == 409 and r.json()["error"]["code"] == "duplicate_document"


async def test_versioning_deactivation_and_delete(client):
    from app.services.ai_dispatch import drain

    acc = await signup(client)
    v1 = (await upload(client, acc, "returns.md", RETURNS_MD)).json()
    r = await client.post(
        f"/api/knowledge/documents/{v1['id']}/versions",
        files={"file": ("returns.md", RETURNS_MD.replace(b"30 days", b"45 days"))},
        headers=acc.headers,
    )
    await drain()
    v2 = r.json()
    assert r.status_code == 201 and v2["version"] == 2 and v2["document_key"] == v1["document_key"]
    detail = (await client.get(f"/api/knowledge/documents/{v2['id']}", headers=acc.headers)).json()
    assert [v["version"] for v in detail["versions"]] == [2, 1] and detail["versions"][1]["is_active"] is False
    listing = (await client.get("/api/knowledge/documents", headers=acc.headers)).json()
    assert [d["version"] for d in listing["items"]] == [2]  # latest versions only by default
    res = (await client.post("/api/knowledge/search", json={"query": "return window days"}, headers=acc.headers)).json()
    assert "45 days" in res["results"][0]["content"] and all("30 days" not in h["content"] for h in res["results"])

    await client.patch(f"/api/knowledge/documents/{v2['id']}", json={"is_active": False}, headers=acc.headers)
    res = (await client.post("/api/knowledge/search", json={"query": "return window days"}, headers=acc.headers)).json()
    assert res["results"] == []
    assert (await client.delete(f"/api/knowledge/documents/{v2['id']}", headers=acc.headers)).status_code == 204
    assert (await client.get(f"/api/knowledge/documents/{v2['id']}", headers=acc.headers)).status_code == 404


async def test_faq_and_permissions_and_isolation(client):
    from app.services.ai_dispatch import drain

    a = await signup(client, "Alpha Co")
    b = await signup(client, "Beta Co")
    agent = await add_member(client, a, "support_agent")
    assert (
        await client.post("/api/knowledge/faqs", json={"title": "FAQ", "content": "Q: x?\nA: y"}, headers=agent.headers)
    ).status_code == 403
    r = await client.post(
        "/api/knowledge/faqs",
        json={
            "title": "Store FAQ",
            "category": "store",
            "content": "Q: Are you open on Sunday?\nA: Yes, 10am to 4pm for pickups.",
        },
        headers=a.headers,
    )
    await drain()
    assert r.status_code == 201
    hits = (await client.post("/api/knowledge/search", json={"query": "open sunday pickups"}, headers=a.headers)).json()
    assert hits["results"] and "10am to 4pm" in hits["results"][0]["content"]
    other = (
        await client.post("/api/knowledge/search", json={"query": "open sunday pickups"}, headers=b.headers)
    ).json()
    assert other["results"] == []  # never another tenant's knowledge
    assert (await client.get(f"/api/knowledge/documents/{r.json()['id']}", headers=b.headers)).status_code == 404
    # agents can read and search, but not deactivate
    assert (
        await client.patch(
            f"/api/knowledge/documents/{r.json()['id']}", json={"is_active": False}, headers=agent.headers
        )
    ).status_code == 403
