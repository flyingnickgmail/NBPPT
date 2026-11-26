"""Zero-bloat offline multi-format document parser (.docx, .xlsx, .pptx, .pdf, .csv, .tsv, text)."""
from __future__ import annotations

import csv
import io
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List

MAX_UPLOAD_BYTES = 15_000_000
MAX_ZIP_UNCOMPRESSED = 30_000_000
MAX_TABLE_ROWS = 400
MAX_TABLE_COLS = 36
SUPPORTED_EXTENSIONS = frozenset({".txt", ".md", ".json", ".csv", ".tsv", ".docx", ".xlsx", ".pptx", ".pdf"})


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _md_table(rows: List[List[str]]) -> str:
    cleaned: List[List[str]] = []
    max_cols = 0
    for row in rows[:MAX_TABLE_ROWS]:
        cells = [" ".join(str(c or "").split()).replace("|", "\\|") for c in row[:MAX_TABLE_COLS]]
        while cells and not cells[-1]:
            cells.pop()
        if any(cells):
            cleaned.append(cells)
            max_cols = max(max_cols, len(cells))
    if not cleaned or max_cols == 0:
        return ""
    norm = [r + [""] * (max_cols - len(r)) for r in cleaned]
    lines = [
        "| " + " | ".join(norm[0]) + " |",
        "| " + " | ".join("---" for _ in range(max_cols)) + " |",
    ]
    for row in norm[1:]:
        lines.append("| " + " | ".join(row) + " |")
    if len(rows) > MAX_TABLE_ROWS:
        lines.append(f"\n[注：原表共 {len(rows)} 行，仅保留前 {MAX_TABLE_ROWS} 行]")
    return "\n".join(lines)


def _safe_open_zip(raw: bytes) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValueError("文档压缩包损坏，无法解析。") from exc
    total = sum(info.file_size for info in zf.infolist())
    if total > MAX_ZIP_UNCOMPRESSED:
        zf.close()
        raise ValueError("文档解压后体积过大（超过 30 MB 安全限制），请精简后上传。")
    return zf


def _read_zip_member(zf: zipfile.ZipFile, name: str) -> bytes:
    info = zf.getinfo(name)
    if info.file_size > MAX_ZIP_UNCOMPRESSED:
        raise ValueError("文档内部节点体积异常，已拒绝解析。")
    return zf.read(name)


def _docx_paragraph_text(p_el: ET.Element) -> tuple[str, str]:
    style_val = ""
    parts: List[str] = []
    for node in p_el.iter():
        lname = _local(node.tag)
        if lname == "pStyle" and not style_val:
            for k, v in node.attrib.items():
                if _local(k) == "val":
                    style_val = v
                    break
        elif lname == "t" and node.text:
            parts.append(node.text)
        elif lname == "tab":
            parts.append("\t")
        elif lname == "br":
            parts.append("\n")
    return " ".join("".join(parts).split()), style_val


def _parse_docx(raw: bytes, notes: List[str]) -> str:
    with _safe_open_zip(raw) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("Word 文档缺少 word/document.xml 正文。")
        root = ET.fromstring(_read_zip_member(zf, "word/document.xml"))
    body = next((el for el in root if _local(el.tag) == "body"), root)
    blocks: List[str] = []
    for child in body:
        tag = _local(child.tag)
        if tag == "p":
            txt, style = _docx_paragraph_text(child)
            if not txt:
                continue
            low = style.lower()
            if "title" in low or low in {"1", "heading1"}:
                blocks.append(f"# {txt}")
            elif "heading2" in low or low == "2":
                blocks.append(f"## {txt}")
            elif "heading" in low or low in {"3", "4"}:
                blocks.append(f"### {txt}")
            else:
                blocks.append(txt)
        elif tag == "tbl":
            rows: List[List[str]] = []
            for tr in child:
                if _local(tr.tag) != "tr":
                    continue
                row_cells: List[str] = []
                for tc in tr:
                    if _local(tc.tag) != "tc":
                        continue
                    cell_parts = [_docx_paragraph_text(p)[0] for p in tc if _local(p.tag) == "p"]
                    row_cells.append(" / ".join(p for p in cell_parts if p))
                if any(row_cells):
                    rows.append(row_cells)
            tbl_md = _md_table(rows)
            if tbl_md:
                blocks.append(tbl_md)
    if not blocks:
        notes.append("Word 文档中未检测到有效文字段落")
    return "\n\n".join(blocks)


def _col_ref_to_idx(ref: str) -> int:
    m = re.match(r"^([A-Za-z]+)", str(ref or ""))
    if not m:
        return -1
    idx = 0
    for ch in m.group(1).upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _parse_xlsx(raw: bytes, notes: List[str]) -> str:
    with _safe_open_zip(raw) as zf:
        names = set(zf.namelist())
        shared: List[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(_read_zip_member(zf, "xl/sharedStrings.xml"))
            for si in ss_root:
                if _local(si.tag) == "si":
                    shared.append("".join(el.text or "" for el in si.iter() if _local(el.tag) == "t"))

        rels_map: Dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rel_root = ET.fromstring(_read_zip_member(zf, "xl/_rels/workbook.xml.rels"))
            for rel in rel_root:
                rid = rel.attrib.get("Id", "")
                target = rel.attrib.get("Target", "").lstrip("/")
                if rid and target:
                    rels_map[rid] = target if target.startswith("xl/") else f"xl/{target}"

        sheets: List[tuple[str, str]] = []
        if "xl/workbook.xml" in names:
            wb_root = ET.fromstring(_read_zip_member(zf, "xl/workbook.xml"))
            for sh in wb_root.iter():
                if _local(sh.tag) != "sheet":
                    continue
                sname = sh.attrib.get("name") or f"工作表{len(sheets) + 1}"
                rid = next((v for k, v in sh.attrib.items() if _local(k) == "id"), "")
                path = rels_map.get(rid) or f"xl/worksheets/sheet{len(sheets) + 1}.xml"
                if path in names:
                    sheets.append((sname, path))

        if not sheets:
            sheet_paths = sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
            sheets = [(f"工作表{i + 1}", p) for i, p in enumerate(sheet_paths)]
        if not sheets:
            raise ValueError("Excel 工作簿未包含可读取的工作表。")

        sections: List[str] = []
        for sname, spath in sheets:
            sroot = ET.fromstring(_read_zip_member(zf, spath))
            rows: List[List[str]] = []
            for row_el in sroot.iter():
                if _local(row_el.tag) != "row":
                    continue
                row_vals: Dict[int, str] = {}
                seq_idx = 0
                for c_el in row_el:
                    if _local(c_el.tag) != "c":
                        continue
                    c_idx = _col_ref_to_idx(c_el.attrib.get("r", ""))
                    if c_idx < 0:
                        c_idx = seq_idx
                    seq_idx = c_idx + 1
                    c_type = c_el.attrib.get("t", "")
                    val = ""
                    if c_type == "inlineStr":
                        is_el = next((ch for ch in c_el if _local(ch.tag) == "is"), None)
                        if is_el is not None:
                            val = "".join(el.text or "" for el in is_el.iter() if _local(el.tag) == "t")
                    else:
                        v_el = next((ch for ch in c_el if _local(ch.tag) == "v"), None)
                        raw_v = v_el.text if v_el is not None and v_el.text is not None else ""
                        if c_type == "s" and raw_v.isdigit() and int(raw_v) < len(shared):
                            val = shared[int(raw_v)]
                        elif c_type == "b":
                            val = "TRUE" if raw_v == "1" else "FALSE"
                        else:
                            val = raw_v
                    if val != "":
                        row_vals[c_idx] = val
                if row_vals:
                    width = min(MAX_TABLE_COLS, max(row_vals.keys()) + 1)
                    rows.append([row_vals.get(i, "") for i in range(width)])
            tbl_md = _md_table(rows)
            if tbl_md:
                sections.append(f"## 工作表：{sname}\n\n{tbl_md}")
    if not sections:
        notes.append("Excel 工作簿中未检测到有效表格数据")
    return "\n\n".join(sections)


def _slide_text_lines(slide_root: ET.Element) -> List[str]:
    lines: List[str] = []
    seen: set[str] = set()
    for sp in slide_root.iter():
        sname = _local(sp.tag)
        if sname == "sp":
            paras: List[str] = []
            for p_el in sp.iter():
                if _local(p_el.tag) != "p":
                    continue
                txt = "".join(el.text or "" for el in p_el.iter() if _local(el.tag) == "t").strip()
                if txt:
                    paras.append(" ".join(txt.split()))
            for p in paras:
                if p not in seen:
                    seen.add(p)
                    lines.append(p)
        elif sname == "tbl":
            rows: List[List[str]] = []
            for tr in sp:
                if _local(tr.tag) != "tr":
                    continue
                cells: List[str] = []
                for tc in tr:
                    if _local(tc.tag) != "tc":
                        continue
                    cell_txt = " ".join(el.text or "" for el in tc.iter() if _local(el.tag) == "t").strip()
                    cells.append(" ".join(cell_txt.split()))
                if any(cells):
                    rows.append(cells)
            tbl_md = _md_table(rows)
            if tbl_md and tbl_md not in seen:
                seen.add(tbl_md)
                lines.append(tbl_md)
    return lines


def _parse_pptx(raw: bytes, notes: List[str]) -> str:
    with _safe_open_zip(raw) as zf:
        names = set(zf.namelist())
        slide_entries: List[tuple[int, str]] = []
        for n in names:
            m = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n)
            if m:
                slide_entries.append((int(m.group(1)), n))
        slide_entries.sort(key=lambda pair: pair[0])
        if not slide_entries:
            raise ValueError("PPTX 文件中未找到幻灯片页。")

        sections: List[str] = []
        for s_num, spath in slide_entries:
            sroot = ET.fromstring(_read_zip_member(zf, spath))
            lines = _slide_text_lines(sroot)
            rel_path = f"ppt/slides/_rels/slide{s_num}.xml.rels"
            if rel_path in names:
                rel_root = ET.fromstring(_read_zip_member(zf, rel_path))
                for rel in rel_root:
                    if rel.attrib.get("Type", "").endswith("/notesSlide"):
                        target = rel.attrib.get("Target", "").replace("../", "ppt/")
                        if target in names:
                            nroot = ET.fromstring(_read_zip_member(zf, target))
                            note_lines = [
                                ln for ln in _slide_text_lines(nroot)
                                if not ln.isdigit()
                            ]
                            if note_lines:
                                lines.append("讲稿备注：" + "；".join(note_lines[:4]))
            if lines:
                sections.append(f"## 第 {s_num} 页\n\n" + "\n".join(lines))
    if not sections:
        notes.append("PPTX 幻灯片中未提取到可选中文字")
    return "\n\n".join(sections)


def _parse_pdf(raw: bytes, notes: List[str]) -> str:
    pdftotext = shutil.which("pdftotext")
    if not pdftotext:
        raise ValueError("本机未检测到 pdftotext 工具，暂无法直接解析 PDF。")
    with tempfile.TemporaryDirectory() as tmp:
        pdf_path = Path(tmp) / "input.pdf"
        pdf_path.write_bytes(raw)
        try:
            proc = subprocess.run(
                [pdftotext, "-layout", "-nopgbrk", str(pdf_path), "-"],
                capture_output=True,
                timeout=15,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("PDF 文本提取超时，请拆分后上传。") from exc
    if proc.returncode != 0:
        raise ValueError("PDF 解析失败，请确认文件未损坏且未加密。")
    raw_text = _decode_text(proc.stdout)
    lines = [ln.rstrip() for ln in raw_text.splitlines()]
    collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not collapsed:
        raise ValueError("该 PDF 未检测到可选中文本（可能是扫描图片版），请先 OCR 或转为文本后上传。")
    notes.append("已通过 pdftotext 提取 PDF 文本")
    return collapsed


def _parse_csv(raw: bytes, delimiter: str, notes: List[str]) -> str:
    txt = _decode_text(raw)
    rows = list(csv.reader(io.StringIO(txt), delimiter=delimiter))
    md = _md_table(rows)
    if not md:
        notes.append("表格文件为空")
        return ""
    return md


def _clip_at_boundary(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    cut = text.rfind("\n", 0, max_chars)
    if cut < int(max_chars * 0.7):
        cut = max_chars
    return text[:cut].rstrip(), True


def parse_uploaded_document(filename: str, raw_bytes: bytes, *, max_chars: int = 60000) -> Dict[str, Any]:
    """Extract clean Markdown/plain text from uploaded business documents without cloud calls."""
    if not raw_bytes:
        raise ValueError("上传文件为空，请选择包含内容的文件。")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("上传文件超过 15 MB 大小限制，请拆分或压缩后重试。")

    safe_name = Path(filename or "document.txt").name
    ext = Path(safe_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"暂不支持 {ext or '未知'} 格式；支持 .docx / .xlsx / .pptx / .pdf / .csv / .tsv / .txt / .md / .json。"
        )

    notes: List[str] = []
    if ext in {".txt", ".md", ".json"}:
        extracted = _decode_text(raw_bytes).strip()
    elif ext == ".csv":
        extracted = _parse_csv(raw_bytes, ",", notes)
    elif ext == ".tsv":
        extracted = _parse_csv(raw_bytes, "\t", notes)
    elif ext == ".docx":
        extracted = _parse_docx(raw_bytes, notes)
    elif ext == ".xlsx":
        extracted = _parse_xlsx(raw_bytes, notes)
    elif ext == ".pptx":
        extracted = _parse_pptx(raw_bytes, notes)
    elif ext == ".pdf":
        extracted = _parse_pdf(raw_bytes, notes)
    else:
        raise ValueError(f"暂不支持 {ext} 格式。")

    if not extracted.strip():
        raise ValueError(f"文件《{safe_name}》未提取到有效文本内容。")

    orig_len = len(extracted)
    final_text, truncated = _clip_at_boundary(extracted, max_chars)
    if truncated:
        notes.append(f"原文档共 {orig_len:,} 字，已按整行截断至 {len(final_text):,} 字上限")

    return {
        "text": final_text,
        "filename": safe_name,
        "format": ext.lstrip("."),
        "char_count": len(final_text),
        "original_char_count": orig_len,
        "truncated": truncated,
        "notes": notes,
    }
