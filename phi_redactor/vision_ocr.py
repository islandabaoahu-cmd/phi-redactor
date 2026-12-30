"""On-device OCR using Apple's built-in Vision framework (macOS only)."""
import io
import re
import sys


def load():
    if sys.platform != "darwin":
        raise ImportError("Apple Vision is only available on macOS.")
    import Vision
    import Quartz
    return Vision, Quartz


def available():
    try:
        load()
        return True
    except Exception:
        return False


def _result(value):
    if isinstance(value, tuple):
        if len(value) == 2:
            return value
        raise RuntimeError("Unexpected response from Apple Vision.")
    return value, None


def _pixel_box(rect, width, height):
    """Convert Vision's normalized bottom-left coordinates to top-left pixels."""
    points = []
    for name in ("topLeft", "topRight", "bottomLeft", "bottomRight"):
        getter = getattr(rect, name, None)
        if getter is not None:
            try:
                p = getter()
                points.append((float(p.x), float(p.y)))
            except Exception:
                pass
    b = rect.boundingBox()
    x, y = float(b.origin.x), float(b.origin.y)
    w, h = float(b.size.width), float(b.size.height)
    if w <= 0 or h <= 0:
        raise ValueError("Empty OCR box")
    points.extend([(x, y), (x + w, y + h)])
    xs = [max(0.0, min(float(width), p[0] * width)) for p in points]
    ys = [max(0.0, min(float(height), (1.0 - p[1]) * height)) for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _utf16(text):
    return len(text.encode("utf-16-le")) // 2


def _segment_line(img, line_box, words):
    """Recover word boxes from whitespace when Vision returns only a line box."""
    import math
    x0, y0, x1, y1 = line_box
    box = (max(0, math.floor(x0)), max(0, math.floor(y0)),
           min(img.width, math.ceil(x1)), min(img.height, math.ceil(y1)))
    if box[2] <= box[0] or box[3] <= box[1]:
        return None
    from .media import _profile
    cols, start = _profile(img.convert("L"), box)
    h = max(1.0, line_box[3] - line_box[1])
    min_gap = max(2, int(round(h * 0.22)))
    groups = []
    begin = None
    last = None
    for i, ink in enumerate(cols):
        if not ink:
            continue
        x = start + i
        if begin is None:
            begin = x
        elif x - last - 1 >= min_gap:
            groups.append((begin, last + 1))
            begin = x
        last = x
    if begin is not None:
        groups.append((begin, last + 1))
    if len(groups) == len(words):
        # Include faint antialiased edge pixels that the ink threshold skipped,
        # so a recovered word box still starts at the glyph's outer edge.
        gray = img.convert("L")
        px = gray.load()
        hist = gray.crop(box).histogram()
        bg = max(range(256), key=lambda i: hist[i])
        faint = 6

        def column_faint(x):
            if x < box[0] or x >= box[2]:
                return False
            for y in range(box[1], box[3]):
                v = px[x, y]
                if bg >= 110:
                    if v <= bg - faint:
                        return True
                elif v >= bg + faint:
                    return True
            return False

        expanded = []
        for i, (a, b) in enumerate(groups):
            left_limit = box[0] if i == 0 else groups[i - 1][1] + 1
            right_limit = box[2] if i == len(groups) - 1 else groups[i + 1][0] - 1
            for _ in range(2):
                if a - 1 >= left_limit and column_faint(a - 1):
                    a -= 1
                else:
                    break
            for _ in range(2):
                if b < right_limit and column_faint(b):
                    b += 1
                else:
                    break
            expanded.append((a, b))
        return [(float(a), float(y0), float(b), float(y1)) for a, b in expanded]
    return None


_OBJC = None
_OBJC_READY = False


def _autorelease_pool():
    """Keep the PyObjC module object so a later import cannot reload objc._objc."""
    global _OBJC, _OBJC_READY
    if not _OBJC_READY:
        _OBJC_READY = True
        try:
            import objc
            _OBJC = objc
        except Exception:
            _OBJC = None
    if _OBJC is not None and hasattr(_OBJC, "autorelease_pool"):
        return _OBJC.autorelease_pool()
    import contextlib
    return contextlib.nullcontext()


def recognize(img):
    Vision, Quartz = load()
    pool = _autorelease_pool()
    with pool:
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG")
        data = buf.getvalue()
        from Foundation import NSData
        nsdata = NSData.dataWithBytes_length_(data, len(data))
        source = Quartz.CGImageSourceCreateWithData(nsdata, None)
        if source is None:
            raise RuntimeError("Couldn't decode the image for Apple Vision.")
        cgimage = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
        if cgimage is None:
            raise RuntimeError("Couldn't decode the image for Apple Vision.")
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(True)
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cgimage, {})
        ok, error = _result(handler.performRequests_error_([request], None))
        if not ok:
            raise RuntimeError("Apple Vision couldn't read the image.")

        width, height = img.size
        lines = []
        for observation in request.results() or []:
            candidates = observation.topCandidates_(1)
            if not candidates:
                continue
            candidate = candidates[0]
            raw = str(candidate.string())
            matches = list(re.finditer(r"\S+", raw))
            if not matches:
                continue
            try:
                conf = float(candidate.confidence()) * 100.0
            except (TypeError, ValueError):
                conf = 0.0
            if not conf == conf:
                conf = 0.0
            conf = max(0.0, min(100.0, conf))
            line_box = _pixel_box(observation, width, height)
            boxes = []
            coarse = False
            for m in matches:
                try:
                    nsrange = (_utf16(raw[:m.start()]), _utf16(m.group()))
                    rect, err = _result(candidate.boundingBoxForRange_error_(nsrange, None))
                    if rect is None or err is not None:
                        raise ValueError("No word box")
                    box = _pixel_box(rect, width, height)
                    line_width = line_box[2] - line_box[0]
                    if len(matches) > 1 and (box[2] - box[0]) >= line_width * 0.92:
                        raise ValueError("Only a line-level box")
                except Exception:
                    box = None
                    coarse = True
                boxes.append(box)

            unresolved = False
            words = [m.group() for m in matches]
            if coarse:
                recovered = _segment_line(img, line_box, words)
                for i, m in enumerate(matches):
                    if recovered:
                        boxes[i] = recovered[i]
                    elif boxes[i] is None:
                        unresolved = True
                        a = line_box[0] + (line_box[2] - line_box[0]) * m.start() / max(1, len(raw))
                        b = line_box[0] + (line_box[2] - line_box[0]) * m.end() / max(1, len(raw))
                        boxes[i] = (a, line_box[1], b, line_box[3])

            text, spans = "", []
            last = None
            for m, box in zip(matches, boxes):
                if text:
                    gap = box[0] - last
                    text += "   " if gap > max(35, (box[3] - box[1]) * 2.8) else " "
                word = m.group()
                word_conf = min(conf, 50.0) if unresolved else conf
                spans.append((len(text), len(text) + len(word), tuple(box), word_conf))
                text += word
                last = box[2]
            line = {"text": text, "spans": spans}
            if unresolved:
                line["line_only"] = tuple(line_box)
            lines.append(line)
        lines.sort(key=lambda ln: min(sp[2][1] for sp in ln["spans"]))
        return lines
