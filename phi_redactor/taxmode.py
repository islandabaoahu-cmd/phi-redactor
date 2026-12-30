"""Tax & financial documents mode for PDFs (IRS / Hawaii returns, K-1s, bank
and loan statements). Local only. Never logs or returns matched values.

How it works: every text line on every page is rebuilt from its characters
(with their exact boxes). Patterns are matched on that line; the boxes of the
matched characters get a true PyMuPDF redaction (text removed, black box
drawn). Form fields and annotations are "baked" into the page first so their
values are redacted the same way and nothing editable is left behind.
Dollar amounts, line numbers, tax years and form numbers are left alone.
"""
import os
import re

TAX_RULE_LABELS = {
    "ssn": "Social Security / ITIN numbers",
    "ein": "Employer ID numbers (EIN, ##-#######)",
    "bank": "Bank routing & account numbers (keeps last 4 when it can)",
    "long_number": "Other long ID numbers (8-17 digits)",
    "ptin": "Preparer PTIN (P########)",
    "ip_pin": "Identity Protection PIN",
    "dob": "Dates of birth",
    "phone": "Phone / fax numbers",
    "email": "Email addresses",
    "address": "Street addresses / City, HI ZIP",
    "header_zone": "Always black out the top-right 'Your social security number' box",
    "names": "Names (off by default; type the names to hide below)",
    "card_details": "Cardmember names and digits after ending in",
}
TAX_DEFAULT_RULES = {k: True for k in TAX_RULE_LABELS}
TAX_DEFAULT_RULES["names"] = False

DETECT = re.compile(
    r"(?i)(form\s+1040|u\.s\.\s+individual income tax|return of partnership income|form\s+1065|"
    r"form\s+1120-?s|schedule\s+k-1|internal revenue service|department of the treasury|"
    r"form\s+n-(11|15|20|30|35|40)|hawaii.{0,40}department of taxation|state of hawaii.{0,40}tax|"
    r"statement period|account summary|beginning balance|ending balance|routing number|"
    r"escrow|principal balance|loan number|form\s+w-2|form\s+1099)")

_SEP = r"[\s\-–:#.]*"
RX = {
    "ssn": re.compile(r"(?<![\d\-])\d{3}[- ]\d{2}[- ]\d{4}(?![\d\-])"),
    # 9 digits as 3-2-4 with -, space or nothing; or one digit per box with spaces/dashes
    "ssn_any": re.compile(r"(?<![\d,.$])(?:\d{3}[ \-]{0,3}\d{2}[ \-]{0,3}\d{4}|\d(?:[ \-]{1,3}\d){8})(?![\d,]|\.\d)"),
    "ssn_dv": re.compile(r"(?<![\d,])\d(?: {0,10}\d){8}(?![\d,])"),
    "ein_dv": re.compile(r"(?<![\d,])\d{2} {1,10}\d{7}(?![\d,])"),
    "efile_pin": re.compile(r"(?i)(?:ero|practitioner|taxpayer'?s?|spouse'?s?|self[- ]select|signature)\s*pin\b"
                            r"[^\d]{0,80}?(\d(?:[ \-_]{0,3}\d){4,10})(?![\d,])"),
    "very_long": re.compile(r"\d{18,}"),
    "ein": re.compile(r"(?<![\d\-])\d{2}-\d{7}(?![\d\-])"),
    "ptin": re.compile(r"\bP\d{8}\b"),
    "email": re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+"),
    "phone": re.compile(r"(?<!\d)(?:\+?1[\s.\-]?)?\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}(?!\d)"),
    # labeled values: label ... value (value group 1)
    "bank": re.compile(r"(?i)(?:routing|rtn|aba|account|acct|loan)\s*(?:number|no\.?|num|#)?" + _SEP +
                       r"((?:[A-Z]{0,3}\d[\d\- ]{2,22}\d|[X*•]{2,}[\dX*•\- ]*\d{2,4}))"),
    "ip_pin": re.compile(r"(?i)(?:identity protection pin|ip\s*pin)[^\d]{0,40}(\d(?:\s?\d){5})"),
    "dob": re.compile(r"(?i)(?:date of birth|birth\s*date|dob|born)[^\d]{0,15}"
                      r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|[A-Z][a-z]{2,8}\.? \d{1,2},? \d{4})"),
    "long_number": re.compile(r"(?<![\d.,$\-/])\d{8,17}(?![\d,]|\.\d)"),
    "spaced_digits": re.compile(r"(?<![\d.,])\d(?: \d){7,16}(?![\d,])"),
    "address": re.compile(
        r"\b\d{1,6}(?:-\d{1,4})?[A-Z]?\s+(?:[A-Za-z0-9ʻ'’.\-]+\s+){0,5}"
        r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Way|Pl|Place|Ct|Court|Hwy|Highway|"
        r"Pkwy|Parkway|Loop|Cir|Circle|Ter|Terrace|Trl|Trail|Sq|Square|Street)\b\.?"
        r"(?:,?\s*(?:Apt|Unit|Suite|Ste|#)\.?\s*[\w\-]+)?"
        r"|\bP\.?\s?O\.?\s*Box\s+\d+"
        r"|\b[A-Z][A-Za-zʻ'’ ]{1,30},?\s+(?:HI|Hawaii)\s+\d{5}(?:-\d{4})?\b"),
}


def looks_like_tax(texts):
    hits = set(m.group(0).lower() for t in texts[:6] for m in DETECT.finditer(t))
    return len(hits) >= 2


def _lines(page):
    """Rebuild visual lines from individual characters across ALL spans and
    blocks (print-to-PDF and tax software often put each digit in its own
    span/block). Returns list of (text, boxes); boxes[i] is the bbox of
    text[i] or None for inserted spaces. A tab marks a wide column gap."""
    raw = page.get_text("rawdict", flags=0)
    horiz, other = [], []
    for b in raw.get("blocks", []):
        for ln in b.get("lines", []):
            d = ln.get("dir", (1, 0))
            chars = [c for sp in ln.get("spans", []) for c in sp.get("chars", [])]
            if abs(d[1]) > 0.01 or d[0] < 0:
                if chars:
                    other.append(("".join(c["c"] for c in chars), [c["bbox"] for c in chars]))
                continue
            for c in chars:
                if c["c"].isspace():
                    continue
                x0, y0, x1, y1 = c["bbox"]
                horiz.append((c["c"], (x0, y0, x1, y1)))
    # cluster by vertical center
    horiz.sort(key=lambda t: ((t[1][1] + t[1][3]) / 2, t[1][0]))
    rows = []
    for ch, bb in horiz:
        cy = (bb[1] + bb[3]) / 2
        h = max(1.0, bb[3] - bb[1])
        if rows and abs(rows[-1]["cy"] - cy) <= max(2.0, 0.35 * min(h, rows[-1]["h"])):
            rows[-1]["c"].append((ch, bb))
        else:
            rows.append({"cy": cy, "h": h, "c": [(ch, bb)]})
    out = []
    for r in rows:
        cs = sorted(r["c"], key=lambda t: t[1][0])
        text, boxes = [], []
        prev = None
        for ch, bb in cs:
            if prev is not None:
                h = max(1.0, min(bb[3] - bb[1], prev[3] - prev[1]))
                gap = bb[0] - prev[2]
                if gap > 4.5 * h:
                    text.append("\t"); boxes.append(None)
                elif gap > 0.2 * h:
                    text.append(" "); boxes.append(None)
            text.append(ch); boxes.append(bb)
            prev = bb
        out.append(("".join(text), boxes))
    return out + other


def _find(line, rules, names_rx):
    """Return list of (rule, start, end) spans to black out in this line."""
    out = []

    def add(rule, s, e):
        if e > s:
            out.append((rule, s, e))

    def keep4(rule, s, e):
        val = line[s:e]
        digits = [i for i, ch in enumerate(val) if ch.isdigit()]
        if len(digits) >= 8:  # long enough that last 4 alone identify nothing
            add(rule, s, s + digits[-4])
        elif re.search(r"[X*•]", val):  # already masked like XXXX1234
            return
        else:
            add(rule, s, e)

    # "digit view": same length as line; letters -> '|' (breaks a number),
    # fill characters (_ ( ) - – . spaces tabs) -> ' ', digits/commas kept.
    dv = "".join(ch if ch.isdigit() or ch == "," else (" " if ch in " _()-–—\t:#*" else "|") for ch in line)
    if rules.get("ssn"):
        for m in RX["ssn_any"].finditer(line):
            add("ssn", m.start(), m.end())
        for m in RX["ssn_dv"].finditer(dv):
            add("ssn", m.start(), m.end())
    if rules.get("ein"):
        for m in RX["ein_dv"].finditer(dv):
            if "-" in line[m.start():m.end()] or "_" in line[m.start():m.end()]:
                add("ein", m.start(), m.end())
    if rules.get("ip_pin"):
        for m in RX["efile_pin"].finditer(line):
            add("ip_pin", m.start(1), m.end(1))
    if rules.get("long_number"):
        for m in RX["very_long"].finditer(line):
            add("long_number", m.start(), m.end())
    for rule in ("ssn", "ein", "ptin", "email", "phone"):
        if rules.get(rule):
            for m in RX[rule].finditer(line):
                add(rule, m.start(), m.end())
    if rules.get("bank"):
        for m in RX["bank"].finditer(line):
            v = m.group(1).strip()
            s = m.start(1)
            e = s + len(m.group(1).rstrip())
            if re.search(r"(?i)routing|rtn|aba", m.group(0)[:12]):
                add("bank", s, e)
            else:
                if re.fullmatch(r"\d{1,4}", v):
                    continue
                keep4("bank", s, e)
    if rules.get("ip_pin"):
        for m in RX["ip_pin"].finditer(line):
            add("ip_pin", m.start(1), m.end(1))
    if rules.get("dob"):
        for m in RX["dob"].finditer(line):
            add("dob", m.start(1), m.end(1))
    if rules.get("long_number"):
        for m in RX["long_number"].finditer(line):
            n = m.end() - m.start()
            if n in (8, 9):
                add("long_number", m.start(), m.end())
            else:
                keep4("long_number", m.start(), m.end())
        for m in RX["spaced_digits"].finditer(line):
            add("long_number", m.start(), m.end())
    if rules.get("address"):
        for m in RX["address"].finditer(line):
            add("address", m.start(), m.end())
    if rules.get("names") and names_rx is not None:
        for m in names_rx.finditer(line):
            add("names", m.start(), m.end())
    if rules.get("card_details", True):
        from .core import _card_holders, _ending_ids
        for s, e, _ in _card_holders(line):
            add("card_details", s, e)
        for m in _ending_ids(line):
            add("card_details", m.start(2), m.end(2))
    return out


LABEL = re.compile(r"(?i)(social\s*security|\bssn\b|identifying\s*(number|no)|\bi?tin\b|\bein\b|"
                   r"taxpayer\s*identification|employer\s*identification|date\s*of\s*birth|\bdob\b|\bpin\b|\befin\b)")
NOT_ID_BEFORE = re.compile(r"(?i)(form|line|lines|schedule|box|page|code|[x*•]{2,}-?)\s*$")
ID_TOKEN = re.compile(r"(?<![\d,.$])\d[\d \-]{2,}\d(?![\d,]|\.\d)")
DATE_TOKEN = re.compile(r"\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}")


def _bounds(boxes):
    bs = [b for b in boxes if b]
    if not bs:
        return None
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def _proximity(lines, rules):
    """Digits on the same line right of an SSN/EIN/TIN/DOB label, or in the
    next two lines below it (roughly same column), are redacted.
    Returns list of (line_index, rule, start, end)."""
    hits = []
    if not (rules.get("ssn") or rules.get("ein")):
        return hits
    geo = [_bounds(b) for _, b in lines]
    for li, (text, boxes) in enumerate(lines):
        for m in LABEL.finditer(text):
            lb = _bounds(boxes[m.start():m.end()])
            if not lb:
                continue
            rule = ("dob" if re.search(r"(?i)birth|dob", m.group(0)) else
                    "ip_pin" if re.search(r"(?i)pin|efin", m.group(0)) else "ssn")
            if not rules.get(rule):
                continue
            seg_end = text.find("\t", m.end())
            seg_end = len(text) if seg_end < 0 else seg_end
            for t in list(ID_TOKEN.finditer(text[m.end():seg_end])) + list(DATE_TOKEN.finditer(text[m.end():seg_end])):
                if NOT_ID_BEFORE.search(text[max(m.end(), m.end() + t.start() - 12):m.end() + t.start()]):
                    continue
                if sum(ch.isdigit() for ch in t.group(0)) >= 4:
                    hits.append((li, rule, m.end() + t.start(), m.end() + t.end()))
            h = lb[3] - lb[1]
            for lj in range(li + 1, min(len(lines), li + 6)):
                g = geo[lj]
                if not g or g[1] - lb[3] > 1.8 * h:
                    continue
                if g[1] < lb[1]:
                    continue
                t2, b2 = lines[lj]
                for t in list(ID_TOKEN.finditer(t2)) + list(DATE_TOKEN.finditer(t2)):
                    tb = _bounds(b2[t.start():t.end()])
                    nd = sum(ch.isdigit() for ch in t.group(0))
                    if not tb or nd < (4 if rule != "ssn" else 5):
                        continue
                    if NOT_ID_BEFORE.search(t2[max(0, t.start() - 12):t.start()]):
                        continue
                    if tb[2] >= lb[0] - 30 and tb[0] <= lb[2] + 60:
                        hits.append((lj, rule, t.start(), t.end()))
    return hits


def _header_zones(page, lines):
    """If an SSN / identifying-number label sits in the top band of the page,
    return a rectangle covering the value area beside/below it."""
    zones = []
    band = page.rect.y0 + page.rect.height * 0.18
    for text, boxes in lines:
        for m in re.finditer(r"(?i)social\s*security\s*number|identifying\s*number|\bssn\b", text):
            lb = _bounds(boxes[m.start():m.end()])
            if not lb or lb[1] > band:
                continue
            h = lb[3] - lb[1]
            if lb[0] < page.rect.width * 0.5:
                continue  # only the top-right box
            zones.append((max(lb[0] - 15, page.rect.width * 0.5), lb[1] - h, page.rect.x1, lb[3] + 2.6 * max(h, 7)))
    return zones


def _names_rx(names):
    names = [n.strip() for n in (names or []) if n and len(n.strip()) >= 2]
    if not names:
        return None
    names.sort(key=len, reverse=True)
    return re.compile(r"(?i)\b(" + "|".join(re.escape(n) for n in names) + r")\b")


def _merge_rects(pymupdf, boxes):
    rects = []
    for bb in boxes:
        if bb is None:
            continue
        r = pymupdf.Rect(bb)
        if rects and abs(rects[-1].y0 - r.y0) < 2 and r.x0 - rects[-1].x1 < 6:
            rects[-1] |= r
        else:
            rects.append(r)
    return rects


def run(path, doc, pymupdf, cfg, overrides, write, output_path_fn):
    """Analyze or redact. Returns (stats, warnings, out, renamed, rules)."""
    rules = dict(TAX_DEFAULT_RULES)
    rules.update(cfg.get("tax_rules") or {})
    for k, v in ((overrides or {}).get("text_rules") or {}).items():
        if k in rules:
            rules[k] = bool(v)
    overrides_rules = (overrides or {}).get("text_rules") or {}
    if overrides_rules.get("labeled_name") is False and overrides_rules.get("labeled_id") is False:
        rules["card_details"] = False
    names = list(cfg.get("tax_names") or []) + [
        n for n in re.split(r"[,\n;]", (overrides or {}).get("names") or "")]
    nrx = _names_rx(names)
    if rules.get("names") and nrx is None:
        rules_warn = ["'Names' is checked but no names were typed in the box, so no names were hidden."]
    else:
        rules_warn = []

    try:
        doc.bake()  # turn form fields / annotations into plain page content
    except Exception:
        pass

    stats = {"columns": {}, "text": {}, "other": {}}
    warnings = list(rules_warn)
    picture_pages = []
    card_holders = []
    if rules.get("card_details", True):
        from .core import _card_holders
        for pg in doc:
            for line, _ in _lines(pg):
                card_holders.extend(name for _, _, name in _card_holders(line))
    for pi, page in enumerate(doc):
        txt = page.get_text("text").strip()
        imgs = page.get_images()
        if len(txt) < 40 and imgs:
            picture_pages.append(pi + 1)
        elif imgs:
            # text page with a big picture covering a lot of it (scanned insert)
            area = page.rect.width * page.rect.height
            for info in page.get_image_info():
                bb = pymupdf.Rect(info["bbox"])
                if bb.width * bb.height > 0.4 * area:
                    picture_pages.append(pi + 1)
                    break
        lines = _lines(page)
        spans = [(li, r, a, b) for li, (line, _) in enumerate(lines) for r, a, b in _find(line, rules, nrx)]
        if rules.get("card_details", True):
            from .core import _card_holders
            holders = set(card_holders)
            for name in holders:
                for li, (line, _) in enumerate(lines):
                    for m in re.finditer(re.escape(name), line, re.I):
                        spans.append((li, "card_details", m.start(), m.end()))
        spans += _proximity(lines, rules)
        seen = set()
        for li, rule, a, b in spans:
            key = (li, a, b)
            if key in seen:
                continue
            seen.add(key)
            stats["text"][rule] = stats["text"].get(rule, 0) + 1
            if write:
                for r in _merge_rects(pymupdf, lines[li][1][a:b]):
                    page.add_redact_annot(r + (-0.5, -0.5, 0.5, 0.5), fill=(0, 0, 0))
        if rules.get("header_zone"):
            for z in _header_zones(page, lines):
                stats["other"]["top-right SSN boxes blacked out"] = stats["other"].get("top-right SSN boxes blacked out", 0) + 1
                if write:
                    page.add_redact_annot(pymupdf.Rect(z), fill=(0, 0, 0))
        if write:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                  graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
            for a in list(page.annots() or []):
                page.delete_annot(a)
    if picture_pages:
        pages = ", ".join(str(p) for p in picture_pages[:30])
        warnings.insert(0, f"Page(s) {pages} are a picture (photo or scan), so this tool can't read the "
                           "numbers on them. Check those pages by hand in Preview (Tools > Redact).")
        stats["other"]["pages that are pictures (check by hand)"] = len(picture_pages)
    if all(len(p.get_text("text").strip()) < 40 for p in doc):
        warnings.insert(0, "This whole PDF is pictures (like phone photos), so NOTHING was redacted "
                           "automatically. Redact it by hand in Preview: Tools > Redact, then File > Export as PDF.")

    out = renamed = None
    if write:
        doc.set_metadata({})
        try:
            doc.del_xml_metadata()
        except Exception:
            pass
        out = tax_output_path(path)
        doc.save(out, garbage=4, deflate=True, clean=True)
        doc.close()
        # Verify on the saved file: no detector should fire again.
        check = pymupdf.open(out)
        left = 0
        ssn_pages = []
        for vi, page in enumerate(check):
            lines = _lines(page)
            for line, _ in lines:
                left += len(_find(line, rules, nrx))
                dv = "".join(ch if ch.isdigit() or ch == "," else (" " if ch in " _()-–—\t:#*" else "|") for ch in line)
                if RX["ssn_any"].search(line) or RX["ssn"].search(line) or RX["ssn_dv"].search(dv):
                    if vi + 1 not in ssn_pages:
                        ssn_pages.append(vi + 1)
            left += len(_proximity(lines, rules))
        check.close()
        if ssn_pages:
            warnings.insert(0, "Do NOT share yet: something that looks like a 9-digit Social Security number "
                               "is still readable on page(s) " + ", ".join(map(str, ssn_pages)) +
                               ". Open the copy and black it out by hand in Preview.")
            stats["other"]["pages with possible SSN left (see warning)"] = len(ssn_pages)
        if left:
            warnings.append(f"{left} item(s) still matched after redaction. Do NOT share yet; "
                            "open the copy and black them out by hand in Preview.")
            stats["other"]["items still found after redaction (see warning)"] = left
    return stats, warnings, out, bool(renamed), rules


def tax_output_path(path):
    folder, base = os.path.split(path)
    stem = os.path.splitext(base)[0]
    stem2 = RX["ssn"].sub("XXX", stem)
    stem2 = RX["ein"].sub("XX", stem2)
    stem2 = re.sub(r"\d{8,17}", "X", stem2)
    return os.path.join(folder, f"{stem2} - REDACTED.pdf")
