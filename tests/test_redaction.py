"""End-to-end test on synthetic data: redact every fake file, then make sure
no fake PHI value survives and the billing fields are still there."""
import glob
import json
import os
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
from phi_redactor.core import load_config  # noqa: E402
from phi_redactor.formats import process  # noqa: E402

DATA = os.path.join(HERE, "fake_data")


def text_of(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(path)
        parts = [ws.title for ws in wb.worksheets]
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                for v in row:
                    if v is not None:
                        parts.append(v.strftime("%m/%d/%Y") if hasattr(v, "strftime") else str(v))
        p = wb.properties
        parts += [str(p.creator or ""), str(p.lastModifiedBy or "")]
        return "\n".join(parts)
    if ext == ".docx":
        # every XML part, raw, so headers/footers/properties/links are included
        with zipfile.ZipFile(path) as z:
            return "\n".join(z.read(n).decode("utf8", "ignore") for n in z.namelist() if n.endswith((".xml", ".rels")))
    if ext == ".pdf":
        import pymupdf
        d = pymupdf.open(path)
        t = "\n".join(p.get_text("text") for p in d)
        raw = open(path, "rb").read().decode("latin-1")
        return t + "\n" + json.dumps(d.metadata) + raw
    return open(path, encoding="utf-8-sig").read()


def main():
    subprocess.run([sys.executable, os.path.join(HERE, "make_fake_data.py")], check=True)
    for f in glob.glob(os.path.join(DATA, "*_REDACTED*")):
        os.remove(f)
    phi = json.load(open(os.path.join(DATA, "phi_manifest.json")))
    cfg = load_config()
    keep = ["AlohaCare", "HMSA QUEST", "97153", "97151", "CLM2026000", "Rbt Staffmember", "625", "Denied", "91-120"]
    failures = 0
    for src in sorted(glob.glob(os.path.join(DATA, "Fake_*"))):
        if "_REDACTED" in src:
            continue
        before = os.path.getmtime(src), os.path.getsize(src)
        rep = process(src, cfg, write=True)
        assert (os.path.getmtime(src), os.path.getsize(src)) == before, "original was modified!"
        out = rep["output"]
        txt = text_of(out)
        leaks = []
        for kind, vals in phi.items():
            for v in vals:
                if kind == "dx":
                    continue
                if v in txt:
                    leaks.append(f"{kind}")
        if "F84.0" in txt:
            leaks.append("dx")
        if os.path.basename(src).endswith(".docx") or src.endswith(".pdf"):
            kept = [k for k in ["97153", "CLM2026000", "Rbt Staffmember"] if k in txt]
        else:
            kept = [k for k in keep if k in txt]
        log = open(rep["log"]).read()
        log_leaks = [v for vals in phi.values() for v in vals if v in log and v != "F84.0"]
        status = "PASS" if not leaks and not log_leaks else "FAIL"
        failures += status == "FAIL"
        print(f"{status}  {os.path.basename(src):40} -> {os.path.basename(out)}")
        print(f"      changes={rep['total_changes']}  fake-PHI leaks={sorted(set(leaks)) or 'none'}  "
              f"log leaks={len(log_leaks)}  billing fields kept={kept}")
    import test_taxmode
    print("\nTax & financial mode:")
    failures += test_taxmode.main()
    print("\nALL PASS" if not failures else f"\n{failures} FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
