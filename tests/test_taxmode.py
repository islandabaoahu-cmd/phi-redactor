"""Tax & financial mode test on FAKE documents only (made up numbers/names)."""
import os, sys, glob, re
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
try:
    import pymupdf
except ImportError:
    import fitz as pymupdf
from phi_redactor.core import load_config
from phi_redactor.formats import process

D = os.path.join(HERE, "fake_tax")
SECRETS = {
    "ssn": ["900-12-3456", "900-65-4321"], "ein": ["98-7654321"], "ptin": ["P01234567"],
    "routing": ["021000021"], "account_head": ["55501234"], "phone": ["(808) 555-0199"],
    "dob": ["03/14/1985"], "ip_pin": ["4 8 2 9 1 7"], "address": ["123 Fakestreet Rd", "Kaneohe, HI 96744"],
    "email": ["testy@example.com"],
    "hdr_ssn": ["900001111"], "glyph_ssn": ["900002222"], "ooo_ssn": ["900003333"], "under_ssn": ["900004444"],
    "dash_broken": ["900005555"], "ein_split": ["987650000"], "pins": ["13579", "24680", "11223"],
    "dep_dob": ["07/04/2015"], "barcode": ["900006666"], "widget": ["900-11-2222"], "spaced": ["0 2 1 0 0 0 0 2 1"],
}
KEEP = ["52,340.", "1,234.56", "2025", "Form 1040", "35b", "Schedule K-1", "Testy Fakerson", "Fake Biz LLC", "9876", "XXX-XX-9876", "Form 8879"]


def lines_pdf(path, pages):
    d = pymupdf.open()
    for lines in pages:
        p = d.new_page()
        y = 60
        for l in lines:
            p.insert_text((50, y), l, fontsize=10); y += 18
    return d


def make():
    os.makedirs(D, exist_ok=True)
    for f in glob.glob(os.path.join(D, "*")):
        os.remove(f)
    d = lines_pdf(None, [[
        "Form 1040 U.S. Individual Income Tax Return 2025",
        "Department of the Treasury - Internal Revenue Service",
        "Your first name Testy Fakerson   Your social security number 900-12-3456",
        "Spouse SSN 900-65-4321",
        "Home address 123 Fakestreet Rd  Kaneohe, HI 96744",
        "1a Wages 52,340.   11 Adjusted gross income 1,234.56",
        "35b Routing number 021000021   35d Account number 5550123459876",
        "Identity Protection PIN 4 8 2 9 1 7",
        "Date of birth 03/14/1985   Phone (808) 555-0199   testy@example.com",
        "Paid preparer PTIN P01234567  Firm's EIN 98-7654321",
        "Routing 0 2 1 0 0 0 0 2 1",
    ], ["Schedule K-1 (Form 1065) 2025  Fake Biz LLC", "Partnership EIN 98-7654321  Partner 900-12-3456"]])
    # page simulating print-to-PDF / tax-software statements: one glyph per insert,
    # odd spacing, inserted OUT OF reading order, underscores, dash-broken spans
    import random
    rnd = random.Random(7)
    p = d.new_page()
    def glyphs(x, y, text, step=5.6, order=None):
        pos = []
        for ch in text:
            pos.append((x, ch)); x += step + rnd.choice([0, 0.4, 1.1])
        if order == "shuffle":
            rnd.shuffle(pos)
        for gx, ch in pos:
            p.insert_text((gx, y), ch, fontsize=9)
    p.insert_text((50, 40), "Schedule E (Form 1040) 2025   Page 2", fontsize=9)
    p.insert_text((50, 52), "Name(s) shown on return  Testy Fakerson", fontsize=8)
    p.insert_text((420, 40), "Your social security number", fontsize=7)
    glyphs(430, 54, "900 00 1111", step=6.5)
    p.insert_text((50, 90), "Interest income summary   Payer: Fake Bank   1,234.56", fontsize=9)
    p.insert_text((50, 110), "Taxpayer SSN", fontsize=9); glyphs(130, 110, "900002222", step=9)
    p.insert_text((50, 130), "K-1 pass-through recap", fontsize=9); glyphs(200, 130, "900-00-3333", order="shuffle")
    p.insert_text((50, 150), "Shareholder", fontsize=9); glyphs(120, 150, "9__0__0__0__0__4__4__4__4", step=4)
    x = 50
    for part in ["9000", "0-", "55", "-5", "5"]:  # dash-broken across separate spans
        p.insert_text((x, 170), part, fontsize=9); x += 6 * len(part) + 2
    p.insert_text((50, 190), "S corporation's EIN", fontsize=9)
    p.insert_text((160, 190), "98-", fontsize=9); p.insert_text((180, 190), "765", fontsize=9); p.insert_text((200, 190), "0000", fontsize=9)
    p.insert_text((50, 210), "Form 8879  ERO PIN 13579   Taxpayer's PIN 24680", fontsize=9)
    p.insert_text((50, 230), "Spouse's PIN", fontsize=9); p.insert_text((50, 242), "11223", fontsize=9)
    p.insert_text((50, 262), "Dependents  (2) Social security number   Date of birth", fontsize=9)
    p.insert_text((180, 274), "07/04/2015", fontsize=9)
    p.insert_text((50, 294), "Masked XXX-XX-9876   Total 52,340.", fontsize=9)
    p.insert_text((20, 700), "40900006666202512345", fontsize=6, rotate=90)
    # a form field (fillable PDF) holding an SSN
    w = pymupdf.Widget(); w.field_name = "f1_ssn"; w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    w.rect = pymupdf.Rect(50, 300, 250, 320); w.field_value = "900-11-2222"
    d[0].add_widget(w)
    # picture-only page
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 200), 0); pix.clear_with(200)
    p = d.new_page(); p.insert_image(p.rect, pixmap=pix)
    d.save(os.path.join(D, "Fake 2025 Return.pdf"))
    s = lines_pdf(None, [["Fake Bank  Account Summary  Statement Period 09/01/2025 - 09/30/2025",
                          "Account number 5550123459876   Beginning balance 1,234.56",
                          "Loan number 55501234   Ending balance 52,340."]])
    s.save(os.path.join(D, "Fake Statement.pdf"))


def alltext(path):
    from phi_redactor.taxmode import _lines
    d = pymupdf.open(path)
    dig = "|".join(re.sub(r"[^0-9/]", "", l) for p in d for l, _ in _lines(p))
    t = "\n".join(p.get_text("text") for p in d)
    raw = open(path, "rb").read().decode("latin-1")
    for p in d:
        for w in (p.widgets() or []):
            t += "\n" + str(w.field_value)
    return t + raw + "\n" + dig


def main():
    make()
    cfg = load_config()
    fails = 0
    for name, ov in [("Fake 2025 Return.pdf", None), ("Fake Statement.pdf", None),
                     ("Fake 2025 Return.pdf", {"mode": "tax", "text_rules": {"names": True},
                                               "names": "Testy Fakerson, Fake Biz LLC"})]:
        src = os.path.join(D, name)
        rep = process(src, cfg, overrides=ov, write=True)
        out = rep["output"]
        t = alltext(out)
        flat = re.sub(r"\s", "", t)
        leaks = [k for k, vs in SECRETS.items() for v in vs if v in t or (len(v) > 6 and v.replace(" ", "") in flat and k != "address")]
        keep = KEEP if not ov else [k for k in KEEP if k not in ("Testy Fakerson", "Fake Biz LLC")]
        if "Statement" in name:
            keep = ["1,234.56", "52,340.", "9876", "Statement Period"]
        lost = [k for k in keep if k not in t]
        if ov and ("Testy Fakerson" in t or "Fake Biz LLC" in t):
            leaks.append("names")
        pic_warn = any("picture" in w for w in rep["warnings"])
        need_pic = "Return" in name
        ok = (not leaks and not lost and rep["pdf_mode"] == "tax" and out.endswith(" - REDACTED.pdf")
              and pic_warn == need_pic and not any("still matched" in w for w in rep["warnings"]))
        fails += not ok
        print(("PASS" if ok else "FAIL"), name, "names" if ov else "", "changes=%d" % rep["total_changes"],
              "leaks=%s" % (leaks or "none"), "lost=%s" % (lost or "none"), "picture-warning=%s" % pic_warn)
        os.remove(out); os.remove(rep["log"])
    print("\nTAX MODE ALL PASS" if not fails else "\n%d FAILED" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
