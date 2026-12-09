"""Read / redact / write each supported file type. Local files only."""
import copy
import csv
import datetime as _dt
import io
import os
import re

from . import __version__
from .taxmode import looks_like_tax, run as tax_run, TAX_RULE_LABELS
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
    raw = open(path, "rb").read()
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
    texts = [page.get_text("text") for page in doc]
    mode = (overrides or {}).get("mode") or cfg.get("pdf_mode", "auto")
    is_tax = mode == "tax" or (mode == "auto" and looks_like_tax(texts))
    cfg["_pdf_mode_detected"] = "tax" if is_tax else "standard"
    if is_tax:
        stats, warnings, out, renamed, trules = tax_run(path, doc, pymupdf, cfg, overrides, write, output_path)
        cfg["_tax_rules"] = trules
        return [], stats, warnings, out, renamed
    chars = sum(len(t.strip()) for t in texts)
    if chars < 40 * max(1, len(doc)):
        raise RedactError("This PDF looks like a scan or a picture (there's almost no real text in it). "
                          "This tool can't safely redact scanned PDFs. Ask for the original Excel/CSV "
                          "export instead, or black out the PHI by hand.")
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
    if any(len(p.get_images()) for p in pymupdf.open(path)):
        warnings.append("This PDF has pictures (logos, signatures or scanned parts). Text inside pictures "
                        "can't be checked. Look at them before sharing.")
    return [p for _, _, _, p in tables], stats, warnings, out, renamed


HANDLERS = {".xlsx": _xlsx, ".xlsm": _xlsx, ".xls": _xls, ".csv": _csv, ".txt": _txt, ".docx": _docx, ".pdf": _pdf}


def process(path, cfg, overrides=None, write=False):
    """Analyze (write=False) or redact (write=True) one file.
    Returns a report dict that never contains cell values except
    already-redacted samples (initials)."""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise RedactError("That file doesn't exist anymore. Try choosing it again.")
    ext = os.path.splitext(path)[1].lower()
    if ext not in HANDLERS:
        raise RedactError(f"This tool works with Excel (.xlsx, .xls), CSV, Word (.docx) and text PDFs. "
                          f"'{ext or 'no extension'}' files aren't supported.")
    if os.path.splitext(path)[0].endswith(("_REDACTED", " - REDACTED")):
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
    lines += ["", "PATTERNS FOUND INSIDE OTHER TEXT"]
    if report["text_findings"]:
        for k, v in sorted(report["text_findings"].items()):
            lines.append(f"  {report['text_rule_labels'].get(k, k)}: {v}")
    else:
        lines.append("  (none)")
    off = [report["text_rule_labels"][k] for k, v in report["text_rules"].items() if not v]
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
