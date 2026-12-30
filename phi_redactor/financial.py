"""Financial / Insurance mode: redact identifiers from life-insurance policy summaries,
statements and other personal financial documents, while keeping names, dollar amounts,
rates, dates of coverage, beneficiaries, insurer names and phone numbers.

Text PDFs: matched text is permanently removed (PyMuPDF redactions), not just covered.
Scanned PDFs / PNG / JPG / TIFF: local OCR finds the text, black boxes are burned into
the page image, and the output is a flattened image-only PDF (no hidden text layer)."""
import os
import re
import shutil

FIN_EXTS = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".txt")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff")
OCR_DPI = 300

FIN_RULE_LABELS = {
    "ssn": "Social Security / Tax ID numbers (fully removed)",
    "account": "Policy, certificate, contract, account, loan, member, routing numbers (last 4 kept)",
    "dob": "Dates of birth next to a DOB / birth date label",
    "long_number": "Barcode-like long digit strings and mailing / OMR codes",
}

_NUM_LABEL = (r"(?:policy|certificate|cert\.?|contract|account|acct\.?|a/c|loan|member|routing|aba|"
              r"group|plan|customer|client|reference|ref\.?|annuity|claim|subscriber|card)")
_NUM_SUFFIX = r"(?:\s*(?:number|num\.?|no\.?|nbr\.?|#|id|ident\w*))?"
_SSN_LABEL = (r"(?:ssn|s\.s\.n\.?|tin|itin|ein|social\s+security(?:\s+(?:number|no\.?|#))?|"
              r"taxpayer\s+(?:identification\s+)?(?:number|id|no\.?)|tax\s*id(?:\s+(?:number|no\.?))?|"
              r"(?:recipient|payer|insured|owner|your)(?:'s)?\s+(?:ssn|tin|taxpayer\s+identification\s+number|"
              r"identification\s+number|social\s+security\s+number))")
_DOB_LABEL = r"(?:dob|d\.o\.b\.?|date\s+of\s+birth|birth\s*date|birthdate|born)"
_DATE = (r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}-\d{2}-\d{2}|"
         r"[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})")
_SEP = r"[\s:#.\-]*"
# an ID token: letters/digits/dashes/spaces-in-groups, must contain >= 4 digits
_ID = r"(?=[A-Za-z]{0,5}[\d-])(?=(?:[A-Za-z\-\s]*\d){4})[A-Za-z0-9](?:[A-Za-z0-9\-]|\s(?=[A-Za-z0-9]*\d)){3,30}[A-Za-z0-9]"

RX = {
    "ssn_fmt": re.compile(r"(?<![\w$.,/-])\d{3}[- ]\d{2}[- ]\d{4}(?![\w,/-]|\.\d)"),
    "ssn_lab": re.compile(r"(?i)\b" + _SSN_LABEL + r"\b" + _SEP + r"(\d{3}[- ]?\d{2}[- ]?\d{4}|\d{2}[- ]?\d{7})(?!\d)"),
    "ssn_lab_only": re.compile(r"(?i)\b" + _SSN_LABEL + r"\b"),
    "acct_lab": re.compile(r"(?i)\b" + _NUM_LABEL + r"\b" + _NUM_SUFFIX + _SEP + r"(" + _ID + r")"),
    "acct_lab_only": re.compile(r"(?i)\b" + _NUM_LABEL + r"\b" + _NUM_SUFFIX + r"\s*[:#]?\s*$"),
    "dob_lab": re.compile(r"(?i)\b" + _DOB_LABEL + r"\b" + r"[\s:#\-]*(" + _DATE + r")"),
    "dob_lab_only": re.compile(r"(?i)\b" + _DOB_LABEL + r"\b[\s:]*$"),
    # unlabeled policy-style ids: letters + 6 or more digits, e.g. LT12345678, A00-1234567
    "alnum_id": re.compile(r"(?<![\w$])(?=[A-Z0-9\-]*[A-Z])(?=(?:[A-Z\-]*\d){6})[A-Z]{1,5}[- ]?\d[\dA-Z\-]{4,}\d(?![\w])"),
    "long": re.compile(r"(?<![\w$.,])\d{9,}(?![\w]|[.,]\d)"),
    "spaced_long": re.compile(r"(?<![\w$.,])\d{3,6}(?: \d{3,6}){2,}(?![\w]|[.,]\d)"),
    "omr": re.compile(r"(?<![\w])(?:[|!lI]{8,}|[*]{0,1}[A-Z0-9]{2,}\*[A-Z0-9]{6,}\*)(?![\w])"),
    "phone": re.compile(r"\(?\b\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}\b|\b1[\s.\-]\d{3}[\s.\-]\d{3}[\s.\-]\d{4}\b"),
}


def last4(token):
    digits = re.sub(r"\D", "", token)
    return "****" + digits[-4:] if len(digits) >= 4 else "****"


def _rules(overrides):
    r = {k: True for k in FIN_RULE_LABELS}
    for k, v in ((overrides or {}).get("text_rules") or {}).items():
        if k in r:
            r[k] = bool(v)
    return r


def find_in_line(line, prev_line="", rules=None):
    """Return a list of (rule, original_substring, replacement, start, end)."""
    rules = rules or {k: True for k in FIN_RULE_LABELS}
    hits = []
    taken = []

    def add(rule, s, e, repl):
        if s >= e or any(s < te and e > ts for ts, te in taken):
            return
        taken.append((s, e))
        hits.append((rule, line[s:e], repl, s, e))

    if rules["ssn"]:
        for m in RX["ssn_lab"].finditer(line):
            add("ssn", m.start(1), m.end(1), "")
        for m in RX["ssn_fmt"].finditer(line):
            if RX["phone"].search(line[max(0, m.start() - 1):m.end() + 1]) and not RX["ssn_lab_only"].search(line):
                # ###-###-#### phones never match ###-##-####, but be safe with spaced forms
                pass
            add("ssn", m.start(), m.end(), "")
        # IRS-style box: label on the previous line, 9 digits alone on this one
        if RX["ssn_lab_only"].search(prev_line):
            for m in re.finditer(r"(?<!\d)(\d{3}[- ]?\d{2}[- ]?\d{4}|\d{2}-\d{7})(?!\d)", line):
                add("ssn", m.start(1), m.end(1), "")
    if rules["dob"]:
        for m in RX["dob_lab"].finditer(line):
            add("dob", m.start(1), m.end(1), "")
        if RX["dob_lab_only"].search(prev_line):
            m = re.match(r"\s*(" + _DATE + r")", line)
            if m:
                add("dob", m.start(1), m.end(1), "")
    if rules["account"]:
        for m in RX["acct_lab"].finditer(line):
            tok = m.group(1)
            # don't swallow dollar amounts / dates that follow a label like "Plan" or "Group"
            if (re.fullmatch(r"[\d,]+\.\d{2}", tok) or re.fullmatch(_DATE, tok)
                    or RX["phone"].search(tok)):
                continue
            add("account", m.start(1), m.end(1), last4(tok))
        if RX["acct_lab_only"].search(prev_line):
            m = re.match(r"\s*(" + _ID + r")", line)
            if m and not re.fullmatch(_DATE, m.group(1)) and not RX["phone"].fullmatch(m.group(1).strip()):
                add("account", m.start(1), m.end(1), last4(m.group(1)))
        for m in RX["alnum_id"].finditer(line):
            add("account", m.start(), m.end(), last4(m.group()))
    if rules["long_number"]:
        for m in RX["long"].finditer(line):
            if RX["phone"].fullmatch(m.group()):
                continue
            n = len(m.group())
            if n == 9 and rules["ssn"]:
                add("ssn", m.start(), m.end(), "")  # bare 9 digits: treat as possible SSN/TIN
            else:
                add("long_number", m.start(), m.end(), "")
        for m in RX["spaced_long"].finditer(line):
            if RX["phone"].fullmatch(m.group()):
                continue
            add("long_number", m.start(), m.end(), "")
        for m in RX["omr"].finditer(line):
            add("long_number", m.start(), m.end(), "")
    return hits


def scan_lines(lines, rules):
    out = []
    prev = ""
    for line in lines:
        out.append(find_in_line(line, prev, rules))
        if line.strip():
            prev = line
    return out


# ------------------------------------------------------------------ OCR helpers

class OCRMissing(Exception):
    pass


MANUAL_MSG = ("This file is a scan or picture, and local OCR isn't available on this computer, "
              "so it can NOT be redacted automatically. Nothing was created. On a Mac, run install.command "
              "again to restore the built-in Apple Vision support. On other systems, install Tesseract. "
              "You can also redact the file by hand before sharing.")


def missing_message():
    return MANUAL_MSG


def _require_ocr():
    from . import vision_ocr
    if vision_ocr.available():
        return
    _tesseract()


def _tesseract():
    try:
        import pytesseract
    except ImportError:
        raise OCRMissing(MANUAL_MSG)
    cmd = shutil.which("tesseract")
    for p in ("/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract"):
        if not cmd and os.path.exists(p):
            cmd = p
    if not cmd:
        raise OCRMissing(MANUAL_MSG)
    pytesseract.pytesseract.tesseract_cmd = cmd
    return pytesseract


def ocr_lines(img):
    """OCR a PIL image. Returns list of lines; each line = (text, [(start, end, box), ...])."""
    from . import vision_ocr
    if vision_ocr.available():
        try:
            lines = vision_ocr.recognize(img.convert("RGB"))
        except Exception:
            _tesseract()
        else:
            # Legacy callers get the whole line when individual word positions are unknown.
            return [(ln["text"], [(s, e, ln.get("line_only", box)) for s, e, box, c in ln["spans"]])
                    for ln in lines]
    pt = _tesseract()
    d = pt.image_to_data(img, output_type=pt.Output.DICT, config="--psm 3")
    groups = {}
    for i, w in enumerate(d["text"]):
        if not w or not w.strip():
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        groups.setdefault(key, []).append((d["left"][i], d["top"][i], d["width"][i], d["height"][i], w.strip()))
    lines = []
    for key in sorted(groups, key=lambda k: (min(t for _, t, _, _, _ in groups[k]), k)):
        words = sorted(groups[key])
        text, spans = "", []
        for (x, y, w, h, s) in words:
            if text:
                text += " "
            spans.append((len(text), len(text) + len(s), (x, y, x + w, y + h)))
            text += s
        lines.append((text, spans))
    return lines


def redact_image(img, rules, stats, collect):
    """Black out matches in a PIL image in place. Returns number of boxes drawn."""
    from PIL import ImageDraw
    img = img.convert("RGB")
    lines = ocr_lines(img)
    found = scan_lines([t for t, _ in lines], rules)
    draw = ImageDraw.Draw(img)
    n = 0
    pad = max(2, img.width // 600)
    for (text, spans), hits in zip(lines, found):
        for rule, orig, repl, s, e in hits:
            stats[rule] = stats.get(rule, 0) + 1
            collect.append(orig)
            for ws, we, (x0, y0, x1, y1) in spans:
                if ws < e and we > s:
                    draw.rectangle([x0 - pad, y0 - pad, x1 + pad, y1 + pad], fill=(0, 0, 0))
                    n += 1
    return img, n


# ------------------------------------------------------------------ main entry

def _norm(s):
    return re.sub(r"[\s\-]", "", s).lower()


def process_financial(path, cfg, overrides, write, output_path):
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    from PIL import Image
    ext = os.path.splitext(path)[1].lower()
    rules = _rules(overrides)
    stats, warnings, other = {}, [], {}
    out = None

    if ext == ".txt":
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().split("\n")
        res = []
        for line, hits in zip(lines, scan_lines(lines, rules)):
            for rule, orig, repl, s, e in sorted(hits, key=lambda h: -h[3]):
                stats[rule] = stats.get(rule, 0) + 1
                line = line[:s] + (repl or "[REDACTED]") + line[e:]
            res.append(line)
        if write:
            out = output_path(".txt")
            with open(out, "w", encoding="utf-8") as f:
                f.write("\n".join(res))
        return stats, warnings, other, out

    # ---- build list of pages: ("text", page) or ("image", PIL image)
    src = None
    pages = []
    if ext in IMAGE_EXTS:
        try:
            im = Image.open(path)
            frames = []
            i = 0
            while True:
                im.seek(i)
                frames.append(im.convert("RGB").copy())
                i += 1
        except EOFError:
            pass
        except Exception as e:
            raise ValueError(f"Couldn't open this picture ({type(e).__name__}).")
        pages = [("image", f) for f in frames]
    else:
        try:
            src = pymupdf.open(path)
        except Exception as e:
            raise ValueError(f"Couldn't open this PDF ({type(e).__name__}).")
        if src.needs_pass:
            raise ValueError("This PDF is password-protected. Remove the password first, then try again.")
        for page in src:
            txt = page.get_text("text")
            has_img = bool(page.get_images())
            if len(txt.strip()) < 40 or (has_img and _image_area(page) > 0.5):
                pages.append(("scan", page))
            else:
                pages.append(("text", page))
    n_ocr = sum(1 for k, _ in pages if k != "text")
    if n_ocr:
        _require_ocr()  # raises OCRMissing with the manual-redaction message
        other["pages read with OCR (scan/picture)"] = n_ocr

    removed = []      # original strings removed from text pages (for verification)
    ocr_removed = []  # strings blacked out on image pages
    out_doc = pymupdf.open()
    for kind, obj in pages:
        if kind == "text":
            page = obj
            lines = page.get_text("text").split("\n")
            targets = []
            for hits in scan_lines(lines, rules):
                for rule, orig, repl, s, e in hits:
                    stats[rule] = stats.get(rule, 0) + 1
                    targets.append((orig.strip(), repl))
            if write:
                for orig, repl in targets:
                    rects = page.search_for(orig)
                    for r in rects:
                        if repl:
                            page.add_redact_annot(r, text=repl, fontsize=max(4, min(10, r.height * 0.75)),
                                                  fill=(1, 1, 1), text_color=(0, 0, 0))
                        else:
                            page.add_redact_annot(r, fill=(0, 0, 0))
                    removed.append(orig)
                # pixels of any image under a box are blanked too (logos w/ text, signatures)
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS)
                for a in list(page.annots() or []):
                    page.delete_annot(a)
                for w in list(page.widgets() or []):
                    if isinstance(w.field_value, str) and any(find_in_line(w.field_value, "", rules)):
                        w.field_value = ""
                        w.update()
                out_doc.insert_pdf(src, from_page=page.number, to_page=page.number)
        else:
            if kind == "scan":
                pix = obj.get_pixmap(dpi=OCR_DPI)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                w_pt, h_pt = obj.rect.width, obj.rect.height
            else:
                img = obj
                dpi = img.info.get("dpi", (OCR_DPI, OCR_DPI))[0] or OCR_DPI
                w_pt, h_pt = img.width * 72.0 / dpi, img.height * 72.0 / dpi
                if img.width < 1500:  # small screenshots: upscale for better OCR
                    f = 1500.0 / img.width
                    img = img.resize((int(img.width * f), int(img.height * f)))
            img, _ = redact_image(img, rules, stats, ocr_removed)
            if write:
                import io
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                p = out_doc.new_page(width=w_pt, height=h_pt)
                p.insert_image(p.rect, stream=buf.getvalue())
    if not write:
        return stats, warnings, other, None

    out_doc.set_metadata({})
    try:
        out_doc.del_xml_metadata()
    except Exception:
        pass
    out = output_path(".pdf")
    out_doc.save(out, garbage=4, deflate=True, clean=True)
    out_doc.close()

    # ---- verify: text left in the file, and a fresh OCR of image pages
    chk = pymupdf.open(out)
    after = _norm("\n".join(p.get_text("text") for p in chk))
    left = [o for o in set(removed + ocr_removed) if len(_norm(o)) >= 4 and _norm(o) in after]
    ocr_after = ""
    if ocr_removed:
        for p in chk:
            if not p.get_text("text").strip():
                pix = p.get_pixmap(dpi=OCR_DPI)
                im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                ocr_after += "\n".join(t for t, _ in ocr_lines(im))
        ocr_after = _norm(ocr_after)
        left += [o for o in set(ocr_removed) if len(_norm(o)) >= 4 and _norm(o) in ocr_after]
    chk.close()
    if left:
        warnings.append(f"{len(left)} item(s) could still be read in the redacted copy. Do NOT share it; "
                        "black those out by hand in Preview.")
        other["items still readable after redaction (see warning)"] = len(left)
    if n_ocr:
        warnings.append("Scanned/picture pages were read with OCR and turned into flat images with black boxes. "
                        "OCR can miss faint, tiny, rotated or handwritten text, QR codes and barcodes. "
                        "Zoom in and check every page before sharing.")
    return stats, warnings, other, out


def _image_area(page):
    try:
        total = 0.0
        for info in page.get_image_info():
            r = info.get("bbox")
            if r:
                total += max(0, (r[2] - r[0])) * max(0, (r[3] - r[1]))
        return total / max(1.0, page.rect.width * page.rect.height)
    except Exception:
        return 0.0
