"""Version 2 tests. Every person, document and identifier here is made up.
Run: python tests/test_expanded.py
"""
import io
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import docx
import openpyxl
import pymupdf
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from lxml import etree

from phi_redactor.core import load_config, scrub_text, NameBook
from phi_redactor.formats import process, RedactError
from phi_redactor import financial

BILL = [
    "Sample Power Company",
    "Account Holder: Morgan Faketown",
    "Spouse: Avery Faketown",
    "Billing Address: 742 Invented Avenue, Apt 3, Testville, HI 96801",
    "Email: morgan.fake@example.com   Phone: (808) 555-0198",
    "SSN: 900-12-3456   DOB: 02/03/1981",
    "Account Number: 1234567809",
    "Card Number: 4111 1111 1111 1111",
    "11/03/2026 Electric usage 420 kWh $84.20",
    "11/05/2026 COSTCO $32.10",
    "Total Due $116.30   Due Date 11/20/2026",
    "Plan: Fixed rate 3.00% through 12/31/2027",
]
BILL_SECRETS = ["Morgan", "Faketown", "Avery", "742 Invented", "Testville", "96801",
                "morgan.fake@example.com", "555-0198", "900-12-3456", "02/03/1981",
                "1234567809", "4111 1111 1111 1111"]
BILL_KEEP = ["11/03/2026", "420 kWh", "$84.20", "COSTCO", "$32.10", "$116.30", "11/20/2026", "3.00%"]

CLIENT = [
    "Client: Taylor Mockperson   DOB: 04/05/2018",
    "Guardian: Riley Mockperson   Phone: (808) 555-0123",
    "Address: 88 Pretend Road, Testville, HI 96802",
    "Email: riley.mock@example.com",
    "Payment card: 4111 1111 1111 1111",
    "11/03/2026 Direct therapy 97153 Units 8 Billed $240.00",
    "Rendering provider: Rbt Staffmember",
]
CLIENT_SECRETS = ["Taylor", "Mockperson", "Riley", "04/05/2018", "555-0123",
                  "88 Pretend", "96802", "riley.mock@example.com", "4111"]
CLIENT_KEEP = ["11/03/2026", "97153", "$240.00"]


def font(size=28, bold=False):
    for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % ("-Bold" if bold else ""),
              "/System/Library/Fonts/Supplemental/Arial.ttf"]:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def image_of(lines, photo=False, faint=False):
    im = Image.new("RGB", (1500, 90 + 55 * len(lines)), "white")
    d = ImageDraw.Draw(im)
    for i, line in enumerate(lines):
        d.text((40, 40 + i * 55), line, fill=(190, 190, 190) if faint else "black", font=font())
    if photo:
        im = im.rotate(2, expand=True, fillcolor=(210, 210, 210)).filter(ImageFilter.GaussianBlur(.5))
    return im


def ocr_available():
    try:
        financial._require_ocr()
        return True
    except financial.OCRMissing:
        return False


def read_image(im):
    from phi_redactor import vision_ocr
    if vision_ocr.available():
        return "\n".join(text for text, _ in financial.ocr_lines(im.convert("RGB")))
    pt = financial._tesseract()
    return pt.image_to_string(im.convert("RGB"))


def extract(path):
    """Read visible content and all decompressed stored content where possible."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".docx", ".xlsx", ".xlsm"):
        parts = []
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                data = z.read(n)
                if "/media/" in n:
                    with Image.open(io.BytesIO(data)) as im:
                        parts.append(read_image(im))
                else:
                    parts.append(data.decode("utf-8", "ignore"))
        return "\n".join(parts)
    if ext == ".pdf":
        parts = []
        with pymupdf.open(path) as d:
            parts.append(str(d.metadata))
            for p in d:
                parts.append(p.get_text())
                if p.get_images():
                    pix = p.get_pixmap(dpi=150)
                    parts.append(read_image(Image.frombytes("RGB", (pix.width, pix.height), pix.samples)))
            for x in range(1, d.xref_length()):
                try:
                    parts.append(d.xref_object(x))
                    if d.xref_is_stream(x):
                        data = d.xref_stream(x)
                        parts.append(data.decode("latin-1", "ignore"))
                except Exception:
                    pass
        return "\n".join(parts)
    if ext in (".png", ".jpg", ".jpeg"):
        with Image.open(path) as im:
            return read_image(im) + str(im.info)
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


class ExpandedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="phi-expanded-")
        self.cfg = load_config()
        self.counter = 0

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, suffix):
        self.counter += 1
        return os.path.join(self.tmp, "Sample%d%s" % (self.counter, suffix))

    def write_text(self, lines, suffix=".txt"):
        p = self.path(suffix)
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return p

    def make(self, kind, lines):
        p = self.path(kind)
        if kind == ".txt":
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        elif kind == ".docx":
            d = docx.Document()
            for line in lines:
                d.add_paragraph(line)
            d.save(p)
        elif kind == ".pdf":
            d = pymupdf.open()
            pg = d.new_page()
            for i, line in enumerate(lines):
                pg.insert_text((35, 50 + 24 * i), line, fontsize=10)
            d.set_metadata({"author": lines[0], "title": lines[0]})
            d.save(p)
            d.close()
        elif kind in (".png", ".jpg"):
            im = image_of(lines, photo=kind == ".jpg")
            if kind == ".jpg":
                ex = Image.Exif()
                ex[315] = "Hidden Metadata Person"
                im.save(p, exif=ex)
            else:
                im.save(p)
        elif kind == "scan":
            p = self.path(".pdf")
            im = image_of(lines)
            b = io.BytesIO()
            im.save(b, format="PNG")
            d = pymupdf.open()
            pg = d.new_page(width=750, height=750 * im.height / im.width)
            pg.insert_image(pg.rect, stream=b.getvalue())
            d.save(p)
            d.close()
        return p

    def check(self, src, mode, secrets, keep):
        with open(src, "rb") as f:
            original = f.read()
        pre = process(src, self.cfg, mode=mode, write=False)
        self.assertIsNone(pre["output"])
        rep = process(src, self.cfg, mode=mode, write=True)
        out = rep["output"]
        with open(src, "rb") as f:
            self.assertEqual(original, f.read())
        text = extract(out)
        compact = " ".join(text.split()).lower()
        for s in secrets:
            self.assertNotIn(s.lower(), compact, "%s leaked from %s (%s)" % (s, os.path.basename(src), mode))
        for k in keep:
            self.assertIn(k.lower(), compact, "%s missing from %s (%s)\n%s" %
                          (k, os.path.basename(src), mode, text[:3000]))
        with open(rep["log"], encoding="utf-8") as f:
            log = f.read().lower()
        for s in secrets:
            self.assertNotIn(s.lower(), log)
        return rep

    def test_personal_text_word_pdf(self):
        for kind in (".txt", ".docx", ".pdf"):
            with self.subTest(kind=kind):
                rep = self.check(self.make(kind, BILL), "financial", BILL_SECRETS, BILL_KEEP)
                self.assertTrue(rep["output"].endswith(kind))
                self.assertIn("[NAME 1]", extract(rep["output"]))

    def test_client_text_word_pdf_and_cards(self):
        for kind in (".txt", ".docx", ".pdf"):
            with self.subTest(kind=kind):
                rep = self.check(self.make(kind, CLIENT), "phi", CLIENT_SECRETS, CLIENT_KEEP)
                self.assertIn("Rbt Staffmember", extract(rep["output"]))
        for card in ["4111 1111 1111 1111", "4111-1111-1111-1111", "3782 822463 10005",
                     "4111\u00a01111\u00a01111\u00a01111", "5555  5555  5555  4444"]:
            with self.subTest(card=card):
                new, found = scrub_text("Paid with " + card + " on 11/03/2026 for $25.00",
                                        self.cfg, NameBook(self.cfg))
                self.assertNotIn(card, new)
                self.assertIn("11/03/2026", new)
                self.assertIn("$25.00", new)

    def test_unlabeled_mailing_block_and_transfers(self):
        lines = ["Jordan Example", "19 Willow Lane", "Testville, HI 96803", "",
                 "11/21/2026   ZELLE TO KAI TESTER       -150.00",
                 "11/22/2026   STARBUCKS                 -5.50",
                 "Policy Number: AB-445566", "Member ID: M778899",
                 "Transfer to savings ****4411          -500.00",
                 "Account Holder: Casey Example & Riley Example"]
        rep = self.check(self.write_text(lines), "financial",
                         ["Jordan Example", "19 Willow", "KA I".replace(" ", "") + " TESTER",
                          "AB-445566", "M778899", "4411", "Casey", "Riley"],
                         ["STARBUCKS", "-5.50", "11/21/2026", "-150.00"])

    def test_personal_spreadsheets(self):
        import csv
        rows = [
            ["Account Holder", "Address", "Phone", "Email", "Account Number", "Date of Birth"],
            ["Morgan Faketown", "742 Invented Avenue", "8085550198", "morgan.fake@example.com", "1234567809", "02/03/1981"],
            [],
            ["Date", "Description", "Amount"],
            ["11/03/2026", "COSTCO", "32.10"],
        ]
        p = self.path(".csv")
        with open(p, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(rows)
        secrets = ["Morgan", "Faketown", "742 Invented", "8085550198", "morgan.fake@example.com",
                   "1234567809", "02/03/1981"]
        self.check(p, "financial", secrets, ["COSTCO", "32.10", "11/03/2026"])
        for mode in ("phi", "financial"):
            with self.subTest(mode=mode):
                wb = openpyxl.Workbook()
                ws = wb.active
                ws.title = "Bill"
                if mode == "phi":
                    for row in [
                        ["Client Name", "Address", "Phone", "Email", "Description", "Date of Birth"],
                        ["Morgan Faketown", "742 Invented Avenue", "(808) 555-0198", "morgan.fake@example.com", "COSTCO", "02/03/1981"],
                        [], [],
                        ["", "", "Payment 4111 1111 1111 1111", "", "11/03/2026", ""],
                    ]:
                        ws.append(row)
                else:
                    for row in rows:
                        ws.append(row)
                hidden = wb.create_sheet("Hidden")
                hidden.append(["Hidden spreadsheet secret"])
                hidden.sheet_state = "hidden"
                from openpyxl.comments import Comment
                ws["A5"].comment = Comment("Hidden comment secret", "Fake Author")
                ws["C5"] = "Payment 4111 1111 1111 1111"
                wb.properties.creator = "Fake Metadata Author"
                p = self.path(".xlsx")
                wb.save(p)
                secrets2 = ["Hidden spreadsheet secret", "Hidden comment secret", "Fake Metadata Author",
                            "4111 1111 1111 1111"]
                if mode == "financial":
                    secrets2 += ["Morgan", "Faketown", "8085550198", "morgan.fake@example.com", "1234567809"]
                else:
                    secrets2 += ["Morgan", "Faketown", "morgan.fake@example.com", "02/03/1981"]
                self.check(p, mode, secrets2, ["COSTCO", "11/03/2026"])

    @unittest.skipUnless(ocr_available(), "Tesseract OCR is not installed")
    def test_images_and_scans_both_modes(self):
        for mode, lines, secrets, keep in [
            ("phi", CLIENT, CLIENT_SECRETS, CLIENT_KEEP),
            ("financial", BILL, BILL_SECRETS, BILL_KEEP),
        ]:
            for kind in (".png", ".jpg", "scan"):
                with self.subTest(mode=mode, kind=kind):
                    rep = self.check(self.make(kind, lines), mode, secrets + ["Hidden Metadata Person"], keep)
                    expected = ".pdf" if kind == "scan" else ".png"
                    self.assertTrue(rep["output"].endswith(expected))
                    if kind == "scan":
                        with pymupdf.open(rep["output"]) as d:
                            self.assertEqual("".join(p.get_text() for p in d).strip(), "")
                    self.assertTrue(any("OCR" in w for w in rep["warnings"]))

    @unittest.skipUnless(ocr_available(), "Tesseract OCR is not installed")
    def test_low_confidence_and_blank_images_flagged(self):
        for mode in ("phi", "financial"):
            p = self.path(".png")
            image_of(CLIENT, faint=True).filter(ImageFilter.GaussianBlur(1.6)).save(p)
            rep = process(p, self.cfg, mode=mode, write=True)
            self.assertTrue(rep["needs_manual_review"], rep["warnings"])
            p = self.path(".png")
            Image.new("RGB", (500, 300), "white").save(p)
            rep = process(p, self.cfg, mode=mode)
            self.assertTrue(rep["needs_manual_review"])

    @unittest.skipUnless(ocr_available(), "Tesseract OCR is not installed")
    def test_word_pictures_and_hidden_content(self):
        for mode, lines, secrets, keep in [
            ("phi", CLIENT, CLIENT_SECRETS, CLIENT_KEEP),
            ("financial", BILL, BILL_SECRETS, BILL_KEEP),
        ]:
            with self.subTest(mode=mode):
                p = self.make(".docx", lines)
                d = docx.Document(p)
                b = io.BytesIO()
                image_of(lines).save(b, format="JPEG")
                b.seek(0)
                d.add_picture(b, width=docx.shared.Inches(6))
                d.sections[0].header.paragraphs[0].text = "Header kept for context"
                d.save(p)

                with zipfile.ZipFile(p) as z:
                    files = {n: z.read(n) for n in z.namelist()}
                W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                root = etree.fromstring(files["word/document.xml"])
                body = root.find("{%s}body" % W)
                additions = etree.fromstring((
                    '<w:p xmlns:w="%s">'
                    '<w:del w:id="1" w:author="Fake Editor"><w:r><w:delText>Deleted tracked secret</w:delText></w:r></w:del>'
                    '<w:ins w:id="2" w:author="Fake Editor"><w:r><w:t>Accepted insertion</w:t></w:r></w:ins>'
                    '<w:r><w:rPr><w:vanish/></w:rPr><w:t>Hidden word secret</w:t></w:r>'
                    '</w:p>') % W)
                body.insert(0, additions)
                files["word/document.xml"] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

                # Add a Word comment with a package relationship.
                comment = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                           '<w:comments xmlns:w="%s"><w:comment w:id="0" w:author="Fake Editor">'
                           '<w:p><w:r><w:t>Comment secret</w:t></w:r></w:p></w:comment></w:comments>') % W
                files["word/comments.xml"] = comment.encode()
                rels = etree.fromstring(files["word/_rels/document.xml.rels"])
                etree.SubElement(rels, rels[0].tag, Id="rIdCommentTest",
                                 Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments",
                                 Target="comments.xml")
                files["word/_rels/document.xml.rels"] = etree.tostring(rels, xml_declaration=True, encoding="UTF-8")
                ct = etree.fromstring(files["[Content_Types].xml"])
                ns = etree.QName(ct).namespace
                etree.SubElement(ct, "{%s}Override" % ns, PartName="/word/comments.xml",
                                 ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml")
                files["[Content_Types].xml"] = etree.tostring(ct, xml_declaration=True, encoding="UTF-8")
                with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
                    for n, data in files.items():
                        z.writestr(n, data)

                rep = self.check(p, mode, secrets + ["Deleted tracked secret", "Hidden word secret",
                                                    "Comment secret", "Fake Editor"],
                                 keep + ["Accepted insertion"])
                reopened = docx.Document(rep["output"])
                self.assertEqual(len(reopened.inline_shapes), 1)

    def test_unreadable_word_picture_removed(self):
        for mode in ("phi", "financial"):
            p = self.make(".docx", ["Useful line item $12.00"])
            d = docx.Document(p)
            b = io.BytesIO()
            Image.new("RGB", (20, 20), "white").save(b, format="PNG")
            b.seek(0)
            d.add_picture(b)
            d.save(p)
            with zipfile.ZipFile(p) as z:
                files = {n: z.read(n) for n in z.namelist()}
            media = next(n for n in files if n.startswith("word/media/"))
            files[media] = b"unreadable image secret"
            with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
                for n, data in files.items():
                    z.writestr(n, data)
            rep = process(p, self.cfg, mode=mode, write=True)
            self.assertTrue(rep["needs_manual_review"])
            with zipfile.ZipFile(rep["output"]) as z:
                self.assertFalse(any(b"unreadable image secret" in z.read(n) for n in z.namelist()))

    @unittest.skipUnless(ocr_available(), "Tesseract OCR is not installed")
    def test_mixed_pdf_and_hidden_pdf_content(self):
        for mode, lines, secrets, keep in [
            ("phi", CLIENT, CLIENT_SECRETS, CLIENT_KEEP),
            ("financial", BILL, BILL_SECRETS, BILL_KEEP),
        ]:
            with self.subTest(mode=mode):
                text = self.make(".pdf", lines)
                scan = self.make("scan", lines)
                d = pymupdf.open(text)
                with pymupdf.open(scan) as s:
                    d.insert_pdf(s)
                d[0].add_text_annot((30, 30), "PDF annotation secret")
                d.embfile_add("secret.txt", b"PDF attachment secret")
                p = self.path(".pdf")
                d.save(p)
                d.close()
                rep = self.check(p, mode, secrets + ["PDF annotation secret", "PDF attachment secret"], keep)
                with pymupdf.open(rep["output"]) as result:
                    self.assertEqual(len(result), 2)
                    self.assertEqual(result.embfile_count(), 0)

    def test_personal_word_table_keeps_headers(self):
        p = self.path(".docx")
        d = docx.Document()
        t = d.add_table(rows=2, cols=3)
        for c, value in zip(t.rows[0].cells, ["Client", "DOS", "Amount"]):
            c.text = value
        for c, value in zip(t.rows[1].cells, ["Morgan Faketown", "11/03/2026", "$25.00"]):
            c.text = value
        d.save(p)
        self.check(p, "financial", ["Morgan", "Faketown"], ["DOS", "11/03/2026", "$25.00", "Amount"])

    def test_extra_details(self):
        p = self.write_text(["Nickname Sunshine appears here.", "Useful amount $10.00"])
        for mode in ("phi", "financial"):
            rep = process(p, self.cfg, {"extra_terms": ["Sunshine"]}, write=True, mode=mode)
            self.assertNotIn("Sunshine", extract(rep["output"]))
            self.assertIn("$10.00", extract(rep["output"]))

    def test_review_required_before_release(self):
        from phi_redactor import review
        p = self.write_text(BILL)
        r = review.create_review({"path": p, "mode": "financial"})
        self.assertFalse(os.path.exists(os.path.splitext(p)[0] + "_REDACTED.txt"))
        for action in ("save", "download", "copy"):
            with self.assertRaises(RedactError):
                review.release({"review": r["review"], "reviewed": False}, action)
        saved = review.release({"review": r["review"], "reviewed": True}, "save")
        self.assertTrue(os.path.exists(saved["output"]))
        self.assertNotIn("Morgan", review.release({"review": r["review"], "reviewed": True}, "copy")["text"])
        review.reset()



    def test_client_cardmember_and_ending_digits(self):
        lines = [
            "FakeCard Visa Credit Card Statement",
            "Cardmember: Jordan Q Fakeperson",
            "456 Sample Road",
            "Account ending in: 7788",
            "Card Number: 4111 1111 1111 7788",
            "Previous Balance $1,204.55",
            "New Balance $642.10",
            "Minimum Payment Due $35.00",
            "Payment received 11/03/2026 using card ending in 6622",
            "Again: Jordan Q Fakeperson",
        ]
        for kind in (".txt", ".docx", ".pdf", ".csv"):
            with self.subTest(kind=kind):
                if kind == ".csv":
                    import csv
                    p = self.path(".csv")
                    with open(p, "w", newline="") as f:
                        w = csv.writer(f)
                        w.writerow(["Description", "Notes"])
                        for line in lines:
                            w.writerow([line, ""])
                else:
                    p = self.make(kind, lines)
                # Digits can occur inside other stored PDF structures; check visible content there.
                if kind == ".pdf":
                    rep = process(p, self.cfg, write=True, mode="phi")
                    with pymupdf.open(rep["output"]) as d:
                        text = "\n".join(pg.get_text() for pg in d)
                    for secret in ("Jordan", "Fakeperson", "7788", "6622"):
                        self.assertNotIn(secret, text)
                    for keep in ("Cardmember:", "Account ending in:", "$1,204.55", "$642.10", "$35.00", "11/03/2026"):
                        self.assertIn(keep, text)
                else:
                    self.check(p, "phi", ["Jordan", "Fakeperson", "7788", "6622"],
                               ["Cardmember:", "Account ending in:", "$1,204.55", "$642.10", "$35.00", "11/03/2026"])
        for text, secrets in [
            ("Card Holder: Avery Faketown", ["Avery", "Faketown"]),
            ("CARDMEMBER: AVERY FAKETOWN", ["AVERY", "FAKETOWN"]),
            ("Visa ending in ****4455", ["4455"]),
            ("Card ends with 3344", ["3344"]),
        ]:
            new, _ = scrub_text(text, self.cfg, NameBook(self.cfg))
            for secret in secrets:
                self.assertNotIn(secret, new)
        unchanged = "Cardmember Services. Plan period ending in 2027. Cost $125.00 on 11/03/2026."
        self.assertEqual(scrub_text(unchanged, self.cfg, NameBook(self.cfg))[0], unchanged)

    @unittest.skipUnless(ocr_available(), "OCR is not available")
    def test_client_cardmember_image(self):
        p = self.make(".png", ["Cardmember: Jordan Fakeperson", "Account ending in: 7788",
                               "New Balance $642.10"])
        rep = process(p, self.cfg, write=True, mode="phi")
        text = extract(rep["output"])
        self.assertNotIn("Jordan", text)
        self.assertNotIn("Fakeperson", text)
        self.assertNotIn("7788", text)
        self.assertIn("642.10", text)
        # Check the retained label directly, since a neighboring black box can affect OCR.
        # Use the label's own ink, because font widths differ between Linux and macOS.
        with Image.open(p) as before, Image.open(rep["output"]) as after:
            before = before.convert("RGB")
            after = after.convert("RGB")
            label = Image.new("L", before.size, 0)
            ImageDraw.Draw(label).text((40, 40), "Cardmember:", font=font(), fill=255)
            name = Image.new("L", before.size, 0)
            ImageDraw.Draw(name).text((40, 40), "Cardmember: Jordan", font=font(), fill=255)
            lb, nb = label.load(), name.load()
            bp, ap = before.load(), after.load()
            label_pixels = 0
            for y in range(before.height):
                for x in range(before.width):
                    if lb[x, y] > 40:
                        label_pixels += 1
                        self.assertEqual(bp[x, y], ap[x, y], "Cardmember label changed at %s" % ((x, y),))
            self.assertGreater(label_pixels, 20)
            name_pixels = 0
            covered = 0
            for y in range(before.height):
                for x in range(before.width):
                    if nb[x, y] > 80 and lb[x, y] <= 40 and sum(bp[x, y]) < 420:
                        name_pixels += 1
                        if ap[x, y] == (0, 0, 0):
                            covered += 1
            self.assertGreater(name_pixels, 20)
            self.assertEqual(covered, name_pixels, "A visible part of the cardmember name was not covered")

    @unittest.skipUnless(ocr_available(), "OCR is not available")
    def test_image_boxes_cover_every_hidden_pixel(self):
        from phi_redactor import media
        from phi_redactor.personal import Personal
        groups = [
            ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"],
            ["/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
             "/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf"],
            ["/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
             "/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Supplemental/Courier New.ttf"],
        ]
        fonts = []
        for candidates in groups:
            found = next((p for p in candidates if os.path.exists(p)), None)
            if found and found not in fonts:
                fonts.append(found)
        self.assertTrue(fonts, "No test fonts found")
        cases = []
        for fp in fonts:
            for size in (20, 32, 48):
                cases.append((fp, size, 0))
            cases.append((fp, 30, 3))
        cases.append((fonts[0], 30, -3))

        for fp, size, angle in cases:
            fnt = ImageFont.truetype(fp, size)
            width, height = 1500, max(300, size * 9)
            secret = Image.new("L", (width, height), 0)
            labels = Image.new("L", (width, height), 0)
            sd, ld = ImageDraw.Draw(secret), ImageDraw.Draw(labels)
            rows = [("Client:", "Jordan Faketown", "DOB:"),
                    ("Guardian:", "Avery Mockperson", "Phone:"),
                    ("Email:", "jordan.fake@example.com", "Plan:")]
            for i, (before, hidden, after) in enumerate(rows):
                x, y = 70, 50 + i * size * 2
                ld.text((x, y), before, font=fnt, fill=255)
                x += ld.textlength(before + " ", font=fnt)
                sd.text((x, y), hidden, font=fnt, fill=255)
                x += sd.textlength(hidden + " ", font=fnt)
                ld.text((x + size * .4, y), after, font=fnt, fill=255)
            if angle:
                secret = secret.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=0)
                labels = labels.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=0)
            bg = 238 if angle else 255
            sp, lp = secret.tobytes(), labels.tobytes()
            gray = bytes(max(0, bg - max(a, b) * bg // 255) for a, b in zip(sp, lp))
            im = Image.frombytes("L", (width, height), gray).convert("RGB")
            if angle:
                im = im.filter(ImageFilter.GaussianBlur(.4))
            for mode in ("phi", "financial"):
                with self.subTest(font=os.path.basename(fp), size=size, angle=angle, mode=mode):
                    engine = media.ClientEngine(self.cfg) if mode == "phi" else Personal()
                    _, ol, _ = media.ocr(im)
                    engine.learn([ln["text"] for ln in ol])
                    out, _, _, _ = media.redact_picture(im, engine)
                    op = out.convert("RGB").tobytes()
                    original_pixels = im.convert("RGB").tobytes()
                    leaked = 0
                    covered_labels = 0
                    for i in range(width * height):
                        px = op[3 * i:3 * i + 3]
                        if sp[i] >= 40 and px != b"\x00\x00\x00":
                            leaked += 1
                        if lp[i] >= 128 and px != original_pixels[3 * i:3 * i + 3]:
                            covered_labels += 1
                    self.assertEqual(leaked, 0, "Ink from a hidden word remains outside the black box")
                    self.assertEqual(covered_labels, 0, "A neighboring label was covered")


    def test_client_card_details_in_tax_pdf(self):
        try:
            import phi_redactor.taxmode  # noqa: F401
        except ImportError:
            self.skipTest("Tax PDF mode is not included")
        p = self.make(".pdf", [
            "FakeCard Credit Card Statement",
            "Statement Period 11/01/2026 - 11/30/2026",
            "Cardmember: Jordan Fakeperson",
            "Account ending in: 7788",
            "Beginning balance $100.00",
            "Ending balance $250.00",
            "Reminder for Jordan Fakeperson",
        ])
        rep = process(p, self.cfg, write=True, mode="phi")
        self.assertEqual(rep.get("pdf_mode"), "tax")
        with pymupdf.open(rep["output"]) as d:
            text = "\n".join(pg.get_text() for pg in d)
        for secret in ("Jordan", "Fakeperson", "7788"):
            self.assertNotIn(secret, text)
        for keep in ("Cardmember:", "$100.00", "$250.00", "11/01/2026"):
            self.assertIn(keep, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
