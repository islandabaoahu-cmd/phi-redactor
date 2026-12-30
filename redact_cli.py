#!/usr/bin/env python3
"""Command-line version: python3 redact_cli.py FILE [FILE...] [--yes] [--mode phi|financial]
(--financial is short for --mode financial: insurance policies, statements, scans, PNG/JPG)
Shows the preview, asks before writing (unless --yes)."""
import json
import sys

from phi_redactor.core import load_config
from phi_redactor.formats import process, RedactError


def show(rep):
    print(f"\nFile type: {rep['format']}   Mode: {rep.get('mode', 'phi')}")
    for t in rep["tables"]:
        print(f"  {t['label']} (header row: {'none found' if t['header_row'] is None else t['header_row'] + 1})")
        for c in t["columns"]:
            if c["action"] != "keep" or c["count"]:
                print(f"    {c['letter']:>3} {c['header'][:30]:<30} {c['category_label']:<32} {c['action_label']:<24} {c['count']}")
    if rep["text_findings"]:
        print("  Found inside other text:")
        for k, v in rep["text_findings"].items():
            print(f"    {rep['text_rule_labels'].get(k, k)}: {v}")
    for k, v in rep["other"].items():
        print(f"  {k}: {v}")
    for w in rep["warnings"]:
        print(f"  WARNING: {w}")


def main(argv):
    yes = "--yes" in argv
    mode = "financial" if "--financial" in argv else "phi"
    if "--mode" in argv:
        i = argv.index("--mode")
        mode = argv[i + 1] if i + 1 < len(argv) else "phi"
        argv = argv[:i] + argv[i + 2:]
    if mode not in ("phi", "financial"):
        print("--mode must be phi or financial")
        return 2
    files = [a for a in argv if not a.startswith("--")]
    if not files:
        print(__doc__)
        return 2
    cfg = load_config()
    rc = 0
    for f in files:
        try:
            rep = process(f, cfg, write=False, mode=mode)
            show(rep)
            if not yes and input("\nCreate the redacted copy? [y/N] ").strip().lower() != "y":
                continue
            rep = process(f, cfg, write=True, mode=mode)
            print(f"  Saved: {rep['output']}\n  Log:   {rep['log']}")
        except RedactError as e:
            print(f"  Problem: {e}")
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
