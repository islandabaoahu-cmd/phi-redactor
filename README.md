# PHI Redactor

A small, **local-only** tool for macOS that makes a safe copy of a spreadsheet or document with
protected health information (PHI) removed, so a clinic can share its data with payers, auditors,
attorneys, or AI tools without exposing client information.

Built for Island ABA, a small ABA therapy provider in Kaneohe, Hawaii, by its CEO, Jennifer Bishop.

* **Runs 100% on your Mac.** The tool is a tiny web page served only on `127.0.0.1` (this computer).
  It has no upload feature and makes no network calls. The installer uses the internet once, to download
  four free Python libraries.
* **Your original file is never changed.** You get a new file next to it named `…_REDACTED.xlsx`
  (or `.csv`, `.docx`, `.pdf`; tax PDFs use `… - REDACTED.pdf`).
* **Client names become initials**: the first 2 letters of the first name + the first 2 of the last name
  (Alex Prado → **AlPr**). The length is configurable.
* **You review before anything is written.** A preview lists every column and what will happen to it
  (*Change to initials*, *Remove*, *Keep*, *Keep, but scan for PHI*), and you can change any of them.

---

## Why it exists

A small clinic regularly has to send billing reports, aging reports, appeal letters and EOBs to
insurance payers, auditors, attorneys and accountants. Those files are full of client names, dates of
birth, member IDs and diagnoses. Online "redaction" services mean uploading that PHI to someone else's
server. PHI Redactor does the work on the clinic's own computer, in a few clicks, and leaves the
billing details that the other side actually needs (payer, CPT codes, units, amounts, dates of service).

It also has a **Tax & financial mode** for PDFs such as tax returns, K-1s and bank or loan statements,
which blacks out SSNs, EINs, bank numbers and similar identifiers while leaving dollar amounts alone.

## How it works

1. **Open a file**: drag it onto the **PHI Redactor** icon on the Desktop, or double-click the icon and
   click **Choose a file…**. You can also use the command line (`redact_cli.py`).
2. **Preview**: the local page shows each detected table, each column's header, what the tool thinks the
   column is, and how many cells would change. Nothing is saved yet.
3. **Redact**: click **Create redacted copy**. The copy and a short log are saved next to the original.
   The log lists **counts and column headers only**, never the values that were removed.

### Supported formats

| Format | What happens |
|---|---|
| Excel `.xlsx` / `.xlsm` | Read and written with openpyxl; formatting and formulas are kept |
| Old Excel `.xls` | Read with xlrd and saved as a new `.xlsx` copy (values only; colors and formulas aren't kept) |
| CSV and plain text `.txt` | Redacted in place in a new copy; original encoding is kept |
| Word `.docx` | Body, tables, headers, footers, footnotes, endnotes and comments are scanned |
| Text PDFs | True, permanent PyMuPDF redactions (the text is removed, not just covered) |
| Tax / financial PDFs | Separate mode (see below) that blacks out identifiers |

### What it detects (client / billing mode, default settings)

| Changed to initials | Removed (`[REDACTED]`) | Kept |
|---|---|---|
| Client / patient / member / subscriber / guardian / responsible-party names | Date of birth | Payer / insurance company name |
| | SSN | CPT codes, modifiers, units |
| | Member / subscriber / policy / Medicaid / insurance IDs, MRN, patient account # | Billed / paid / balance amounts |
| | Group numbers | Dates of service, payment dates |
| | Street address, city, ZIP | Claim status, denial reasons*, aging buckets |
| | Phone numbers, email addresses | Claim numbers / ICN |
| | Diagnosis codes (e.g., F84.0) and descriptions | Provider, BCBA, RBT and staff names, NPI, auth # |

\*Text columns like Notes or Denial Reason are kept but **scanned**: any DOB, SSN, phone, email, address,
ID number, diagnosis code or known client name inside them is removed.

It also cleans hidden places: cell comments, document properties (author, etc.), print headers/footers,
email/phone links, sheet tab names that contain a client name, and the file name itself
(`Appeal_Alex_Prado.docx` → `Appeal_AlPr_REDACTED.docx`).

"Known client names" means names the tool found in a name column (or after a label like "Client:" or
"Patient:") in the same file. Those names are then replaced wherever else they appear in that file.

### Tax & financial mode (PDFs)

For PDFs that look like IRS or Hawaii tax returns, K-1s, W-2s/1099s, or bank/loan statements (or when you
pick this mode on the preview page), the tool:

* rebuilds each visual line of text **character by character**, so it can still find SSNs that tax
  software splits into separate pieces, prints one digit per box, or draws out of reading order;
* blacks out SSNs/ITINs, EINs, preparer PTINs, Identity Protection PINs and e-file PINs, bank routing,
  account and loan numbers (keeping the last 4 digits when the number is long enough), dates of birth,
  phone numbers, email addresses, street addresses and "City, HI ZIP", and other long ID numbers;
* looks for digits just to the right of, or just below, an SSN/EIN/DOB label;
* always blacks out the top-right "Your social security number" box when it finds that label there;
* turns fillable form fields and annotations into page content first, so their values are redacted too;
* optionally hides names you type into a "Names to hide" box (off by default);
* **re-checks the saved copy** and warns you with "Do NOT share yet" if something that looks like an SSN
  or another detector still matches;
* leaves dollar amounts, line numbers, tax years and form numbers alone.

## Quick start (macOS)

1. Download or clone this repository.
2. **Double-click `install.command`.**
   * If macOS says it "can't be opened because it is from an unidentified developer":
     **right-click** `install.command` → **Open** → **Open**.
   * If it asks to install "command line developer tools", click **Install**, wait for it to finish,
     then double-click `install.command` again.
3. The installer copies the tool to `~/PHI-Redactor`, creates a private Python environment, runs the
   self-test on fake data, and puts a **PHI Redactor** icon on your Desktop.

(Terminal option: `bash install.command`)

**Use it**

1. Drag a file onto the **PHI Redactor** icon, or double-click the icon and click **Choose a file…**.
2. Check the **preview** and change any dropdown if needed.
3. Click **Create redacted copy**, then open the new file and **spot-check it** before sharing.

**Command line**

```bash
~/PHI-Redactor/.venv/bin/python ~/PHI-Redactor/redact_cli.py "path/to/file.xlsx"
```

Add `--yes` to skip the confirmation.

**Other systems:** the redaction engine and `redact_cli.py` are plain Python and can run on Windows or
Linux with the libraries in `requirements.txt`. The Desktop icon, installer and "Choose a file…" picker
are macOS-only.

## Settings

Copy `config.example.json` to `config.json` in the tool folder (`~/PHI-Redactor/`) and edit it with
TextEdit. Examples:

* `"keep_claim_number": false` removes claim numbers too.
* `"redact_diagnosis": false` keeps diagnosis codes.
* `"initials": {"first_letters": 2, "last_letters": 2}` sets the initials length.
* `"extra_name_headers"`, `"extra_blank_headers"`, `"extra_keep_headers"` let you add your own column names.

Most of these can also be changed for one file using the dropdowns on the preview page.

## Screenshots

*Screenshot placeholder: the preview page (step 2), listing each column and what will happen to it.*
*Screenshot placeholder: a fake billing report before and after redaction.*

The screenshots above should be captured using the **fake** test files only (`tests/make_fake_data.py`),
never real client files.

## Tests

The tests build **100% fake** files (made-up names like "Testy Fakerson", `example.com` emails and
555 phone numbers), redact them, and check that no fake PHI survives while the billing fields remain.
The tax-mode test also covers tricky layouts: one glyph per character, shuffled drawing order,
underscores, dash-broken numbers, fillable form fields and picture-only pages.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt xlwt   # xlwt only to build the fake .xls
.venv/bin/python tests/test_redaction.py
```

## Limitations (please read)

* **Always spot-check the redacted copy before sharing.** This tool is a strong helper, not a guarantee.
* **Scanned PDFs (pictures of paper) can't be redacted** in client/billing mode; the tool refuses them.
  In tax mode it warns you about picture-only pages, which you must check by hand.
* **Pictures aren't checked.** Text inside images, screenshots or charts isn't read. Charts and images
  are dropped from redacted spreadsheets. Word/PDF files with images get a warning.
* **Names in free-written sentences** are caught only if that name also appears in a name column or after
  a label like "Client:" / "Patient:" (or, in tax mode, if you type it in the names box). A name typed
  alone in a note may slip through.
* It may **over-redact** sometimes (e.g., a long number that looks like an ID). Change the dropdown and
  click **Update counts**.
* Old `.doc` files aren't supported: open them in Word and *Save As* `.docx` first.
* Word tracked changes: accept or reject all changes before redacting (the tool warns you).
* Column detection works from header names. Unusual headers may show as "Keep, but scan for PHI".

## Project layout

```
app.py                 local web server (127.0.0.1 only) behind the browser page
redact_cli.py          command-line version
phi_redactor/core.py   detection rules, column classification, initials, known-name tracking
phi_redactor/formats.py  readers/writers for xlsx, xls, csv, txt, docx, pdf, and the counts-only log
phi_redactor/taxmode.py  tax & financial PDF mode
phi_redactor/page.html   the preview / redact page
install.command        macOS installer (builds the Desktop droplet with osacompile)
run.sh                 starts the local server and opens the page
tests/                 fake-data generator and end-to-end tests
config.example.json    settings template
```

## Uninstall

Double-click `uninstall.command` (in the original folder, or `~/PHI-Redactor`). It removes the app only,
not your files.

## Troubleshooting

* **Nothing happens / page won't load:** double-click the Desktop icon again. It reopens the page.
* **"Operation not permitted":** System Settings → Privacy & Security → Files and Folders, and turn on
  access for PHI Redactor (or osascript/Python). Or move the file to your Desktop and try again.

## Built with Grok

Built with Grok in October 2026.

## Disclaimer

PHI Redactor is an aid, **not a guarantee** of de-identification or HIPAA compliance. Automated detection
can miss information or remove too much. You are responsible for reviewing every redacted copy before
sharing it and for meeting your organization's privacy and HIPAA obligations. The software is provided
"as is", without warranty (see [LICENSE](LICENSE)).

## License

[MIT](LICENSE) © 2026 Jennifer Bishop
