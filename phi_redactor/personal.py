"""Personal / financial detection. Local rules only; returns spans, never logs values."""
import re

LABELS = {
    "name": "Names of account holders and family members",
    "address": "Addresses",
    "email": "Email addresses",
    "phone": "Phone and fax numbers",
    "ssn": "Social Security / tax ID numbers",
    "dob": "Dates of birth",
    "account": "Account, member, policy and card numbers",
    "long_number": "Other long identifiers and mailing codes",
}
REPLACE = {
    "name": "[NAME]", "address": "[ADDRESS]", "email": "[EMAIL]", "phone": "[PHONE]",
    "ssn": "[SSN]", "dob": "[BIRTH DATE]", "account": "[ACCOUNT NUMBER]",
    "long_number": "[ID]",
}

MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE = (r"(?:\d{1,2}\s*[/\-.]\s*\d{1,2}\s*[/\-.]\s*(?:\d{4}|\d{2})|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}|"
        + MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|\d{1,2}\s+" + MONTH + r"\.?,?\s+\d{4})")

NAME_LABEL = (
    r"(?:primary\s+|joint\s+|secondary\s+|additional\s+)?"
    r"(?:account[\s-]*holders?|account\s+owners?|account\s+name|customer|card\s*member|card[\s-]*holder|"
    r"policy\s*holder|policy\s+owners?|policy\s+insured|insured(?:\s+person)?|member|subscriber|"
    r"patient|guardian|parent|mother|father|spouse|partner|dependent|dependents|beneficiar(?:y|ies)|"
    r"child(?:ren)?|son|daughter|husband|wife|family\s+members?|client|taxpayer|owner|owners|"
    r"first\s+name|last\s+name|full\s+name|middle\s+name|name|bill(?:ed)?\s+to|sold\s+to|ship\s+to|"
    r"prepared\s+for|sent\s+to|received\s+from|recipient|payee|payer\s+name|emergency\s+contact|"
    r"authorized\s+users?|annuitant|borrower|co[\s-]?borrower|tenant|resident|student|learner)"
    r"(?:\s*\(s\))?(?:['’]s)?(?:\s+name)?")
NAME_LABEL_ONLY = re.compile(r"(?i)^\s*" + NAME_LABEL + r"\s*[:#-]?\s*$")

ID_LABEL = (
    r"(?:bank\s+)?(?:account|acct\.?|a/c|policy|certificate|cert\.?|contract|loan|member(?:ship)?|"
    r"routing|aba|group|customer|client|subscriber|insurance|medicaid|medicare|mrn|medical\s+record|"
    r"patient|annuity|claim|beneficiary|taxpayer|driver['’]?s?\s+licen[cs]e|passport|"
    r"credit\s+card|debit\s+card|card|checking|savings|iban|swift|meter|service|invoice|confirmation|"
    r"reference|ref\.?|transaction|employer\s+identification)")
ID_SUFFIX = r"(?:\s*(?:number|num\.?|no\.?|nbr\.?|nº|#|id|ident(?:ifier|ification)?|code))?"

STOP_LABELS = (
    r"(?:date\s+of\s+birth|birth\s*date|dob|d\.o\.b\.?|ssn|social\s+security|tin|phone(?:\s+number)?|"
    r"telephone|tel|mobile|cell|fax|e-?mail|"
    r"(?:mailing\s+|billing\s+|service\s+|home\s+|street\s+)?address|"
    r"(?:account|acct|policy|certificate|contract|loan|member|routing|group|customer|card|subscriber|claim)"
    r"\s*(?:number|num\.?|no\.?|#|id)|"
    r"statement(?:\s+(?:period|date))?|billing\s+period|service\s+period|due\s+date|payment\s+due|"
    r"insured|policy\s+owner|account\s+holder|spouse|date|balance|amount|relationship|plan|"
    r"customer\s+service|age|sex|gender|status|coverage)")

NAME_STOP = set("""
statement statements account accounts account's balance balances bank billing bill bills summary
service services customer monthly annual insurance policy plan plans payment payments amount amounts
total current previous new minimum due date dates period page details detail information info
description transaction transactions checking savings credit debit card visa mastercard american
express electric utility utilities company co corp corporation inc llc ltd insurance department
health care provider member members number address mailing notice invoice receipt history
from to for and or the of in on at by your you our this that dear hello
internet online mobile transfer deposit direct autopay automatic payment fee fees charge charges
coverage benefits benefit premium premiums interest rate value cash face surrender
relationship spouse child children self none unknown n/a not available
one two three four five please thank thanks questions
costco amazon walmart target safeway starbucks netflix apple google paypal zelle venmo
irs internal revenue united states
conservative standard options terms term effective expiration
""".split()) - {"and"}

ORG = re.compile(r"(?i)\b(bank|company|insurance|inc|llc|ltd|corp|corporation|department|services?|"
                 r"utilities|utility|electric|credit union|association|agency|hospital|clinic|"
                 r"federal|government|trust company|market|store|statement|summary)\b")

WORD = r"[^\W\d_](?:[^\W\d_]|[ʻ'’\-])*"
NAME_WORD = re.compile(WORD, re.UNICODE)

def norm(s):
    return re.sub(r"\s+", " ", str(s or "").replace("_", " ")).strip()

def key(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9#]+", " ", str(s or "").lower())).strip()

STATES = (r"AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|PR|"
          r"Hawaii|Hawaiʻi|California|Washington|Oregon|Nevada|Arizona|Texas|Florida|New York|Colorado|Utah|Alaska")
SUFFIX = (r"(?:St|Street|Ave|Av|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Way|Pl|Place|Ct|Court|"
          r"Hwy|Highway|Pkwy|Parkway|Loop|Cir|Circle|Ter|Terrace|Trl|Trail|Sq|Square|Aly|Alley|"
          r"Cv|Cove|Pt|Point|Path|Run|Ridge|Pike|Cres|Crescent|Mews|Row)")
UNIT = r"(?:,?\s*(?:Apt\.?|Apartment|Unit|Suite|Ste\.?|#)\s*[A-Za-z0-9\-]+)"

# A street line: keep it within one logical field.
STREET = re.compile(
    r"(?i)(?<![\w$.,/])\d{1,6}(?:-\d{1,4})?[A-Z]?[ \t]+"
    r"(?:(?!(?:am|pm)\b)[A-Za-z0-9ʻĀāĒēĪīŌōŪū'’.\-]+[ \t]+){1,6}?"
    + SUFFIX + r"\b\.?" + UNIT + "?")
POBOX = re.compile(r"(?i)\b(?:P\.?[ \t]*O\.?[ \t]*Box|Post[ \t]+Office[ \t]+Box|PO[ \t]*Drawer)[ \t]*#?[ \t]*\d+\b")
CITYZIP = re.compile(
    r"(?<![\w])(?:[A-ZĀĒĪŌŪ][A-Za-zʻ'’.\-]*[ \t]+){0,3}"
    r"[A-ZĀĒĪŌŪ][A-Za-zʻ'’.\-]*[ \t]*,?[ \t]+(?:" + STATES + r")"
    r"[ \t]+(?:\d{5}(?:-\d{4})?)(?!\d)")
STATEZIP = re.compile(r"(?i)\b(?:" + STATES + r")[ \t]+\d{5}(?:-\d{4})?\b")
ZIP_ONLY = re.compile(r"(?i)\b(?:zip(?:[ \t]*code)?|postal[ \t]*code|postcode)\b[ \t]*[:#]?[ \t]*(\d{5}(?:-\d{4})?|[A-Z]\d[A-Z][ ]?\d[A-Z]\d)\b")

ADDRESS_LABEL = r"(?:(?:mailing|billing|service|home|street|residential|permanent|current|shipping|customer|property|physical)[ \t]+)?(?:address|addr\.?)(?:[ \t]+(?:line[ \t]*)?[12])?"

EMAIL = re.compile(r"(?i)[A-Z0-9.!#$%&'*+/=?^_\x60{|}~\-]+@[A-Z0-9](?:[A-Z0-9\-]*[A-Z0-9])?(?:\.[A-Z0-9](?:[A-Z0-9\-]*[A-Z0-9])?)+")
EMAIL = re.compile(r"(?i)[\w.%+\-]+@[\w\-]+(?:\.[\w\-]+)*\.[A-Za-z]{2,}")

CARD = re.compile(
    r"(?<![\w$.,/\-])(?:"
    r"\d{4}(?:[ \t\u00a0\u2007\u202f\-–—.]\d{4}){2,3}(?:[ \t\u00a0\-]\d{1,4})?"
    r"|\d{4}[ \t\u00a0\-]\d{6}[ \t\u00a0\-]\d{4,5}"
    r"|\d{4}[ \t\u00a0\-]\d{4}[ \t\u00a0\-]\d{5}"
    r"|\d{13,19}"
    r")(?![\w/]|\.\d|,\d)")

PHONE = re.compile(
    r"(?<![\w$.,/\-])(?:\+?1[ \t.\-–]?)?(?:\(\d{3}\)[ \t.\-]*|\d{3}[ \t.\-–])\d{3}[ \t.\-–]\d{4}(?![\w/\-]|\.\d)")
INTL_PHONE = re.compile(r"(?<![\w])\+\d{1,3}(?:[ \t.\-]?\(?\d{1,4}\)?){2,5}(?![\w])")

SSN_LABEL = (r"(?:ssn|s\.s\.n\.?|s s n|tin|itin|ein|social[ \t]+security(?:[ \t]+(?:number|no\.?|#))?|"
             r"taxpayer[ \t]+(?:identification[ \t]+)?(?:number|id|no\.?)|tax[ \t]*id(?:[ \t]+(?:number|no\.?))?)")
DOB_LABEL = r"(?:dob|d\.o\.b\.?|d/o/b|date[ \t]+of[ \t]+birth|birth[ \t]*date|birthdate|birthday|born(?:[ \t]+on)?)"

def category(label):
    """Classify a standalone field label or table header."""
    h = key(label)
    if not h or len(h) > 65:
        return None
    if re.search(r"\b(dob|d o b|date of birth|birth date|birthdate|birthday)\b", h):
        return "dob"
    if re.search(r"\b(ssn|s s n|social security|tin|itin|ein|tax id|taxpayer identification)\b", h):
        return "ssn"
    if re.search(r"\b(e mail|email)\b", h):
        return "email"
    if re.fullmatch(r"(?:home |work |mobile |cell |day |evening |primary |contact |customer service )?(?:phone|telephone|tel|mobile|cell|fax)(?: number| no)?", h):
        return "phone"
    if re.search(r"\b(address|addr|street|city|zip|zipcode|zip code|postal code|postcode)\b", h) and not re.search(r"\b(web|website|ip)\b", h):
        return "address"
    if re.search(r"\b(balance|amount|premium|payment due|minimum payment|interest|rate|total|taxable)\b", h):
        return None
    if re.fullmatch(ID_LABEL + r"(?: (?:number|num|no|nbr|#|id|identifier|code))?(?: #)?", h):
        # Bare group, service, checking, savings, invoice etc. are ambiguous as columns.
        if h in ("group", "service", "checking", "savings", "invoice", "confirmation", "reference", "ref",
                 "customer", "client", "member", "subscriber", "patient", "beneficiary", "insurance"):
            if h in ("customer", "client", "member", "subscriber", "patient", "beneficiary"):
                return "name"
            return None
        return "account"
    if re.fullmatch(r"(?:account|card|policy) ending(?: in)?", h):
        return "account"
    if re.fullmatch(r"(?:company|business|bank|plan|merchant|employer|insurance company|insurer|provider|product|branch|store|program) name", h):
        return None
    if re.fullmatch(NAME_LABEL, str(label).strip().rstrip(":").strip(), re.I):
        return "name"
    return None


def _trim(line, s, e):
    while s < e and line[s] in " \t:;,#-–|":
        s += 1
    while e > s and line[e - 1] in " \t:;,|":
        e -= 1
    return s, e

def _name_parts(value, base=0, loose=False):
    """Split one labeled name value into individual people."""
    # Cut at the next field.
    cut = len(value)
    for rx in (r"[\t|;()\[\]{}$]", r"\s{2,}", r"\d", r"\b" + STOP_LABELS + r"\b"):
        m = re.search(rx, value, re.I)
        if m and m.start() < cut:
            # single spaces around the next label
            if m.start() == 0:
                cut = 0
            else:
                cut = m.start()
    value = value[:cut]
    out = []
    pos = 0
    for m in re.finditer(r"\s+(?:&|and|or|/)\s+|\s*[/&]\s*|;\s*", value, re.I):
        out.append((pos, m.start()))
        pos = m.end()
    out.append((pos, len(value)))
    result = []
    for a, b in out:
        a, b = _trim(value, a, b)
        chunk = value[a:b]
        # Strip honorifics from storage but include them? Keep honorific visible is fine.
        hm = re.match(r"(?i)(?:mr|mrs|ms|mx|dr|miss)\.?\s+", chunk)
        if hm:
            a += hm.end()
            chunk = value[a:b]
        chunk = chunk.rstrip(". ") if not re.search(r"\b[A-Z]\.$", chunk) else chunk
        b = a + len(chunk)
        toks = chunk.replace(",", " ").split()
        if not toks or len(toks) > 6:
            continue
        if not all(re.fullmatch(WORD + r"\.?", t, re.UNICODE) for t in toks):
            continue
        if ORG.search(chunk):
            continue
        if all(t.lower().strip(".") in NAME_STOP for t in toks):
            continue
        if toks[0].lower() in ("number", "id", "name", "type", "status", "information", "service", "services"):
            continue
        if not loose and not any(t[0].isupper() for t in toks):
            continue
        if len(chunk) < 2:
            continue
        result.append((base + a, base + b))
    return result


def looks_like_person(line):
    s = line.strip().strip(",")
    if not s or len(s) > 70 or re.search(r"[\d:@$\[\]]", s) or ORG.search(s):
        return False
    parts = re.split(r"\s+(?:&|and)\s+|/", s, flags=re.I)
    for p in parts:
        toks = p.split()
        if not 1 < len(toks) <= 5:
            return False
        for t in toks:
            if not re.fullmatch(r"[A-ZĀĒĪŌŪ][\wʻ'’\-]*\.?", t):
                return False
            if t.lower().strip(".") in NAME_STOP:
                return False
    return True


class Personal:
    def __init__(self, overrides=None):
        overrides = overrides or {}
        self.rules = {k: True for k in LABELS}
        for k, v in (overrides.get("text_rules") or {}).items():
            if k in self.rules:
                self.rules[k] = bool(v)
        self.people = []   # list of dicts: full, tokens, label
        self.alias = {}    # lowercase alias -> replacement
        self.extra = [str(x).strip() for x in (overrides.get("extra_terms") or []) if str(x).strip()]
        self.known = {}    # lowercase sensitive value -> (rule, replacement)
        self.ids = {}
        self.stats = {}

    def add_name(self, value):
        value = re.sub(r"\s+", " ", str(value or "")).strip()
        if not value:
            return
        parts = _name_parts(value, loose=True)
        for a, b in parts:
            p = value[a:b].strip()
            low = p.lower()
            if low in self.alias:
                continue
            toks = [t for t in re.findall(WORD, p, re.UNICODE)]
            meaningful = [t for t in toks if len(t) > 1 and t.lower() not in ("jr", "sr", "ii", "iii")]
            person = None
            # Match a shorter form such as "Robin" to an existing full name only if unambiguous.
            if len(meaningful) == 1:
                matches = [x for x in self.people if low in [t.lower() for t in x["tokens"]]]
                if len(matches) == 1:
                    person = matches[0]
            else:
                for x in self.people:
                    xt = [t.lower() for t in x["tokens"]]
                    mt = [t.lower() for t in meaningful]
                    if xt == mt or (len(xt) == 1 and xt[0] in mt and x["tokens"]):
                        person = x
                        break
            if person is None:
                person = {"tokens": list(meaningful), "label": "[NAME %d]" % (len(self.people) + 1)}
                self.people.append(person)
            elif len(meaningful) > len(person["tokens"]):
                person["tokens"] = list(meaningful)
            label = person["label"]
            self.alias[low] = label
            if len(meaningful) >= 2:
                first, last = meaningful[0], meaningful[-1]
                self.alias.setdefault((first + " " + last).lower(), label)
                self.alias.setdefault((last + ", " + first).lower(), label)
                self.alias.setdefault((last + " " + first).lower(), label)
            for t in meaningful:
                if len(t) >= 2 and t.lower() not in ("mr", "ms", "dr"):
                    self.alias.setdefault(t.lower(), label)

    def harvest_line(self, line, prev=""):
        # Explicit labels
        rx = re.compile(r"(?i)(?<![\w])(" + NAME_LABEL + r")(?P<sep>\s*[:：]\s*|\s+[-–]\s+)")
        for m in rx.finditer(line):
            before = line[:m.start()]
            lab = m.group(1).lower()
            if lab in ("name",) and re.search(r"(?i)(?:company|business|bank|plan|merchant|employer|insurer|provider|product|branch|store|program|insurance company)\s+$", before):
                continue
            value = line[m.end():]
            for a, b in _name_parts(value, loose=True):
                self.add_name(value[a:b])

        # Labels without colon, e.g. "Account Holder Jordan Example"
        rx2 = re.compile(
            r"(?i)(?<![\w])(?:account[\s-]*holders?|account\s+owner|card\s*member|card[\s-]*holder|"
            r"policy\s*holder|policy\s+owner|primary\s+insured|insured|customer\s+name|member\s+name|"
            r"patient\s+name|bill\s+to|billed\s+to|spouse|beneficiary|dependent)(?!\s*[:：#])\s+")
        for m in rx2.finditer(line):
            value = line[m.end():]
            for a, b in _name_parts(value, loose=False):
                self.add_name(value[a:b])

        if prev:
            prevs = re.split(r"\t+|\s{2,}|\s*\|\s*", prev.strip())
            cur = re.split(r"\t+|\s{2,}|\s*\|\s*", line.strip())
            if category(prev.strip()) == "name":
                for a, b in _name_parts(line, loose=True):
                    self.add_name(line[a:b])
            elif len(prevs) > 1 and len(prevs) == len(cur):
                for h, v in zip(prevs, cur):
                    if category(h) == "name":
                        for a, b in _name_parts(v, loose=True):
                            self.add_name(v[a:b])

        # Salutations and honorifics
        for m in re.finditer(r"(?i:\b(?:dear|hello|mr\.?|mrs\.?|ms\.?|dr\.?)|^\s*(?:hi|aloha))\s+([A-ZĀĒĪŌŪ][\wʻ'’\-]*(?:[ \t]+[A-ZĀĒĪŌŪ][\wʻ'’\-]*){0,3})", line):
            v = m.group(1)
            if v.lower() not in ("customer", "customers", "member", "valued customer", "sir", "madam", "team", "account holder", "cardholder", "policyholder"):
                self.add_name(v)

        # Person-to-person payments; ordinary merchants remain.
        p2p = re.compile(
            r"(?i)\b(?:zelle|venmo|cash\s*app|paypal|apple\s*cash|wire|transfer|online\s+transfer|ach)"
            r"(?:\s+(?:payment|transfer|sent|received|pmt))*\s+(?:to|from)\s+"
            r"([A-Za-zĀ-ū][A-Za-zĀ-ūʻ'’\-]*(?:[ \t][A-Za-zĀ-ū][A-Za-zĀ-ūʻ'’\-]*){1,3})")
        for m in p2p.finditer(line):
            v = m.group(1)
            # Drop trailing merchant/transaction descriptors
            words = []
            for w in v.split():
                if w.lower() in NAME_STOP or w.lower() in ("checking", "savings", "conf", "confirmation"):
                    break
                words.append(w)
            if len(words) >= 2 and not ORG.search(v):
                self.add_name(" ".join(words))

        for m in re.finditer(r"(?i)\b(?:my|our|his|her|their)\s+(?:wife|husband|spouse|son|daughter|mother|father|child|partner|brother|sister)[, ]+(?:is[ ]+|named[ ]+)?([A-Z][\wʻ'’\-]+(?:[ ]+[A-Z][\wʻ'’\-]+){0,2})", line):
            self.add_name(m.group(1))

    def learn(self, lines):
        lines = [str(x or "") for x in lines]
        prev = ""
        for i, line in enumerate(lines):
            self.harvest_line(line, prev)
            if line.strip():
                prev = line

        # Mailing blocks: a person's name on the line directly above the street address.
        for i, line in enumerate(lines):
            st = STREET.search(line) or POBOX.search(line)
            addr_label = re.match(r"(?i)\s*" + ADDRESS_LABEL + r"\s*:", line)
            if st or addr_label:
                j = i - 1
                while j >= 0 and not lines[j].strip():
                    j -= 1
                if j >= 0 and looks_like_person(lines[j]):
                    self.add_name(lines[j])

        for x in self.extra:
            # Additional items entered by the user are treated as names if alphabetic.
            if re.fullmatch(r"[^\W\d_](?:[^\W\d_]|[ ʻ'’,\-])*", x, re.UNICODE):
                self.add_name(x)
            else:
                self.known[x.lower()] = ("account", "[ID]")

    def learn_table(self, rows):
        rows = [["" if v is None else v for v in r] for r in rows]
        # Vertical key/value pairs
        for r in rows:
            vals = [(i, v) for i, v in enumerate(r) if str(v).strip()]
            if is_header(r):
                continue
            for j in range(len(vals) - 1):
                _, a = vals[j]
                _, b = vals[j + 1]
                c = category(a) if isinstance(a, str) else None
                if c == "name" and isinstance(b, str):
                    self.add_name(b)
            self.harvest_line("\t".join(str(v) for v in r))
        # Horizontal tables
        for i, r in enumerate(rows):
            if is_header(r):
                cats = [category(v) if isinstance(v, str) else None for v in r]
                for later in rows[i + 1:]:
                    if not any(str(v).strip() for v in later):
                        break
                    if is_header(later):
                        break
                    for c, cat in enumerate(cats):
                        if cat == "name" and c < len(later) and isinstance(later[c], str):
                            self.add_name(later[c])

    def label_for(self, name):
        return self.alias.get(re.sub(r"\s+", " ", str(name)).strip().lower(), "[NAME]")

    def account_label(self, value):
        k = re.sub(r"[^A-Za-z0-9]", "", value).lower()
        if k not in self.ids:
            self.ids[k] = "[ID %d]" % (len(self.ids) + 1)
        return self.ids[k]

    def find(self, line, prev=""):
        line = str(line)
        hits = []

        def add(rule, s, e, repl=None):
            if not self.rules.get(rule, True):
                return
            s, e = int(s), int(e)
            if s >= e:
                return
            if any(s < h[4] and e > h[3] for h in hits):
                return
            orig = line[s:e]
            if not orig.strip():
                return
            if repl is None:
                if rule == "name":
                    repl = self.label_for(orig)
                elif rule in ("account", "long_number"):
                    repl = self.account_label(orig)
                else:
                    repl = REPLACE[rule]
            hits.append((rule, orig, repl, s, e))

        # User additions and emails first.
        for x in sorted(self.extra, key=len, reverse=True):
            for m in re.finditer(r"(?<!\w)" + re.escape(x) + r"(?!\w)", line, re.I):
                if x.lower() in self.alias:
                    add("name", m.start(), m.end())
                else:
                    add("account", m.start(), m.end(), "[ID]")
        for m in EMAIL.finditer(line):
            add("email", m.start(), m.end())

        # Dates of birth
        for m in re.finditer(r"(?i)\b" + DOB_LABEL + r"\b[\s:#=\-]*(" + DATE + r")", line):
            add("dob", m.start(1), m.end(1))
        if re.fullmatch(r"(?i)\s*" + DOB_LABEL + r"[\s:#=\-]*", prev or ""):
            m = re.match(r"(?i)\s*(" + DATE + r")", line)
            if m:
                add("dob", m.start(1), m.end(1))

        # SSN / tax IDs
        for m in re.finditer(r"(?i)\b" + SSN_LABEL + r"\b[\s:#=\-]*([X*\d]{2,3}[- ]?[X*\d]{2,3}[- ]?\d{4}|\d{2}[- ]?\d{7})(?!\d)", line):
            add("ssn", m.start(1), m.end(1))
        if re.fullmatch(r"(?i).*?\b" + SSN_LABEL + r"[\s:#=\-]*", prev or "") and len(prev or "") < 80:
            m = re.match(r"\s*(\d{3}[- ]?\d{2}[- ]?\d{4}|\d{2}[- ]?\d{7})\s*$", line)
            if m:
                add("ssn", m.start(1), m.end(1))
        for m in re.finditer(r"(?<![\w$.,/\-])(?:\d{3}|[*Xx]{3})[- ](?:\d{2}|[*Xx]{2})[- ]\d{4}(?![\w/\-]|\.\d)", line):
            add("ssn", m.start(), m.end())

        # Payment cards before phone numbers.
        for m in CARD.finditer(line):
            digits = re.sub(r"\D", "", m.group())
            if 13 <= len(digits) <= 19:
                add("account", m.start(), m.end())

        # Phones before generic account labels: "Customer service" etc.
        for m in PHONE.finditer(line):
            add("phone", m.start(), m.end())
        for m in INTL_PHONE.finditer(line):
            if 8 <= len(re.sub(r"\D", "", m.group())) <= 15:
                add("phone", m.start(), m.end())
        for m in re.finditer(r"(?i)\b(?:phone|telephone|tel|mobile|cell|fax|call)(?:[ \t]*(?:number|no\.?|#))?[ \t]*[:#=\-]?[ \t]*(\+?\d[\d \t().\-]{5,}\d)", line):
            v = m.group(1)
            if 7 <= len(re.sub(r"\D", "", v)) <= 15:
                add("phone", m.start(1), m.end(1))

        # Masked account numbers.
        for m in re.finditer(r"(?i)(?<![\w])(?:[*xX•●]{2,}[ \t\-]*)+(?:\d{2,6})(?![\w])", line):
            add("account", m.start(), m.end())
        for m in re.finditer(r"(?i)\b(?:ending|ends)(?:[ \t]+(?:in|with))?|\blast[ \t]+(?:4|four)(?:[ \t]+digits)?", line):
            n = re.match(r"[\s:#=\-]*(\d{3,6})(?!\d)", line[m.end():])
            if n:
                add("account", m.end() + n.start(1), m.end() + n.end(1))

        # Labeled identifiers.
        id_rx = re.compile(r"(?i)(?<![\w])(?P<label>" + ID_LABEL + r")(?P<suffix>" + ID_SUFFIX + r")"
                           r"(?P<sep>[ \t]*(?:[:#=]|-[ \t])[ \t]*|[ \t]+)")
        for m in id_rx.finditer(line):
            lab = m.group("label").lower()
            suffix = m.group("suffix").strip()
            sep = m.group("sep")
            explicit = bool(suffix or re.search(r"[:#=]", sep))
            if not explicit and lab in ("group", "service", "checking", "savings", "invoice", "confirmation",
                                        "reference", "ref", "transaction", "customer", "card", "credit card",
                                        "debit card", "beneficiary", "patient", "client"):
                # Still allow a long numeric value immediately following some of these.
                if lab not in ("card", "customer", "credit card", "debit card", "client", "patient"):
                    continue
            start = m.end()
            rest = line[start:]
            if not rest or rest[0] in "$€£(":
                continue
            tm = re.match(r"[A-Za-z0-9*]+(?:(?:[ \t]+|[-–])[A-Za-z0-9*]+)*", rest)
            if not tm:
                continue
            token = self._id_token(tm.group(), explicit)
            if token:
                add("account", start, start + len(token))

        pc = category(prev.strip()) if prev and len(prev.strip()) < 65 else None
        if pc:
            self._previous_field(line, pc, add)

        # IBAN
        for m in re.finditer(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b", line):
            add("account", m.start(), m.end())

        # Addresses
        for m in re.finditer(r"(?i)(?<![\w])(?:e-?mail|email|web|website|ip)[ \t]+address\b", line):
            pass
        for m in re.finditer(r"(?i)(?<![\w])(?<!mail )(?<!e-mail )(?<!email )(?<!web )(?<!ip )" + ADDRESS_LABEL + r"[ \t]*[:#=][ \t]*", line):
            before = line[max(0, m.start() - 12):m.start()]
            if re.search(r"(?i)(?:e-?mail|web|website|ip)[ \t-]*$", before):
                continue
            s = m.end()
            rest = line[s:]
            stop = re.search(r"\t|\s{2,}|\||;|(?i:\b(?:phone|telephone|tel|email|e-mail|account|policy|dob|ssn)\b)", rest)
            e = s + (stop.start() if stop else len(rest))
            s, e = _trim(line, s, e)
            if e > s:
                # If smaller address matches were already added, expand to the whole labeled address.
                self._force(hits, "address", line, s, e)

        for m in STREET.finditer(line):
            add("address", m.start(), m.end())
        for m in POBOX.finditer(line):
            add("address", m.start(), m.end())
        for m in CITYZIP.finditer(line):
            s, e = m.start(), m.end()
            # Don't consume unrelated preceding words before a city if they're separated by labels.
            txt = line[s:e]
            cuts = list(re.finditer(r"(?i)\b(?:address|city|phone|email)\s*:\s*", txt))
            if cuts:
                s += cuts[-1].end()
            add("address", s, e)
        for m in STATEZIP.finditer(line):
            add("address", m.start(), m.end())
        for m in ZIP_ONLY.finditer(line):
            add("address", m.start(1), m.end(1))
        # International postal / city, state continuation after an address
        if prev and (STREET.search(prev) or POBOX.search(prev) or category(prev) == "address"):
            if re.fullmatch(r"\s*[A-Za-zĀ-ūʻ'’.\- ]{2,35},\s*(?:" + STATES + r")(?:\s+\d{5}(?:-\d{4})?)?\s*", line, re.I):
                s, e = _trim(line, 0, len(line))
                add("address", s, e)
            elif re.match(r"(?i)\s*(?:apt\.?|apartment|unit|suite|ste\.?)\s*[A-Za-z0-9\-]+\s*$", line):
                s, e = _trim(line, 0, len(line))
                add("address", s, e)

        # Known names, longest first.
        if self.rules.get("name", True) and self.alias:
            aliases = sorted(self.alias, key=len, reverse=True)
            rx = re.compile(r"(?<![\w\[])(" + "|".join(re.escape(a).replace(r"\ ", r"\s+") for a in aliases) + r")(?![\w\]])", re.I)
            for m in rx.finditer(line):
                add("name", m.start(), m.end(), self.label_for(m.group()))

        # Previously detected sensitive values repeated without labels.
        for v, (rule, repl) in sorted(self.known.items(), key=lambda kv: -len(kv[0])):
            if len(v) < 4:
                continue
            for m in re.finditer(r"(?<!\w)" + re.escape(v) + r"(?!\w)", line, re.I):
                add(rule, m.start(), m.end(), repl)

        # Unlabeled long identifiers.
        for m in re.finditer(r"(?<![\w$.,/\-])(?:[A-Z]{1,5}[-]?)?\d{7,}[A-Z0-9]*(?![\w]|\.\d|,\d)", line):
            v = m.group()
            digits = re.sub(r"\D", "", v)
            if len(digits) == 9 and v.isdigit() and self.rules.get("ssn", True):
                add("ssn", m.start(), m.end())
            elif len(digits) == 10 and v.isdigit() and self.rules.get("phone", True):
                add("phone", m.start(), m.end())
            else:
                add("long_number", m.start(), m.end())
        for m in re.finditer(r"(?<![\w$.,/\-])[A-Z]{1,5}-?\d{5,}[A-Z0-9]*(?![\w])", line):
            add("account", m.start(), m.end())
        for m in re.finditer(r"(?<![\w$.,/\-])\d{3,6}(?:[ \t]+\d{3,6}){2,}(?![\w]|[.,]\d)", line):
            add("long_number", m.start(), m.end())
        for m in re.finditer(r"(?<![\w])(?:[|!lI]{8,}|[*]{0,1}[A-Z0-9]{2,}\*[A-Z0-9]{6,}\*)(?![\w])", line):
            add("long_number", m.start(), m.end(), "[ID]")

        return sorted(hits, key=lambda h: h[3])

    def _force(self, hits, rule, line, s, e):
        if not self.rules.get(rule, True):
            return
        hits[:] = [h for h in hits if not (s < h[4] and e > h[3])]
        hits.append((rule, line[s:e], REPLACE[rule], s, e))

    def _id_token(self, token, explicit):
        # Take consecutive identifier chunks; stop before text, money-like? or dates.
        chunks = list(re.finditer(r"[A-Za-z0-9*]+(?:[-–][A-Za-z0-9*]+)*", token))
        if not chunks:
            return ""
        first = chunks[0].group()
        if not re.search(r"\d", first):
            # e.g. "AB 123456"
            if len(chunks) > 1 and len(first) <= 4 and first.isupper() and chunks[1].group().isdigit():
                pass
            else:
                return ""
        selected = [chunks[0]]
        for c in chunks[1:]:
            v = c.group()
            gap = token[selected[-1].end():c.start()]
            if gap.strip():
                break
            if not v.isdigit() and not re.fullmatch(r"[\d*Xx\-]+", v):
                break
            # A following date should remain.
            if DATE_FULL.match(token[c.start():].split(" ")[0]):
                break
            selected.append(c)
            if sum(ch.isdigit() for x in selected for ch in x.group()) >= 24:
                break
        out = token[:selected[-1].end()]
        if DATE_FULL.fullmatch(first) or DATE_FULL.fullmatch(out):
            return ""
        digits = sum(ch.isdigit() for ch in out)
        minimum = 3 if explicit else 4
        if digits < minimum:
            return ""
        # Don't treat a year after a bare word like "Account 2026" ... it's still ambiguous.
        if not explicit and re.fullmatch(r"(?:19|20)\d{2}", out):
            return ""
        return out

    def _previous_field(self, line, pc, add):
        if not line.strip():
            return
        if pc == "name":
            for a, b in _name_parts(line, loose=True):
                if looks_like_person(line[a:b]) or line[a:b].lower() in self.alias:
                    add("name", a, b)
        elif pc == "address":
            if re.search(r"\d", line) and not re.search(r"\$", line):
                s, e = _trim(line, 0, len(line))
                add("address", s, e)
        elif pc in ("account", "phone", "ssn"):
            tok = self._id_token(line.strip(), True)
            if tok:
                s = len(line) - len(line.lstrip())
                add(pc, s, s + len(tok))
        elif pc == "dob":
            m = re.match(r"(?i)\s*(" + DATE + r")", line)
            if m:
                add("dob", m.start(1), m.end(1))

    def scan(self, lines, prime=True):
        """Scan lines; first pass collects repeated values across the document."""
        lines = [str(x or "") for x in lines]

        def run():
            out, prev = [], ""
            for line in lines:
                out.append(self.find(line, prev))
                if line.strip():
                    prev = line
            return out

        first = run()
        if prime:
            for hs in first:
                for rule, orig, repl, s, e in hs:
                    if rule in ("account", "ssn", "phone", "email", "address", "dob", "long_number") and len(orig) >= 4:
                        self.known.setdefault(orig.lower(), (rule, repl))
            return run()
        return first

    def replace(self, line, hits, record=True):
        for rule, orig, repl, s, e in sorted(hits, key=lambda h: -h[3]):
            line = line[:s] + repl + line[e:]
            if record:
                self.stats[rule] = self.stats.get(rule, 0) + 1
        return line

    def text(self, text, record=True):
        if text is None:
            return text
        lines = str(text).split("\n")
        return "\n".join(self.replace(l, h, record) for l, h in zip(lines, self.scan(lines, prime=False)))

    def cell(self, value, cat, record=True):
        """Redact a table cell forced to a category."""
        if value is None or value == "":
            return value
        if cat and self.rules.get(cat, True):
            s = str(value)
            if cat == "name":
                self.add_name(s)
                repl = self.label_for(s)
                if repl == "[NAME]":
                    hs = self.find(s)
                    repl = self.replace(s, hs, record=False) if hs else "[NAME]"
            elif cat == "account":
                repl = self.account_label(s)
            else:
                repl = REPLACE[cat]
            if record and repl != s:
                self.stats[cat] = self.stats.get(cat, 0) + 1
            return repl
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            # Preserve ordinary monetary values and units.
            if isinstance(value, float) and not value.is_integer():
                return value
            s = str(int(value))
            if len(s.lstrip("-")) >= 9:
                new = self.text(s, record=record)
                return new if new != s else value
            return value
        if isinstance(value, str):
            return self.text(value, record=record)
        return value


DATE_FULL = re.compile(r"(?i)" + DATE)


def is_header(row):
    vals = [v for v in row if v is not None and str(v).strip()]
    if len(vals) < 2:
        return False
    cats = [category(v) for v in vals if isinstance(v, str)]
    recognized = sum(1 for c in cats if c)
    common = sum(1 for v in vals if isinstance(v, str) and key(v) in
                 ("date", "description", "amount", "balance", "merchant", "transaction", "transaction date",
                  "posting date", "debit", "credit", "notes", "relationship", "plan", "category", "type"))
    # A two-column key/value row: "Account Holder", "Jordan Example"
    if len(vals) == 2 and category(vals[0]) and not category(vals[1]) and key(vals[1]) not in (
            "date", "description", "amount", "balance"):
        # Could be a header such as "Name", "Notes"; treat as vertical unless second is a generic header.
        return False
    return recognized >= 1 and (recognized + common >= 2)


def table_map(rows):
    """Return {(row, col): category} for structured personal/financial tables."""
    mapping = {}
    active = None
    for i, r in enumerate(rows):
        r = list(r)
        vals = [(j, v) for j, v in enumerate(r) if v is not None and str(v).strip()]
        if not vals:
            active = None
            continue
        if is_header(r):
            active = {j: category(v) for j, v in enumerate(r) if isinstance(v, str) and category(v)}
            continue
        # vertical key/value pairs take precedence when the first value is a label
        if vals and isinstance(vals[0][1], str) and category(vals[0][1]) and len(vals) == 2:
            mapping[(i, vals[1][0])] = category(vals[0][1])
            continue
        if active:
            for j, c in active.items():
                if j < len(r) and r[j] is not None and str(r[j]).strip():
                    mapping[(i, j)] = c
    return mapping
