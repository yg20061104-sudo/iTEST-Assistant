"""Local, source-attributed full-text retrieval; no embedding API is required."""
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import uuid
import unicodedata
import zipfile
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "knowledge/index.sqlite3"
OCR_DIR = ROOT / "knowledge/ocr"
SUPPORTED = {".pdf", ".docx", ".doc", ".rtf", ".txt", ".md"}
STOP = set("the and that this with from have has were was are for you your will would should could can not but into about which their they them these those been being more most some also than when where what how why its our out all any each both only other such following translate translation writing reading listening comprehension directions section part answer answers question questions words passage chinese english write read according choose based".split())
HEADINGS = re.compile(r"(?im)(?:^|\n)\s*(?:Part\s*(?:[IVX]+|\d+)\s*[.：:]?\s*)?(Writing|Listening\s*Comprehension|Reading\s*Comprehension|Translation|写作|翻译)\b")


def tokens(text):
    result = [word for word in re.findall(r"[a-z][a-z'-]{2,}", text.lower()) if word not in STOP]
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        result.extend(run[index:index + 2] for index in range(len(run) - 1))
    return result


def infer_level(text):
    if re.search(r"六级|cet[\s-]*6\b|level\s*6\b", text, re.I):
        return "cet6"
    if re.search(r"四级|cet[\s-]*4\b|level\s*4\b", text, re.I):
        return "cet4"
    return ""


def metadata(path, source_url=""):
    value = str(path).replace("\\", "/")
    year = re.search(r"(?<!\d)(20\d\d)(?!\d)", Path(path).name) or re.search(r"(?<!\d)(20\d\d)(?!\d)", value)
    return {"title": Path(path).name, "level": infer_level(value),
            "year": int(year.group(1)) if year else 0,
            "source_url": source_url, "role": "reference_answer" if re.search(r"解析|答案|answer", value, re.I) else "question"}


def _legibility(text):
    letters = [char for char in text if unicodedata.category(char).startswith("L")]
    if not letters:
        return 0
    return sum(char.isascii() or "\u4e00" <= char <= "\u9fff" for char in letters) / (len(letters) + text.count("\ufffd"))


def pdf_page_text(page):
    # Many public PDFs contain both real text and an overlapping OCR layer.
    # Sorting both together duplicates words ("PartPart", "WritingWriting").
    visible, hidden = [], []
    import pymupdf
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            primary, ocr = [], []
            for span in line["spans"]:
                target = primary if span.get("alpha", 255) and span.get("char_flags", 24) & 24 else ocr
                target.append(span["text"])
            if primary:
                visible.append("".join(primary))
            if ocr:
                hidden.append("".join(ocr))
    primary, ocr = "\n".join(visible), "\n".join(hidden)
    if visible and hidden:
        if len(primary) < len(ocr) * 0.25 or _legibility(primary) + 0.05 < _legibility(ocr):
            return ocr
        return primary
    return primary or ocr


def extract_pages(path, diagnostics=None):
    """Return (page number, text); a scanned page is never reported as indexed text."""
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        import pymupdf
        with pymupdf.open(path) as document:
            if document.is_encrypted:
                raise ValueError("encrypted_pdf")
            pages = [(index + 1, pdf_page_text(page)) for index, page in enumerate(document)]
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        cache = OCR_DIR / (digest + ".json")
        if cache.exists():
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("source_sha256") == digest:
                recognized = {item["page"]: item["text"] for item in data.get("pages", []) if item.get("accepted")}
                applied = sum(len("".join(text.split())) < 40 and page in recognized for page, text in pages)
                pages = [(page, recognized[page] if len("".join(text.split())) < 40 and page in recognized else text) for page, text in pages]
                if diagnostics is not None:
                    diagnostics["ocr_pages"] = applied
        return pages
    if path.suffix.lower() == ".docx":
        with zipfile.ZipFile(path) as document:
            info = document.getinfo("word/document.xml")
            if info.file_size > 25_000_000:
                raise ValueError("document_xml_too_large")
            root = ElementTree.fromstring(document.read(info))
        namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        text = "\n".join("".join(p.itertext()) for p in root.findall(".//w:p", namespace))
        return [(1, text)]
    data = path.read_bytes()
    if path.suffix.lower() in {".doc", ".rtf"}:
        if not data.lstrip().startswith(b"{\\rtf"):
            raise ValueError("legacy_doc_needs_conversion")
        from striprtf.striprtf import rtf_to_text
        return [(1, rtf_to_text(data.decode("latin-1"), errors="ignore"))]
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return [(1, data.decode(encoding))]
        except UnicodeDecodeError:
            continue
    raise ValueError("unknown_text_encoding")


def split_chunks(pages, size=1600, overlap=220):
    kind = "general"
    for page, text in pages:
        # Discard visibly broken font mappings instead of feeding them to the model.
        lines = [line for line in text.splitlines()
                 if sum(unicodedata.category(char).startswith("L") for char in line) < 6 or _legibility(line) >= 0.8]
        text = re.sub(r"[ \t]+", " ", "\n".join(lines)).strip()
        if len(re.sub(r"\s", "", text)) < 40:
            continue
        boundaries = list(HEADINGS.finditer(text))
        ranges = []
        cursor = 0
        for match in boundaries:
            if match.start() > cursor:
                ranges.append((kind, text[cursor:match.start()]))
            heading = match.group(1).lower()
            kind = "writing" if heading in {"writing", "写作"} else "translation" if heading in {"translation", "翻译"} else "listening" if heading.startswith("listening") else "reading"
            cursor = match.start()
        ranges.append((kind, text[cursor:]))
        for section_kind, section in ranges:
            section = section.strip()
            for offset in range(0, len(section), size - overlap):
                body = section[offset:offset + size]
                if len(body.strip()) >= 40:
                    yield {"page": page, "kind": section_kind, "text": body}


def build_index(files, db_path=DEFAULT_DB, source_urls=None, progress=None):
    """Rebuild atomically; keep the previous usable database on extraction failure."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = db_path.with_name(db_path.name + ".building-" + uuid.uuid4().hex)
    source_urls = source_urls or {}
    report = []
    try:
        with closing(sqlite3.connect(temporary)) as db:
            db.executescript("""
                CREATE TABLE documents(id INTEGER PRIMARY KEY, path TEXT, title TEXT, level TEXT,
                  year INTEGER, source_url TEXT, role TEXT, sha256 TEXT, status TEXT, pages INTEGER,
                  blank_pages INTEGER, chunks INTEGER, detail TEXT);
                CREATE TABLE chunks(id INTEGER PRIMARY KEY, document_id INTEGER, page INTEGER,
                  kind TEXT, body TEXT, body_hash TEXT UNIQUE);
                CREATE VIRTUAL TABLE chunks_fts USING fts5(search_text, content='');
            """)
            total_chunks = 0
            for index, value in enumerate(files):
                path = Path(value)
                info = metadata(path, source_urls.get(str(path.resolve()), ""))
                item = dict(info, path=str(path.resolve()), status="failed", pages=0, blank_pages=0, chunks=0, detail="")
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                    diagnostics = {}
                    pages = extract_pages(path, diagnostics)
                    item["ocr_pages"] = diagnostics.get("ocr_pages", 0)
                    item["pages"] = len(pages)
                    item["blank_pages"] = sum(len(re.sub(r"\s", "", text)) < 40 for _, text in pages)
                    chunks = list(split_chunks(pages))
                    item["status"] = "indexed" if chunks else "ocr_required"
                    if chunks and item["ocr_pages"]:
                        item["status"] = "indexed_ocr"
                    if chunks and item["blank_pages"]:
                        item["status"] = "partial"
                    cursor = db.execute("INSERT INTO documents(path,title,level,year,source_url,role,sha256,status,pages,blank_pages,chunks,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (item["path"], info["title"], info["level"], info["year"], info["source_url"], info["role"], digest, item["status"], len(pages), item["blank_pages"], 0, ""))
                    document_id = cursor.lastrowid
                    for chunk in chunks:
                        body_hash = hashlib.sha256((info["level"] + chunk["kind"] + chunk["text"]).encode()).hexdigest()
                        inserted = db.execute("INSERT OR IGNORE INTO chunks(document_id,page,kind,body,body_hash) VALUES(?,?,?,?,?)",
                            (document_id, chunk["page"], chunk["kind"], chunk["text"], body_hash))
                        if inserted.rowcount:
                            db.execute("INSERT INTO chunks_fts(rowid,search_text) VALUES(?,?)", (inserted.lastrowid, " ".join(tokens(chunk["text"]))))
                            item["chunks"] += 1
                            total_chunks += 1
                    db.execute("UPDATE documents SET chunks=? WHERE id=?", (item["chunks"], document_id))
                except Exception as exc:
                    item.update(status="failed", detail=str(exc)[:120])
                    db.execute("INSERT INTO documents(path,title,level,year,source_url,role,sha256,status,pages,blank_pages,chunks,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (item["path"], info["title"], info["level"], info["year"], info["source_url"], info["role"], "", "failed", 0, 0, 0, item["detail"]))
                report.append(item)
                if progress and (index % 20 == 0 or index + 1 == len(files)):
                    progress(f"已解析 {index + 1}/{len(files)} 份文档，{total_chunks} 个检索片段")
            db.commit()
        # Do not replace a usable library with an entirely unreadable import.
        if not total_chunks:
            raise ValueError("未提取到可用文本；原资料库保持不变。扫描 PDF 需要先 OCR，旧版二进制 DOC 需要转换。")
        temporary.replace(db_path)
        return {"files": len(report), "chunks": total_chunks, "documents": report,
                "indexed": sum(r["status"] in {"indexed", "indexed_ocr", "partial"} for r in report),
                "needs_attention": sum(r["status"] not in {"indexed", "indexed_ocr"} for r in report)}
    finally:
        temporary.unlink(missing_ok=True)


class KnowledgeBase:
    def __init__(self, path=DEFAULT_DB):
        self.path = Path(path)

    def connect(self):
        return sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)

    def stats(self):
        if not self.path.is_file():
            return {"documents": 0, "chunks": 0, "years": {}, "needs_attention": 0}
        with closing(self.connect()) as db:
            years = {level: [row[0] for row in db.execute("SELECT DISTINCT year FROM documents WHERE level=? AND chunks>0 AND year>0 ORDER BY year", (level,))] for level in ("cet4", "cet6")}
            return {"documents": db.execute("SELECT count(*) FROM documents WHERE chunks>0").fetchone()[0],
                    "chunks": db.execute("SELECT count(*) FROM chunks").fetchone()[0], "years": years,
                    "needs_attention": db.execute("SELECT count(*) FROM documents WHERE status NOT IN ('indexed','indexed_ocr')").fetchone()[0],
                    "ocr_documents": db.execute("SELECT count(*) FROM documents WHERE status='indexed_ocr'").fetchone()[0]}

    def search(self, query, kind="general", level="", limit=3, char_budget=4200):
        if not self.path.is_file():
            return []
        counts = Counter(tokens(query))
        terms = sorted(counts, key=lambda term: (-min(counts[term], 3), -len(term), term))[:32]
        if not terms:
            return []
        expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
        with closing(self.connect()) as db:
            rows = db.execute("""SELECT c.body,c.page,c.kind,d.title,d.level,d.year,d.source_url,d.role,d.sha256,d.status
                FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid JOIN documents d ON d.id=c.document_id
                WHERE chunks_fts MATCH ? AND (?='' OR d.level='' OR d.level=?)
                  AND (?='general' OR c.kind='general' OR c.kind=?)
                ORDER BY bm25(chunks_fts) LIMIT ?""", (expression, level, level, kind, kind, max(limit * 5, 15))).fetchall()
        result, used, seen_documents = [], 0, set()
        for body, page, section, title, item_level, year, url, role, digest, status in rows:
            if len(set(terms) & set(tokens(body))) < 2:
                continue
            if digest in seen_documents:
                continue
            remaining = char_budget - used
            if remaining < 100:
                break
            excerpt = body[:remaining]
            result.append({"title": title, "level": item_level, "year": year, "page": page,
                           "kind": section, "role": role, "source_url": url, "document_sha256": digest,
                           "extraction": "ocr" if status == "indexed_ocr" else "native_or_partial",
                           "text": excerpt})
            used += len(excerpt)
            seen_documents.add(digest)
            if len(result) >= limit:
                break
        return result


def index_downloaded(root=ROOT, progress=print):
    root = Path(root)
    manifest = json.loads((root / "knowledge/sources/cet46-public.json").read_text(encoding="utf-8"))
    raw = root / "knowledge/raw"
    files = sorted(p for p in raw.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED)
    local = root / "knowledge/local"
    if local.exists():
        files.extend(sorted(p for p in local.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED))
    urls = {str((raw / item["path"]).resolve()): item["url"] for item in manifest["files"]}
    report = build_index(files, root / "knowledge/index.sqlite3", urls, progress)
    report["coverage"] = KnowledgeBase(root / "knowledge/index.sqlite3").stats()
    (root / "knowledge/coverage.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    counts = Counter(item["status"] for item in report["documents"])
    lines = ["# 四、六级真题资料库覆盖报告", "",
             f"原始文档：{report['files']} 份；实际含检索片段的文档：{report['coverage']['documents']} 份；片段：{report['chunks']} 个。", "",
             "来源：[0609x/CET46-Resources](https://github.com/0609x/CET46-Resources)，2016—2025 年，文件校验记录见 download-report.json。", "",
             "覆盖年份不代表每个考次和每套题卷均完整。相同内容会去重；OCR 是机器识别文本，须以原始 PDF 为准。", "",
             "| 年份 | 四级可检索文档 | 六级可检索文档 |", "|---|---:|---:|"]
    for year in range(2016, 2026):
        numbers = [sum(item["year"] == year and item["level"] == level and item["chunks"] > 0 for item in report["documents"]) for level in ("cet4", "cet6")]
        lines.append(f"| {year} | {numbers[0]} | {numbers[1]} |")
    lines.extend(["", "状态统计：" + "，".join(f"{key}={value}" for key, value in counts.items()) + "。", "",
                  "indexed 为原生文字；indexed_ocr 含本地 OCR 补充；partial 为仍有部分页面无文本；ocr_required 为未取得有效文字；failed 为格式需转换或读取失败。", "",
                  "## 待检查文档", "", "| 文档 | 状态 | 说明 |", "|---|---|---|"])
    for item in report["documents"]:
        if item["status"] not in {"indexed", "indexed_ocr"}:
            lines.append(f"| {item['title'].replace('|', ' ')} | {item['status']} | {item.get('detail') or str(item['blank_pages']) + ' 页无可用文字'} |")
    (root / "knowledge/覆盖报告.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report
