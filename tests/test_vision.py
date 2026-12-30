"""Mocked tests for the macOS Vision backend. All data is made up."""
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from PIL import Image, ImageDraw, ImageFont
from phi_redactor import financial, media, vision_ocr
from phi_redactor.core import load_config


def rect(box, size=(1000, 400)):
    x0, y0, x1, y1 = box
    w, h = size
    b = types.SimpleNamespace(
        origin=types.SimpleNamespace(x=x0 / w, y=1 - y1 / h),
        size=types.SimpleNamespace(width=(x1 - x0) / w, height=(y1 - y0) / h))
    return types.SimpleNamespace(boundingBox=lambda: b)


class Candidate:
    def __init__(self, text, words, confidence=0.98, line_only=False):
        self.text = text
        self.words = words
        self.conf = confidence
        self.line_only = line_only
        self.ranges = []

    def string(self):
        return self.text

    def confidence(self):
        return self.conf

    def boundingBoxForRange_error_(self, nsrange, error):
        self.ranges.append(nsrange)
        start, length = nsrange
        encoded = self.text.encode("utf-16-le")
        word = encoded[start * 2:(start + length) * 2].decode("utf-16-le")
        if self.line_only:
            return rect(self.line_box()), None
        return rect(self.words[word]), None

    def line_box(self):
        bs = list(self.words.values())
        return (min(b[0] for b in bs), min(b[1] for b in bs),
                max(b[2] for b in bs), max(b[3] for b in bs))


class VisionTests(unittest.TestCase):
    def setUp(self):
        media._CACHE.clear()
        self.image = Image.new("RGB", (1000, 400), "white")
        d = ImageDraw.Draw(self.image)
        self.words = {}
        fp = next(p for p in [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ] if os.path.exists(p))
        fnt = ImageFont.truetype(fp, 32)
        mask_boxes = {}
        for word, x in [("Client:", 40), ("Jordan", 180), ("Faketown", 320)]:
            layer = Image.new("L", self.image.size, 0)
            ImageDraw.Draw(layer).text((x, 80), word, font=fnt, fill=255)
            mask_boxes[word] = layer.getbbox()
            d.text((x, 80), word, font=fnt, fill=(20, 20, 20))
        self.words = mask_boxes
        self.success = True

    def tearDown(self):
        media._CACHE.clear()

    def modules(self, candidate):
        outer = self
        observation = types.SimpleNamespace(
            topCandidates_=lambda n: [candidate],
            boundingBox=lambda: rect(candidate.line_box()).boundingBox())
        request = mock.MagicMock()
        request.results.return_value = [observation]
        handler = mock.MagicMock()
        handler.performRequests_error_.side_effect = lambda reqs, err: (outer.success, None if outer.success else "error")

        Vision = types.ModuleType("Vision")
        Vision.VNRequestTextRecognitionLevelAccurate = 0
        Vision.VNRecognizeTextRequest = types.SimpleNamespace(
            alloc=lambda: types.SimpleNamespace(init=lambda: request))
        Vision.VNImageRequestHandler = types.SimpleNamespace(
            alloc=lambda: types.SimpleNamespace(initWithCGImage_options_=lambda image, opts: handler))
        Quartz = types.ModuleType("Quartz")
        Quartz.CGImageSourceCreateWithData = mock.Mock(return_value="source")
        Quartz.CGImageSourceCreateImageAtIndex = mock.Mock(return_value="image")
        Foundation = types.ModuleType("Foundation")
        Foundation.NSData = types.SimpleNamespace(dataWithBytes_length_=lambda data, length: data)
        self.vision, self.request = Vision, request
        return mock.patch.dict(sys.modules, {"Vision": Vision, "Quartz": Quartz, "Foundation": Foundation})

    def darwin(self):
        return mock.patch.object(vision_ocr.sys, "platform", "darwin")

    def candidate(self, **kw):
        return Candidate("Client: Jordan Faketown", self.words, **kw)

    def test_word_boxes_coordinates_and_confidence(self):
        c = self.candidate(confidence=0.62)
        with self.modules(c), self.darwin(), mock.patch.object(financial, "_tesseract", side_effect=AssertionError("Tesseract used")):
            _, lines, info = media.ocr(self.image)
            self.assertEqual(lines[0]["text"], "Client: Jordan Faketown")
            expected = [
                (0, 7, self.words["Client:"], 62),
                (8, 14, self.words["Jordan"], 62),
                (15, 23, self.words["Faketown"], 62),
            ]
            for got, want in zip(lines[0]["spans"], expected):
                self.assertEqual(got[:2], want[:2])
                for a, b in zip(got[2], want[2]):
                    self.assertAlmostEqual(a, b, delta=1)
                self.assertAlmostEqual(got[3], want[3])
            self.assertTrue(info["flag"])
            self.assertEqual(len(financial.ocr_lines(self.image)), 1)

    def test_utf16_ranges(self):
        words = {"\U0001f642": (10, 20, 30, 40), "Jordan": (50, 20, 120, 40)}
        c = Candidate("\U0001f642 Jordan", words)
        with self.modules(c), self.darwin():
            lines = vision_ocr.recognize(self.image)
        self.assertEqual(c.ranges, [(0, 2), (3, 6)])
        self.assertEqual(lines[0]["text"], "\U0001f642 Jordan")

    def test_line_only_boxes_recovered_from_pixels(self):
        c = self.candidate(line_only=True)
        with self.modules(c), self.darwin():
            lines = vision_ocr.recognize(self.image)
            self.assertNotIn("line_only", lines[0])
            self.assertEqual(len(lines[0]["spans"]), 3)
            self.assertEqual(lines[0]["spans"][1][2][0], self.words["Jordan"][0])
            engine = media.ClientEngine(load_config())
            engine.learn([lines[0]["text"]])
            out, _, _, _ = media.redact_picture(self.image, engine)
            self.assertEqual(out.getpixel((self.words['Jordan'][0], 95)), (0, 0, 0))
            label = self.words["Client:"]
            self.assertEqual(out.crop(label).tobytes(), self.image.crop(label).tobytes())

    def test_unresolved_line_only_boxes_cover_whole_line_and_warn(self):
        c = self.candidate(line_only=True)
        with self.modules(c), self.darwin(), mock.patch.object(vision_ocr, "_segment_line", return_value=None):
            engine = media.ClientEngine(load_config())
            out, _, warnings, _ = media.redact_picture(self.image, engine)
            for x in (self.words["Client:"][0], self.words["Jordan"][0], self.words["Faketown"][0], self.words["Faketown"][2] - 1):
                self.assertEqual(out.getpixel((x, 95)), (0, 0, 0))
            self.assertTrue(any(w.startswith("NEEDS MANUAL REVIEW") for w in warnings))

    def test_tesseract_fallback_elsewhere(self):
        with mock.patch.object(vision_ocr.sys, "platform", "linux"), \
                mock.patch.object(financial, "_tesseract", side_effect=financial.OCRMissing("missing")) as tess:
            self.assertFalse(vision_ocr.available())
            with self.assertRaises(financial.OCRMissing):
                media._ocr_once(self.image)
            tess.assert_called()

    def test_vision_failure_uses_fallback_or_reports_error(self):
        c = self.candidate()
        self.success = False
        with self.modules(c), self.darwin(), \
                mock.patch.object(financial, "_tesseract", side_effect=financial.OCRMissing("missing")):
            with self.assertRaises(financial.OCRMissing):
                media._ocr_once(self.image)
        pt = mock.MagicMock()
        pt.image_to_data.return_value = {
            "text": ["Hello"], "conf": [90], "block_num": [1], "par_num": [1], "line_num": [1],
            "left": [10], "top": [20], "width": [30], "height": [15]}
        with self.modules(c), self.darwin(), mock.patch.object(financial, "_tesseract", return_value=pt):
            lines = media._ocr_once(self.image)
            self.assertEqual(lines[0]["spans"], [(0, 5, (10, 20, 40, 35), 90.0)])

    def test_heic_uses_built_in_sips_on_mac(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "sample.heic")
            with open(src, "wb") as f:
                f.write(b"made-up heic")

            def convert(cmd, **kwargs):
                self.assertEqual(cmd[0], "/usr/bin/sips")
                self.assertEqual(cmd[1:6], ["-s", "format", "png", src, "--out"])
                self.image.save(cmd[-1], format="PNG")
                return subprocess.CompletedProcess(cmd, 0)

            original_exists = os.path.exists
            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch("os.path.exists", side_effect=lambda p: True if p == "/usr/bin/sips" else original_exists(p)), \
                    mock.patch("subprocess.run", side_effect=convert) as run:
                images = media.load_images(src)
            run.assert_called_once()
            self.assertEqual(images[0].size, self.image.size)


if __name__ == "__main__":
    unittest.main(verbosity=2)
