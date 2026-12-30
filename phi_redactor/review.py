"""Private, temporary review copies for the local web interface."""
import atexit
import base64
import csv
import io
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import zipfile

from .formats import process, RedactError, write_log
from .core import load_config
from . import media as M

LOCK = threading.RLock()
TEMP = tempfile.mkdtemp(prefix="phi-redactor-")
os.chmod(TEMP, 0o700)
SOURCES = {}
REVIEWS = {}
MAX_BYTES = 50 * 1024 * 1024


def cleanup():
    with LOCK:
        shutil.rmtree(TEMP, ignore_errors=True)
        SOURCES.clear()
        REVIEWS.clear()


atexit.register(cleanup)


def reset():
    with LOCK:
        for n in os.listdir(TEMP) if os.path.isdir(TEMP) else []:
            p = os.path.join(TEMP, n)
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    os.remove(p)
                except OSError:
                    pass
        os.makedirs(TEMP, mode=0o700, exist_ok=True)
        SOURCES.clear()
        REVIEWS.clear()
    return {"ok": True}


def upload(body):
    with LOCK:
        if "text" in body:
            text = body.get("text") or ""
            if not isinstance(text, str) or not text.strip():
                raise RedactError("Paste some text first.")
            data = text.encode("utf-8")
            name = "Pasted_text.txt"
            kind = "text"
        else:
            name = str(body.get("name") or "").replace("\\", "/").split("/")[-1]
            if not name or name in (".", ".."):
                raise RedactError("Choose a file first.")
            try:
                data = base64.b64decode(body.get("data") or "", validate=True)
            except Exception:
                raise RedactError("Couldn't read this file. Choose it again.")
            kind = "upload"
        if len(data) > MAX_BYTES:
            raise RedactError("This file is larger than 50 MB. Choose a smaller file or split it first.")
        token = secrets.token_urlsafe(24)
        folder = os.path.join(TEMP, token, "source")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "wb") as f:
            f.write(data)
        SOURCES[token] = {"path": path, "kind": kind}
        return {"ok": True, "source": token, "path": path, "kind": kind}


def _data(img):
    img = img.convert("RGB")
    if img.width > 1400:
        ratio = 1400.0 / img.width
        img = img.resize((1400, max(1, int(img.height * ratio))))
    return "data:image/png;base64," + base64.b64encode(M.png_bytes(img)).decode("ascii")


def extract(path):
    ext = os.path.splitext(path)[1].lower()
    images, text = [], ""
    truncated = False
    if ext == ".pdf":
        texts = []
        with M.pymupdf.open(path) as d:
            for i, page in enumerate(d):
                t = page.get_text("text", sort=True)
                if i < 30:
                    img = M.render_page(page, dpi=120)
                    images.append({"label": "Page %d of %d" % (i + 1, len(d)), "src": _data(img)})
                else:
                    truncated = True
                if page.get_images():
                    try:
                        _, lines, _ = M.ocr(M.render_page(page, dpi=150))
                        ocr_text = "\n".join(l["text"] for l in lines)
                        t = (t + "\n" + ocr_text).strip() if t.strip() else ocr_text
                    except Exception:
                        pass
                texts.append(t)
        text = "\n\n".join(texts)
    elif ext in M.IMAGE_EXTS:
        from PIL import Image
        with Image.open(path) as im:
            img = im.convert("RGB")
        images.append({"label": "Redacted picture", "src": _data(img)})
        try:
            _, lines, _ = M.ocr(img)
            text = "\n".join(l["text"] for l in lines)
        except Exception:
            text = ""
    elif ext in (".txt", ".csv"):
        from .formats import _read_text
        text, _ = _read_text(path)
        if ext == ".csv":
            # Keep CSV content available for copying as plain text.
            pass
    elif ext == ".xlsx":
        import openpyxl
        from .expanded import display
        wb = openpyxl.load_workbook(path, data_only=True)
        lines = []
        for ws in wb.worksheets:
            lines.append("Sheet: " + ws.title)
            for row in ws.iter_rows(values_only=True):
                if any(v is not None for v in row):
                    lines.append("\t".join(display(v) for v in row))
        wb.close()
        text = "\n".join(lines)
    elif ext == ".docx":
        from .expanded import read_package, word_parts, para_text, q
        from PIL import Image
        files = read_package(path)
        lines = []
        parts = word_parts(files)
        for n in sorted(parts, key=lambda n: (n != "word/document.xml", n)):
            for p in parts[n].iter(q("p")):
                t = para_text(p)
                if t.strip():
                    lines.append(t)
        for i, n in enumerate([n for n in files if n.startswith("word/media/")], 1):
            with Image.open(io.BytesIO(files[n])) as im:
                img = im.convert("RGB")
            images.append({"label": "Picture %d" % i, "src": _data(img)})
            try:
                from .financial import ocr_lines
                from . import financial
                financial._require_ocr()
                _, ol, _ = M.ocr(img)
                lines.append("\n[Picture %d]\n" % i + "\n".join(l["text"] for l in ol))
            except Exception:
                pass
        text = "\n".join(lines)
    return text, images, truncated


def create_review(body):
    with LOCK:
        mode = body.get("mode", "phi")
        source_token = body.get("source")
        if source_token:
            source = SOURCES.get(source_token)
            if not source:
                raise RedactError("This document is no longer open. Add it again.")
            path, kind = source["path"], source["kind"]
        else:
            path = os.path.abspath(os.path.expanduser(str(body.get("path") or "")))
            kind = "local"
        if not os.path.isfile(path):
            raise RedactError("That file doesn't exist anymore. Try choosing it again.")

        overrides = body.get("overrides") or {}
        extra = overrides.get("extra_terms") or []
        if not isinstance(extra, list):
            raise RedactError("Enter additional details one per line.")
        overrides["extra_terms"] = [str(x).strip() for x in extra if str(x).strip()][:100]

        # Keep only the current review copy.
        for old in list(REVIEWS.values()):
            shutil.rmtree(old["folder"], ignore_errors=True)
        REVIEWS.clear()

        token = secrets.token_urlsafe(24)
        folder = os.path.join(TEMP, token)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        try:
            temp_src = os.path.join(folder, os.path.basename(path))
            shutil.copy2(path, temp_src)
            rep = process(temp_src, load_config(), overrides, write=True, mode=mode)
            output = rep["output"]
            text, images, truncated = extract(output)
            REVIEWS[token] = {
                "folder": folder, "source": path, "kind": kind, "output": output,
                "log": rep.get("log"), "text": text, "saved": None,
            }
            rep.pop("path", None)
            rep["output"] = None
            rep.pop("log", None)
            rep.update({
                "review": token, "source": source_token, "path": path if kind == "local" else "",
                "kind": kind, "output_name": os.path.basename(output),
                "preview_text": text[:200000], "preview_images": images,
                "preview_truncated": truncated or len(text) > 200000,
                "mode": mode,
            })
            return rep
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise


def _unique(folder, name):
    stem, ext = os.path.splitext(name)
    candidate = os.path.join(folder, name)
    i = 2
    while os.path.exists(candidate) or os.path.exists(os.path.splitext(candidate)[0] + "_LOG.txt"):
        # Retain the _REDACTED marker so the app still recognizes previous copies.
        candidate = os.path.join(folder, "%s-%d%s" % (stem, i, ext))
        i += 1
    return candidate


def get_reviewed(body):
    item = REVIEWS.get(body.get("review"))
    if not item:
        raise RedactError("This review has expired. Add the document again.")
    if body.get("reviewed") is not True:
        raise RedactError("Check the redacted copy and tick the review box first.")
    return item


def release(body, action):
    with LOCK:
        item = get_reviewed(body)
        if action == "copy":
            return {"ok": True, "text": item["text"]}
        if action == "download":
            with open(item["output"], "rb") as f:
                data = f.read()
            return {"ok": True, "name": os.path.basename(item["output"]),
                    "data": base64.b64encode(data).decode("ascii"),
                    "type": mime(item["output"])}
        if action == "save":
            if item["saved"]:
                return {"ok": True, **item["saved"]}
            if item["kind"] == "local":
                folder = os.path.dirname(item["source"])
            else:
                folder = os.path.join(os.path.expanduser("~"), "Downloads")
                os.makedirs(folder, exist_ok=True)
            dest = _unique(folder, os.path.basename(item["output"]))
            # Exclusive creation prevents overwriting an existing file.
            with open(item["output"], "rb") as src, open(dest, "xb") as dst:
                shutil.copyfileobj(src, dst)
            log = os.path.splitext(dest)[0] + "_LOG.txt"
            if item.get("log") and os.path.exists(item["log"]):
                with open(item["log"], encoding="utf-8") as f:
                    content = f.read()
                old_name = os.path.basename(item["output"])
                content = content.replace("Redacted copy: " + old_name, "Redacted copy: " + os.path.basename(dest))
                with open(log, "x", encoding="utf-8") as f:
                    f.write(content)
            item["saved"] = {"output": dest, "output_name": os.path.basename(dest)}
            return {"ok": True, **item["saved"]}
        raise RedactError("Unknown action.")


def mime(path):
    return {
        ".pdf": "application/pdf", ".png": "image/png",
        ".txt": "text/plain;charset=utf-8", ".csv": "text/csv;charset=utf-8",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
