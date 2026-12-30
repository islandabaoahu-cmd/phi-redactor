# PHI Redactor 2.0.0

PHI Redactor makes a local copy of a client document or personal bill, statement, insurance policy,
or other document, hiding personal details while keeping the useful content. Review every copy before
sharing it with another person or an AI assistant. **Automatic redaction does not catch everything.**

## Use it

1. Open PHI Redactor and choose **Client PHI** or **Personal / Financial**.
2. Choose a file, drop a file into the page, or paste text.
3. Review the redacted copy. Expand **Change redaction settings** if needed. You can also add names
   or other details to hide.
4. Tick the box confirming that you checked the copy, then save, download, or copy it.

Files chosen with the Mac file picker are saved next to the original as `…_REDACTED`, with a log
containing counts and column labels. Files added by dropping or selecting them in the browser are downloaded after review.
The original file is never changed.

## What is hidden and what is kept

| | Client PHI | Personal / Financial |
|---|---|---|
| Names | Client, patient, guardian and related names become initials, e.g. Alex Prado → AlPr | Detected account-holder and family names become consistent labels such as `[NAME 1]` |
| Other hidden details | Cardholder names, dates of birth, SSNs, member and account IDs, remaining digits after "ending in", addresses, phones, emails, diagnoses, grouped credit card numbers | Addresses, phones, emails, SSNs, birth dates, account, member, policy, routing and card numbers |
| Kept | Payers, CPT codes, units, amounts, service dates, provider and staff names, claim numbers (default settings) | Amounts, transaction and coverage dates, merchants, plan terms and line items |

Personal / Financial mode uses neutral labels such as `[ADDRESS]`, `[EMAIL]` and `[ID 1]`.
It removes whole account numbers, including the last four digits. This changes the previous financial
mode, which kept names, phone numbers and the last four digits of some identifiers.

## Supported files

| Input | Output |
|---|---|
| Excel `.xlsx` | `.xlsx`, preserving visible sheets and formatting |
| Excel `.xlsm` | `.xlsx`, without macros |
| Old Excel `.xls` | `.xlsx`, values only |
| CSV, plain text, pasted text | CSV or plain text |
| Word `.docx` | `.docx`, including redacted pictures |
| PDF, including scanned and mixed PDFs | `.pdf` |
| PNG, JPG, BMP, WebP and other common pictures | `.png` |
| Multi-page TIFF | `.pdf` |

Both modes support these formats. HEIC photos are converted on a Mac with the built-in `sips` tool. Other systems need the
optional Pillow HEIF library. Old `.doc` files must first be saved as `.docx`.

Text removed from PDFs is deleted from the PDF. Scanned pages and PDF pages containing pictures become
flat images with solid boxes. Image output contains newly saved pixels without the original metadata.
Word pictures that cannot be read are removed and flagged. Hidden spreadsheet sheets, comments, document
metadata, Word tracked changes and hidden Word text are removed.

## Privacy

Documents are processed by a small web server on `127.0.0.1` only. The page, logo and scripts are
bundled locally; the running app makes no outside requests. The installer needs internet access once
to install dependencies. Review copies are kept in a private temporary folder and removed when you
start another document, close the app normally, or when the process exits.

## Install on macOS

1. **Right-click `install.command` → Open**, or run `bash install.command`.
   Close PHI Redactor first.
2. Follow the installer. It installs the app in `~/PHI-Redactor`. Before upgrading, it saves a
   timestamped full backup beside that folder and keeps your existing settings. If installation or
   the self-test fails, it restores the previous installation.
   Existing launcher apps on the Desktop, in Desktop folders, or in your Applications folder are
   updated where they are. A Desktop icon is created only if no launcher exists.
3. On a Mac, pictures and scanned PDFs are read on the device by Apple's built-in Vision framework.
   The installer adds the required Python packages; no separate OCR installation is needed.
   On other systems, install Tesseract to read pictures and scans.

If OCR is unavailable, the app refuses standalone pictures and PDFs that need OCR. It removes pictures
from Word documents and flags that removal.

## Command line

```bash
~/PHI-Redactor/.venv/bin/python ~/PHI-Redactor/redact_cli.py "/path/to/file.pdf"
~/PHI-Redactor/.venv/bin/python ~/PHI-Redactor/redact_cli.py "/path/to/bill.pdf" --financial
```

The command shows a summary and asks before writing. Check the saved file before sharing it.
Add `--yes` only when you will still review the resulting file yourself.

The local web page uses port 8765 by default. To use another port for a separate preview:
`python app.py --port 18765`.

## Settings

Settings are read from `config.json` next to the app. If it does not exist, built-in defaults are used.
Client-mode options include initials length, `redact_diagnosis`, `redact_group_number`,
`redact_city_zip`, `keep_claim_number`, and extra column names under `extra_name_headers`,
`extra_blank_headers` and `extra_keep_headers`. The installer keeps an existing `config.json`.

## Compatibility with earlier public tax mode

When **Client PHI** is selected, a text PDF recognized as a tax form or financial document still uses
the earlier public tax-specific rules. Those rules handle tax-form layouts, but they usually keep names
and may keep the last four digits of account numbers. Choose **Personal / Financial** to hide those
details as well. You can set `"pdf_mode": "standard"` in `config.json` to disable this automatic
tax-specific handling.

## Limits

- Names in free text can be missed, especially when they appear without a label or alone.
  Add them under **Add names or other details to hide**.
- OCR can miss handwriting, signatures, faces, small or faint print, angled photos, QR codes and barcodes.
  Low-confidence OCR is flagged for manual review. A page without that flag still needs checking.
- The tool may hide useful content that looks like a personal identifier.
- Spreadsheet pictures and charts are removed. Check the preview for warnings.
- Removing identifiers does not guarantee legal de-identification or HIPAA compliance.

## Tests

All tests generate made-up documents.

```bash
python tests/test_redaction.py
python tests/test_financial.py
python tests/test_expanded.py
python tests/test_vision.py
python tests/test_taxmode.py
```

The OCR tests require Apple Vision on macOS or Tesseract on other systems. Some additional test fixtures use `xlwt` to create old Excel files.

## Uninstall

Double-click `uninstall.command`. It removes the app, not your documents.

## Changes in 2.0.0

- New interface matching the Island ABA Report Auditor, with file, pasted-text and review steps.
- Personal / Financial mode now hides personal names and contact details and supports more file types.
- Client mode now removes grouped credit card numbers.
- Local OCR for pictures and scanned PDFs in both modes, including pictures inside Word files.
- More thorough removal of hidden document content.
- Apple Vision OCR on macOS and an installer with automatic backup and restore.

## License

[MIT](LICENSE) © 2026. See the license file for copyright details.
