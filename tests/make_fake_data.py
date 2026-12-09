"""Generate 100% synthetic, obviously fake test files. No real people."""
import csv
import datetime as dt
import os
import random

import openpyxl
import docx
try:
    import xlwt
except ImportError:
    xlwt = None

random.seed(7)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_data")
os.makedirs(OUT, exist_ok=True)

FIRST = ["Testy", "Fakey", "Sampla", "Mocky", "Dummo", "Placey", "Notta", "Zzyzx"]
LAST = ["Fakerson", "Testwell", "Notreal", "Mockford", "Samplesby", "Placeholdo", "Dummington", "Fictionalo"]
GUARD = ["Parenty Fakerson", "Guardy Testwell", "Momma Notreal", "Poppa Mockford"]
PAYERS = ["AlohaCare", "HMSA QUEST", "Kaiser", "UHC Community Plan"]
CPT = ["97151", "97153", "97155", "97156", "97158"]
STAFF = ["Rbt Staffmember", "Bcba Supervisorly"]   # staff names are KEPT
STATUS = ["Paid", "Denied", "Pending", "In Review"]
BUCKET = ["0-30", "31-60", "61-90", "91-120", "120+"]

PHI = {"names": set(), "ssn": set(), "phone": set(), "email": set(), "member_id": set(), "dob": set(),
       "address": set(), "dx": set()}


def person(i):
    f, l = FIRST[i % len(FIRST)], LAST[i % len(LAST)]
    PHI["names"] |= {f, l}
    return f, l


rows = []
for i in range(24):
    f, l = person(i)
    mid = f"999{random.randint(100000000, 999999999)}"
    ssn = f"900-{random.randint(10, 99)}-{random.randint(1000, 9999)}"
    phone = f"(808) 555-01{random.randint(10, 99)}"
    email = f"{f.lower()}.{l.lower()}@example.com"
    dob = dt.datetime(2015 + i % 8, 1 + i % 12, 1 + i % 27)
    addr = f"{100 + i} Fake Street"
    dx = "F84.0"
    PHI["ssn"].add(ssn); PHI["phone"].add(phone); PHI["email"].add(email); PHI["member_id"].add(mid)
    PHI["dob"].add(dob.strftime("%m/%d/%Y")); PHI["address"].add(addr)
    billed = random.choice([125.0, 250.0, 437.5, 625.0, 1000.0])
    paid = random.choice([0, 0, billed * 0.8])
    rows.append({
        "Client Name": f"{l}, {f}" if i % 3 == 0 else f"{f} {l}",
        "DOB": dob, "Member ID": mid, "SSN": ssn, "Guardian": GUARD[i % 4],
        "Address": addr, "City": "Testville", "Zip": "96999", "Phone": phone, "Email": email,
        "Diagnosis": "F84.0 Autism spectrum disorder (FAKE)",
        "Payer": PAYERS[i % 4], "Claim #": f"CLM{2026000 + i}", "DOS": dt.datetime(2026, 6 + i % 4, 1 + i % 28),
        "CPT": CPT[i % 5], "Units": 4 + i % 8, "Billed": billed, "Paid": paid, "Balance": billed - paid,
        "Status": STATUS[i % 4], "Aging Bucket": BUCKET[i % 5], "Rendering Provider": STAFF[i % 2],
        "Notes": (f"Called guardian at {phone}; DOB {dob:%m/%d/%Y}. Member ID: {mid}. {f} doing well."
                  if i % 2 == 0 else f"Resubmitted. Reach {email}. Client: {f} {l}"),
    })
PHI["names"] |= {g.split()[0] for g in GUARD} | {g.split()[1] for g in GUARD}

# 1) Aging report .xlsx with title rows above the header (like real exports)
wb = openpyxl.Workbook()
ws = wb.active
ws.title = "Aging"
ws.append(["Island ABA (FAKE TEST DATA) - Outstanding Balance Report as of 10/20/2026"])
ws.append([f"Prepared for review. Example client: {FIRST[0]} {LAST[0]} (DOB 03/04/2016)"])
ws.append([])
hdr = list(rows[0].keys())
ws.append(hdr)
for r in rows:
    ws.append([r[h] for h in hdr])
ws.append(hdr)  # repeated header like a paginated export
ws.append(["TOTAL", None, None, None, None, None, None, None, None, None, None, None, None, None, None,
           None, sum(r["Billed"] for r in rows), sum(r["Paid"] for r in rows), sum(r["Balance"] for r in rows)])
ws2 = wb.create_sheet(f"{FIRST[1]} {LAST[1]}")   # sheet named after a client
ws2.append(["Patient First Name", "Patient Last Name", "Subscriber ID", "Payer", "CPT", "Units", "Balance"])
for i in range(5):
    f, l = person(i + 1)
    mid = f"999{random.randint(100000000, 999999999)}"
    PHI["member_id"].add(mid)
    ws2.append([f, l, mid, PAYERS[i % 4], CPT[i % 5], 8, 250.0])
wb.save(os.path.join(OUT, "Fake_Aging_Report_10.20.2026.xlsx"))

# 2) Billing report CSV
with open(os.path.join(OUT, "Fake_Billing_Report.csv"), "w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["Patient", "Patient DOB", "Insurance ID", "Payer", "Claim ID", "Service Date", "CPT Code",
                "Units", "Charge Amount", "Rendering Provider", "Comments"])
    for i, r in enumerate(rows[:12]):
        w.writerow([r["Client Name"], r["DOB"].strftime("%m/%d/%Y"), r["Member ID"], r["Payer"], r["Claim #"],
                    r["DOS"].strftime("%m/%d/%Y"), r["CPT"], r["Units"], f"{r['Billed']:.2f}",
                    r["Rendering Provider"], r["Notes"]])

# 3) Old .xls (only if xlwt is available; it's a test-only add-on)
if xlwt:
    book = xlwt.Workbook()
    sh = book.add_sheet("Claims")
    h3 = ["Member Name", "Medicaid ID", "Payer", "CPT", "Billed", "Paid", "Claim Status"]
    for c, v in enumerate(h3):
        sh.write(0, c, v)
    for i, r in enumerate(rows[:6]):
        for c, v in enumerate([r["Client Name"], r["Member ID"], r["Payer"], r["CPT"], r["Billed"], r["Paid"], r["Status"]]):
            sh.write(i + 1, c, v)
    book.save(os.path.join(OUT, "Fake_Claims_Old.xls"))

# 4) Word doc: letter + table
d = docx.Document()
d.add_heading("FAKE Appeal Letter - synthetic test data", 1)
r0 = rows[0]
f0, l0 = FIRST[0], LAST[0]
d.add_paragraph(f"Re: Patient Name: {f0} {l0}   DOB: {r0['DOB']:%m/%d/%Y}   Member ID: {r0['Member ID']}")
d.add_paragraph(f"Address on file: {r0['Address']}, Testville, HI 96999. Phone {r0['Phone']}. Email {r0['Email']}.")
d.add_paragraph(f"{f0} has diagnosis F84.0. SSN on file 900-11-2222. Rendering provider: {STAFF[0]}.")
PHI["ssn"].add("900-11-2222")
t = d.add_table(rows=1, cols=6)
for c, v in enumerate(["Client", "DOS", "CPT", "Units", "Billed", "Claim Number"]):
    t.rows[0].cells[c].text = v
for r in rows[:5]:
    cells = t.add_row().cells
    for c, v in enumerate([r["Client Name"], f"{r['DOS']:%m/%d/%Y}", r["CPT"], str(r["Units"]), f"${r['Billed']:.2f}", r["Claim #"]]):
        cells[c].text = v
sec = d.sections[0]
sec.header.paragraphs[0].text = f"Confidential - {f0} {l0}"
d.core_properties.author = "Fake Author"
d.save(os.path.join(OUT, f"Fake_Appeal_{f0}_{l0}.docx"))

# 5) Text PDF made from a simple layout
try:
    import pymupdf
    pdf = pymupdf.open()
    page = pdf.new_page()
    y = 60
    lines = ["FAKE Explanation of Benefits - synthetic test data",
             f"Member: {f0} {l0}    DOB: {r0['DOB']:%m/%d/%Y}    Member ID: {r0['Member ID']}",
             f"Address: {r0['Address']}, Testville, HI 96999   Phone: {r0['Phone']}",
             "Claim CLM2026000   DOS 06/01/2026   CPT 97153   Units 8   Billed $625.00   Paid $0.00",
             f"Rendering provider: {STAFF[0]}   Diagnosis F84.0"]
    for ln in lines:
        page.insert_text((50, y), ln, fontsize=10)
        y += 20
    pdf.save(os.path.join(OUT, "Fake_EOB.pdf"))
except ImportError:
    pass

import json
with open(os.path.join(OUT, "phi_manifest.json"), "w") as fh:
    json.dump({k: sorted(v) for k, v in PHI.items()}, fh, indent=1)
print("Fake files written to", OUT)
