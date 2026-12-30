"""Detection and redaction rules. Pure Python, no network access.

Everything here works on plain values (strings, numbers, dates). The format
modules (formats.py) read files into "tables" (lists of rows) and text
chunks, call these functions, and write the results back.
"""
import copy
import json
import os
import re
import datetime as _dt

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT_CONFIG = {
    # Initials style: first N letters of first name + first N letters of last name.
    # 2 + 2 turns "Alex Prado" into "AlPr".
    "initials": {"first_letters": 2, "last_letters": 2},
    # What goes in a cell that is blanked out.
    "blank_text": "[REDACTED]",
    "redact_diagnosis": True,        # diagnosis codes + descriptions
    "keep_claim_number": True,       # claim numbers are kept by default
    "redact_group_number": True,     # insurance group numbers
    "redact_city_zip": True,         # city / ZIP / county columns
    "scan_free_text": True,          # look inside other text cells for PHI patterns
    "text_rules": {
        "dob": True,            # dates written next to "DOB" / "Date of birth"
        "ssn": True,            # 123-45-6789
        "email": True,
        "phone": True,          # (808) 555-0123, 808-555-0123, 808.555.0123
        "labeled_id": True,     # "Member ID: 12345678", "MRN# A12345"
        "labeled_name": True,   # "Client: First Last" -> initials
        "known_names": True,    # client names found in name columns, anywhere else in the file
        "address": True,        # street addresses, "City, HI 96xxx", PO boxes
        "long_number": True,    # 9+ digit numbers / letter+7 digit IDs in free text
        "credit_card": True,    # grouped credit / debit card numbers
        "diagnosis_code": True, # ICD-10 codes like F84.0 in free text
    },
    # Add your own header words here (lower case) if a report uses unusual column names.
    "extra_name_headers": [],     # columns to convert to initials
    "extra_blank_headers": [],    # columns to blank out completely
    "extra_keep_headers": [],     # columns to always keep untouched
}

TEXT_RULE_LABELS = {
    "dob": "Dates of birth written in text",
    "ssn": "Social Security numbers",
    "email": "Email addresses",
    "phone": "Phone / fax numbers",
    "labeled_id": "Labeled IDs (Member ID:, MRN:, Acct #...)",
    "labeled_name": "Labeled names (Client:, Patient:, Guardian:...)",
    "known_names": "Client names found elsewhere in the file",
    "address": "Street addresses / ZIP codes",
    "long_number": "Long ID-like numbers (9+ digits)",
    "credit_card": "Credit and debit card numbers",
    "diagnosis_code": "Diagnosis (ICD-10) codes in text",
}

CATEGORY_LABELS = {
    "name": "Client / guardian name",
    "first_name": "First name",
    "last_name": "Last name",
    "middle_name": "Middle name",
    "dob": "Date of birth",
    "ssn": "Social Security number",
    "id": "Member / patient ID or account #",
    "group": "Insurance group number",
    "address": "Address",
    "city_zip": "City / ZIP / county",
    "phone": "Phone / fax",
    "email": "Email",
    "diagnosis": "Diagnosis",
    "claim_id": "Claim number",
    "keep": "Billing info (kept)",
    "unknown": "Other text (scanned for PHI)",
}

ACTION_LABELS = {
    "initials": "Change to initials",
    "blank": "Remove",
    "scan": "Keep, but scan for PHI",
    "keep": "Keep as is",
}


def load_config(path=None):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    path = path or os.path.join(HERE, "config.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            user = json.load(f)
        for k, v in user.items():
            if k.startswith("_"):
                continue
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


# ---------------------------------------------------------------- headers

def norm_header(h):
    if h is None:
        return ""
    s = str(h).lower().replace("#", " number ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _has(pattern, s):
    return re.search(pattern, s) is not None

MONEY = (r"\b(balance|bal|amount|amt|paid|billed|bill|charge|charges|payment|payments|pmt|due|total|"
         r"allowed|adjust|adjustment|adj|write off|writeoff|copay|coins|coinsurance|deductible|"
         r"responsibility|resp|units|unit|rate|fee|cost|aging|age|days|status|outstanding|owed|"
         r"collected|expected|count|visits|sessions)\b")
KEEP_WORDS = (r"\b(provider|rendering|referring|supervis\w*|therapist|rbt|bcba|bcaba|staff|employee|"
              r"technician|tech|clinician|payer|payor|insurance company|carrier|plan|company|facility|"
              r"location|service|billing|biller|user|created|author|program|cpt|hcpcs|procedure|"
              r"modifier|mod|org|organization|agency|npi|tax|tin|place|pos|authorization|auth|"
              r"funding|funder|contract)\b")
RECOGNIZED = (r"\b(cpt|code|units|billed|paid|balance|amount|date|dos|payer|payor|insurance|status|"
              r"claim|provider|modifier|charge|aging|days|total|service|npi|rate|adjust|name|client|"
              r"patient|member|dob|birth|id|address|phone|diagnosis|dx|icd|subscriber|policy|"
              r"medicaid|zip|city|email|ssn|guardian|first|last|account|acct|notes|comment|due|"
              r"bucket|current|over|denial|reason|session|rbt|bcba|location)\b")


def classify_header(header, cfg):
    """Return a category string for a column header."""
    h = norm_header(header)
    if not h:
        return "unknown"
    for w in cfg.get("extra_keep_headers", []):
        if w.lower() in h:
            return "keep"
    for w in cfg.get("extra_blank_headers", []):
        if w.lower() in h:
            return "id"
    for w in cfg.get("extra_name_headers", []):
        if w.lower() in h:
            return "name"

    if _has(r"\b(claim|icn|tcn)\b", h):
        if _has(r"\b(number|id|no|num|icn|tcn|control|ref|reference)\b", h) or h in ("claim", "icn", "tcn"):
            return "claim_id"
        return "keep"
    if _has(r"\b(ssn|social security|social sec|soc sec)\b", h):
        return "ssn"
    if _has(r"\b(dob|d o b|date of birth|birth date|birthdate|birthday|birth)\b", h):
        return "dob"
    if _has(r"\b(diagnosis|diagnoses|diag|dx|icd|icd10|icd 10)\b", h) and not _has(r"\bdate\b", h):
        return "diagnosis"
    if _has(r"\b(e mail|email)\b", h):
        return "email"
    if _has(r"\b(phone|telephone|tel|mobile|cell|fax|contact number)\b", h):
        return "phone"
    if _has(r"\b(address|addr|street|address line|apt|apartment)\b", h):
        return "address"
    if _has(r"\b(city|zip|zipcode|zip code|postal|postal code|county)\b", h):
        return "city_zip"
    if _has(MONEY, h):
        return "keep"
    if _has(r"\b(payer|payor|carrier)\b", h):
        return "keep"
    if _has(r"\bgroup\b", h) and _has(r"\b(number|no|id|num)\b", h):
        return "group"
    if (_has(r"\b(member|subscriber|policy|medicaid|medicare|insured|patient|client|beneficiary|"
             r"recipient|learner|insurance|ins|student|child|pt)\b", h)
            and _has(r"\b(id|number|no|num)\b", h)):
        return "id"
    if _has(r"\b(mrn|medical record|chart|account|acct|policy|medicaid|medicare id|hicn|mbi|"
            r"subscriber id|member id|patient id|client id|insurance id|case number)\b", h):
        return "id"
    if _has(r"\b(first name|fname|given name|first)\b", h) and not _has(KEEP_WORDS, h):
        return "first_name"
    if _has(r"\b(last name|lname|surname|family name|last)\b", h) and not _has(KEEP_WORDS, h):
        return "last_name"
    if _has(r"\b(middle name|middle initial|mi|middle)\b", h) and not _has(KEEP_WORDS, h):
        return "middle_name"
    if _has(KEEP_WORDS, h):
        return "keep"
    if _has(r"\b(guardian|parent|responsible party|caregiver|mother|father|emergency contact|"
            r"policy holder|policyholder|insured|subscriber)\b", h):
        return "name"
    if _has(r"\b(patient|pt|client|member|beneficiary|learner|child|student|consumer|recipient|"
            r"individual)\b", h):
        words = h.split()
        if "name" in words or len(words) <= 2:
            return "name"
    if re.fullmatch(r"(?:primary |additional |joint )?card (?:member|holder|owner)(?: name)?|card(?:member|holder|owner)(?: name)?", h):
        return "name"
    if h in ("name", "full name", "names"):
        return "name"
    return "unknown"


def header_score(row):
    score = 0
    for v in row:
        if isinstance(v, str) and 0 < len(v) <= 60 and _has(RECOGNIZED, norm_header(v)):
            score += 1
    return score


def find_header_row(rows, max_scan=25):
    best, best_score = None, 1
    for i, row in enumerate(rows[:max_scan]):
        s = header_score(row)
        if s > best_score:
            best, best_score = i, s
    return best


def default_action(category, cfg):
    if category in ("name", "first_name", "last_name"):
        return "initials"
    if category == "diagnosis":
        return "blank" if cfg.get("redact_diagnosis", True) else "keep"
    if category == "claim_id":
        return "keep" if cfg.get("keep_claim_number", True) else "blank"
    if category == "group":
        return "blank" if cfg.get("redact_group_number", True) else "keep"
    if category == "city_zip":
        return "blank" if cfg.get("redact_city_zip", True) else "keep"
    if category in ("middle_name", "dob", "ssn", "id", "address", "phone", "email"):
        return "blank"
    if category == "unknown":
        return "scan" if cfg.get("scan_free_text", True) else "keep"
    return "keep"


# --------------------------------------------------------------- initials

_TOKEN = re.compile(r"[^\W\d_][^\W\d_ʻ'’\-]*(?:[ʻ'’\-][^\W\d_]+)*", re.UNICODE)
_NOT_NAMES = {"total", "totals", "grand total", "subtotal", "sub total", "n/a", "na", "none", "unknown", "tbd"}
_SUFFIX = {"jr", "sr", "ii", "iii", "iv", "v", "md", "phd"}


def _letters(token, n):
    letters = [c for c in token if c.isalpha() and c not in "ʻʼ'’`"]
    out = "".join(letters[:n])
    return out[:1].upper() + out[1:].lower()


def split_name(value):
    """Return (first, last) from 'First Last', 'First M. Last' or 'Last, First'."""
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", str(value)).strip()
    if "," in s:
        last, first = s.split(",", 1)
        ft = [t for t in _TOKEN.findall(first) if t.lower().strip(".") not in _SUFFIX]
        lt = [t for t in _TOKEN.findall(last) if t.lower().strip(".") not in _SUFFIX]
        return (ft[0] if ft else ""), (lt[-1] if lt else "")
    toks = [t for t in _TOKEN.findall(s) if t.lower().strip(".") not in _SUFFIX]
    toks_long = [t for t in toks if len([c for c in t if c.isalpha()]) > 1] or toks
    if not toks_long:
        return "", ""
    if len(toks_long) == 1:
        return toks_long[0], ""
    return toks_long[0], toks_long[-1]


def looks_like_initials(value, cfg):
    fn = cfg["initials"]["first_letters"]
    ln = cfg["initials"]["last_letters"]
    return re.fullmatch(r"[A-Z][a-z]{%d}[A-Z][a-z]{%d}" % (fn - 1, ln - 1), str(value).strip()) is not None


def to_initials(value, cfg):
    if value is None:
        return value
    s = str(value).strip()
    if not s or looks_like_initials(s, cfg) or s.lower() in _NOT_NAMES or s == cfg["blank_text"]:
        return s
    first, last = split_name(s)
    fn = cfg["initials"]["first_letters"]
    ln = cfg["initials"]["last_letters"]
    out = _letters(first, fn) + (_letters(last, ln) if last else "")
    return out or cfg["blank_text"]


# ----------------------------------------------------------- known names

class NameBook:
    """Collects client names seen in name columns so they can also be
    replaced when they show up inside notes, titles, file names, etc."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.map = {}       # surface string -> initials
        self._rx = None

    def add(self, value, initials=None):
        if value is None:
            return
        s = re.sub(r"\(.*?\)", " ", str(value)).strip()
        s = re.sub(r"\s+", " ", s)
        if not s or looks_like_initials(s, self.cfg) or s == self.cfg["blank_text"]:
            return
        ini = initials or to_initials(s, self.cfg)
        first, last = split_name(s)
        cands = {s}
        if first and last:
            cands |= {f"{first} {last}", f"{last}, {first}", f"{last},{first}", f"{last} {first}"}
        for t in (first, last):
            if t and len(t) >= 3 and t[0].isupper():
                cands.add(t)
        for c in cands:
            if len(c) >= 3:
                self.map.setdefault(c, ini)
        self._rx = None

    def add_parts(self, first, last):
        first = (str(first).strip() if first else "")
        last = (str(last).strip() if last else "")
        if first and last:
            self.add(f"{first} {last}")
        elif first or last:
            fn = self.cfg["initials"]["first_letters"]
            ln = self.cfg["initials"]["last_letters"]
            t = first or last
            if len(t) >= 3 and t[0].isupper():
                self.map.setdefault(t, _letters(t, fn if first else ln))
                self._rx = None

    def regex(self):
        if self._rx is None and self.map:
            keys = sorted(self.map, key=len, reverse=True)
            self._rx = re.compile(r"(?<!\w)(" + "|".join(re.escape(k) for k in keys) + r")(?!\w)")
        return self._rx

    def __len__(self):
        return len(self.map)


# ------------------------------------------------------------ text rules

_NOT_LABEL = (r"(?!(?:DOB|D\.O\.B|Date|Member|ID|SSN|Phone|Address|Age|Sex|Gender|MRN|Acct|Account|"
              r"Insurance|Policy|Claim|DOS|Payer|CPT|Email|Medicaid|Subscriber|Diagnosis|Dx)\b)")
_DATE = r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}-\d{2}-\d{2}|[A-Z][a-z]{2,8}\.? \d{1,2},? \d{4}|\d{1,2} [A-Z][a-z]{2,8} \d{4})"
RX = {
    "dob": re.compile(r"(?i)\b(DOB|D\.O\.B\.?|date of birth|birth\s?date|born(?: on)?)(\s*[:#\-]?\s*)(" + _DATE + r")"),
    "ssn": re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)|(?i:\b(?:ssn|social security(?: number)?)\s*[:#]?\s*)\d{9}\b"),
    "email": re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    "labeled_id": re.compile(r"(?i)\b((?:member|subscriber|policy|medicaid|medicare|mrn|acct|account|patient|client|"
                             r"insurance|ins|chart|record|mbi|case)\s*(?:id|#|no\.?|number|num)?\s*[:#]\s*)"
                             r"((?=[A-Z0-9\-]*\d)[A-Z0-9][A-Z0-9\-]{3,})"),
    "phone": re.compile(r"(?<![\d\-/.])(?:\+?1[\s.\-]?)?\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}(?![\d\-/])"),
    "labeled_name": re.compile(
        r"\b((?:[Pp]atient|[Cc]lient|[Mm]ember|[Ss]ubscriber|[Gg]uardian|[Pp]arent|[Ii]nsured|[Ll]earner|"
        r"[Cc]hild|[Bb]eneficiary|[Cc]onsumer|[Rr]esponsible [Pp]arty|[Nn]ame|NAME|PATIENT|CLIENT|MEMBER)"
        r"(?:\s+(?:[Nn]ame|NAME))?\s*[:\-–]\s*)"
        r"((?:[A-ZÀ-ÞʻĀĒĪŌŪ][\wʻ'’\-]+,\s*[A-ZÀ-ÞʻĀĒĪŌŪ][\wʻ'’\-]+)|"
        r"(?:[A-ZÀ-ÞʻĀĒĪŌŪ][\wʻ'’\-]+(?:[ ][A-Z]\.?)?(?:[ ]" + _NOT_LABEL + r"[A-ZÀ-ÞʻĀĒĪŌŪ][\wʻ'’\-]+){1,2}))"),
    "address": re.compile(
        r"\b\d{1,6}(?:-\d{1,4})?\s+(?:[A-Z0-9ʻĀĒĪŌŪ][\wʻ'’.\-]*\s+){1,5}"
        r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Way|Pl|Place|Ct|Court|Hwy|Highway|"
        r"Pkwy|Parkway|Loop|Cir|Circle|Ter|Terrace|Trl|Trail|Sq|Square|Ave\.)\b\.?"
        r"(?:,?\s*(?:Apt|Unit|Suite|Ste|#)\.?\s*[\w\-]+)?"
        r"|\bP\.?\s?O\.?\s*Box\s+\d+"
        r"|\b[A-Z][A-Za-zʻ'’ ]{1,30},\s*(?:HI|Hawaii|[A-Z]{2})\s+\d{5}(?:-\d{4})?\b"
        r"|\b(?:HI|Hawaii)\s+\d{5}(?:-\d{4})?\b"),
    "long_number": re.compile(r"(?<![\d.$,\-/])\d{9,}(?![\d,]|\.\d)|\b[A-Z]{1,4}\d{7,}\b"),
    "diagnosis_code": re.compile(r"\b[A-TV-Z]\d{2}\.[0-9A-Z]{1,4}\b"),
}
# Payment cards, including groups separated by spaces, hyphens or dots.
# Luhn validation is intentionally not required: a mistyped or misread card is still sensitive.
_CARD_SEP = r"(?:[ \t\u00a0\u2000-\u200b\u202f\u205f\u3000\r\n]+|[\-\u2010-\u2015\u2212.])"
CARD_RX = re.compile(
    r"(?<![\w$.,/\-])(?:"
    r"\d{4}" + _CARD_SEP + r"\d{4}" + _CARD_SEP + r"\d{4}" + _CARD_SEP + r"\d{4}(?:" + _CARD_SEP + r"\d{3})?"
    r"|\d{4}" + _CARD_SEP + r"\d{6}" + _CARD_SEP + r"\d{4,5}"
    r"|\d{4}" + _CARD_SEP + r"\d{4}" + _CARD_SEP + r"\d{4}"
    r"|\d{4}" + _CARD_SEP + r"\d{4}" + _CARD_SEP + r"\d{4}" + _CARD_SEP + r"\d{1,3}"
    r")(?!\d|[.,]\d)")

# Card statements often name the cardholder separately.
_CARD_HOLDER_LABEL = r"(?i:card[ \t-]*(?:member|holder)s?|card[ \t-]*owner)"
_NAME_PART = r"[A-ZÀ-ÞʻĀĒĪŌŪ][\wʻ'’\-]*"
CARD_HOLDER_RX = re.compile(
    r"\b(" + _CARD_HOLDER_LABEL + r"(?:[ \t]+(?i:name))?(?:[ \t]*[:#\-–][ \t]*|[ \t]+|\r?\n))"
    r"(" + _NOT_LABEL + _NAME_PART +
    r"(?:(?:,[ \t]*|[ \t]+)" + _NOT_LABEL + _NAME_PART + r"\.?){0,4})")
_CARD_GENERIC = {
    "service", "services", "agreement", "benefits", "benefit", "notice", "notices", "information",
    "info", "rewards", "support", "assistance", "terms", "statement", "statements", "signature",
    "copy", "phone", "number", "care", "protection", "privileges", "offers", "center", "customer",
    "id", "account", "card", "cards", "the", "and", "or", "is", "are", "please", "authorization",
    "balance", "credit", "payment", "payments", "billing", "address", "previous", "new", "minimum",
}

# Remaining identifier digits, such as "Account ending in: 7788".
ENDING_ID_RX = re.compile(
    r"(?i)\b((?:ending|ends|ended)[ \t]+(?:in|with)[ \t]*[:#\-–]?[ \t]*(?:\r?\n[ \t]*)?"
    r"|last[ \t]+(?:4|four)(?:[ \t]+digits)?[ \t]*[:#\-–]?[ \t]*)"
    r"((?:[x*•]+[ \t\-]*)*\d{3,6})(?![\w/%]|[.,\-]\d)")
_PERIOD_BEFORE = re.compile(
    r"(?i)\b(?:year|month|week|quarter|period|fiscal|term|season|fy|date|coverage)"
    r"(?:[ \t]+\w+)?[ \t]*$")


def _card_holders(text):
    """Yield (start, end, name) for names identified as cardholders."""
    for m in CARD_HOLDER_RX.finditer(text):
        start, end = m.start(2), m.end(2)
        value = text[start:end]
        # Do not consume the next field or generic headings such as "Cardmember Services".
        stops = set(_CARD_GENERIC)
        parts = list(re.finditer(r"[^\s,]+", value))
        cut = len(value)
        for i, part in enumerate(parts):
            word = part.group().rstrip(".").lower()
            if word in stops:
                cut = part.start()
                break
        value = value[:cut].rstrip(" ,")
        if value.endswith(".") and not re.search(r"(?:^|[ ,])[A-Z]\.$", value):
            value = value[:-1]
        if len(value) >= 2:
            yield start, start + len(value), value


def _ending_ids(text):
    for m in ENDING_ID_RX.finditer(text):
        prefix = m.group(1).lower()
        if prefix.startswith("end") and _PERIOD_BEFORE.search(text[max(0, m.start() - 30):m.start()]):
            continue
        yield m


_PROVIDER_CTX = re.compile(r"(?i)(provider|therapist|rbt|bcba|staff|supervisor|rendering|referring|payer|payor|"
                           r"employee|technician|clinician|company|biller|signed|user)\s*$")


def scrub_text(text, cfg, names, rules=None, collect=None):
    """Scrub PHI patterns out of a free-text string.

    Returns (new_text, findings) where findings is a list of
    (rule, original_substring, replacement). Never logs values itself.
    """
    if text is None or text == "":
        return text, []
    if not isinstance(text, str):
        return text, []
    rules = rules if rules is not None else cfg["text_rules"]
    blank = cfg["blank_text"]
    findings = []
    s = text

    def on(rule):
        if rule == "diagnosis_code" and not cfg.get("redact_diagnosis", True):
            return False
        return rules.get(rule, True)

    if on("labeled_name"):
        for start, end, name in reversed(list(_card_holders(s))):
            ini = to_initials(name, cfg)
            names.add(name, ini)
            findings.append(("labeled_name", name, ini))
            s = s[:start] + ini + s[end:]

    if on("labeled_name"):
        def _ln(m):
            start = m.start()
            if _PROVIDER_CTX.search(s[max(0, start - 30):start]):
                return m.group(0)
            ini = to_initials(m.group(2), cfg)
            names.add(m.group(2), ini)
            findings.append(("labeled_name", m.group(2), ini))
            return m.group(1) + ini
        s = RX["labeled_name"].sub(_ln, s)

    if on("dob"):
        def _dob(m):
            findings.append(("dob", m.group(3), blank))
            return m.group(1) + m.group(2) + blank
        s = RX["dob"].sub(_dob, s)

    for rule in ("ssn", "email"):
        if on(rule):
            def _f(m, rule=rule):
                findings.append((rule, m.group(0), blank))
                return blank
            s = RX[rule].sub(_f, s)

    if on("labeled_id"):
        def _lid(m):
            findings.append(("labeled_id", m.group(2), blank))
            return m.group(1) + blank
        s = RX["labeled_id"].sub(_lid, s)

    if on("labeled_id"):
        for m in reversed(list(_ending_ids(s))):
            findings.append(("labeled_id", m.group(2), blank))
            s = s[:m.start(2)] + blank + s[m.end(2):]

    if on("credit_card"):
        def _card(m):
            findings.append(("credit_card", m.group(0), blank))
            return blank
        s = CARD_RX.sub(_card, s)

    if on("phone"):
        def _ph(m):
            findings.append(("phone", m.group(0), blank))
            return blank
        s = RX["phone"].sub(_ph, s)

    if on("known_names"):
        rx = names.regex()
        if rx:
            def _kn(m):
                ini = names.map[m.group(1)]
                findings.append(("known_names", m.group(1), ini))
                return ini
            s = rx.sub(_kn, s)

    for rule in ("address", "long_number", "diagnosis_code"):
        if on(rule):
            def _f(m, rule=rule):
                if rule == "long_number" and cfg.get("keep_claim_number", True) and \
                        re.search(r"(?i)\b(claim|icn|tcn|clm)\b[\s#:.no]*$", s_now[max(0, m.start() - 20):m.start()]):
                    return m.group(0)
                findings.append((rule, m.group(0), blank))
                return blank
            s_now = s
            s = RX[rule].sub(_f, s)

    return s, findings


def collect_labeled_names(text, cfg, names):
    """First pass: only harvest 'Client: First Last' style names."""
    if not isinstance(text, str) or not text:
        return
    for m in RX["labeled_name"].finditer(text):
        if _PROVIDER_CTX.search(text[max(0, m.start() - 30):m.start()]):
            continue
        names.add(m.group(2))
    for _, _, name in _card_holders(text):
        names.add(name)


# ---------------------------------------------------------- table engine

def col_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _is_empty(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def analyze_table(rows, cfg, table_id, label):
    """Find the header row and classify every column."""
    hdr = find_header_row(rows)
    ncols = max((len(r) for r in rows), default=0)
    cols = []
    for c in range(ncols):
        header = rows[hdr][c] if hdr is not None and c < len(rows[hdr]) else None
        cat = classify_header(header, cfg) if hdr is not None else "unknown"
        if hdr is not None and _is_empty(header):
            cat = "unknown"
        cols.append({
            "id": f"{table_id}:{c}",
            "index": c,
            "letter": col_letter(c),
            "header": "" if header is None else str(header).strip()[:60],
            "category": cat,
            "category_label": CATEGORY_LABELS[cat],
            "action": default_action(cat, cfg),
        })
    return {"id": table_id, "label": label, "header_row": hdr, "columns": cols}


def harvest_names(rows, plan, cfg, names):
    hdr = plan["header_row"]
    if hdr is None:
        for row in rows:
            for v in row:
                collect_labeled_names(v, cfg, names)
        return
    first_c = [c["index"] for c in plan["columns"] if c["category"] == "first_name" and c["action"] == "initials"]
    last_c = [c["index"] for c in plan["columns"] if c["category"] == "last_name" and c["action"] == "initials"]
    name_c = [c["index"] for c in plan["columns"] if c["category"] == "name" and c["action"] == "initials"]
    header_text = [norm_header(v) for v in rows[hdr]]
    for r, row in enumerate(rows):
        if r <= hdr:
            for v in row:
                collect_labeled_names(v, cfg, names)
            continue
        if [norm_header(v) for v in row] == header_text:
            continue
        for c in name_c:
            if c < len(row) and isinstance(row[c], str) and row[c].strip():
                names.add(row[c])
        f = row[first_c[0]] if first_c and first_c[0] < len(row) else None
        l = row[last_c[0]] if last_c and last_c[0] < len(row) else None
        if isinstance(f, str) or isinstance(l, str):
            names.add_parts(f if isinstance(f, str) else "", l if isinstance(l, str) else "")


def transform_table(rows, plan, cfg, names, rules, stats, skip=None):
    """Return {(r, c): new_value} for every cell that changes.
    skip(r, c, value) -> True means leave the cell alone (e.g. formulas)."""
    changes = {}
    hdr = plan["header_row"]
    actions = {c["index"]: c for c in plan["columns"]}
    header_text = [norm_header(v) for v in rows[hdr]] if hdr is not None else None
    fn = cfg["initials"]["first_letters"]
    ln = cfg["initials"]["last_letters"]
    blank = cfg["blank_text"]
    first_col = next((c["index"] for c in plan["columns"] if c["category"] == "first_name" and c["action"] == "initials"), None)
    last_col = next((c["index"] for c in plan["columns"] if c["category"] == "last_name" and c["action"] == "initials"), None)

    def scan(r, c, v):
        if isinstance(v, str):
            new, found = scrub_text(v, cfg, names, rules)
            for f in found:
                stats["text"][f[0]] = stats["text"].get(f[0], 0) + 1
            if new != v:
                changes[(r, c)] = new
        elif isinstance(v, int) and not isinstance(v, bool) and abs(v) >= 100_000_000 and rules.get("long_number", True):
            changes[(r, c)] = blank
            stats["text"]["long_number"] = stats["text"].get("long_number", 0) + 1

    for r, row in enumerate(rows):
        if hdr is not None and r == hdr:
            continue
        if hdr is not None and r > hdr and [norm_header(x) for x in row] == header_text:
            continue  # repeated header row (paginated exports)
        in_table = hdr is not None and r > hdr
        for c, v in enumerate(row):
            if _is_empty(v):
                continue
            if skip and skip(r, c, v):
                continue
            if not in_table:
                if cfg.get("scan_free_text", True):
                    scan(r, c, v)
                continue
            col = actions.get(c)
            act = col["action"] if col else "scan"
            if act == "keep":
                continue
            if act == "scan":
                scan(r, c, v)
                continue
            if act == "blank":
                new = blank
            else:  # initials
                if col["category"] == "first_name":
                    lv = row[last_col] if last_col is not None and last_col < len(row) else None
                    new = _letters(str(v), fn) + (_letters(str(lv), ln) if not _is_empty(lv) else "")
                elif col["category"] == "last_name":
                    # initials go in the first-name column ("AlPr"); last name is emptied
                    new = "" if first_col is not None else _letters(str(v), ln)
                else:
                    new = to_initials(v, cfg)
            if new != v:
                changes[(r, c)] = new
                stats["columns"][col["id"]] = stats["columns"].get(col["id"], 0) + 1
    return changes


def output_path(path, names, cfg, ext=None):
    folder, base = os.path.split(path)
    stem, e = os.path.splitext(base)
    ext = ext or e
    new_stem, found = scrub_text(stem.replace("_", " "), cfg, names,
                                 {"known_names": True, "labeled_name": True, "ssn": True, "long_number": True,
                                  "dob": True, "email": True, "phone": True})
    renamed = False
    if found:
        stem = new_stem.replace(" ", "_").replace(cfg["blank_text"], "X")
        renamed = True
    out = os.path.join(folder, f"{stem}_REDACTED{ext}")
    return out, renamed
