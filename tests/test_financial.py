"""Financial / Insurance mode test on SYNTHETIC documents only (fake SSNs, fake policy numbers).
Builds a text PDF, a scanned (image-only) PDF and a PNG, redacts each, then checks:
  * every fake identifier is gone (text layer AND a fresh OCR of the output),
  * personal names and phone numbers are removed, while dollar values, rates and coverage dates remain,
  * scanned outputs have no hidden text layer."""
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import pymupdf  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from phi_redactor.core import load_config  # noqa: E402
from phi_redactor.formats import process  # noqa: E402
from phi_redactor.financial import ocr_lines, find_in_line  # noqa: E402

# ---- all FAKE values (SSNs in the never-issued 9xx / 000 ranges)
LINES = [
    "Sample Life Insurance Company   Customer Service 1-800-555-0142",
    "ANNUAL POLICY STATEMENT",
    "Policy Owner: Pat Example        Insured: Robin Example",
    "Policy Number: LT98765432",
    "Certificate No. C-55501234",
    "Contract #: 7733112299",
    "Owner SSN: 987-65-4320",
    "Insured SSN 987 65 4329",
    "TIN: 900123456",
    "Date of Birth: 01/23/1980",
    "Bank Account Number: 000123456789   Routing Number: 021000021",
    "Loan No: 88442211",
    "Face Amount $600,000.00   Monthly Premium $31.15",
    "Cash Value $6,625.00   Surrender Value $1,197.50",
    "Guaranteed Interest Rate 3.00%   Coverage Period 04/12/2010 - 04/12/2040",
    "Primary Beneficiary: Sam Example (Spouse)",
    "Recipient's TIN",
    "912345678",
    "00012345678901234567",
]
SECRETS = ["98765432", "55501234", "7733112299", "987-65-4320", "987 65 4329", "900123456",
           "01/23/1980", "000123456789", "021000021", "88442211", "912345678", "00012345678901234567"]
LAST4_OK = {"5432", "1234", "2299", "6789", "0021", "2211"}  # last 4 may appear as ****1234
KEEP = ["$600,000.00", "$31.15", "$6,625.00", "$1,197.50", "3.00%", "Spouse", "04/12/2040", "Sample Life Insurance"]
PERSONAL_SECRETS = ["Pat Example", "Robin Example", "Sam Example", "1-800-555-0142"]


def norm(s):
    return re.sub(r"[\s\-]", "", s).lower()


def make_image(path=None, scale=1.0):
    W, H = int(2550 * scale), int(3300 * scale)
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    font = None
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
              "/Library/Fonts/Arial.ttf"):
        if os.path.exists(f):
            font = ImageFont.truetype(f, int(44 * scale))
            break
    font = font or ImageFont.load_default()
    y = int(150 * scale)
    for line in LINES:
        d.text((int(150 * scale), y), line, fill="black", font=font)
        y += int(110 * scale)
    if path:
        img.save(path, dpi=(300 * scale, 300 * scale))
    return img


def make_text_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    y = 50
    for line in LINES:
        page.insert_text((40, y), line, fontsize=10)
        y += 18
    doc.save(path)


def make_scan_pdf(path, tmp):
    png = os.path.join(tmp, "scan_src.png")
    make_image(png)
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(page.rect, filename=png)
    doc.save(path)
    os.remove(png)


def _render_pdf(path):
    doc = pymupdf.open(path)
    try:
        pix = doc[0].get_pixmap(dpi=220)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    finally:
        doc.close()


def _company_pixels_kept(source, output):
    """True when the pixels of 'Sample Life Insurance' are unchanged.

    Vision can read the kept word 'Life' as 'Lite' even when nothing was covered.
    """
    source = source.convert("RGB")
    output = output.convert("RGB")
    if output.size != source.size:
        output = output.resize(source.size, Image.Resampling.LANCZOS)
    # The generated page is 2550x3300. The company name is on the first line,
    # left of the customer-service phone number.
    sx = source.width / 2550.0
    sy = source.height / 3300.0
    box = (int(140 * sx), int(140 * sy), int(790 * sx), int(220 * sy))
    return source.crop(box).tobytes() == output.crop(box).tobytes()


def output_text(path):
    doc = pymupdf.open(path)
    layer = "\n".join(p.get_text("text") for p in doc)
    ocr = []
    for p in doc:
        pix = p.get_pixmap(dpi=300)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        ocr += [t for t, _ in ocr_lines(im)]
    return layer, "\n".join(ocr)


def check(label, out, scanned, source=None):
    layer, ocr = output_text(out)
    fails = []
    for s in SECRETS + PERSONAL_SECRETS:
        for where, txt in (("text layer", layer), ("OCR", ocr)):
            if norm(s) in norm(txt):
                fails.append(f"{label}: fake identifier {s!r} still found in {where}")
    if scanned and layer.strip():
        fails.append(f"{label}: scanned output still has a hidden text layer")
    src_txt = layer if not scanned else ocr
    kept = 0
    for k in KEEP:
        if norm(k) in norm(src_txt):
            kept += 1
        elif scanned and source and k == "Sample Life Insurance" and _company_pixels_kept(
                _render_pdf(source), _render_pdf(out)):
            kept += 1
        else:
            fails.append(f"{label}: expected to KEEP {k!r} but it is missing")
    if not scanned:
        for d in LAST4_OK:
            if "****" + d in layer:
                fails.append("%s: account number still shows its last 4 digits" % label)
    return fails


def unit_checks():
    fails = []
    from phi_redactor.personal import Personal
    line = "Face Amount $600,000.00 Premium $31.15 Rate 3.00% call 1-800-555-0142"
    p = Personal()
    new = p.text(line)
    for keep in ("$600,000.00", "$31.15", "3.00%"):
        if keep not in new:
            fails.append("unit: expected to keep " + keep)
    if "1-800-555-0142" in new:
        fails.append("unit: phone number was not removed")
    if not find_in_line("SSN#123456789"):
        fails.append("unit: SSN#123456789 not caught")
    return fails

def main():
    tmp = tempfile.mkdtemp(prefix="fin_test_")
    cfg = load_config()
    fails = unit_checks()
    try:
        cases = [("text PDF", "Statement_text.pdf", False), ("scanned PDF", "Statement_scan.pdf", True),
                 ("PNG", "Statement_photo.png", True)]
        make_text_pdf(os.path.join(tmp, cases[0][1]))
        make_scan_pdf(os.path.join(tmp, cases[1][1]), tmp)
        make_image(os.path.join(tmp, cases[2][1]))
        for label, name, scanned in cases:
            rep = process(os.path.join(tmp, name), cfg, write=True, mode="financial")
            expected_ext = ".png" if name == "Statement_photo.png" else ".pdf"
            if not rep["output"].endswith("_REDACTED" + expected_ext):
                fails.append(f"{label}: unexpected output name {rep['output']}")
            bad = [w for w in rep["warnings"] if "still" in w]
            if name == "Statement_photo.png":
                with Image.open(rep["output"]) as im:
                    # Adapt image output to the existing checker.
                    image_layer = ""
                    image_ocr = "\n".join(t for t, _ in ocr_lines(im.convert("RGB")))
                for secret in SECRETS + PERSONAL_SECRETS:
                    if norm(secret) in norm(image_ocr):
                        fails.append("PNG: fake identifier still found: " + secret)
                for k in KEEP:
                    if norm(k) not in norm(image_ocr):
                        with Image.open(os.path.join(tmp, name)) as src, Image.open(rep["output"]) as out_im:
                            kept_pixels = k == "Sample Life Insurance" and _company_pixels_kept(src, out_im)
                        if not kept_pixels:
                            fails.append("PNG: expected to keep: " + k)
                log = open(rep["log"]).read()
                for secret in SECRETS + PERSONAL_SECRETS:
                    if secret in log:
                        fails.append("PNG log contains a fake identifier")
                fails += ["PNG: tool warning: " + w for w in bad]
                continue
            fails += [f"{label}: tool warning: {w}" for w in bad]
            fails += check(label, rep["output"], scanned, os.path.join(tmp, name))
            log = open(rep["log"]).read()
            for s in SECRETS:
                if s in log:
                    fails.append(f"{label}: log contains {s}")
        # Version 2: client mode also accepts pictures and writes a PNG.
        try:
            rep = process(os.path.join(tmp, "Statement_photo.png"), cfg, mode="phi", write=True)
            if not rep["output"].endswith("_REDACTED.png"):
                fails.append("PHI mode did not create a PNG")
        except Exception as e:
            fails.append("PHI mode could not process a PNG: " + str(e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if fails:
        print("FINANCIAL TEST FAILED:")
        for f in fails:
            print("  -", f)
        return 1
    print("FINANCIAL TEST PASSED: all fake identifiers, personal names and phones removed; dollar values and rates kept.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
