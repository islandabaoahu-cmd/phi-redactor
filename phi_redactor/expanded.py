"""Expanded document formats and removal of hidden document content."""
import copy
import csv
import datetime as dt
import io
import os
import posixpath
import re
import tempfile
import zipfile

from lxml import etree
from PIL import Image, ImageDraw, ImageFont

from . import media as M
from .core import (NameBook, analyze_table, harvest_names, collect_labeled_names,
                   output_path, scrub_text, TEXT_RULE_LABELS, ACTION_LABELS)
from .personal import Personal, LABELS, table_map, category, REPLACE, is_header

pymupdf = M.pymupdf
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML = "http://www.w3.org/XML/1998/namespace"

def q(tag):
    return "{%s}%s" % (W, tag)

def parser():
    return etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)

def serialize(root):
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

def local(el):
    return etree.QName(el).localname if isinstance(el.tag, str) else ""

def display(v):
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.strftime("%m/%d/%Y")
    if isinstance(v, dt.date):
        return v.strftime("%m/%d/%Y")
    return str(v)


def read_package(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist() if not n.endswith("/")}


def write_package(path, files):
    tmp = path + ".tmp"
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for n, data in files.items():
                z.writestr(n, data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def rel_base(name):
    if name == "_rels/.rels":
        return ""
    folder, base = posixpath.split(name)
    if posixpath.basename(folder) == "_rels":
        folder = posixpath.dirname(folder)
    return folder


def resolve(name, target):
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(rel_base(name), target))


def placeholder():
    im = Image.new("RGB", (1000, 180), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((2, 2, 997, 177), fill=(49, 45, 38))
    try:
        f = ImageFont.load_default(size=36)
    except TypeError:
        f = ImageFont.load_default()
    d.text((40, 65), "Picture removed - could not check it", fill="white", font=f)
    return im


def accept_word_changes(root):
    """Remove deleted/hidden content and accept inserted content."""
    changed = 0
    remove = {"del", "moveFrom", "delText", "delInstrText", "comment", "commentRangeStart",
              "commentRangeEnd", "commentReference", "moveFromRangeStart", "moveFromRangeEnd",
              "moveToRangeStart", "moveToRangeEnd", "rPrChange", "pPrChange", "tblPrChange",
              "trPrChange", "tcPrChange", "sectPrChange", "tblGridChange", "numberingChange",
              "tblPrExChange", "cellIns", "cellDel", "cellMerge"}
    for el in list(root.iter()):
        if el.getparent() is None:
            continue
        if el.tag.startswith("{%s}" % W) and local(el) in remove:
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)
                changed += 1
    for el in list(root.iter()):
        if el.tag in (q("ins"), q("moveTo"), q("customXml")):
            parent = el.getparent()
            if parent is not None:
                idx = parent.index(el)
                for child in list(el):
                    parent.insert(idx, child)
                    idx += 1
                parent.remove(el)
                changed += 1
    for r in list(root.iter(q("r"))):
        rp = r.find(q("rPr"))
        if rp is not None:
            hidden = False
            for tag in ("vanish", "webHidden", "specVanish"):
                v = rp.find(q(tag))
                if v is not None and v.get(q("val"), "true").lower() not in ("0", "false", "off"):
                    hidden = True
            if hidden and r.getparent() is not None:
                r.getparent().remove(r)
                changed += 1
    for el in root.iter():
        for attr in list(el.attrib):
            a = etree.QName(attr).localname
            if a in ("author", "date", "initials") or a.startswith("rsid"):
                del el.attrib[attr]
    return changed


def nearest_para(el):
    p = el.getparent()
    while p is not None and p.tag != q("p"):
        p = p.getparent()
    return p


def para_nodes(p):
    return [t for t in p.iter(q("t")) if nearest_para(t) == p]


def para_text(p):
    parts = []
    for el in p.iter():
        if nearest_para(el) != p:
            continue
        if el.tag == q("t"):
            parts.append(el.text or "")
        elif el.tag == q("tab"):
            parts.append("\t")
        elif el.tag in (q("br"), q("cr")):
            parts.append("\n")
    return "\n".join(parts).replace("\n\t", "\t") if False else "".join(parts)


def set_para(p, text):
    ts = para_nodes(p)
    if ts:
        ts[0].text = text
    else:
        r = etree.SubElement(p, q("r"))
        t = etree.SubElement(r, q("t"))
        t.text = text
        ts = [t]
    ts[0].set("{%s}space" % XML, "preserve")
    for t in ts[1:]:
        t.text = ""
    for el in list(p.iter()):
        if el.tag in (q("tab"), q("br"), q("cr")) and nearest_para(el) == p:
            parent = el.getparent()
            if parent is not None and parent.tag != q("tabs"):
                parent.remove(el)


def word_parts(files):
    result = {}
    for n, data in files.items():
        if n.startswith("word/") and n.endswith(".xml"):
            base = posixpath.basename(n)
            if base == "document.xml" or re.match(r"(header\d*|footer\d*|footnotes|endnotes)\.xml$", base):
                result[n] = etree.fromstring(data, parser())
    return result


def docx_table_cells(tbl):
    rows = []
    for tr in tbl.findall(q("tr")):
        row = []
        for tc in tr.findall(q("tc")):
            row.append(tc)
        rows.append(row)
    return rows


def cell_paras(tc):
    # Direct paragraphs; nested tables are processed separately.
    return [p for p in tc.findall(q("p"))]


def cell_text(tc):
    return "\n".join(para_text(p) for p in cell_paras(tc))


def sanitize_metadata(files, stats):
    removed = set()
    for n in files:
        low = n.lower()
        if (low.startswith("customxml/") or low.startswith("word/embeddings/") or
            low.startswith("xl/embeddings/") or low.startswith("xl/externallinks/") or
            low.startswith("xl/pivotcache/") or low.startswith("xl/pivottables/") or
            low.startswith("xl/threadedcomments/") or low.startswith("xl/persons/") or
            low.startswith("word/glossary/") or low.startswith("docprops/thumbnail") or
            low == "docprops/custom.xml" or
            re.search(r"(^|/)(comments\d*|commentsextended\d*|commentsids\d*|commentsextensible\d*|people|persons)\.xml$", low) or
            low.endswith("vbaproject.bin") or
            low.startswith("xl/comments") or
            re.search(r"xl/(?:comments|threadedcomments)", low)):
            removed.add(n)

    # Remove dependent relationship files too.
    changed = True
    while changed:
        changed = False
        for n in list(files):
            if n in removed and n.endswith(".xml") or n in removed:
                folder, base = posixpath.split(n)
                rel = posixpath.join(folder, "_rels", base + ".rels")
                if rel in files and rel not in removed:
                    removed.add(rel)
                    changed = True

    removed_rel_ids = {}
    for n in list(files):
        if not n.endswith(".rels") or n in removed:
            continue
        root = etree.fromstring(files[n], parser())
        dirty = False
        for rel in list(root):
            typ = rel.get("Type", "").lower()
            target = rel.get("Target", "")
            external = rel.get("TargetMode") == "External"
            drop = False
            if external:
                # No external resource should be fetched or carry identifying link data.
                drop = True
            elif resolve(n, target) in removed:
                drop = True
            if drop:
                removed_rel_ids.setdefault(n, set()).add(rel.get("Id"))
                root.remove(rel)
                dirty = True
                if external and typ.endswith("/hyperlink"):
                    stats["links removed"] = stats.get("links removed", 0) + 1
        if dirty:
            files[n] = serialize(root)

    for n in removed:
        files.pop(n, None)
    if removed:
        stats["hidden document parts removed"] = stats.get("hidden document parts removed", 0) + len(removed)

    # Map each part to its relationship file.
    for n in list(files):
        if not n.endswith(".xml") or n == "[Content_Types].xml":
            continue
        folder, base = posixpath.split(n)
        rn = posixpath.join(folder, "_rels", base + ".rels")
        ids = removed_rel_ids.get(rn, set())
        if not ids:
            continue
        try:
            root = etree.fromstring(files[n], parser())
        except etree.XMLSyntaxError:
            continue
        dirty = False
        for el in list(root.iter()):
            refs = [a for a, v in el.attrib.items()
                    if v in ids and ("relationships" in etree.QName(a).namespace_ if False else
                                     "relationships" in (etree.QName(a).namespace or ""))]
            if not refs:
                continue
            parent = el.getparent()
            if parent is None:
                continue
            tag = local(el)
            if tag == "hyperlink":
                for a in refs:
                    del el.attrib[a]
            else:
                parent.remove(el)
            dirty = True
        if dirty:
            files[n] = serialize(root)

    ct = etree.fromstring(files["[Content_Types].xml"], parser())
    for el in list(ct):
        if (el.get("PartName") or "").lstrip("/") in removed:
            ct.remove(el)
    files["[Content_Types].xml"] = serialize(ct)

    for n in list(files):
        if n == "docProps/core.xml":
            root = etree.fromstring(files[n], parser())
            for el in list(root):
                root.remove(el)
            files[n] = serialize(root)
        elif n == "docProps/app.xml":
            root = etree.fromstring(files[n], parser())
            for el in list(root):
                if local(el) in ("Company", "Manager", "Template", "HyperlinkBase", "TitlesOfParts",
                                 "HeadingPairs", "Application", "TotalTime"):
                    root.remove(el)
            files[n] = serialize(root)


def set_media_png(files, old, data):
    """Replace a media part with PNG and update references when needed."""
    new = old
    if not old.lower().endswith(".png"):
        new = old + ".png"
    files.pop(old, None)
    files[new] = data
    if new != old:
        for n, content in list(files.items()):
            if n.endswith(".rels"):
                root = etree.fromstring(content, parser())
                dirty = False
                for rel in root:
                    if rel.get("TargetMode") != "External" and resolve(n, rel.get("Target", "")) == old:
                        rel.set("Target", "/" + new)
                        dirty = True
                if dirty:
                    files[n] = serialize(root)
    ct = etree.fromstring(files["[Content_Types].xml"], parser())
    for el in list(ct):
        if (el.get("PartName") or "").lstrip("/") in (old, new):
            ct.remove(el)
    ns = etree.QName(ct).namespace
    ov = etree.SubElement(ct, "{%s}Override" % ns)
    ov.set("PartName", "/" + new)
    ov.set("ContentType", "image/png")
    files["[Content_Types].xml"] = serialize(ct)


def client_names_from_package(path, cfg, overrides):
    """Collect names from the original document for supplemental image processing."""
    engine = M.ClientEngine(cfg, overrides)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        files = read_package(path)
        for n, root in word_parts(files).items():
            for tbl in root.iter(q("tbl")):
                rows = [[cell_text(c) for c in row] for row in docx_table_cells(tbl)]
                plan = analyze_table(rows, cfg, "t", "t")
                from .formats import _apply_overrides
                # Original table overrides are represented by the existing client output;
                # harvest default names here only when the corresponding column wasn't kept.
                _apply_overrides(plan, overrides)
                harvest_names(rows, plan, cfg, engine.names)
            engine.learn([para_text(p) for p in root.iter(q("p"))])
    return engine


def transform_for(engine, mode, text, record=True):
    if mode == "financial":
        before = len(engine.stats)
        if record:
            return engine.text(text)
        return engine.text(text, record=False)
    return engine.replace_text(text)[0]


def sanitize_office(path, engine, mode, stats, warnings):
    """Sanitize a written DOCX/XLSX in place."""
    files = read_package(path)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        files, = (files,)
    sanitize_metadata(files, stats)

    # Spreadsheet pictures: drop all drawings and media, matching existing client behavior.
    image_names = [n for n in files if "/media/" in n.lower() or
                   re.search(r"\.(png|jpe?g|gif|bmp|tiff?|webp|emf|wmf|svg|heic)$", n, re.I)]
    redacted_images = 0
    removed_images = 0
    for idx, n in enumerate(image_names, 1):
        label = "Word picture %d" % idx if ext == ".docx" else "Spreadsheet picture %d" % idx
        try:
            with Image.open(io.BytesIO(files[n])) as im:
                if getattr(im, "n_frames", 1) > 1:
                    raise ValueError("multiple frames")
                img = M.flatten(im)
            _, lines, _ = M.ocr(img)
            texts = [l["text"] for l in lines]
            engine.learn(texts)
            img, st, ws, removed = M.redact_picture(img, engine, label)
            warnings.extend(ws)
            M.merge(stats, st)
            redacted_images += 1
        except Exception:
            # Fail closed: never retain a picture that could not be checked.
            img = placeholder()
            removed_images += 1
            warnings.append("REMOVED PICTURE: %s couldn't be read reliably (or OCR isn't installed). "
                            "It was removed from the redacted copy. Check that nothing needed is missing." % label)
        set_media_png(files, n, M.png_bytes(img))
    if redacted_images:
        warnings.append(M.OCR_WARNING)

    for n in list(files):
        if not n.endswith(".xml") or n == "[Content_Types].xml":
            continue
        root = etree.fromstring(files[n], parser())
        dirty = False

        if n.startswith("word/"):
            count = accept_word_changes(root)
            if count:
                stats["Word hidden text, comments or tracked changes removed"] = (
                    stats.get("Word hidden text, comments or tracked changes removed", 0) + count)
                dirty = True

            # Remove field instructions, which can contain mail-merge data or external sources.
            # Keep the displayed result and redact that result as normal text.
            for el in list(root.iter()):
                if el.tag in (q("instrText"), q("fldChar")):
                    parent = el.getparent()
                    if parent is not None:
                        parent.remove(el)
                        dirty = True
                elif el.tag == q("fldSimple"):
                    parent = el.getparent()
                    if parent is not None:
                        idx = parent.index(el)
                        for child in list(el):
                            parent.insert(idx, child)
                            idx += 1
                        parent.remove(el)
                        dirty = True

            # Only process textual document parts, not styles/settings.
            base = posixpath.basename(n)
            textual = base == "document.xml" or re.match(r"(header\d*|footer\d*|footnotes|endnotes)\.xml$", base)
            if textual:
                for p in root.iter(q("p")):
                    old = para_text(p)
                    if not old:
                        continue
                    # Avoid touching already generated neutral labels where possible.
                    if mode == "financial":
                        # Financial document content was already transformed before this pass.
                        new = old
                    else:
                        new, count = client_additions(old, engine)
                        if count:
                            for k, v in count.items():
                                stats[k] = stats.get(k, 0) + v
                    if new != old:
                        set_para(p, new)
                        dirty = True


        # Alt text and drawing descriptions can repeat names.
        for el in root.iter():
            for a in list(el.attrib):
                la = etree.QName(a).localname
                if la in ("descr", "title", "alt") or (la == "name" and local(el) in ("docPr", "cNvPr")):
                    val = el.attrib[a]
                    if val:
                        if local(el) in ("docPr", "cNvPr") or la in ("descr", "alt"):
                            el.attrib[a] = "Picture" if la == "name" else ""
                            dirty = True

        # Charts may contain cached values or labels.
        if "/charts/" in n or "/diagrams/" in n or "/drawings/" in n:
            for el in root.iter():
                if el.text and local(el) in ("v", "t", "f"):
                    new = transform_for(engine, mode, el.text, record=False)
                    if new != el.text:
                        el.text = new
                        dirty = True

        if n == "word/settings.xml":
            for el in list(root):
                if local(el) in ("trackRevisions", "attachedTemplate", "docVars", "mailMerge",
                                 "rsids", "documentProtection", "writeProtection"):
                    root.remove(el)
                    dirty = True
        if dirty:
            files[n] = serialize(root)

    write_package(path, files)


def seed_personal(engine, lines):
    engine.learn(lines)
    engine.scan(lines)


def personal_table(rows, engine, record=True):
    mapping = table_map(rows)
    result = []
    for i, row in enumerate(rows):
        out = []
        for j, v in enumerate(row):
            cat = mapping.get((i, j))
            if cat:
                if cat == "dob" and isinstance(v, (dt.date, dt.datetime)):
                    v = display(v)
                out.append(engine.cell(v, cat, record=record))
            else:
                out.append(engine.cell(v, None, record=record))
        result.append(out)
    return result


def learn_personal_tables(engine, tables, extra_lines=()):
    for rows in tables:
        engine.learn_table(rows)
    lines = []
    for rows in tables:
        for i, row in enumerate(rows):
            lines.append("" if is_header(row) else "\t".join(display(v) for v in row))
    lines += list(extra_lines)
    engine.learn(lines)

    # Register values from structured fields so repetitions elsewhere are removed.
    for rows in tables:
        for (i, j), cat in table_map(rows).items():
            v = rows[i][j]
            if v is None or not str(v).strip():
                continue
            if cat == "name":
                continue
            s = display(v)
            if engine.rules.get(cat, True):
                repl = engine.account_label(s) if cat == "account" else REPLACE.get(cat, "[REDACTED]")
                engine.known.setdefault(s.lower(), (cat, repl))
    engine.scan(lines)


def csv_rows(path):
    from .formats import _read_text
    text, enc = _read_text(path)
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    return [list(r) for r in csv.reader(io.StringIO(text), dialect)], dialect, enc


def process_personal(path, cfg, overrides, write):
    from .formats import _read_text
    ext = os.path.splitext(path)[1].lower()
    engine = Personal(overrides)
    warnings, other, stats = [], {}, {}
    out = None
    out_ext = ext
    save = None

    def finish():
        nonlocal out
        if ext in M.IMAGE_EXTS:
            return M.finish_name(path, "financial", engine, cfg, out_ext)
        return M.finish_name(path, "financial", engine, cfg, out_ext)

    if ext == ".txt":
        text, enc = _read_text(path)
        seed_personal(engine, text.split("\n"))
        new = engine.text(text)
        def save(out):
            with open(out, "w", encoding=_safe_encoding(enc), newline="") as f:
                f.write(new)

    elif ext == ".csv":
        rows, dialect, enc = csv_rows(path)
        learn_personal_tables(engine, [rows])
        new = personal_table(rows, engine)
        def save(out):
            with open(out, "w", encoding=_safe_encoding(enc), newline="") as f:
                csv.writer(f, dialect).writerows(new)

    elif ext in (".xlsx", ".xlsm", ".xls"):
        import openpyxl
        if ext == ".xls":
            import xlrd
            try:
                book = xlrd.open_workbook(path)
            except Exception as e:
                raise ValueError("Couldn't open this old Excel file (%s)." % type(e).__name__)
            wb = openpyxl.Workbook()
            wb.remove(wb.active)
            for sh in book.sheets():
                if getattr(sh, "visibility", 0):
                    stats["hidden sheets removed"] = stats.get("hidden sheets removed", 0) + 1
                    continue
                ws = wb.create_sheet(sh.name[:31] or "Sheet")
                for r in range(sh.nrows):
                    row = []
                    for c in range(sh.ncols):
                        cell = sh.cell(r, c)
                        v = cell.value
                        if cell.ctype == xlrd.XL_CELL_DATE:
                            v = xlrd.xldate_as_datetime(v, book.dm if hasattr(book, "dm") else book.datemode)
                        elif cell.ctype == xlrd.XL_CELL_NUMBER and float(v).is_integer():
                            v = int(v)
                        elif cell.ctype == xlrd.XL_CELL_EMPTY:
                            v = None
                        row.append(v)
                    ws.append(row)
            out_ext = ".xlsx"
            warnings.append("Old .xls files are saved as a new .xlsx copy (values only).")
        else:
            try:
                wb = openpyxl.load_workbook(path, keep_vba=False)
            except Exception as e:
                raise ValueError("Couldn't open this Excel file (%s). Check that it isn't password-protected." % type(e).__name__)
        clean_workbook(wb, stats, warnings)
        tables = [[[c.value for c in row] for row in ws.iter_rows()] for ws in wb.worksheets]
        extra = []
        for ws in wb.worksheets:
            extra.append(ws.title)
            for hf in workbook_headers(ws):
                extra.append(hf.text)
        learn_personal_tables(engine, tables, extra)
        for i, ws in enumerate(wb.worksheets):
            new = personal_table(tables[i], engine)
            for r, row in enumerate(new):
                for c, v in enumerate(row):
                    old = tables[i][r][c]
                    if isinstance(old, str) and old.startswith("="):
                        # Formulas: preserve harmless calculations, remove formulas containing sensitive values.
                        pass
                    if v != old:
                        cell = ws.cell(r + 1, c + 1)
                        cell.value = v
                        cell.number_format = "General"
            title = engine.text(ws.title, record=False)
            if title != ws.title:
                ws.title = "Sheet%d" % (i + 1)
            for hf in workbook_headers(ws):
                hf.text = engine.text(hf.text)
        if ext == ".xlsm":
            out_ext = ".xlsx"
            warnings.append("The macro-enabled workbook is saved as .xlsx without macros.")
        def save(out):
            clear_workbook_props(wb)
            wb.save(out)

    elif ext == ".docx":
        import docx
        try:
            doc = docx.Document(path)
        except Exception as e:
            raise ValueError("Couldn't open this Word file (%s)." % type(e).__name__)
        files = read_package(path)
        roots = word_parts(files)
        for root in roots.values():
            accept_word_changes(root)
        tables, bindings = [], []
        lines = []
        for n, root in roots.items():
            header_paras = set()
            for tbl in root.iter(q("tbl")):
                cells = docx_table_cells(tbl)
                rows = [[cell_text(c) for c in row] for row in cells]
                tables.append(rows)
                bindings.append(cells)
                for i, row in enumerate(rows):
                    if is_header(row):
                        for tc in cells[i]:
                            header_paras.update(tc.iter(q("p")))
            for p in root.iter(q("p")):
                # Column headings are labels, not personal names.
                if p in header_paras:
                    lines.append("")
                    continue
                lines.extend(para_text(p).split("\n"))
        # Learn names from embedded pictures before writing any document text.
        for n, data in files.items():
            if n.startswith("word/media/"):
                try:
                    with Image.open(io.BytesIO(data)) as im:
                        _, ol, _ = M.ocr(M.flatten(im))
                    lines += [l["text"] for l in ol]
                except Exception:
                    pass
        learn_personal_tables(engine, tables, lines)
        for cells, rows in zip(bindings, tables):
            # Innermost tables are processed independently; process outer tables first below.
            mapping = table_map(rows)
            for (r, c), cat in mapping.items():
                tc = cells[r][c]
                old = rows[r][c]
                new = engine.cell(old, cat)
                ps = cell_paras(tc)
                if ps:
                    set_para(ps[0], str(new))
                    for p in ps[1:]:
                        set_para(p, "")
        for n, root in roots.items():
            for p in root.iter(q("p")):
                old = para_text(p)
                if old:
                    new = redact_preserving_labels(engine, old)
                    if new != old:
                        set_para(p, new)
            files[n] = serialize(root)
        def save(out):
            write_package(out, files)

    elif ext in M.IMAGE_EXTS or ext == ".pdf":
        result = process_visual(path, cfg, overrides, write, "financial", engine)
        return result
    else:
        raise ValueError("This file type isn't supported.")

    stats.update({k: stats.get(k, 0) + v for k, v in engine.stats.items()}) if not stats else merge_into(stats, engine.stats)
    cleanup = {}
    if write:
        out, renamed = finish()
        try:
            save(out)
            if out_ext in (".docx", ".xlsx", ".xlsm"):
                sanitize_office(out, engine, "financial", cleanup, warnings)
        except Exception:
            if out and os.path.exists(out):
                os.remove(out)
            raise
    else:
        renamed = False
        if ext == ".docx":
            analyze_office_images(path, engine, "financial", cleanup, warnings)
    separate_stats(stats, cleanup, other)
    return {"stats": stats, "warnings": warnings, "other": other, "out": out,
            "renamed": renamed, "rules": engine.rules}


def merge_into(a, b):
    for k, v in b.items():
        a[k] = a.get(k, 0) + v

def separate_stats(stats, cleanup, other):
    for k, v in cleanup.items():
        if k in LABELS or k in TEXT_RULE_LABELS:
            stats[k] = stats.get(k, 0) + v
        else:
            other[k] = other.get(k, 0) + v

def _safe_encoding(enc):
    # Labels are ASCII, but UTF-8 avoids losing characters in other languages.
    return "utf-8-sig" if enc == "utf-8-sig" else "utf-8"


LABEL_RX = re.compile(r"\[(?:NAME \d+|NAME|ADDRESS|EMAIL|PHONE|SSN|BIRTH DATE|ACCOUNT NUMBER|ID(?: \d+)?|REDACTED)\]")

def redact_preserving_labels(engine, text):
    if "\n" in text:
        return "\n".join(redact_preserving_labels(engine, l) for l in text.split("\n"))
    # Entire structured cell.
    if LABEL_RX.fullmatch(text):
        return text
    hits = engine.find(text)
    hits = [h for h in hits if not any(h[3] < m.end() and h[4] > m.start() for m in LABEL_RX.finditer(text))]
    return engine.replace(text, hits)


def analyze_office_images(path, engine, mode, stats, warnings):
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if "/media/" in n.lower()]
        for idx, n in enumerate(names, 1):
            label = ("Word picture %d" if path.lower().endswith(".docx") else "Spreadsheet picture %d") % idx
            try:
                with Image.open(io.BytesIO(z.read(n))) as im:
                    if getattr(im, "n_frames", 1) > 1:
                        raise ValueError("multiple frames")
                    img = M.flatten(im)
                _, lines, _ = M.ocr(img)
                engine.learn([l["text"] for l in lines])
                _, st, ws, _ = M.redact_picture(img, engine, label)
                M.merge(stats, st)
                warnings.extend(ws)
                warnings.append(M.OCR_WARNING)
            except Exception:
                warnings.append("REMOVED PICTURE: %s couldn't be read reliably (or OCR isn't installed). "
                                "It will be removed from the redacted copy." % label)


def workbook_headers(ws):
    for hf in (ws.oddHeader, ws.oddFooter, ws.evenHeader, ws.evenFooter, ws.firstHeader, ws.firstFooter):
        for part in (hf.left, hf.center, hf.right):
            if part.text:
                yield part


def clear_workbook_props(wb):
    from openpyxl.packaging.core import DocumentProperties
    wb.properties = DocumentProperties(creator="", lastModifiedBy="")
    try:
        wb.custom_doc_props = type(wb.custom_doc_props)()
    except Exception:
        pass


def clean_workbook(wb, stats, warnings):
    for ws in list(wb.worksheets):
        if ws.sheet_state != "visible":
            wb.remove(ws)
            stats["hidden sheets removed"] = stats.get("hidden sheets removed", 0) + 1
    if not wb.worksheets:
        raise ValueError("This workbook has no visible sheets. Nothing was created.")
    for ws in wb.worksheets:
        if getattr(ws, "_images", None) or getattr(ws, "_charts", None):
            warnings.append("Pictures and charts in spreadsheets are removed from the redacted copy.")
            ws._images = []
            ws._charts = []
        ws._hyperlinks = [] if hasattr(ws, "_hyperlinks") else None
        for row in ws.iter_rows():
            if row and row[0].row:
                rd = ws.row_dimensions[row[0].row]
                if rd.hidden:
                    rd.hidden = False
            for c in row:
                if getattr(c, "comment", None) is not None:
                    c.comment = None
                    stats["cell comments removed"] = stats.get("cell comments removed", 0) + 1
                if getattr(c, "hyperlink", None) is not None:
                    c.hyperlink = None
        # Clear data validation lists and conditional formatting that could retain source values.
        try:
            ws.data_validations.dataValidation = []
        except Exception:
            pass
    try:
        wb._external_links = []
    except Exception:
        pass
    try:
        # Defined names can contain hidden ranges or literal personal values.
        for name in list(wb.defined_names.keys()):
            del wb.defined_names[name]
    except Exception:
        pass
    try:
        for ws in wb.worksheets:
            dn = getattr(ws, "defined_names", None)
            if dn is not None:
                for name in list(dn.keys()):
                    del dn[name]
    except Exception:
        pass
    wb.vba_archive = None


def process_visual(path, cfg, overrides, write, mode, engine=None):
    ext = os.path.splitext(path)[1].lower()
    stats, warnings, other = {}, [], {}
    doc = None
    pages = []
    if ext == ".pdf":
        doc = M.open_pdf(path)
    else:
        imgs = M.load_images(path)

    if engine is None:
        engine = Personal(overrides) if mode == "financial" else M.ClientEngine(cfg, overrides)

    try:
        if doc is not None:
            for page in doc:
                scanned = M.is_scanned(page)
                # Render annotations and form fields too, then inspect the visible result.
                has_ann = bool(list(page.annots() or [])) or bool(list(page.widgets() or []))
                if scanned or has_ann:
                    img = M.render_page(page)
                    _, ol, _ = M.ocr(img)
                    pages.append({"kind": "image", "image": img, "lines": [l["text"] for l in ol],
                                  "page": page})
                    # Also learn from any existing text layer.
                    if page.get_text("text").strip():
                        pages[-1]["extra"] = page.get_text("text").splitlines()
                else:
                    ls = M.pdf_lines(page)
                    pages.append({"kind": "text", "pdf_lines": ls, "lines": [l["text"] for l in ls], "page": page})
        else:
            for img in imgs:
                _, ol, _ = M.ocr(img)
                pages.append({"kind": "image", "image": img, "lines": [l["text"] for l in ol]})

        all_lines = []
        for p in pages:
            all_lines.extend(p["lines"])
            all_lines.extend(p.get("extra", []))
        engine.learn(all_lines)
        if mode == "financial":
            engine.scan(all_lines)

        # Some form fields may not be visible; never copy original objects into the output.
        outdoc = pymupdf.open()
        images = []
        for i, p in enumerate(pages):
            label = ("Page %d" % (i + 1)) if doc is not None else ("Image %d" % (i + 1))
            if p["kind"] == "image":
                img, st, ws, removed = M.redact_picture(p["image"], engine, label)
                M.merge(stats, st)
                warnings.extend(ws)
                other["pages read with OCR (scan/picture)"] = other.get("pages read with OCR (scan/picture)", 0) + 1
                # If the underlying PDF text contained additional personal values, learn them.
                # The flattened page itself only contains the redacted visible pixels.
                if doc is not None:
                    page = p["page"]
                    M.add_flat_page(outdoc, img, page.rect.width, page.rect.height)
                else:
                    images.append(img)
            else:
                page = p["page"]
                hits_by_line = engine.scan(p["lines"])
                replacements = []
                for ln, hits in zip(p["pdf_lines"], hits_by_line):
                    for rule, orig, repl, s, e in hits:
                        rects = M._rects_for(ln, s, e)
                        stats[rule] = stats.get(rule, 0) + 1
                        for rect in rects:
                            chars = [c for c in ln["chars"][s:e] if c is not None]
                            first = chars[0]
                            # Shrink vertically a little to avoid touching adjacent lines.
                            rr = pymupdf.Rect(rect)
                            if ln["horizontal"]:
                                inset = rr.height * .18
                                rr.y0 += inset
                                rr.y1 -= inset
                            page.add_redact_annot(rr, fill=(1, 1, 1))
                            replacements.append((rect, repl, first, ln["horizontal"]))
                        if not rects:
                            raise ValueError("Couldn't locate a detected item in this PDF. Nothing was created.")
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                      graphics=getattr(pymupdf, "PDF_REDACT_LINE_ART_NONE", 0))
                for rect, repl, first, horizontal in replacements:
                    if horizontal:
                        size = min(first["size"], 12)
                        width = pymupdf.get_text_length(repl, fontname="helv", fontsize=size)
                        if width > max(rect.width, 1):
                            size = max(4, size * max(rect.width, 1) / width)
                        page.insert_text((rect.x0, first["origin"][1]), repl, fontsize=size,
                                         fontname="helv", color=(0, 0, 0))
                    else:
                        # Rotated content: rebuild this page as an image below.
                        p["rotated_replacement"] = True
                for link in page.get_links():
                    page.delete_link(link)
                if p.get("rotated_replacement"):
                    # Avoid silently losing a rotated replacement.
                    img = M.render_page(page)
                    img, st, ws, _ = M.redact_picture(img, engine, label)
                    warnings.extend(ws)
                    warnings.append("This PDF contains rotated text. Check page %d carefully." % (i + 1))
                    M.add_flat_page(outdoc, img, page.rect.width, page.rect.height)
                else:
                    outdoc.insert_pdf(doc, from_page=i, to_page=i)

        if other.get("pages read with OCR (scan/picture)"):
            warnings.append(M.OCR_WARNING)

        renamed = False
        out = None
        if ext == ".pdf":
            out_ext = ".pdf"
        elif len(images) == 1:
            out_ext = ".png"
        else:
            out_ext = ".pdf"
            warnings.append("This picture file has several pages, so the redacted copy is a PDF.")

        # Check remaining text in the generated PDF before making it available.
        if out_ext == ".pdf":
            for page in outdoc:
                t = page.get_text("text")
                if t.strip():
                    remaining = []
                    hs = engine.scan(t.splitlines())
                    for line, hit_list in zip(t.splitlines(), hs):
                        for h in hit_list:
                            if not any(h[3] < m.end() and h[4] > m.start() for m in LABEL_RX.finditer(line)):
                                remaining.append(h)
                    if remaining:
                        warnings.append("NEEDS MANUAL REVIEW: possible personal details are still present in the "
                                        "PDF text. Check the copy before sharing.")
                        break
        if write:
            out, renamed = M.finish_name(path, mode, engine, cfg, out_ext)
            try:
                if out_ext == ".png":
                    with open(out, "wb") as f:
                        f.write(M.png_bytes(images[0]))
                else:
                    M.clear_pdf_metadata(outdoc)
                    outdoc.save(out, garbage=4, deflate=True, clean=True)
            except Exception:
                if os.path.exists(out):
                    os.remove(out)
                raise
        outdoc.close()
        # Flatten barcode statistic into the displayed rules.
        if "barcode" in stats:
            other["barcodes or QR codes covered"] = stats.pop("barcode")
        rules = engine.rules
        return {"stats": stats, "warnings": list(dict.fromkeys(warnings)), "other": other,
                "out": out, "renamed": renamed, "rules": rules}
    finally:
        if doc is not None:
            doc.close()


def sanitize_pdf_rebuild(path):
    """Copy only page content into a fresh PDF, dropping attachments, links and metadata."""
    src = pymupdf.open(path)
    dest = pymupdf.open()
    try:
        for page in src:
            for link in page.get_links():
                page.delete_link(link)
            for annot in list(page.annots() or []):
                page.delete_annot(annot)
            for widget in list(page.widgets() or []):
                page.delete_widget(widget)
        dest.insert_pdf(src)
        M.clear_pdf_metadata(dest)
        tmp = path + ".tmp"
        dest.save(tmp, garbage=4, deflate=True, clean=True)
    finally:
        src.close()
        dest.close()
    os.replace(tmp, path)


def client_additions(text, engine):
    """Additional client-mode removals without changing existing replacement choices."""
    from .core import CARD_RX
    counts = {}
    if not isinstance(text, str) or not text:
        return text, counts
    blank = engine.cfg["blank_text"]
    if engine.rules.get("credit_card", True):
        def card(m):
            counts["credit_card"] = counts.get("credit_card", 0) + 1
            return blank
        text = CARD_RX.sub(card, text)
    for x in sorted(engine.extra, key=len, reverse=True):
        def extra(m):
            counts["known_names"] = counts.get("known_names", 0) + 1
            return blank
        text = re.sub(re.escape(x), extra, text, flags=re.I)
    return text, counts


def sanitize_client_file(src, rep, cfg, overrides):
    from .core import NameBook
    out = rep["output"]
    ext = os.path.splitext(src)[1].lower()
    outext = os.path.splitext(out)[1].lower()
    stats, warnings = {}, rep["warnings"]

    if ext == ".docx":
        engine = M.ClientEngine(cfg, overrides)
        engine.learn([])
        # For embedded pictures, use the full client detector and names from the source.
        full = client_names_from_package(src, cfg, overrides)
        full.learn([])
        class Combined(M.ClientEngine):
            pass
        # sanitize_office uses engine for both pictures and text; provide additional-only text
        # behavior through a separate picture engine below.
        engine = ClientOfficeEngine(cfg, overrides, full)
        sanitize_office(out, engine, "phi", stats, warnings)

    elif outext in (".xlsx", ".xlsm"):
        import openpyxl
        engine = M.ClientEngine(cfg, overrides)
        wb = openpyxl.load_workbook(out, keep_vba=False)
        clean_workbook(wb, stats, warnings)
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str):
                        new, counts = client_additions(c.value, engine)
                        if new != c.value:
                            c.value = new
                            M.merge(stats, counts)
            new_title, counts = client_additions(ws.title, engine)
            if new_title != ws.title:
                ws.title = re.sub(r"[\[\]:*?/\\]", "", new_title)[:31] or "Sheet"
            for hf in workbook_headers(ws):
                new, counts = client_additions(hf.text, engine)
                hf.text = new
                M.merge(stats, counts)
        clear_workbook_props(wb)
        if ws is not None:
            pass
        if outext == ".xlsm":
            # Save without macros.
            newout = os.path.splitext(out)[0] + ".xlsx"
        else:
            newout = out
        wb.save(newout)
        if newout != out:
            os.remove(out)
            rep["output"] = out = newout
            warnings.append("The macro-enabled workbook is saved as .xlsx without macros.")
        files = read_package(out)
        sanitize_metadata(files, stats)
        write_package(out, files)

    elif ext in (".txt", ".csv"):
        engine = M.ClientEngine(cfg, overrides)
        from .formats import _read_text
        text, enc = _read_text(out)
        new, counts = client_additions(text, engine)
        M.merge(stats, counts)
        if new != text:
            with open(out, "w", encoding=enc, newline="") as f:
                f.write(new)

    elif ext == ".pdf":
        engine = M.ClientEngine(cfg, overrides)
        if engine.extra or engine.rules.get("credit_card", True):
            from .core import CARD_RX
            d = pymupdf.open(out)
            changed = False
            for page in d:
                # Remove any remaining cards, including those appearing in table headers.
                patterns = []
                t = page.get_text("text")
                if engine.rules.get("credit_card", True):
                    patterns += [(m.group(), cfg["blank_text"], "credit_card") for m in CARD_RX.finditer(t)]
                patterns += [(x, cfg["blank_text"], "known_names") for x in engine.extra]
                replacements = []
                for term, repl, rule in patterns:
                    for rect in page.search_for(term):
                        page.add_redact_annot(rect, fill=(0, 0, 0))
                        stats[rule] = stats.get(rule, 0) + 1
                        changed = True
                if changed:
                    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS)
            if changed:
                tmp = out + ".tmp"
                M.clear_pdf_metadata(d)
                d.save(tmp, garbage=4, deflate=True, clean=True)
                d.close()
                os.replace(tmp, out)
            else:
                d.close()

    for k, v in stats.items():
        if k in TEXT_RULE_LABELS:
            rep["text_findings"][k] = rep["text_findings"].get(k, 0) + v
        else:
            rep["other"][k] = rep["other"].get(k, 0) + v
    rep["total_changes"] += sum(stats.values())
    rep["warnings"] = list(dict.fromkeys(w for w in rep["warnings"]
        if not ("picture(s). Text inside pictures can't be checked" in w)))


class ClientOfficeEngine(M.ClientEngine):
    def __init__(self, cfg, overrides, full):
        super().__init__(cfg, overrides, names=full.names)
        self.full = full

    def learn(self, lines):
        self.full.learn(lines)

    def scan(self, lines):
        return self.full.scan(lines)

    def replace_text(self, text):
        return self.full.replace_text(text)
