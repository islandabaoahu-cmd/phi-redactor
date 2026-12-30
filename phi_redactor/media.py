"""Local OCR and image/PDF processing shared by both modes."""
import copy
import hashlib
import io
import math
import os
import re
from collections import OrderedDict

from . import financial
from .core import NameBook, scrub_text, collect_labeled_names, output_path
from .personal import Personal

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageSequence

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp", ".heic", ".heif")
LOW_CONFIDENCE = 75
DPI = 220
_CACHE = OrderedDict()

OCR_WARNING = ("Images were read on this computer with OCR. OCR can miss handwriting, signatures, faint or "
               "rotated text, faces, QR codes and barcodes. Check every image and page before sharing.")


def png_bytes(img):
    clean = Image.new("RGB", img.size)
    clean.paste(img.convert("RGB"))
    b = io.BytesIO()
    clean.save(b, format="PNG")
    return b.getvalue()


def flatten(im):
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, "white")
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return im.convert("RGB").copy()


def load_images(path):
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".heic", ".heif"):
            import shutil, subprocess, sys, tempfile
            sips = "/usr/bin/sips" if sys.platform == "darwin" and os.path.exists("/usr/bin/sips") else shutil.which("sips")
            if sys.platform == "darwin" and sips:
                with tempfile.TemporaryDirectory(prefix="phi-heic-") as td:
                    dest = os.path.join(td, "image.png")
                    subprocess.run([sips, "-s", "format", "png", path, "--out", dest],
                                   check=True, capture_output=True, timeout=60)
                    with Image.open(dest) as im:
                        return [flatten(im)]
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except ImportError:
                if sips:
                    with tempfile.TemporaryDirectory(prefix="phi-heic-") as td:
                        dest = os.path.join(td, "image.png")
                        subprocess.run([sips, "-s", "format", "png", path, "--out", dest],
                                       check=True, capture_output=True, timeout=60)
                        with Image.open(dest) as im:
                            return [flatten(im)]
                raise ValueError("This HEIC photo couldn't be opened on this computer. Save it as JPG or PNG and try again.")
        with Image.open(path) as im:
            frames = []
            for fr in ImageSequence.Iterator(im):
                frames.append(flatten(fr.copy()))
            if not frames:
                raise ValueError("empty image")
            return frames
    except ValueError:
        raise
    except Exception as e:
        raise ValueError("Couldn't open this picture (%s). Nothing was created." % type(e).__name__)


def _ocr_once(img):
    from . import vision_ocr
    if vision_ocr.available():
        try:
            return vision_ocr.recognize(img)
        except Exception:
            # Use Tesseract only if it is also available locally.
            try:
                financial._tesseract()
            except financial.OCRMissing:
                raise financial.OCRMissing(financial.missing_message())
    pt = financial._tesseract()
    d = pt.image_to_data(img, output_type=pt.Output.DICT, config="--psm 3", timeout=120)
    groups = {}
    for i, w in enumerate(d["text"]):
        if not w or not w.strip():
            continue
        k = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        try:
            conf = float(d["conf"][i])
        except (ValueError, TypeError):
            conf = 0
        groups.setdefault(k, []).append((d["left"][i], d["top"][i], d["width"][i], d["height"][i], w.strip(), conf))
    lines = []
    for k in sorted(groups, key=lambda k: (min(t[1] for t in groups[k]), k)):
        words = sorted(groups[k], key=lambda t: t[0])
        text, spans = "", []
        last = None
        for x, y, w, h, s, conf in words:
            if text:
                # Preserve wide gaps between columns as field boundaries.
                gap = x - last if last is not None else 0
                text += "   " if gap > max(35, h * 2.8) else " "
            spans.append((len(text), len(text) + len(s), (x, y, x + w, y + h), conf))
            text += s
            last = x + w
        lines.append({"text": text, "spans": spans})
    return lines


def _text_sharpness(img, lines):
    """Median edge sharpness of OCR lines, relative to local contrast.

    Apple Vision often reports high confidence for faint or blurred text, so
    poor pictures are also judged from the pixels themselves.
    """
    from PIL import ImageFilter, ImageChops, ImageStat
    gray = img.convert("L")
    ratios = []
    for ln in lines:
        spans = ln.get("spans") or []
        if not spans:
            continue
        x0 = min(sp[2][0] for sp in spans)
        y0 = min(sp[2][1] for sp in spans)
        x1 = max(sp[2][2] for sp in spans)
        y1 = max(sp[2][3] for sp in spans)
        box = (max(0, int(x0) - 2), max(0, int(y0) - 2),
               min(gray.width, int(x1) + 3), min(gray.height, int(y1) + 3))
        crop = gray.crop(box)
        if crop.width < 4 or crop.height < 4:
            continue
        diff = ImageChops.difference(crop, crop.filter(ImageFilter.GaussianBlur(1.0)))
        mean_diff = ImageStat.Stat(diff).mean[0]
        hist = crop.histogram()
        lo = min(i for i, v in enumerate(hist) if v)
        hi = max(i for i, v in enumerate(hist) if v)
        ratios.append(mean_diff / max(1, hi - lo))
    if not ratios:
        return None
    ratios.sort()
    return ratios[len(ratios) // 2]


def confidence(lines):
    vals = [sp[3] for ln in lines for sp in ln["spans"]]
    if not vals:
        return 0.0, 0
    return sum(vals) / len(vals), sum(1 for v in vals if v < LOW_CONFIDENCE)


def ocr(img):
    """Return an oriented RGB image, OCR lines and confidence information."""
    img = flatten(img)
    h = hashlib.sha256(img.tobytes() + str(img.size).encode()).hexdigest()
    if h in _CACHE:
        _CACHE.move_to_end(h)
        c = _CACHE[h]
        return c[0].copy(), copy.deepcopy(c[1]), dict(c[2])

    def run(im):
        scale = 1.0
        if im.width < 1500:
            scale = min(3.0, 1500.0 / max(1, im.width))
        work = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))),
                         Image.Resampling.LANCZOS) if scale != 1.0 else im
        lines = _ocr_once(work)
        if scale != 1.0:
            for ln in lines:
                ln["spans"] = [(s, e, tuple(v / scale for v in box), c) for s, e, box, c in ln["spans"]]
                if ln.get("line_only"):
                    ln["line_only"] = tuple(v / scale for v in ln["line_only"])
        return lines

    lines = run(img)
    mean, low = confidence(lines)
    # Sideways photos: try orientation detection only when the first reading is poor.
    if not lines or mean < 60:
        try:
            pt = financial._tesseract()
            osd = pt.image_to_osd(img, output_type=pt.Output.DICT, timeout=30)
            angle = int(osd.get("rotate", 0)) % 360
            if angle:
                rotated = img.rotate(-angle, expand=True)
                other = run(rotated)
                om, ol = confidence(other)
                if other and (not lines or om * min(1, sum(len(l["spans"]) for l in other) / 10) >=
                              mean * min(1, sum(len(l["spans"]) for l in lines) / 10)):
                    img, lines = rotated, other
                    mean, low = om, ol
        except financial.OCRMissing:
            from . import vision_ocr
            if not vision_ocr.available():
                raise
        except Exception:
            pass
    words = sum(len(l["spans"]) for l in lines)
    sharpness = _text_sharpness(img, lines) if words else None
    poor_image = sharpness is not None and sharpness < 0.030
    info = {
        "mean": round(mean, 1), "low_words": low, "words": words,
        "flag": (not words or mean < 85 or low >= 1 or poor_image),
        "poor_image": poor_image,
    }
    _CACHE[h] = (img.copy(), copy.deepcopy(lines), dict(info))
    while len(_CACHE) > 24:
        _CACHE.popitem(last=False)
    return img, lines, info


class ClientEngine:
    """Apply existing client-mode rules to OCR or additional hidden content."""
    def __init__(self, cfg, overrides=None, names=None):
        self.cfg = copy.deepcopy(cfg)
        self.rules = dict(cfg["text_rules"])
        self.rules.update((overrides or {}).get("text_rules") or {})
        self.names = names or NameBook(cfg)
        self.extra = [str(x).strip() for x in ((overrides or {}).get("extra_terms") or []) if str(x).strip()]
        for x in self.extra:
            self.names.add(x, cfg["blank_text"])
            self.names.map[x] = cfg["blank_text"]
            self.names._rx = None
        self.stats = {}

    def learn(self, lines):
        prev = ""
        for line in lines:
            collect_labeled_names(line, self.cfg, self.names)
            # Reuse the personal engine to find family names and names above mailing addresses.
            p = Personal()
            p.harvest_line(line, prev)
            for person in p.people:
                if len(person["tokens"]) >= 2:
                    full = next((a for a in p.alias if len(a.split()) == len(person["tokens"]) and "," not in a), None)
                    if full:
                        # Restore original spelling from the line.
                        m = re.search(re.escape(full), line, re.I)
                        if m:
                            self._add_client_name(m.group())
            if prev and (self._address_start(line)):
                from .personal import looks_like_person
                if looks_like_person(prev):
                    self._add_client_name(prev.strip())
            prev = line

    @staticmethod
    def _address_start(line):
        from .personal import STREET, POBOX
        return bool(STREET.search(line) or POBOX.search(line))

    def _add_client_name(self, name):
        from .core import _PROVIDER_CTX
        from .core import RX
        # Avoid changing names that the existing client rules already know.
        if name not in self.names.map:
            self.names.add(name)

    def replace_text(self, text):
        new, found = scrub_text(text, self.cfg, self.names, self.rules)
        for x in sorted(self.extra, key=len, reverse=True):
            rx = re.compile(re.escape(x), re.I)
            count = len(rx.findall(new))
            if count:
                new = rx.sub(lambda m: self.cfg["blank_text"], new)
                found += [("known_names", x, self.cfg["blank_text"])] * count
        return new, found

    def scan(self, lines):
        """Locate client-mode findings as spans."""
        out = []
        prev = ""
        from .personal import Personal, category, DATE
        supplemental = Personal()
        for i, line in enumerate(lines):
            _, found = scrub_text(line, self.cfg, self.names, self.rules)
            hits = []

            def add(rule, s, e, repl=None):
                if s >= e or any(s < h[4] and e > h[3] for h in hits):
                    return
                hits.append((rule, line[s:e], self.cfg["blank_text"] if repl is None else repl, s, e))

            # Prioritize payment cards, then retain existing client findings.
            found = sorted(found, key=lambda f: (0 if f[0] == "credit_card" else 1, -len(f[1])))
            for rule, orig, repl in found:
                if not orig:
                    continue
                pattern = re.escape(orig)
                if orig[0].isalnum():
                    pattern = r"(?<!\w)" + pattern
                if orig[-1].isalnum():
                    pattern += r"(?!\w)"
                matches = list(re.finditer(pattern, line))
                if not matches:
                    matches = list(re.finditer(re.escape(orig), line))
                for m in matches:
                    add(rule, m.start(), m.end(), repl)

            # Supplemental OCR-friendly patterns for financial identifiers and family details.
            for rule, orig, repl, s, e in supplemental.find(line, prev):
                mapped = {"name": "labeled_name", "account": "labeled_id"}.get(rule, rule)
                if rule == "name":
                    continue
                if rule == "long_number" and self.cfg.get("keep_claim_number", True) and \
                        re.search(r"(?i)\b(claim|icn|tcn|clm)\b[\s#:.no]*$", line[max(0, s-20):s]):
                    continue
                if self.rules.get(mapped, True) and (mapped != "diagnosis_code" or self.cfg.get("redact_diagnosis", True)):
                    overlaps = [h for h in hits if s < h[4] and e > h[3]]
                    if rule in ("address", "account") and overlaps and all(
                            h[0] in ("address", "labeled_id", "long_number", "credit_card", "ssn", "phone") for h in overlaps):
                        ns = min([s] + [h[3] for h in overlaps])
                        ne = max([e] + [h[4] for h in overlaps])
                        hits[:] = [h for h in hits if h not in overlaps]
                        add(mapped, ns, ne)
                    else:
                        add(mapped, s, e)

            # Known client names: the OCR image must cover every occurrence.
            if self.rules.get("known_names", True):
                for name in sorted(self.names.map, key=len, reverse=True):
                    for m in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", line, re.I):
                        add("known_names", m.start(), m.end(), self.names.map[name])
            for x in self.extra:
                for m in re.finditer(re.escape(x), line, re.I):
                    add("known_names", m.start(), m.end(), self.cfg["blank_text"])
            out.append(sorted(hits, key=lambda h: h[3]))
            if line.strip():
                prev = line
        return out


def _barcode_boxes(img):
    """Optional local QR/barcode detection when OpenCV is available."""
    boxes = []
    try:
        import cv2
        import numpy as np
        arr = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)
        detectors = [cv2.QRCodeDetector()]
        if hasattr(cv2, "barcode_BarcodeDetector"):
            detectors.append(cv2.barcode_BarcodeDetector())
        for det in detectors:
            try:
                ok, pts = det.detectMulti(arr)
                if ok and pts is not None:
                    for p in np.asarray(pts).reshape(-1, 4, 2):
                        xs, ys = p[:, 0], p[:, 1]
                        boxes.append((int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())))
            except Exception:
                continue
    except Exception:
        pass
    return boxes


def _blank_runs(columns, start):
    runs = []
    begin = None
    for i, ink in enumerate(list(columns) + [True]):
        if not ink and begin is None:
            begin = i
        elif ink and begin is not None:
            runs.append((start + begin, start + i - 1))
            begin = None
    return runs


def _profile(img, box):
    """Return which columns contain ink, using the background around this word."""
    x0, y0, x1, y1 = box
    x0 = max(0, int(math.floor(x0))); y0 = max(0, int(math.floor(y0)))
    x1 = min(img.width, int(math.ceil(x1))); y1 = min(img.height, int(math.ceil(y1)))
    if x1 <= x0 or y1 <= y0:
        return [], x0
    crop = img.crop((x0, y0, x1, y1))
    w, h = crop.size
    data = crop.tobytes()
    # Use the full image to determine whether this is dark text on a light background.
    # A tightly cropped bold word can otherwise be mostly ink.
    ordered = sorted(data[::max(1, len(data) // 4000)])
    bg = ordered[len(ordered) // 2]
    hist = img.histogram()
    total = img.width * img.height
    acc = 0
    overall = bg
    for value, count in enumerate(hist):
        acc += count
        if acc >= total / 2:
            overall = value
            break
    if (overall >= 110) != (bg >= 110):
        bg = overall
    delta = 24
    cols = [False] * w
    if bg >= 110:
        limit = bg - delta
        for y in range(h):
            row = data[y * w:(y + 1) * w]
            for x, v in enumerate(row):
                if v < limit:
                    cols[x] = True
    else:
        limit = bg + delta
        for y in range(h):
            row = data[y * w:(y + 1) * w]
            for x, v in enumerate(row):
                if v > limit:
                    cols[x] = True
    return cols, x0


def _padded_box(img, mask, lines, ln, line_hits, hit, base_pad):
    _, _, _, s, e = hit
    spans = ln["spans"]
    selected = [sp for sp in spans if sp[0] < e and sp[1] > s]
    if not selected:
        return None
    x0 = min(sp[2][0] for sp in selected); y0 = min(sp[2][1] for sp in selected)
    x1 = max(sp[2][2] for sp in selected); y1 = max(sp[2][3] for sp in selected)
    heights = sorted(sp[2][3] - sp[2][1] for sp in spans)
    own = sorted(sp[2][3] - sp[2][1] for sp in selected)
    h = max(6.0, own[len(own) // 2], min(heights[len(heights) // 2], max(own) * 1.5))
    pad_x = max(base_pad, int(math.ceil(h * 0.40)))
    pad_y = max(base_pad, int(math.ceil(h * 0.22 + min(h * 0.12, (x1 - x0) * 0.015))))
    left, right = x0 - pad_x, x1 + pad_x
    top, bottom = y0 - pad_y, y1 + pad_y

    left_nb, right_nb = None, None
    for other in lines:
        other_hits = line_hits.get(id(other), [])
        for sp in other["spans"]:
            b = sp[2]
            if other is ln and sp in selected:
                continue
            hidden = any(sp[0] < hh[4] and sp[1] > hh[3] for hh in other_hits)
            vertical = min(y1, b[3]) - max(y0, b[1])
            if other is ln or vertical >= 0.45 * max(1, min(y1 - y0, b[3] - b[1])):
                if (b[0] + b[2]) / 2 < (x0 + x1) / 2 and b[0] < x0:
                    if left_nb is None or b[2] > left_nb[0][2]:
                        left_nb = (b, hidden)
                elif (b[0] + b[2]) / 2 > (x0 + x1) / 2 and b[2] > x1:
                    if right_nb is None or b[0] < right_nb[0][0]:
                        right_nb = (b, hidden)
            else:
                overlap = min(x1, b[2]) - max(x0, b[0])
                if overlap > 0 and not hidden:
                    if b[3] <= y0:
                        top = max(top, min(y0, (b[3] + y0) / 2.0))
                    elif b[1] >= y1:
                        bottom = min(bottom, max(y1, (y1 + b[1]) / 2.0))

    # Use actual ink to recover glyphs that OCR boxes cut off, while keeping the
    # whitespace between the hidden value and neighboring labels.
    for side in (-1, 1):
        nb = left_nb if side < 0 else right_nb
        if nb and nb[1]:
            continue
        edge = x0 if side < 0 else x1
        reach = max(pad_x * 1.6, h * 0.85)
        if side < 0:
            lo = edge - reach
            hi = min(x1, edge + h * 0.45)
            if nb:
                lo = max(lo, nb[0][2] - min(h * 0.30, (nb[0][2] - nb[0][0]) * 0.35))
        else:
            hi = edge + reach
            lo = max(x0, edge - h * 0.45)
            if nb:
                hi = min(hi, nb[0][0] + min(h * 0.30, (nb[0][2] - nb[0][0]) * 0.35))
        lo = max(0, int(math.floor(lo))); hi = min(img.width, int(math.ceil(hi)))
        cols, start = _profile(mask, (lo, y0 - 1, hi, y1 + 1))
        runs = [(a, b) for a, b in _blank_runs(cols, start) if b - a + 1 >= 2]
        if runs:
            target = edge
            if nb:
                target = (edge + (nb[0][2] if side < 0 else nb[0][0])) / 2.0

            def score(r):
                width = r[1] - r[0] + 1
                center = (r[0] + r[1]) / 2.0
                return min(width, h * 0.65) - 0.18 * abs(center - target)

            a, b = max(runs, key=score)
            if side < 0:
                # b + 1 is where the hidden word's ink begins, unless the run reaches the window edge.
                ink_start = b + 1
                if ink_start < x0:
                    left = min(left, ink_start - max(2, h * 0.12))
                if nb:
                    # Keep half of the separating whitespace beside the neighboring label,
                    # while retaining a margin around the hidden word.
                    mid = (a + b + 1) / 2.0
                    margin = min(max(1.0, h * 0.10), (b - a + 1) / 3.0)
                    left = max(left, min(mid, ink_start - margin))
            else:
                ink_end = a
                if ink_end > x1:
                    right = max(right, ink_end + max(2, h * 0.12))
                if nb:
                    mid = (a + b + 1) / 2.0
                    margin = min(max(1.0, h * 0.10), (b - a + 1) / 3.0)
                    right = min(right, max(mid, ink_end + margin))
        elif nb:
            # No clear pixel gap (for example, a textured photo): use the OCR boundary gap.
            if side < 0:
                boundary = nb[0][2]
                if boundary < x0:
                    left = max(left, boundary + min(1.0, (x0 - boundary) / 2.0))
                else:
                    left = max(left, x0)
            else:
                boundary = nb[0][0]
                if boundary > x1:
                    right = min(right, boundary - min(1.0, (boundary - x1) / 2.0))
                else:
                    right = min(right, x1)

    return (max(0, int(math.floor(left))), max(0, int(math.floor(top))),
            min(img.width - 1, int(math.ceil(right))), min(img.height - 1, int(math.ceil(bottom))))


def _image_email_hits(ln, hits, engine):
    """Join email fragments when OCR inserts spaces into an email address."""
    if not engine.rules.get("email", True):
        return hits
    text = ln["text"]
    spans = ln["spans"]
    result = list(hits)

    def is_label(t):
        return bool(re.fullmatch(r"[A-Za-z][A-Za-z /-]{0,20}:", t))

    def wide(i):
        return i > 0 and len(text[spans[i - 1][1]:spans[i][0]]) >= 3

    ranges = []
    for label in re.finditer(r"(?i)\be-?mail(?:\s+address)?\s*:\s*", text):
        idx = next((i for i, sp in enumerate(spans) if sp[0] >= label.end()), None)
        if idx is None:
            continue
        end = idx
        acc = ""
        for i in range(idx, len(spans)):
            token = text[spans[i][0]:spans[i][1]]
            if is_label(token) or (i > idx and wide(i)):
                break
            if i > idx:
                complete = re.fullmatch(r"[^\s@]+@[^\s@]+\.[A-Za-z]{2,}", acc)
                continuation = (acc.endswith((".", "@", "_", "-", "+")) or
                                token.startswith((".", "@", "_", "-", "+")) or
                                "@" in token or "." in token)
                if complete and not continuation:
                    break
                if "@" not in acc and not continuation and i > idx + 1:
                    break
            acc += token
            end = i + 1
            if i - idx >= 7:
                break
        if end > idx and ("@" in acc or any(h[3] < spans[end - 1][1] and h[4] > spans[idx][0]
                                           and h[0] == "email" for h in hits)):
            ranges.append((spans[idx][0], spans[end - 1][1]))

    # Extend an already detected email across adjacent fragments containing @ or dots.
    for hit in hits:
        if hit[0] != "email":
            continue
        ids = [i for i, sp in enumerate(spans) if sp[0] < hit[4] and sp[1] > hit[3]]
        if not ids:
            continue
        first, last = ids[0], ids[-1]
        while last + 1 < len(spans) and not wide(last + 1):
            cur = text[spans[last][0]:spans[last][1]]
            nxt = text[spans[last + 1][0]:spans[last + 1][1]]
            if is_label(nxt):
                break
            if cur.endswith((".", "@", "_", "-")) or nxt.startswith((".", "@")):
                last += 1
            else:
                break
        while first > 0 and not wide(first):
            cur = text[spans[first][0]:spans[first][1]]
            prev = text[spans[first - 1][0]:spans[first - 1][1]]
            if is_label(prev):
                break
            if cur.startswith(("@", ".")) or prev.endswith(("@", ".")):
                first -= 1
            else:
                break
        if spans[first][0] < hit[3] or spans[last][1] > hit[4]:
            ranges.append((min(hit[3], spans[first][0] if spans[first][1] > hit[3] else hit[3]),
                           max(hit[4], spans[last][1])))

    for s, e in ranges:
        overlap = [h for h in result if s < h[4] and e > h[3]]
        ns = min([s] + [h[3] for h in overlap])
        ne = max([e] + [h[4] for h in overlap])
        result = [h for h in result if h not in overlap]
        result.append(("email", text[ns:ne], "[EMAIL]" if isinstance(engine, Personal) else engine.cfg["blank_text"], ns, ne))
    return sorted(result, key=lambda h: h[3])


def redact_picture(img, engine, label="Image"):
    img, lines, info = ocr(img)
    texts = [l["text"] for l in lines]
    if isinstance(engine, Personal):
        hits = engine.scan(texts)
    else:
        hits = engine.scan(texts)
    hits = [_image_email_hits(ln, hs, engine) for ln, hs in zip(lines, hits)]
    draw = ImageDraw.Draw(img)
    stats = {}
    removed = []
    pad = max(3, int(img.width / 500))
    # Compute every box from the original pixels before painting any of them.
    gray = img.convert("L")
    line_hits = {id(ln): hs for ln, hs in zip(lines, hits)}
    boxes_to_draw = []
    for ln, hs in zip(lines, hits):
        for hit in hs:
            rule, orig = hit[0], hit[1]
            stats[rule] = stats.get(rule, 0) + 1
            removed.append(orig)
            if ln.get("line_only"):
                # Only the whole line's position is known, so hide the whole line.
                x0, y0, x1, y1 = ln["line_only"]
                p = max(pad, int(math.ceil((y1 - y0) * 0.25)))
                box = (max(0, int(math.floor(x0 - p))), max(0, int(math.floor(y0 - p))),
                       min(img.width - 1, int(math.ceil(x1 + p))), min(img.height - 1, int(math.ceil(y1 + p))))
            else:
                box = _padded_box(img, gray, lines, ln, line_hits, hit, pad)
            if box:
                boxes_to_draw.append(box)
    for box in boxes_to_draw:
        draw.rectangle(box, fill=(0, 0, 0))
    for x0, y0, x1, y1 in _barcode_boxes(img):
        draw.rectangle((max(0, x0-pad), max(0, y0-pad), min(img.width-1, x1+pad), min(img.height-1, y1+pad)),
                       fill=(0, 0, 0))
        stats["barcode"] = stats.get("barcode", 0) + 1
    warnings = []
    if not info["words"]:
        warnings.append("NEEDS MANUAL REVIEW: %s - no readable text was found. Don't share it unless you have "
                        "checked the whole picture by hand." % label)
    elif info["flag"] and info.get("poor_image") and not info["low_words"] and info["mean"] >= 85:
        warnings.append("NEEDS MANUAL REVIEW: %s - the picture looks faint or blurred, so OCR may have "
                        "missed or misread text. Check this picture closely before sharing." % label)
    elif info["flag"]:
        warnings.append("NEEDS MANUAL REVIEW: %s - OCR was unsure about %d word(s) (average confidence %.0f%%). "
                        "Check this picture closely before sharing." %
                        (label, max(1, info["low_words"]), info["mean"]))
    if any(ln.get("line_only") and hs for ln, hs in zip(lines, hits)):
        warnings.append("NEEDS MANUAL REVIEW: %s - OCR could only locate whole lines, so each line containing "
                        "personal details was covered completely." % label)
    # Export only pixels; discard EXIF, ICC and other metadata.
    return Image.frombytes("RGB", img.size, img.convert("RGB").tobytes()), stats, warnings, removed


def merge(dst, src):
    for k, v in src.items():
        dst[k] = dst.get(k, 0) + v


def open_pdf(path):
    try:
        d = pymupdf.open(path)
    except Exception as e:
        raise ValueError("Couldn't open this PDF (%s)." % type(e).__name__)
    if d.needs_pass:
        d.close()
        raise ValueError("This PDF is password-protected. Remove the password first, then try again.")
    if len(d) == 0:
        d.close()
        raise ValueError("This PDF has no pages.")
    return d


def render_page(page, dpi=DPI):
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False, annots=True)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def is_scanned(page):
    text = page.get_text("text").strip()
    if page.get_images():
        return True
    if not text and (page.get_drawings() or list(page.annots() or []) or list(page.widgets() or [])):
        return True
    return False


def add_flat_page(out, img, width=None, height=None, text_lines=None):
    if width is None:
        width, height = img.width * 72.0 / 150, img.height * 72.0 / 150
    p = out.new_page(width=width, height=height)
    p.insert_image(p.rect, stream=png_bytes(img))
    # A searchable layer is added only when the caller supplies already-redacted text.
    if text_lines:
        for item in text_lines:
            x, y, text, size = item
            if text.strip():
                try:
                    p.insert_text((x, y), text, fontsize=max(4, size), fontname="helv", render_mode=3)
                except Exception:
                    pass
    return p


def clear_pdf_metadata(d):
    d.set_metadata({})
    try:
        d.del_xml_metadata()
    except Exception:
        pass


def pdf_lines(page):
    """Extract visual lines with character positions, preserving gaps between columns."""
    raw = []
    data = page.get_text("rawdict", sort=True)
    for b in data.get("blocks", []):
        if b.get("type") != 0:
            continue
        for ln in b.get("lines", []):
            chars = []
            for sp in ln.get("spans", []):
                for ch in sp.get("chars", []):
                    chars.append({"c": ch["c"], "bbox": tuple(ch["bbox"]), "origin": tuple(ch["origin"]),
                                  "size": sp.get("size", 10), "dir": ln.get("dir", (1, 0))})
            if chars:
                raw.append(chars)
    # Merge fragments that occupy the same baseline, in left-to-right order.
    rows = []
    for chars in raw:
        horizontal = abs(chars[0]["dir"][1]) < .01 and chars[0]["dir"][0] > 0
        placed = False
        if horizontal:
            for row in rows:
                if row["horizontal"] and abs(row["y"] - chars[0]["origin"][1]) <= max(2, chars[0]["size"] * .25):
                    row["chars"].extend(chars)
                    placed = True
                    break
        if not placed:
            rows.append({"horizontal": horizontal, "y": chars[0]["origin"][1], "chars": list(chars)})
    result = []
    for row in rows:
        chars = row["chars"]
        if row["horizontal"]:
            chars = sorted(chars, key=lambda c: c["bbox"][0])
        text, mapped = "", []
        prev = None
        for ch in chars:
            if prev is not None and row["horizontal"]:
                gap = ch["bbox"][0] - prev["bbox"][2]
                size = max(4, ch["size"])
                if gap > size * .22 and not text.endswith(" ") and ch["c"] != " ":
                    n = 3 if gap > size * 1.5 else 1
                    text += " " * n
                    mapped += [None] * n
            text += ch["c"]
            mapped.append(ch)
            prev = ch
        result.append({"text": text, "chars": mapped, "horizontal": row["horizontal"]})
    return result


def _rects_for(ln, s, e):
    chars = [c for c in ln["chars"][s:e] if c is not None and c["c"].strip()]
    if not chars:
        return []
    r = pymupdf.Rect(chars[0]["bbox"])
    for c in chars[1:]:
        r |= pymupdf.Rect(c["bbox"])
    return [r]


def finish_name(path, mode, engine, cfg, ext):
    if mode != "financial":
        return output_path(path, engine.names, cfg, ext=ext)
    folder, base = os.path.split(path)
    stem = os.path.splitext(base)[0]
    # Underscores are word characters; split them so names in filenames are detected.
    separated = stem.replace("_", " ")
    scrubbed = engine.text(separated, record=False)
    renamed = scrubbed != separated
    if renamed:
        scrubbed = re.sub(r"\[([^\]]+)\]", lambda m: m.group(1).replace(" ", "-"), scrubbed)
        stem = scrubbed.replace(" ", "_")
        stem = re.sub(r'[\\/:*?"<>|]', "-", stem)
    return os.path.join(folder, stem + "_REDACTED" + ext), renamed
