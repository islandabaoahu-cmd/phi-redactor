"""Read / redact / write each supported file type. Local files only."""
import copy
import csv
import datetime as _dt
import io
import os
import re

from . import __version__
from .taxmode import TAX_RULE_LABELS
from .core import (NameBook, analyze_table, harvest_names, transform_table, scrub_text,
                   collect_labeled_names, output_path, TEXT_RULE_LABELS, CATEGORY_LABELS, ACTION_LABELS)

SUPPORTED = (".xlsx", ".xlsm", ".xls", ".csv", ".txt", ".docx", ".pdf")


class RedactError(Exception):
    """A problem we can explain to the user in plain words."""


def _new_stats():
    return {"columns": {}, "text": {}, "other": {}}


def _bump(stats, key, n=1):
    stats["other"][key] = stats["other"].get(key, 0) + n


def _apply_overrides(plan, overrides):
    cols = (overrides or {}).get("columns") or {}
    for c in plan["columns"]:
        if c["id"] in cols and cols[c["id"]] in ACTION_LABELS:
            c["action"] = cols[c["id"]]


def _rules(cfg, overrides):
    rules = dict(cfg["text_rules"])
    rules.update((overrides or {}).get("text_rules") or {})
    if not cfg.get("scan_free_text", True):
        rules = {k: False for k in rules}
    return rules


# ------------------------------------------------------------------ XLSX

def _xlsx(path, cfg, overrides, write):
    import openpyxl
    from openpyxl.cell.cell import MergedCell
    try:
        wb = openpyxl.load_workbook(path)  # keeps formulas and formatting
    except Exception as e:
        raise RedactError(f"Couldn't open this Excel file ({type(e).__name__}). If it's password-protected, "
                          "remove the password in Excel and try again.")
    warnings = []
    names = NameBook(cfg)
    rules = _rules(cfg, overrides)
    sheets = []
    for i, ws in enumerate(wb.worksheets):
        rows = [[c.value for c in row] for row in ws.iter_rows()]
        plan = analyze_table(rows, cfg, f"s{i + 1}", f"Sheet {i + 1}" + (" (hidden)" if ws.sheet_state != "visible" else ""))
        _apply_overrides(plan, overrides)
        sheets.append((ws, rows, plan))
        if getattr(ws, "_images", None) or getattr(ws, "_charts", None):
            warnings.append(f"Sheet {i + 1} has pictures or charts. They are not checked and are dropped "
                            "from the redacted copy.")
    for ws, rows, plan in sheets:
        harvest_names(rows, plan, cfg, names)
    stats = _new_stats()
    for i, (ws, rows, plan) in enumerate(sheets):
        skip = lambda r, c, v: isinstance(v, str) and v.startswith("=")
        changes = transform_table(rows, plan, cfg, names, rules, stats, skip=skip)
        if write:
            for (r, c), new in changes.items():
                cell = ws.cell(row=r + 1, column=c + 1)
                if isinstance(cell, MergedCell):
                    continue
                cell.value = new
                if isinstance(new, str):
                    cell.number_format = "General"
                if cell.hyperlink is not None:
                    cell.hyperlink = None
        for row in ws.iter_rows():
            for cell in row:
                if getattr(cell, "comment", None) is not None:
                    _bump(stats, "cell comments removed")
                    if write:
                        cell.comment = None
                link = getattr(cell, "hyperlink", None)
                if link is not None and str(getattr(link, "target", "") or "").lower().startswith(("mailto:", "tel:")):
                    _bump(stats, "email/phone links removed")
                    if write:
                        cell.hyperlink = None
        rx = names.regex()
        if rx and rx.search(ws.title or ""):
            _bump(stats, "sheet names containing a client name renamed")
            if write:
                ws.title = f"Sheet{i + 1}"
        for hf in (ws.oddHeader, ws.oddFooter, ws.evenHeader, ws.evenFooter, ws.firstHeader, ws.firstFooter):
            for part in (hf.left, hf.center, hf.right):
                if part.text:
                    new, found = scrub_text(part.text, cfg, names, rules)
                    if found:
                        _bump(stats, "print header/footer items redacted", len(found))
                        if write:
                            part.text = new
    out = renamed = None
    if write:
        p = wb.properties
        for attr in ("creator", "lastModifiedBy", "title", "subject", "keywords", "description"):
            try:
                setattr(p, attr, None)
            except Exception:
                pass
        out, renamed = output_path(path, names, cfg)
        wb.save(out)
    return [p for _, _, p in sheets], stats, warnings, out, renamed


# ------------------------------------------------------------------- XLS

def _xls(path, cfg, overrides, write):
    import xlrd
    import openpyxl
    try:
        book = xlrd.open_workbook(path)
    except Exception as e:
        raise RedactError(f"Couldn't open this old-style .xls file ({type(e).__name__}). Try opening it in Excel "
                          "and using File > Save As > .xlsx, then redact the .xlsx.")
    warnings = ["Old .xls files are saved as a new .xlsx copy (values only; colors and formulas aren't kept)."]
    names = NameBook(cfg)
    rules = _rules(cfg, overrides)
    sheets = []
    for i in range(book.nsheets):
        sh = book.sheet_by_index(i)
        rows = []
        for r in range(sh.nrows):
            row = []
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                v = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        v = xlrd.xldate_as_datetime(v, book.datemode)
                    except Exception:
                        pass
                elif cell.ctype == xlrd.XL_CELL_NUMBER and float(v).is_integer():
                    v = int(v)
                elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    v = None
                row.append(v)
            rows.append(row)
        plan = analyze_table(rows, cfg, f"s{i + 1}", f"Sheet {i + 1}")
        _apply_overrides(plan, overrides)
        sheets.append((sh.name, rows, plan))
    for _, rows, plan in sheets:
        harvest_names(rows, plan, cfg, names)
    stats = _new_stats()
    results = []
    for name, rows, plan in sheets:
        changes = transform_table(rows, plan, cfg, names, rules, stats)
        results.append((name, rows, changes))
    out = renamed = None
    if write:
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        rx = names.regex()
        for i, (name, rows, changes) in enumerate(results):
            title = name[:31] or f"Sheet{i + 1}"
            if rx and rx.search(title):
                title = f"Sheet{i + 1}"
                _bump(stats, "sheet names containing a client name renamed")
            ws = wb.create_sheet(title)
            for r, row in enumerate(rows):
                for c, v in enumerate(row):
                    v = changes.get((r, c), v)
                    if v is not None:
                        ws.cell(row=r + 1, column=c + 1, value=v)
        out, renamed = output_path(path, names, cfg, ext=".xlsx")
        wb.save(out)
    return [p for _, _, p in sheets], stats, warnings, out, renamed


# ------------------------------------------------------------------- CSV

def _read_text(path):
    with open(path, "rb") as source_file:
        raw = source_file.read()
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), ("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else enc)
        except UnicodeDecodeError:
            continue
    raise RedactError("Couldn't read the text in this file.")


def _csv(path, cfg, overrides, write):
    text, enc = _read_text(path)
    sample = text[:20000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    rows = [list(r) for r in csv.reader(io.StringIO(text), dialect)]
    rows = [[(v if v != "" else None) for v in r] for r in rows]
    names = NameBook(cfg)
    rules = _rules(cfg, overrides)
    plan = analyze_table(rows, cfg, "s1", "Sheet 1")
    _apply_overrides(plan, overrides)
    harvest_names(rows, plan, cfg, names)
    stats = _new_stats()
    changes = transform_table(rows, plan, cfg, names, rules, stats)
    out = renamed = None
    if write:
        out, renamed = output_path(path, names, cfg)
        with open(out, "w", encoding=enc, newline="") as f:
            w = csv.writer(f, dialect)
            for r, row in enumerate(rows):
                w.writerow([("" if changes.get((r, c), v) is None else changes.get((r, c), v)) for c, v in enumerate(row)])
    return [plan], stats, [], out, renamed


def _txt(path, cfg, overrides, write):
    text, enc = _read_text(path)
    names = NameBook(cfg)
    rules = _rules(cfg, overrides)
    for line in text.splitlines():
        collect_labeled_names(line, cfg, names)
    stats = _new_stats()
    new, found = scrub_text(text, cfg, names, rules)
    for f in found:
        stats["text"][f[0]] = stats["text"].get(f[0], 0) + 1
    out = renamed = None
    if write:
        out, renamed = output_path(path, names, cfg)
        with open(out, "w", encoding=enc, newline="") as f:
            f.write(new)
    return [], stats, [], out, renamed


# ------------------------------------------------------------------ DOCX

def _docx(path, cfg, overrides, write):
    import docx
    from docx.oxml.ns import qn
    from lxml import etree
    try:
        doc = docx.Document(path)
    except Exception as e:
        raise RedactError(f"Couldn't open this Word file ({type(e).__name__}). If it's an old .doc file, open it "
                          "in Word and Save As .docx first.")
    warnings = []
    names = NameBook(cfg)
    rules = _rules(cfg, overrides)
    W_P, W_T, W_DEL = qn("w:p"), qn("w:t"), qn("w:delText")

    # Body tables (including tables nested in cells)
    def all_tables(container):
        for t in container.tables:
            yield t
            for row in t.rows:
                for cell in row.cells:
                    yield from all_tables(cell)

    tables = []
    for ti, t in enumerate(all_tables(doc)):
        try:
            cells = [[cell for cell in row.cells] for row in t.rows]
        except Exception:
            continue
        rows = [[cell.text for cell in row] for row in cells]
        plan = analyze_table(rows, cfg, f"t{ti + 1}", f"Table {ti + 1}")
        _apply_overrides(plan, overrides)
        tables.append((t, cells, rows, plan))

    # XML roots to scan: main body plus headers, footers, footnotes, endnotes, comments
    roots = [("body", doc.element.body, None)]
    for part in doc.part.package.iter_parts():
        pn = str(part.partname)
        if re.search(r"/word/(header|footer|footnotes|endnotes|comments)\d*\.xml$", pn):
            el = getattr(part, "element", None)
            if el is None:
                el = getattr(part, "_element", None)
            if el is None:
                try:
                    el = etree.fromstring(part.blob)
                except Exception:
                    continue
                roots.append((pn, el, part))
            else:
                roots.append((pn, el, None))

    def nearest_p(el):
        el = el.getparent()
        while el is not None and el.tag != W_P:
            el = el.getparent()
        return el

    def para_texts(p):
        return [t for t in p.iter(W_T, W_DEL) if nearest_p(t) is p]

    for _, _, _, plan in tables:
        pass
    for t, cells, rows, plan in tables:
        harvest_names(rows, plan, cfg, names)
    for _, root, _ in roots:
        for p in root.iter(W_P):
            collect_labeled_names("".join(x.text or "" for x in para_texts(p)), cfg, names)

    stats = _new_stats()
    handled = set()

    def set_cell_text(cell, new):
        ps = cell._tc.findall(W_P)
        lines = str(new).split("\n")
        for i, p in enumerate(ps):
            ts = para_texts(p)
            val = lines[i] if i < len(lines) else ""
            if i == len(ps) - 1 and len(lines) > len(ps):
                val = " ".join(lines[i:])
            if ts:
                ts[0].text = val
                ts[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                for x in ts[1:]:
                    x.text = ""
            elif val:
                cell.paragraphs[i].add_run(val)

    for t, cells, rows, plan in tables:
        changes = transform_table(rows, plan, cfg, names, rules, stats)
        for row in cells:
            for cell in row:
                for p in cell._tc.iter(W_P):
                    handled.add(p)
        if write:
            for (r, c), new in changes.items():
                set_cell_text(cells[r][c], new)

    for pn, root, blobpart in roots:
        changed_root = False
        for p in root.iter(W_P):
            if p in handled:
                continue
            ts = para_texts(p)
            if not ts:
                continue
            text = "".join(x.text or "" for x in ts)
            new, found = scrub_text(text, cfg, names, rules)
            for f in found:
                stats["text"][f[0]] = stats["text"].get(f[0], 0) + 1
            if new != text and write:
                ts[0].text = new
                ts[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                for x in ts[1:]:
                    x.text = ""
                changed_root = True
        if blobpart is not None and changed_root and write:
            blobpart._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    for part in doc.part.package.iter_parts():
        for rel in list(part.rels.values()):
            if rel.is_external and str(rel.target_ref).lower().startswith(("mailto:", "tel:")):
                _bump(stats, "email/phone links removed")
                if write:
                    rel._target = "mailto:redacted@example.invalid"
    try:
        n_img = len(doc.inline_shapes)
    except Exception:
        n_img = 0
    if n_img:
        warnings.append(f"This document has {n_img} picture(s). Text inside pictures can't be checked. "
                        "Look at them before sharing.")
    if doc.element.body.find(".//" + qn("w:ins")) is not None or doc.element.body.find(".//" + qn("w:del")) is not None:
        warnings.append("This document has tracked changes. Deleted text was scanned too, but it's safest to "
                        "accept all changes in Word before redacting.")
    out = renamed = None
    if write:
        cp = doc.core_properties
        for attr in ("author", "last_modified_by", "title", "subject", "keywords", "comments", "category"):
            try:
                setattr(cp, attr, "")
            except Exception:
                pass
        out, renamed = output_path(path, names, cfg)
        doc.save(out)
    return [p for _, _, _, p in tables], stats, warnings, out, renamed


# ------------------------------------------------------------------- PDF

def _pdf(path, cfg, overrides, write):
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    try:
        doc = pymupdf.open(path)
    except Exception as e:
        raise RedactError(f"Couldn't open this PDF ({type(e).__name__}).")
    if doc.needs_pass:
        raise RedactError("This PDF is password-protected. Remove the password first, then try again.")
    from .taxmode import looks_like_tax, run as tax_run
    pdf_mode = (overrides or {}).get("mode") or cfg.get("pdf_mode", "auto")
    initial_texts = [page.get_text("text") for page in doc]
    is_tax = pdf_mode == "tax" or (pdf_mode == "auto" and looks_like_tax(initial_texts))
    if is_tax:
        topts = dict(overrides or {})
        extra = list(topts.get("extra_terms") or [])
        if extra:
            topts["names"] = "\n".join([str(topts.get("names") or "")] + extra)
            tr = dict(topts.get("text_rules") or {})
            tr["names"] = True
            topts["text_rules"] = tr
        stats, warnings, out, renamed, trules = tax_run(path, doc, pymupdf, cfg, topts, write, output_path)
        cfg["_pdf_mode_detected"] = "tax"
        cfg["_tax_rules"] = trules
        warnings.append("Tax & financial PDF mode usually keeps names and may keep the last four digits of "
                        "account numbers. Use Personal / Financial mode to hide those details.")
        if write and out:
            from .expanded import sanitize_pdf_rebuild
            # Flatten pages containing images so embedded pictures are checked as well.
            if any(p.get_images() for p in pymupdf.open(path)):
                from . import media as M
                from .personal import Personal
                engine = Personal(overrides)
                sd = pymupdf.open(out)
                od = pymupdf.open()
                try:
                    for pi, page in enumerate(sd):
                        if page.get_images():
                            img = M.render_page(page)
                            _, ol, _ = M.ocr(img)
                            engine.learn([l["text"] for l in ol])
                            img, st, ws, _ = M.redact_picture(img, engine, "Page %d" % (pi + 1))
                            warnings.extend(ws)
                            warnings.append(M.OCR_WARNING)
                            for k, v in st.items():
                                stats["other"]["image items redacted"] = stats["other"].get("image items redacted", 0) + v
                            M.add_flat_page(od, img, page.rect.width, page.rect.height)
                        else:
                            od.insert_pdf(sd, from_page=pi, to_page=pi)
                    M.clear_pdf_metadata(od)
                    od.save(out + ".tmp", garbage=4, deflate=True, clean=True)
                finally:
                    sd.close()
                    od.close()
                os.replace(out + ".tmp", out)
            sanitize_pdf_rebuild(out)
        elif any(p.get_images() for p in pymupdf.open(path)):
            warnings.append("This PDF contains pictures. They will be checked with OCR when the redacted copy is created.")
        return [], stats, warnings, out, renamed
    from . import media as M
    texts = [page.get_text("text") for page in doc]
    visual_pages = set()
    for pi, page in enumerate(doc):
        if M.is_scanned(page) or list(page.annots() or []) or list(page.widgets() or []):
            visual_pages.add(pi)
            from .financial import OCRMissing
            try:
                _, ol, _ = M.ocr(M.render_page(page))
            except OCRMissing as e:
                doc.close()
                raise RedactError(str(e))
            ocr_text = "\n".join(l["text"] for l in ol)
            texts[pi] = (texts[pi] + "\n" + ocr_text).strip()
    warnings = []
    names = NameBook(cfg)
    rules = _rules(cfg, overrides)
    blank = cfg["blank_text"]
    tables = []
    for pi, page in enumerate(doc):
        try:
            found_tables = page.find_tables().tables
        except Exception:
            found_tables = []
        for ti, tab in enumerate(found_tables):
            try:
                rows = tab.extract()
            except Exception:
                continue
            plan = analyze_table(rows, cfg, f"p{pi + 1}t{ti + 1}", f"Page {pi + 1}, table {ti + 1}")
            _apply_overrides(plan, overrides)
            tables.append((pi, tab, rows, plan))
    for _, _, rows, plan in tables:
        harvest_names(rows, plan, cfg, names)
    for t in texts:
        for line in t.splitlines():
            collect_labeled_names(line, cfg, names)

    stats = _new_stats()
    targets = {i: [] for i in range(len(doc))}
    for pi, tab, rows, plan in tables:
        tstats = _new_stats()
        changes = transform_table(rows, plan, cfg, names, rules, tstats)
        for k, v in tstats["columns"].items():
            stats["columns"][k] = stats["columns"].get(k, 0) + v
        for (r, c), new in changes.items():
            try:
                bbox = tab.rows[r].cells[c]
            except Exception:
                bbox = None
            orig = rows[r][c] or ""
            for line in str(orig).split("\n"):
                if line.strip():
                    targets[pi].append((line.strip(), "" if new == blank else str(new), bbox))
    for pi, t in enumerate(texts):
        for line in t.splitlines():
            _, found = scrub_text(line, cfg, names, rules)
            for rule, orig, repl in found:
                stats["text"][rule] = stats["text"].get(rule, 0) + 1
                targets[pi].append((orig, "" if repl == blank else repl, None))
    n_widgets = 0
    for page in doc:
        for w in (page.widgets() or []):
            if isinstance(w.field_value, str) and w.field_value:
                new, found = scrub_text(w.field_value, cfg, names, rules)
                if found or (w.field_name and re.search(r"(?i)name|dob|birth|member|ssn|address|phone|email", w.field_name)):
                    n_widgets += 1
    if n_widgets:
        _bump(stats, "form fields cleared", n_widgets)

    out = renamed = None
    if write:
        all_origs = set()
        for pi, page in enumerate(doc):
            for orig, repl, bbox in targets[pi]:
                if len(orig.strip()) < 2:
                    continue
                clip = pymupdf.Rect(bbox) if bbox else None
                rects = page.search_for(orig, clip=clip) if clip else page.search_for(orig)
                if not rects and clip is not None:
                    rects = page.search_for(orig)
                for rect in rects:
                    size = max(4, min(9, rect.height * 0.75))
                    if repl:
                        page.add_redact_annot(rect, text=repl, fontsize=size, fill=(1, 1, 1), text_color=(0, 0, 0))
                    else:
                        page.add_redact_annot(rect, fill=(0, 0, 0))
                if len(orig) >= 3:
                    all_origs.add(orig)
            for w in (page.widgets() or []):
                if isinstance(w.field_value, str) and w.field_value:
                    new, found = scrub_text(w.field_value, cfg, names, rules)
                    if found or (w.field_name and re.search(r"(?i)name|dob|birth|member|ssn|address|phone|email", w.field_name)):
                        w.field_value = ""
                        w.update()
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE)
            for annot in list(page.annots() or []):
                page.delete_annot(annot)
        doc.set_metadata({})
        try:
            doc.del_xml_metadata()
        except Exception:
            pass
        out, renamed = output_path(path, names, cfg)
        doc.save(out, garbage=4, deflate=True, clean=True)
        doc.close()
        # Verify: re-read the new file and make sure the removed text is gone.
        check = pymupdf.open(out)
        after = "\n".join(p.get_text("text") for p in check).lower()
        check.close()
        left = [o for o in all_origs if o.lower() in after and o not in names.map.values()]
        if left:
            warnings.append(f"{len(left)} item(s) were still found in the PDF text after redaction. "
                            "Do NOT share this PDF; check it by hand or use the Excel/CSV export instead.")
            _bump(stats, "items still found after redaction (see warning)", len(left))
    if visual_pages:
        from .expanded import sanitize_pdf_rebuild
        engine = M.ClientEngine(cfg, overrides, names=names)
        all_lines = [line for t in texts for line in t.splitlines()]
        engine.learn(all_lines)
        source = pymupdf.open(out if write else path)
        dest = pymupdf.open()
        try:
            for pi, page in enumerate(source):
                if pi in visual_pages:
                    img = M.render_page(page)
                    img, st, ws, _ = M.redact_picture(img, engine, "Page %d" % (pi + 1))
                    for k, v in st.items():
                        if k == "barcode":
                            _bump(stats, "barcodes or QR codes covered", v)
                        else:
                            # Text already counted above may also be found by OCR.
                            # Count OCR findings only for pages without a text layer.
                            original_text = pymupdf.open(path)
                            try:
                                had_text = bool(original_text[pi].get_text("text").strip())
                            finally:
                                original_text.close()
                            if not had_text:
                                stats["text"][k] = stats["text"].get(k, 0) + v
                    warnings.extend(ws)
                    M.add_flat_page(dest, img, page.rect.width, page.rect.height)
                    _bump(stats, "pages read with OCR (scan/picture)", 1)
                else:
                    dest.insert_pdf(source, from_page=pi, to_page=pi)
            warnings.append(M.OCR_WARNING)
            if write:
                tmp = out + ".tmp"
                M.clear_pdf_metadata(dest)
                dest.save(tmp, garbage=4, deflate=True, clean=True)
                os.replace(tmp, out)
        finally:
            source.close()
            dest.close()
    if write and out:
        from .expanded import sanitize_pdf_rebuild
        sanitize_pdf_rebuild(out)
    if not write:
        doc.close()
    return [p for _, _, _, p in tables], stats, warnings, out, renamed

HANDLERS = {".xlsx": _xlsx, ".xlsm": _xlsx, ".xls": _xls, ".csv": _csv, ".txt": _txt, ".docx": _docx, ".pdf": _pdf}


def _process_financial(path, ext, cfg, overrides, write):
    from .financial import process_financial, OCRMissing, FIN_RULE_LABELS, FIN_EXTS, _rules as _frules
    if ext not in FIN_EXTS:
        raise RedactError("Financial / Insurance mode works with PDFs (text or scanned), pictures "
                          "(.png, .jpg, .tif) and .txt files. Switch to PHI mode for spreadsheets and Word files.")
    names = NameBook(cfg)
    try:
        stats, warnings, other, out = process_financial(
            path, cfg, overrides, write, lambda e: output_path(path, names, cfg, ext=e)[0])
    except OCRMissing as e:
        raise RedactError(str(e))
    except ValueError as e:
        raise RedactError(str(e))
    report = {
        "ok": True, "mode": "financial", "format": ext.lstrip("."), "file_name": os.path.basename(path),
        "tables": [], "text_findings": stats, "other": other, "text_rule_labels": FIN_RULE_LABELS,
        "text_rules": _frules(overrides), "action_labels": ACTION_LABELS,
        "total_changes": sum(stats.values()), "warnings": warnings, "output": out, "renamed": False,
    }
    if write:
        report["log"] = write_log(path, out, report)
    return report


def _process_existing(path, cfg, overrides=None, write=False, mode="phi"):
    """Analyze (write=False) or redact (write=True) one file.
    Returns a report dict that never contains cell values except
    already-redacted samples (initials)."""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise RedactError("That file doesn't exist anymore. Try choosing it again.")
    ext = os.path.splitext(path)[1].lower()
    if mode == "financial":
        if os.path.splitext(path)[0].endswith("_REDACTED"):
            raise RedactError("This file is already a _REDACTED copy. Choose the original file instead.")
        return _process_financial(path, ext, copy.deepcopy(cfg), overrides, write)
    if ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff"):
        raise RedactError("Pictures can only be redacted in Financial / Insurance mode (choose it at the top). "
                          "For client PHI, ask for the original Excel/CSV export or black it out by hand in Preview.")
    if ext not in HANDLERS:
        raise RedactError(f"This tool works with Excel, CSV, Word (.docx), PDF, text and pictures. "
                          f"'{ext or 'no extension'}' files aren't supported.")
    if os.path.splitext(path)[0].endswith("_REDACTED"):
        raise RedactError("This file is already a _REDACTED copy. Choose the original file instead.")
    cfg = copy.deepcopy(cfg)
    plans, stats, warnings, out, renamed = HANDLERS[ext](path, cfg, overrides, write)
    for plan in plans:
        for c in plan["columns"]:
            c["count"] = stats["columns"].get(c["id"], 0)
            c["action_label"] = ACTION_LABELS[c["action"]]
    total = sum(stats["columns"].values()) + sum(stats["text"].values()) + sum(stats["other"].values())
    report = {
        "ok": True,
        "format": ext.lstrip("."),
        "file_name": os.path.basename(path),
        "tables": plans,
        "text_findings": stats["text"],
        "other": stats["other"],
        "text_rule_labels": TAX_RULE_LABELS if cfg.get("_tax_rules") else TEXT_RULE_LABELS,
        "text_rules": cfg.get("_tax_rules") or _rules(cfg, overrides),
        "pdf_mode": cfg.get("_pdf_mode_detected"),
        "action_labels": ACTION_LABELS,
        "total_changes": total,
        "warnings": warnings,
        "output": out,
        "renamed": bool(renamed),
    }
    if write:
        if renamed:
            report["warnings"].append("The original file name included a client name, so the redacted copy "
                                      "uses initials in its name instead.")
        report["log"] = write_log(path, out, report)
    return report


def write_log(src, out, report):
    """Plain-text log with counts only. No names, IDs or other cell values."""
    log_path = os.path.splitext(out)[0] + "_LOG.txt"
    now = _dt.datetime.now().strftime("%Y-%m-%d %I:%M %p")
    lines = [
        "PHI Redactor - redaction log",
        f"Tool version: {__version__}",
        f"Date: {now} (this Mac's local time)",
        f"File type: {report['format']}",
        f"Redacted copy: {os.path.basename(out)}",
        "This log lists only counts and column headers. It contains no patient information.",
        "",
        f"Total items changed: {report['total_changes']}",
        "",
        "COLUMNS",
    ]
    any_col = False
    for plan in report["tables"]:
        for c in plan["columns"]:
            if c["action"] in ("initials", "blank") or c["count"]:
                any_col = True
                hdr = c["header"] if c["header"] else "(no header)"
                lines.append(f"  {plan['label']}, column {c['letter']} \"{hdr}\": {c['action_label']} "
                             f"- {c['count']} cell(s)")
    if not any_col:
        lines.append("  (no whole columns redacted)")
    labels = report.get("text_rule_labels") or TEXT_RULE_LABELS
    lines += ["", "PATTERNS FOUND INSIDE OTHER TEXT"]
    if report["text_findings"]:
        for k, v in sorted(report["text_findings"].items()):
            lines.append(f"  {labels.get(k, k)}: {v}")
    else:
        lines.append("  (none)")
    labels = report.get("text_rule_labels") or TEXT_RULE_LABELS
    if report.get("mode") == "financial":
        lines.insert(4, "Mode: Financial / Insurance")
    off = [labels.get(k, k) for k, v in report["text_rules"].items() if not v]
    if off:
        lines.append("  Turned off for this file: " + "; ".join(off))
    if report["other"]:
        lines += ["", "OTHER"]
        for k, v in report["other"].items():
            lines.append(f"  {k}: {v}")
    if report["warnings"]:
        lines += ["", "WARNINGS"]
        for w in report["warnings"]:
            lines.append(f"  - {w}")
    lines += ["", "Always open the redacted copy and spot-check it before sharing."]
    with open(log_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return log_path


def process(path, cfg, overrides=None, write=False, mode="phi"):
    """Analyze or redact a file locally. Original files are never modified."""
    import shutil
    import tempfile
    from . import media as M
    from . import expanded as E
    from .financial import OCRMissing
    from .personal import LABELS

    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise RedactError("That file doesn't exist anymore. Try choosing it again.")
    ext = os.path.splitext(path)[1].lower()
    if mode not in ("phi", "financial"):
        raise RedactError("Choose Client PHI or Personal / Financial mode.")
    if os.path.splitext(path)[0].endswith("_REDACTED"):
        raise RedactError("This file is already a _REDACTED copy. Choose the original file instead.")

    image_exts = M.IMAGE_EXTS
    try:
        if mode == "financial" or ext in image_exts:
            if ext not in tuple(HANDLERS) + tuple(image_exts):
                raise RedactError("This tool works with Excel, CSV, Word (.docx), PDF, text and pictures. "
                                  "'%s' files aren't supported." % (ext or "no extension"))
            if mode == "financial":
                r = E.process_personal(path, copy.deepcopy(cfg), overrides, write)
            else:
                r = E.process_visual(path, copy.deepcopy(cfg), overrides, write, "phi")
            labels = LABELS if mode == "financial" else TEXT_RULE_LABELS
            stats = r["stats"]
            other = dict(r["other"])
            text_findings = {}
            for k, v in stats.items():
                if k in labels:
                    text_findings[k] = v
                else:
                    other[k] = other.get(k, 0) + v
            rep = {
                "ok": True, "mode": mode, "format": ext.lstrip("."), "file_name": os.path.basename(path),
                "tables": [], "text_findings": text_findings, "other": other,
                "text_rule_labels": labels, "text_rules": r["rules"], "action_labels": ACTION_LABELS,
                "total_changes": sum(v for k, v in stats.items()),
                "warnings": list(dict.fromkeys(r["warnings"])), "output": r["out"],
                "renamed": r["renamed"],
            }
            rep["needs_manual_review"] = any(
                w.startswith(("NEEDS MANUAL REVIEW", "REMOVED PICTURE")) for w in rep["warnings"])
            if write:
                rep["log"] = write_log(path, r["out"], rep)
            return rep

        # Build the same final copy for preview, in a private temporary folder.
        if not write and ext in HANDLERS:
            with tempfile.TemporaryDirectory(prefix="phi-preview-") as td:
                temp_src = os.path.join(td, os.path.basename(path))
                shutil.copy2(path, temp_src)
                rep = process(temp_src, cfg, overrides, write=True, mode=mode)
                rep["output"] = None
                rep.pop("log", None)
                return rep

        rep = _process_existing(path, cfg, overrides, write=write, mode=mode)
        if write and rep.get("ok"):
            try:
                E.sanitize_client_file(path, rep, copy.deepcopy(cfg), overrides)
                # Remove card numbers or user-supplied details from the output filename as well.
                out = rep["output"]
                folder, base = os.path.split(out)
                stem, suffix = os.path.splitext(base)
                engine = M.ClientEngine(cfg, overrides)
                clean, counts = E.client_additions(stem, engine)
                if clean != stem:
                    clean = clean.replace(cfg["blank_text"], "X")
                    newout = os.path.join(folder, clean + suffix)
                    os.replace(out, newout)
                    rep["output"] = out = newout
                    rep["renamed"] = True
                old_log = rep.pop("log", None)
                if old_log and os.path.exists(old_log):
                    os.remove(old_log)
                rep["needs_manual_review"] = any(
                    w.startswith(("NEEDS MANUAL REVIEW", "REMOVED PICTURE")) or "still found" in w
                    for w in rep["warnings"])
                rep["log"] = write_log(path, out, rep)
            except Exception:
                # Do not leave an incompletely sanitized copy available.
                out = rep.get("output")
                if out and os.path.abspath(out) != path and os.path.exists(out):
                    os.remove(out)
                raise
        return rep
    except RedactError:
        raise
    except OCRMissing as e:
        raise RedactError(str(e))
    except ValueError as e:
        raise RedactError(str(e))
