from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import email.utils
import hashlib
import html
import io
import json
import os
import re
import smtplib
import sqlite3
import ssl
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from unittest.mock import patch


APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
DEFAULT_SOURCES = APP_DIR / "sources.json"
DATABASE = APP_DIR / "job_digest.sqlite3"
OUTPUT_DIR = APP_DIR / "out"
BLOCKED_REPORT = APP_DIR / "blocked_sources.md"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

ROLE_WORDS = re.compile(
    r"fresher|graduate|entry[\s.-]?level|trainee|walk[\s.-]?in|campus|off[\s.-]?campus|"
    r"associate|junior|software|engineer|developer|analyst|support|intern|apprentice|"
    r"get\b|sde\s*[-–]?\s*[i1]\b|drive|hiring|recruitment|bpo|voice|process|exec",
    re.I,
)
FRESHER_WORDS = re.compile(
    r"fresher|fresh graduate|recent graduate|entry[\s.-]?level|graduate (?:engineer )?trainee|"
    r"graduate program|campus hiring|off[\s.-]?campus|walk[\s.-]?in|up to [12] years?|"
    r"0\s*(?:-|to|–)\s*[123]\s*years?|no experience|early[\s.-]?career|new grad|"
    r"university grad|202[4567]\s*batch|batch\s*202[4567]|intern(?:ship)?|apprentice|trainee",
    re.I,
)
DEGREE_WORDS = re.compile(
    r"\b(b\.?\s?tech|b\.?\s?e\.?|bachelor|any degree|any graduate|fresh graduate|"
    r"b\.?\s?sc|b\.?\s?com|bca|bba|m\.?\s?tech|mca|m\.?\s?sc|degree)\b",
    re.I,
)
SENIOR_EXCLUDE_WORDS = re.compile(
    r"\b(senior|sr\.?|staff|principal|architect|director|vp\b|vice president|head of|"
    r"team lead|lead\s+(?:engineer|developer|manager)|(?:engineering|assistant|hr|sales|product|project|marketing)\s+manager|"
    r"manager\s+[ivx23]+|legal counsel|cardiologist|radiologist|physician|doctor|nurse|mbbs|"
    r"5\+\s*years|6\+\s*years|7\+\s*years|8\+\s*years|10\+\s*years|min(?:imum)?\s+[4-9]\s*years|"
    r"[4-9]\s*(?:-|to|–)\s*\d+\s*years)\b",
    re.I,
)
EXPIRED_WORDS = re.compile(
    r"position (?:has been )?filled|job is closed|applications closed|no longer accepting|"
    r"expired|registration closed",
    re.I,
)
ACTIVE_HIRING_WORDS = re.compile(
    r"hiring|recruit(?:ing|ment)?|walk[\s.-]?in|off[\s.-]?campus|campus drive|"
    r"applications open|apply now|open role|vacanc(?:y|ies)|selection drive|job mela|drive",
    re.I,
)
INDIA_LOCATIONS = re.compile(
    r"\b(india|hyderabad|secunderabad|telangana|bangalore|bengaluru|karnataka|chennai|"
    r"tamil nadu|pune|mumbai|noida|gurgaon|gurugram|delhi|ncr|kolkata|kochi|coimbatore|"
    r"ahmedabad|visakhapatnam|vizag|vijayawada|pan india)\b",
    re.I,
)
NON_INDIA_LOCATIONS = re.compile(
    r"\b(united states|usa\b|california|san francisco|long beach|new york|texas|seattle|"
    r"las vegas|nevada|brazil|sao paulo|uk\b|united kingdom|london|germany|berlin|france|"
    r"paris|canada|toronto|australia|sydney|singapore|dubai|uae|ireland|dublin|poland|"
    r"netherlands|japan|tokyo|mexico|spain|italy|europe|emea|latam|apac\s+ex)\b",
    re.I,
)
HYD_AREAS = re.compile(
    r"\b(hyderabad|secunderabad|hitec city|hi-?tech city|gachibowli|madhapur|raidurg(?:am)?|"
    r"kondapur|banjara hills|jubilee hills|begumpet|ameerpet|uppal|kukatpally|khajaguda|"
    r"malkajgiri|hafeezpet|miyapur|lb nagar|dilsukhnagar|somajiguda|nanakramguda|financial district)\b",
    re.I,
)
NEWS_ARTICLE_WORDS = re.compile(
    r"stock|share price|q[1-4]\s*results|down\s*\d+%|layoff|crisis|dwindle|vs\b|deals win|"
    r"earnings|revenue|profit|ipo\b|ceo\b|market today|analysis|opinion|review|rrb mains",
    re.I,
)
SALES_EXCLUDE_WORDS = re.compile(
    r"\b(sales|business development|\bbde\b|\bbda\b|telesales|tele[\s-]?sales|tele[\s-]?caller|"
    r"telemarketing|cold call|inside sales|field sales|bench sales|direct sales|channel sales|"
    r"relationship manager|insurance advisor|life advisor|branch sales|car sales|auto sales|"
    r"education counselor|counsellor|admission counselor|presales|pre[\s-]?sales|account executive|"
    r"real estate|property advisor|commission based|sales executive|sales trainee|sales associate|"
    r"sales officer|sales representative|sales consultant)\b",
    re.I,
)
TECH_ROLE_WORDS = re.compile(
    r"\b(software|developer|engineer|engineering|programmer|coding|coder|full[\s-]?stack|backend|"
    r"back[\s-]?end|frontend|front[\s-]?end|web dev|mobile dev|android|ios\b|flutter|react|angular|"
    r"node\.?js|java\b|python|javascript|typescript|c\+\+|c#|dotnet|\.net|golang|rust|sql|database|"
    r"data\s+(?:engineer|analyst|science|scientist|analytics)|ml\b|ai\b|machine learning|devops|cloud|"
    r"aws|azure|gcp|sre|qa\b|test(?:ing|er)?|automation|selenium|cyber[\s-]?security|infosec|network|"
    r"linux|sysadmin|system admin|it\s+(?:support|fresher|trainee|analyst|associate|intern)|"
    r"tech(?:nical)?\s+support|\btse\b|\bsde\b|\bget\b|sap\b|oracle|salesforce|power\s?bi|tableau|"
    r"embedded|vlsi|firmware|blockchain|ui/ux|ux\b|product\s+analyst|erp\b|mis\b|bi\b)\b",
    re.I,
)
SALARY_PATTERN = re.compile(
    r"(?:₹|rs\.?|inr)\s*[\d,]+(?:\.\d+)?\s*(?:-|–|to)?\s*(?:₹|rs\.?|inr)?\s*[\d,]*(?:\.\d+)?\s*"
    r"(?:lpa|lakhs?(?:\s*p\.?a\.?)?|k(?:\s*/\s*month)?|per\s*(?:month|annum))",
    re.I,
)
MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
BOT_TITLE_WORDS = re.compile(
    r"verify\s*-|access denied|attention required|just a moment|captcha|cloudflare|"
    r"robot check|sign in|log in|login to continue|403 forbidden|blocked",
    re.I,
)
EMBED_MODEL_WORDS = re.compile(r"embed|nomic-embed|bge-|e5-|rerank", re.I)

_HOST_LOCK = threading.Lock()
_HOST_LAST_HIT: dict[str, float] = {}


@dataclass
class Job:
    title: str
    company: str = "Not stated"
    url: str = ""
    source: str = ""
    source_category: str = ""
    location: str = "Not stated"
    hiring_type: str = "Not stated"
    address: str = "Not stated"
    eligibility: str = "Not stated"
    degree_eligible: bool | None = None
    experience: str = "Not stated"
    salary: str = "Not stated"
    posted: str = "Not stated"
    deadline: str = "Not stated"
    event_date: str = "Not stated"
    description: str = ""
    specific_listing: bool = False
    is_news_alert: bool = False
    is_fresher: bool = False
    is_active_hiring: bool = False
    fit_note: str = "Needs review"
    observed_at: str = ""

    @property
    def key(self) -> str:
        canonical = canonical_url(self.url)
        basis = canonical or "|".join((self.company.lower(), self.title.lower(), self.location.lower()))
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()


@dataclass
class SourceResult:
    name: str
    url: str
    source_type: str
    status: str
    jobs_found: int = 0
    detail: str = ""
    alternative: str = ""
    checked_at: str = field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.text_parts: list[str] = []
        self.json_ld: list[str] = []
        self.meta: dict[str, str] = {}
        self.title_parts: list[str] = []
        self._anchor_href: str | None = None
        self._anchor_text: list[str] = []
        self._in_title = False
        self._in_json_ld = False
        self._in_skip_tag = 0
        self._script_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        values = {key.lower(): value or "" for key, value in attrs}
        if tag_l in {"script", "style", "noscript"}:
            if tag_l == "script" and values.get("type", "").lower() == "application/ld+json":
                self._in_json_ld = True
                self._script_parts = []
            else:
                self._in_skip_tag += 1
        elif tag_l == "a" and values.get("href"):
            self._anchor_href = html.unescape(values["href"])
            self._anchor_text = []
        elif tag_l == "title":
            self._in_title = True
        elif tag_l == "meta":
            key = values.get("property") or values.get("name") or values.get("itemprop")
            if key and values.get("content"):
                self.meta[key.lower()] = values["content"]

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "script" and self._in_json_ld:
            self.json_ld.append("".join(self._script_parts))
            self._in_json_ld = False
        elif tag_l in {"script", "style", "noscript"} and self._in_skip_tag > 0:
            self._in_skip_tag -= 1
        elif tag_l == "a" and self._anchor_href is not None:
            label = clean_text(" ".join(self._anchor_text))
            self.links.append((self._anchor_href, label))
            self._anchor_href = None
            self._anchor_text = []
        elif tag_l == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_json_ld:
            self._script_parts.append(data)
            return
        if self._in_skip_tag > 0:
            return
        if data.strip():
            self.text_parts.append(data.strip())
            if self._anchor_href is not None:
                self._anchor_text.append(data)
            if self._in_title:
                self.title_parts.append(data)


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        if "value" in value and isinstance(value["value"], dict):
            # Schema.org MonetaryAmount
            inner = value["value"]
            cur = clean_text(value.get("currency", ""))
            lo = inner.get("minValue", "")
            hi = inner.get("maxValue", "")
            unit = clean_text(inner.get("unitText", ""))
            if lo or hi:
                rng = f"{lo}-{hi}".strip("-")
                return clean_text(f"{cur} {rng} {unit}")
            return clean_text(inner.get("value", ""))
        value = value.get("name") or value.get("value") or value.get("label") or value.get("description") or ""
    elif isinstance(value, list):
        value = ", ".join(clean_text(part) for part in value if clean_text(part))
    text = re.sub(r"<[^>]+>", " ", html.unescape(str(value)))
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def canonical_url(value: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(html.unescape(value).strip())
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            return ""
        drop_prefixes = ("utm_", "position_in_results", "jobtype", "ref=", "trk", "trackingid")
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        query = [(k, v) for k, v in query if not k.lower().startswith(drop_prefixes) and k.lower() not in {"position_in_results", "jobtype"}]
        return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), urllib.parse.urlencode(query), ""))
    except (ValueError, AttributeError):
        return ""


def parse_date(value: str) -> date | None:
    value = clean_text(value)
    if not value or value.lower() == "not stated":
        return None
    # ISO datetime / date
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", value)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    # RFC 2822 email date
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed:
            return parsed.date()
    except (TypeError, ValueError, OverflowError):
        pass
    # "December 18, 2026" or "18 Dec 2026"
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})", value)
    if m and m.group(2).lower() in MONTH_MAP:
        try:
            return date(int(m.group(3)), MONTH_MAP[m.group(2).lower()], int(m.group(1)))
        except ValueError:
            pass
    m = re.search(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", value)
    if m and m.group(1).lower() in MONTH_MAP:
        try:
            return date(int(m.group(3)), MONTH_MAP[m.group(1).lower()], int(m.group(2)))
        except ValueError:
            pass
    # "18 Dec" (assume current year)
    m = re.search(r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b", value, re.I)
    if m:
        month = MONTH_MAP.get(m.group(2).lower()[:3])
        if month:
            try:
                return date(date.today().year, month, int(m.group(1)))
            except ValueError:
                pass
    return None


def load_env(path: Path = APP_DIR / ".env") -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key and key not in os.environ:
            os.environ[key] = value


def _respect_host_delay(url: str) -> None:
    delay = max(0.0, float(os.getenv("REQUEST_DELAY_SECONDS", "0.6")))
    if delay <= 0:
        return
    host = urllib.parse.urlsplit(url).netloc.lower()
    with _HOST_LOCK:
        now = time.monotonic()
        last = _HOST_LAST_HIT.get(host, 0.0)
        wait = delay - (now - last)
        if wait > 0:
            time.sleep(min(wait, 2.5))
        _HOST_LAST_HIT[host] = time.monotonic()


def fetch(
    url: str,
    timeout: int = 15,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    max_bytes: int = 4_000_000,
) -> tuple[bytes, str]:
    _respect_host_delay(url)
    hdrs = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/json,application/rss+xml,application/atom+xml,application/xml;q=0.9,*/*;q=0.7",
        "Accept-Language": "en-IN,en;q=0.9",
    }
    if headers:
        hdrs.update(headers)
    request = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(max_bytes), response.headers.get_content_type()


def json_ld_objects(parser: PageParser) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            kind = value.get("@type", [])
            if isinstance(kind, str):
                kind = [kind]
            if any("jobposting" in str(item).lower() for item in kind):
                found.append(value)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for raw in parser.json_ld:
        try:
            visit(json.loads(raw))
        except (json.JSONDecodeError, TypeError):
            continue
    return found


def _job_location(value: Any) -> str:
    locations = value if isinstance(value, list) else [value]
    parts: list[str] = []
    for location in locations:
        if not isinstance(location, dict):
            continue
        address = location.get("address", location)
        if isinstance(address, dict):
            line = ", ".join(
                clean_text(address.get(key))
                for key in ("streetAddress", "addressLocality", "addressRegion", "addressCountry")
                if clean_text(address.get(key))
            )
            if line:
                parts.append(line)
    return "; ".join(dict.fromkeys(parts))


def enrich_from_text(job: Job) -> Job:
    text = f"{job.title} {job.description} {job.eligibility} {job.location}"
    if job.salary in {"", "Not stated"}:
        m = SALARY_PATTERN.search(text)
        if m:
            job.salary = clean_text(m.group(0))
    if job.location in {"", "Not stated"}:
        matches = dict.fromkeys(m.group(0) for m in INDIA_LOCATIONS.finditer(text))
        if matches:
            job.location = ", ".join(list(matches)[:3])
    if job.address in {"", "Not stated"} and re.search(r"walk[\s.-]?in", text, re.I):
        areas = dict.fromkeys(m.group(0) for m in HYD_AREAS.finditer(text))
        if areas:
            job.address = ", ".join(list(areas)[:3])
    if job.hiring_type in {"", "Not stated"}:
        if re.search(r"walk[\s.-]?in", text, re.I):
            job.hiring_type = "Walk-in Drive"
        elif re.search(r"off[\s.-]?campus", text, re.I):
            job.hiring_type = "Off-campus Drive"
        elif re.search(r"campus (?:drive|hiring)", text, re.I):
            job.hiring_type = "Campus Hiring"
        elif re.search(r"work from home|remote|virtual", text, re.I):
            job.hiring_type = "Virtual / Remote"
        elif re.search(r"intern", text, re.I):
            job.hiring_type = "Internship / Trainee"
    if job.eligibility in {"", "Not stated"}:
        degs = dict.fromkeys(m.group(0) for m in DEGREE_WORDS.finditer(text))
        if degs:
            job.eligibility = ", ".join(list(degs)[:5])
    if job.event_date in {"", "Not stated"} and re.search(r"walk[\s.-]?in|drive|mela", text, re.I):
        m = re.search(r"\b(\d{1,2}\s*(?:-|–|to)\s*\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s+\d{4})?)\b", text, re.I)
        if m:
            job.event_date = clean_text(m.group(1))
    return job


def job_from_jsonld(data: dict[str, Any], source: str, fallback_url: str = "", category: str = "") -> Job:
    organization = data.get("hiringOrganization", {})
    company = clean_text(organization.get("name")) if isinstance(organization, dict) else clean_text(organization)
    location = _job_location(data.get("jobLocation"))
    description = clean_text(data.get("description"))
    qualifications = clean_text(data.get("qualifications") or data.get("educationRequirements"))
    exp = clean_text(data.get("experienceRequirements"))
    if isinstance(data.get("experienceRequirements"), dict):
        months = data["experienceRequirements"].get("monthsOfExperience")
        if months is not None:
            exp = "0 years (Fresher)" if int(months) == 0 else f"{int(months)//12} year(s)"
    posted = clean_text(data.get("datePosted"))
    deadline = clean_text(data.get("validThrough"))
    hiring = clean_text(data.get("employmentType"))
    if data.get("jobLocationType"):
        hiring = f"{hiring}; {clean_text(data.get('jobLocationType'))}".strip("; ")
    job = Job(
        title=clean_text(data.get("title")) or "Untitled role",
        company=company or "Not stated",
        url=canonical_url(clean_text(data.get("url")) or fallback_url),
        source=source,
        source_category=category,
        location=location or ("Remote" if data.get("jobLocationType") else "Not stated"),
        hiring_type=hiring or "Not stated",
        address=location if re.search(r"walk[\s.-]?in", description, re.I) and location else "Not stated",
        eligibility=qualifications or "Not stated",
        experience=exp or "Not stated",
        salary=clean_text(data.get("baseSalary")) or "Not stated",
        posted=posted[:10] if posted else "Not stated",
        deadline=deadline[:10] if deadline else "Not stated",
        description=description[:2000],
        specific_listing=True,
    )
    return enrich_from_text(job)


def parse_rss(content: bytes, source: str, category: str = "") -> list[Job]:
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return []
    is_news_feed = any(k in source.lower() for k in ("google news", "bing news"))
    jobs: list[Job] = []
    for item in root.iter():
        tag = item.tag.rsplit("}", 1)[-1].lower()
        if tag not in {"item", "entry"}:
            continue
        values: dict[str, str] = {}
        for child in item:
            key = child.tag.rsplit("}", 1)[-1].lower()
            text = clean_text(child.text)
            if key == "link" and not text:
                text = child.attrib.get("href", "")
            if key == "source" and text:
                values["publisher"] = text
            elif text and key not in values:
                values[key] = text
        title = values.get("title", "").strip()
        link = canonical_url(values.get("link", ""))
        description = values.get("description") or values.get("summary") or ""
        if not title or not link:
            continue
        combined = f"{title} {description}"
        if not ROLE_WORDS.search(combined):
            continue
        if is_news_feed and NEWS_ARTICLE_WORDS.search(title) and not re.search(r"walk[\s.-]?in|off[\s.-]?campus|job mela|recruitment drive", title, re.I):
            continue
        pub_raw = values.get("pubdate") or values.get("published") or values.get("updated") or ""
        pub_d = parse_date(pub_raw)
        job = Job(
            title=title[:220],
            company=values.get("publisher") or "Not stated",
            url=link,
            source=source,
            source_category=category,
            posted=pub_d.isoformat() if pub_d else (pub_raw[:25] or "Not stated"),
            description=description[:2000],
            specific_listing=not is_news_feed,
            is_news_alert=is_news_feed,
        )
        jobs.append(enrich_from_text(job))
    return jobs


def parse_unstop(content: bytes, source: str, max_details: int, category: str = "") -> list[Job]:
    data = json.loads(content.decode("utf-8", errors="replace"))
    rows = data.get("data", {}).get("data", []) if isinstance(data, dict) else []
    jobs: list[Job] = []
    for item in rows[:max_details * 2]:
        title = clean_text(item.get("title"))
        pub_url = item.get("public_url") or ""
        if not title or not pub_url:
            continue
        url = pub_url if pub_url.startswith("http") else f"https://unstop.com/{pub_url.lstrip('/')}"
        org = item.get("organisation") or {}
        company = clean_text(org.get("name")) if isinstance(org, dict) else "Not stated"
        regn = item.get("regnRequirements") or {}
        jd = item.get("jobDetail") or {}
        locs = [clean_text(x) for x in (jd.get("locations") or item.get("locations") or []) if clean_text(x)]
        location = ", ".join(dict.fromkeys(locs)) or ("Remote / Online" if item.get("region") == "online" else "India")
        filters = [clean_text(f.get("name")) for f in (item.get("filters") or []) if isinstance(f, dict)]
        skills = [clean_text(s.get("skill_name") or s.get("name")) for s in (item.get("required_skills") or []) if isinstance(s, dict)]
        min_exp = jd.get("min_experience")
        max_exp = jd.get("max_experience")
        exp = "Fresher / 0 years" if (min_exp in (None, 0) and max_exp in (None, 0, 1)) else f"{min_exp or 0}-{max_exp or ''} years"
        start_d = parse_date(regn.get("start_regn_dt") or item.get("updated_at") or "")
        end_d = parse_date(regn.get("end_regn_dt") or item.get("end_date") or "")
        work_type = clean_text(jd.get("type") or item.get("region") or "").replace("_", " ").title()
        sal = "Not stated"
        if jd.get("show_salary") and (jd.get("min_salary") or jd.get("max_salary")):
            sal = f"INR {jd.get('min_salary') or ''}-{jd.get('max_salary') or ''}".strip("-")
        desc_parts = [clean_text(item.get("details") or "")]
        if skills:
            desc_parts.append(f"Skills: {', '.join(skills[:8])}")
        if filters:
            desc_parts.append(f"Eligible: {', '.join(filters[:6])}")
        job = Job(
            title=title[:220],
            company=company or "Not stated",
            url=canonical_url(url),
            source=source,
            source_category=category,
            location=location[:220],
            hiring_type=f"{work_type} / Hiring Drive".strip(" /"),
            eligibility=", ".join(filters[:6]) or "Freshers / Graduates",
            degree_eligible=True if any(re.search(r"fresher|grad|b\.?tech|b\.?e|eng|degree|undergrad", f, re.I) for f in filters) else None,
            experience=exp,
            salary=sal,
            posted=start_d.isoformat() if start_d else "Not stated",
            deadline=end_d.isoformat() if end_d else "Not stated",
            description=" | ".join(p for p in desc_parts if p)[:2000],
            specific_listing=True,
            is_fresher=any(re.search(r"fresher|grad|student|entry", f, re.I) for f in filters) or bool(FRESHER_WORDS.search(title)),
        )
        jobs.append(enrich_from_text(job))
    return jobs


def parse_amazon(content: bytes, source: str, max_details: int, category: str = "") -> list[Job]:
    data = json.loads(content.decode("utf-8", errors="replace"))
    rows = data.get("jobs", []) if isinstance(data, dict) else []
    jobs: list[Job] = []
    for item in rows:
        title = clean_text(item.get("title"))
        if not title or SENIOR_EXCLUDE_WORDS.search(title):
            continue
        path = item.get("job_path") or ""
        url = f"https://www.amazon.jobs{path}" if path.startswith("/") else path
        posted_d = parse_date(item.get("posted_date") or item.get("updated_time") or "")
        desc = clean_text(f"{item.get('basic_qualifications', '')} {item.get('description_short', '')}")
        job = Job(
            title=title[:220],
            company="Amazon",
            url=canonical_url(url),
            source=source,
            source_category=category,
            location=clean_text(item.get("normalized_location") or item.get("location")) or "India",
            hiring_type="MNC / University / Full-time",
            eligibility=clean_text(item.get("basic_qualifications"))[:350] or "Not stated",
            posted=posted_d.isoformat() if posted_d else "Not stated",
            description=desc[:2000],
            specific_listing=True,
        )
        jobs.append(enrich_from_text(job))
        if len(jobs) >= max_details * 2:
            break
    return jobs


def parse_greenhouse(content: bytes, source: str, max_details: int, category: str = "") -> list[Job]:
    company = source.replace("Jobs API (Greenhouse)", "").strip()
    data = json.loads(content.decode("utf-8", errors="replace"))
    rows = data.get("jobs", []) if isinstance(data, dict) else []
    jobs: list[Job] = []
    for item in rows:
        title = clean_text(item.get("title"))
        loc = clean_text((item.get("location") or {}).get("name")) if isinstance(item.get("location"), dict) else ""
        if not title or SENIOR_EXCLUDE_WORDS.search(title):
            continue
        if loc and not INDIA_LOCATIONS.search(loc):
            continue
        if not (FRESHER_WORDS.search(title) or re.search(r"intern|graduate|trainee|associate|analyst|engineer\s*i\b|sde\s*1\b", title, re.I)):
            continue
        desc = clean_text(item.get("content") or "")
        updated_d = parse_date(item.get("updated_at") or item.get("first_published") or "")
        job = Job(
            title=title[:220],
            company=company or "Not stated",
            url=canonical_url(item.get("absolute_url") or ""),
            source=source,
            source_category=category,
            location=loc or "India",
            hiring_type="MNC / Direct Employer",
            posted=updated_d.isoformat() if updated_d else "Not stated",
            description=desc[:2000],
            specific_listing=True,
        )
        jobs.append(enrich_from_text(job))
        if len(jobs) >= max_details:
            break
    return jobs


def parse_lever(content: bytes, source: str, max_details: int, category: str = "") -> list[Job]:
    company = source.replace("Jobs API (Lever)", "").strip()
    rows = json.loads(content.decode("utf-8", errors="replace"))
    if not isinstance(rows, list):
        return []
    jobs: list[Job] = []
    for item in rows:
        title = clean_text(item.get("text"))
        cats = item.get("categories") or {}
        loc = clean_text(cats.get("location") or "")
        if not title or SENIOR_EXCLUDE_WORDS.search(title):
            continue
        if loc and not INDIA_LOCATIONS.search(loc):
            continue
        desc = clean_text(item.get("descriptionPlain") or item.get("description") or "")
        if not (FRESHER_WORDS.search(title + " " + desc[:400]) or re.search(r"intern|graduate|trainee|associate|sde\s*1", title, re.I)):
            continue
        created_ms = item.get("createdAt")
        posted = datetime.fromtimestamp(created_ms / 1000, tz=timezone.utc).date().isoformat() if isinstance(created_ms, (int, float)) else "Not stated"
        job = Job(
            title=title[:220],
            company=company or "Not stated",
            url=canonical_url(item.get("hostedUrl") or ""),
            source=source,
            source_category=category,
            location=loc or "India",
            hiring_type=clean_text(cats.get("commitment") or "Direct Employer"),
            posted=posted,
            description=desc[:2000],
            specific_listing=True,
        )
        jobs.append(enrich_from_text(job))
        if len(jobs) >= max_details:
            break
    return jobs


def parse_smartrecruiters(content: bytes, source: str, max_details: int, category: str = "") -> list[Job]:
    data = json.loads(content.decode("utf-8", errors="replace"))
    rows = data.get("content", []) if isinstance(data, dict) else []
    jobs: list[Job] = []
    for item in rows:
        title = clean_text(item.get("name"))
        if not title or SENIOR_EXCLUDE_WORDS.search(title):
            continue
        loc_obj = item.get("location") or {}
        loc = ", ".join(p for p in (clean_text(loc_obj.get("city")), clean_text(loc_obj.get("region")), clean_text(loc_obj.get("country"))) if p)
        if loc and not INDIA_LOCATIONS.search(loc) and loc_obj.get("country", "").upper() != "IN":
            continue
        if not (FRESHER_WORDS.search(title) or re.search(r"intern|graduate|trainee|associate|junior|entry", title, re.I)):
            continue
        comp = clean_text((item.get("company") or {}).get("name")) or source.split(" ")[0]
        ref = item.get("ref") or ""
        ident = item.get("company", {}).get("identifier") or ""
        job_id = item.get("id") or ""
        url = f"https://jobs.smartrecruiters.com/{ident}/{job_id}" if ident and job_id else ref
        rel_d = parse_date(item.get("releasedDate") or "")
        job = Job(
            title=title[:220],
            company=comp,
            url=canonical_url(url),
            source=source,
            source_category=category,
            location=loc or "India",
            hiring_type="MNC / Early Career",
            posted=rel_d.isoformat() if rel_d else "Not stated",
            description=clean_text(f"{(item.get('experienceLevel') or {}).get('label', '')} {(item.get('department') or {}).get('label', '')}"),
            specific_listing=True,
        )
        jobs.append(enrich_from_text(job))
        if len(jobs) >= max_details:
            break
    return jobs


def parse_workday(content: bytes, source: str, api_url: str, max_details: int, category: str = "") -> list[Job]:
    data = json.loads(content.decode("utf-8", errors="replace"))
    rows = data.get("jobPostings", []) if isinstance(data, dict) else []
    parsed_api = urllib.parse.urlsplit(api_url)
    base_origin = f"{parsed_api.scheme}://{parsed_api.netloc}"
    site_slug = parsed_api.path.split("/wday/cxs/", 1)[-1].split("/jobs")[0]
    company = source.split(" ")[0]
    jobs: list[Job] = []
    for item in rows:
        title = clean_text(item.get("title"))
        if not title or SENIOR_EXCLUDE_WORDS.search(title):
            continue
        loc = clean_text(item.get("locationsText") or "")
        if loc and not INDIA_LOCATIONS.search(loc):
            continue
        ext_path = item.get("externalPath") or ""
        url = f"{base_origin}/en-US/{site_slug.split('/')[-1]}{ext_path}" if ext_path else api_url
        posted_on = clean_text(item.get("postedOn") or "")
        posted = "Not stated"
        if re.search(r"today", posted_on, re.I):
            posted = date.today().isoformat()
        elif re.search(r"yesterday", posted_on, re.I):
            posted = (date.today() - timedelta(days=1)).isoformat()
        elif m := re.search(r"(\d+)\s+day", posted_on, re.I):
            posted = (date.today() - timedelta(days=int(m.group(1)))).isoformat()
        job = Job(
            title=title[:220],
            company=company,
            url=canonical_url(url),
            source=source,
            source_category=category,
            location=loc or "India",
            hiring_type="MNC / Workday Portal",
            posted=posted,
            description=clean_text(f"{title} | {loc} | {posted_on}"),
            specific_listing=True,
        )
        jobs.append(enrich_from_text(job))
        if len(jobs) >= max_details:
            break
    return jobs


def parse_linkedin_guest(content: bytes, source: str, category: str = "") -> list[Job]:
    text = content.decode("utf-8", errors="replace")
    cards = re.findall(r'<div[^>]*class="[^"]*base-card[^"]*"[^>]*>(.*?)</li>', text, re.S)
    jobs: list[Job] = []
    for card in cards:
        link_m = re.search(r'href="(https://[^"]*linkedin\.com/jobs/view/[^"]+)"', card)
        title_m = re.search(r'base-search-card__title[^>]*>(.*?)</h3>', card, re.S)
        comp_m = re.search(r'base-search-card__subtitle[^>]*>(.*?)</h4>', card, re.S)
        loc_m = re.search(r'job-search-card__location[^>]*>(.*?)</span>', card, re.S)
        date_m = re.search(r'datetime="(\d{4}-\d{2}-\d{2})"', card)
        if not link_m or not title_m:
            continue
        title = clean_text(title_m.group(1))
        if SENIOR_EXCLUDE_WORDS.search(title):
            continue
        job = Job(
            title=title[:220],
            company=clean_text(comp_m.group(1)) if comp_m else "Not stated",
            url=canonical_url(link_m.group(1)),
            source=source,
            source_category=category,
            location=clean_text(loc_m.group(1)) if loc_m else "India",
            hiring_type="LinkedIn Public Listing",
            posted=date_m.group(1) if date_m else "Not stated",
            description=title,
            specific_listing=True,
        )
        jobs.append(enrich_from_text(job))
    return jobs


def _is_bot_or_login_wall(parser: PageParser, raw_text: str) -> str:
    page_title = clean_text(" ".join(parser.title_parts))
    if BOT_TITLE_WORDS.search(page_title):
        return f"Bot/login challenge page ({page_title[:60]})"
    visible_len = len(clean_text(" ".join(parser.text_parts)))
    if len(raw_text) > 5000 and visible_len < 220 and not parser.json_ld:
        return "JS-only shell (no server-rendered job text)"
    return ""


def _pick_candidate_links(parser: PageParser, page_url: str) -> list[tuple[str, str]]:
    host = urllib.parse.urlsplit(page_url).netloc.lower()
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()
    for href, label in parser.links:
        absolute = canonical_url(urllib.parse.urljoin(page_url, href))
        if not absolute or absolute in seen or absolute == canonical_url(page_url):
            continue
        low = absolute.lower()
        if any(part in low for part in ("/login", "/signin", "/signup", "/register", "/privacy", "/terms", "/about", "/contact", "mailto:", "javascript:")):
            continue
        # High-precision patterns for verified server-rendered portals
        is_internshala_job = "internshala.com" in host and "/job/detail/" in low
        is_shine_job = "shine.com" in host and bool(re.search(r"/jobs/[^/]+/[^/]+/\d+", low))
        is_specific_portal_job = is_internshala_job or is_shine_job
        if not is_specific_portal_job:
            if not label or not ROLE_WORDS.search(label):
                continue
            if not re.search(r"/(?:job|jobs|opening|openings|career|careers|position|drive|vacancy|opportunity)/", low):
                continue
            if low.endswith(("/jobs", "/careers", "/career", "/campus-hiring", "/early-careers")):
                continue
        seen.add(absolute)
        candidates.append((absolute, label or "Job listing"))
    return candidates


def parse_html(content: bytes, source: str, page_url: str, max_details: int, category: str = "") -> tuple[list[Job], str]:
    raw_text = content.decode("utf-8", errors="replace")
    parser = PageParser()
    parser.feed(raw_text)
    wall = _is_bot_or_login_wall(parser, raw_text)
    if wall:
        return [], wall

    structured = [job_from_jsonld(data, source, page_url, category) for data in json_ld_objects(parser)]
    if structured:
        return structured[:max_details], ""

    candidates = _pick_candidate_links(parser, page_url)
    jobs: list[Job] = []
    for url, label in candidates[:max_details]:
        try:
            detail, _ = fetch(url, timeout=12, max_bytes=1_500_000)
            detail_text = detail.decode("utf-8", errors="replace")
            detail_parser = PageParser()
            detail_parser.feed(detail_text)
            postings = json_ld_objects(detail_parser)
            if postings:
                jobs.append(job_from_jsonld(postings[0], source, url, category))
            else:
                if _is_bot_or_login_wall(detail_parser, detail_text):
                    continue
                title = clean_text(detail_parser.meta.get("og:title") or " ".join(detail_parser.title_parts) or label)
                desc = clean_text(detail_parser.meta.get("description") or detail_parser.meta.get("og:description"))
                page_text = clean_text(" ".join(detail_parser.text_parts))
                specific = len(label.split()) >= 2 and bool(ROLE_WORDS.search(label))
                job = Job(
                    title=title[:220],
                    url=url,
                    source=source,
                    source_category=category,
                    description=(desc or page_text)[:1800],
                    specific_listing=specific,
                )
                jobs.append(enrich_from_text(job))
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            continue
    return jobs, ""


def load_sources(path: Path) -> list[dict[str, str]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("sources.json must contain a JSON array")
    allowed = {"html", "rss", "unstop", "amazon", "greenhouse", "lever", "smartrecruiters", "workday", "linkedin_guest"}
    sources: list[dict[str, str]] = []
    names: set[str] = set()
    for item in raw:
        if not isinstance(item, dict) or not item.get("name") or not item.get("url"):
            raise ValueError("Each source needs a name and URL")
        kind = str(item.get("type", "html")).lower()
        url = str(item["url"])
        if kind not in allowed or urllib.parse.urlsplit(url).scheme not in {"http", "https"}:
            raise ValueError(f"Invalid source type or URL for {item['name']}: {kind}")
        if item["name"] in names:
            raise ValueError(f"Duplicate source name: {item['name']}")
        names.add(str(item["name"]))
        sources.append({
            "name": str(item["name"]),
            "url": url,
            "type": kind,
            "category": str(item.get("category", "")),
            "alternative": str(item.get("alternative", "")),
        })
    return sources


def fetch_source(source: dict[str, str], max_details: int) -> tuple[list[Job], SourceResult]:
    name, url, kind = source["name"], source["url"], source["type"]
    cat, alt = source.get("category", ""), source.get("alternative", "")
    try:
        if kind == "workday":
            payload = json.dumps({"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "India graduate fresher"}).encode()
            content, content_type = fetch(url, method="POST", data=payload, headers={"Content-Type": "application/json", "Accept": "application/json"})
        else:
            content, content_type = fetch(url)

        wall = ""
        if kind == "rss" or "xml" in content_type or "rss" in content_type or "atom" in content_type:
            jobs = parse_rss(content, name, cat)[:max_details * 2]
        elif kind == "unstop":
            jobs = parse_unstop(content, name, max_details, cat)
        elif kind == "amazon":
            jobs = parse_amazon(content, name, max_details, cat)
        elif kind == "greenhouse":
            jobs = parse_greenhouse(content, name, max_details, cat)
        elif kind == "lever":
            jobs = parse_lever(content, name, max_details, cat)
        elif kind == "smartrecruiters":
            jobs = parse_smartrecruiters(content, name, max_details, cat)
        elif kind == "workday":
            jobs = parse_workday(content, name, url, max_details, cat)
        elif kind == "linkedin_guest":
            jobs = parse_linkedin_guest(content, name, cat)[:max_details * 2]
        else:
            jobs, wall = parse_html(content, name, url, max_details, cat)

        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        for job in jobs:
            job.observed_at = now_iso

        if wall:
            status = "js_only" if "js-only" in wall.lower() else "login_or_bot"
            return [], SourceResult(name, url, kind, status, 0, detail=wall, alternative=alt)
        status = "checked" if jobs else "checked_no_matches"
        return jobs, SourceResult(name, url, kind, status, len(jobs), alternative=alt)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            status = "rate_limited"
        elif exc.code in {401, 403, 451}:
            status = "blocked"
        else:
            status = "failed"
        return [], SourceResult(name, url, kind, status, 0, detail=f"HTTP {exc.code}", alternative=alt)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        return [], SourceResult(name, url, kind, "failed", 0, detail=str(exc)[:200], alternative=alt)


def resolve_ollama_model(base: str, configured: str) -> str:
    try:
        req = urllib.request.Request(base + "/api/tags", headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        installed = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return ""
    if not installed:
        return ""
    if configured and configured.lower() != "auto":
        for name in installed:
            if name == configured or name.split(":")[0] == configured.split(":")[0]:
                return name
    chat_models = [n for n in installed if not EMBED_MODEL_WORDS.search(n)]
    if not chat_models:
        return ""
    for pref in ("qwen2.5", "llama3", "mistral", "gemma"):
        for n in chat_models:
            if pref in n.lower():
                return n
    return chat_models[0]


def ollama_classify(jobs: list[Job]) -> tuple[bool, str, str]:
    if not jobs:
        return False, "No candidates", ""
    base = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    configured = os.getenv("OLLAMA_MODEL", "auto").strip()
    model = resolve_ollama_model(base, configured)
    if not model:
        return False, f"Ollama unavailable or no chat model installed (requested: {configured})", ""
    today = date.today()
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    month_end = (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    ok_batches = 0
    total_batches = 0
    batch_size = int(os.getenv("OLLAMA_BATCH_SIZE", "4"))
    max_items = int(os.getenv("OLLAMA_MAX_ITEMS", "20"))
    last_err = ""
    for offset in range(0, min(len(jobs), max_items), batch_size):
        total_batches += 1
        batch = jobs[offset:offset + batch_size]
        payload_jobs = [
            {
                "id": job.key[:10],
                "title": job.title[:120],
                "company": job.company[:60],
                "location": job.location[:60],
                "posted": job.posted,
                "deadline": job.deadline,
                "salary": job.salary[:40],
                "info": job.description[:240],
            }
            for job in batch
        ]
        prompt = (
            f"Today is {today.isoformat()} (this month: {month_start.isoformat()} to {month_end.isoformat()}). "
            "Classify these job listings for B.Tech / Bachelor's degree FRESHERS (0-2 yrs) in India. "
            "Return ONLY JSON: {\"jobs\":[{\"id\":str,\"is_fresher\":bool,\"is_active_hiring\":bool,\"degree_eligible\":bool|null,"
            "\"hiring_type\":str,\"address\":str,\"eligibility\":str,\"salary\":str,\"event_date\":str,\"fit_note\":str}]}. "
            "Never invent venues/salaries; use \"Not stated\" if absent.\nData:\n"
            + json.dumps(payload_jobs, ensure_ascii=False)
        )
        body = json.dumps({
            "model": model,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.1, "num_predict": 650},
            "messages": [{"role": "user", "content": prompt}],
        }).encode("utf-8")
        try:
            req = urllib.request.Request(base + "/api/chat", data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=180) as response:
                result = json.loads(response.read().decode("utf-8"))
            parsed = json.loads(result.get("message", {}).get("content", "{}"))
            items = parsed if isinstance(parsed, list) else parsed.get("jobs", parsed.get("results", []))
            by_id = {str(item.get("id")): item for item in items if isinstance(item, dict)}
            matched: set[str] = set()
            for job in batch:
                item = by_id.get(job.key[:10])
                if not item:
                    continue
                if isinstance(item.get("is_fresher"), bool):
                    job.is_fresher = item["is_fresher"]
                    matched.add(job.key)
                if isinstance(item.get("is_active_hiring"), bool):
                    job.is_active_hiring = item["is_active_hiring"]
                if isinstance(item.get("degree_eligible"), bool):
                    job.degree_eligible = item["degree_eligible"]
                note = clean_text(item.get("fit_note"))
                if note:
                    job.fit_note = note[:200]
                for field_name in ("hiring_type", "address", "eligibility", "salary", "event_date"):
                    val = clean_text(item.get(field_name))
                    if val and val.lower() not in {"not stated", "null", "none", "n/a"} and getattr(job, field_name) in {"", "Not stated"}:
                        setattr(job, field_name, val[:300])
            fallback_classify([j for j in batch if j.key not in matched])
            ok_batches += 1
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
            last_err = str(exc)[:120]
            fallback_classify(batch)

    if len(jobs) > max_items:
        fallback_classify(jobs[max_items:])

    if ok_batches == 0:
        return False, f"Ollama fallback ({model}): {last_err or 'no valid JSON'}", ""

    summary_text = ""
    try:
        top_titles = [f"{j.company}: {j.title}" for j in jobs if j.is_fresher and j.is_active_hiring and is_tech_role(j)][:4]
        top_titles += [f"{j.company}: {j.title}" for j in jobs if j.is_fresher and j.is_active_hiring and not is_tech_role(j)][:3]
        if top_titles:
            sp = (
                f"Write exactly 2 natural English sentences (NO bullet points, NO dashes, NO colon lists) summarizing today's ({today.strftime('%d %b %Y')}) "
                f"fresher hiring highlights in India for B.Tech and degree graduates. Key roles: {'; '.join(top_titles)}."
            )
            sbody = json.dumps({"model": model, "stream": False, "options": {"temperature": 0.3, "num_predict": 140}, "messages": [{"role": "user", "content": sp}]}).encode()
            sreq = urllib.request.Request(base + "/api/chat", data=sbody, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(sreq, timeout=60) as sresp:
                summary_text = clean_text(json.loads(sresp.read().decode("utf-8")).get("message", {}).get("content", ""))[:500]
    except Exception:
        summary_text = ""
    return True, f"Ollama model: {model} ({ok_batches}/{total_batches} batch(es))", summary_text


def _looks_like_keyword_dump(text: str) -> bool:
    if not text or len(text) < 40:
        return True
    if text.count(" - ") >= 3 or text.count("\n-") >= 2 or text.count("•") >= 2:
        return True
    if text.count(":") >= 4:
        return True
    return False


def build_executive_summary(jobs: list[Job], raw_llm_summary: str = "", today: date | None = None) -> str:
    today = today or date.today()
    cleaned = clean_text(raw_llm_summary)
    if cleaned and not _looks_like_keyword_dump(cleaned):
        return cleaned[:520]
    if not jobs:
        return f"No active fresher openings matched on {today.strftime('%d %b %Y')}. Check blocked_sources.md for login-gated portals to review manually."
    tech = [j for j in jobs if is_tech_role(j)]
    nontech = [j for j in jobs if not is_tech_role(j)]
    hyd = [j for j in jobs if job_section(j) == "Hyderabad Walk-ins"]
    remote = [j for j in jobs if job_section(j) == "Virtual / Remote"]
    mnc_names = list(dict.fromkeys(
        j.company for j in (tech + jobs)
        if j.company and j.company.lower() != "not stated" and len(j.company) <= 32
    ))[:5]
    parts = [
        f"Today's digest ({today.strftime('%d %b %Y')}) brings {len(jobs)} active fresher opportunities — "
        f"{len(tech)} IT / Software roles listed first and {len(nontech)} Non-Tech roles second (sales excluded)."
    ]
    if hyd:
        parts.append(f"There are {len(hyd)} Hyderabad walk-in / local listings and {len(remote)} remote/virtual openings currently active.")
    if mnc_names:
        parts.append(f"Notable employers hiring right now include {', '.join(mnc_names)}.")
    parts.append("Prioritize roles with upcoming walk-in dates or deadlines and verify venue details on each official link before travelling.")
    return " ".join(parts)


def fallback_classify(jobs: list[Job]) -> None:
    for job in jobs:
        enrich_from_text(job)
        text = f"{job.title} {job.description} {job.eligibility} {job.experience}"
        if SENIOR_EXCLUDE_WORDS.search(job.title):
            job.is_fresher = False
            job.is_active_hiring = False
            job.fit_note = "Excluded (senior/experienced role title)"
            continue
        job.is_fresher = job.is_fresher or bool(FRESHER_WORDS.search(text)) or (
            job.specific_listing and bool(re.search(r"intern|trainee|graduate|associate|fresher|walk[\s.-]?in", job.title, re.I))
        )
        quals = f"{job.eligibility} {job.description}".lower()
        has_degree = bool(DEGREE_WORDS.search(quals))
        non_degree_only = bool(re.search(r"\b(iti|diploma|10th|12th|high school)\b", quals)) and not has_degree
        if job.degree_eligible is None:
            job.degree_eligible = False if non_degree_only else True if has_degree else None
        in_window = is_in_current_hiring_window(job)
        has_hiring_signal = bool(ACTIVE_HIRING_WORDS.search(text)) or job.specific_listing
        job.is_active_hiring = bool(job.is_fresher and has_hiring_signal and in_window)
        if job.fit_note in {"", "Needs review"}:
            if job.is_fresher and job.is_active_hiring:
                job.fit_note = "Fresher / degree-friendly opening in current window"
            elif job.is_fresher:
                job.fit_note = "Fresher wording matched; verify date/eligibility on employer page"
            else:
                job.fit_note = "Fresher fit not confirmed"


def is_current(job: Job, today: date | None = None) -> bool:
    today = today or date.today()
    if EXPIRED_WORDS.search(f"{job.title} {job.description}"):
        return False
    deadline = parse_date(job.deadline)
    event_date = parse_date(job.event_date)
    if deadline and deadline < today:
        return False
    if event_date and event_date < today:
        return False
    return bool(canonical_url(job.url))


def is_in_current_hiring_window(job: Job, today: date | None = None) -> bool:
    today = today or date.today()
    month_start = today.replace(day=1)
    week_start = today - timedelta(days=today.weekday())
    period_start = min(week_start, month_start)
    month_end = (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    event_date = parse_date(job.event_date)
    deadline = parse_date(job.deadline)
    posted = parse_date(job.posted)
    if event_date:
        return today <= event_date <= month_end
    if deadline:
        # Allow active deadlines open today through end of next month (e.g. Dec 20 -> Jan 3!)
        if deadline >= today:
            return deadline <= (month_end + timedelta(days=35))
        return False
    if posted:
        return period_start <= posted <= today
    # Portal job postings from verified structured boards without a printed date: keep only specific listings
    return bool(job.specific_listing and job.posted in {"", "Not stated"})


def job_section(job: Job) -> str:
    text = f"{job.title} {job.company} {job.hiring_type} {job.location} {job.address} {job.description}".lower()
    if job.is_news_alert:
        return "Hiring News & Alerts"
    is_walkin = bool(re.search(r"walk[\s.-]?in|job mela", text))
    is_hyd = bool(HYD_AREAS.search(text))
    if is_walkin and is_hyd:
        return "Hyderabad Walk-ins"
    if re.search(r"virtual|remote|work from home|\bwfh\b", text):
        return "Virtual / Remote"
    if re.search(r"campus|off[\s.-]?campus|graduate program|hiring drive|unstop", text) or job.source_category == "campus":
        return "Campus & Off-Campus Drives"
    if job.source_category == "mnc" or any(
        c in text for c in ("hcltech", "tcs", "infosys", "capgemini", "cognizant", "persistent", "coforge", "optum", "sanofi", "ltimindtree", "tech mahindra", "wipro", "amazon", "bosch", "zscaler", "razorpay", "salesforce", "nvidia", "micron", "groww", "cred")
    ):
        return "MNC & Tech Roles"
    if is_hyd:
        return "Hyderabad Walk-ins"
    return "Campus & Off-Campus Drives"


def is_tech_role(job: Job) -> bool:
    if re.search(r"\bnon[\s-]?tech(?:nical)?\b|\bnon[\s-]?it\b", f"{job.title} {job.hiring_type}", re.I):
        return False
    if TECH_ROLE_WORDS.search(job.title):
        return True
    # Check description only for clear IT/software phrases if title is generic (e.g. "Fresher Graduate")
    return bool(re.search(r"\b(software developer|software engineer|web developer|java developer|python developer|full[\s-]?stack|backend developer|frontend developer|qa engineer|automation testing|data engineer|devops engineer|cloud engineer|technical support|it support)\b", job.description[:500], re.I))


def job_track(job: Job) -> str:
    return "IT / Software" if is_tech_role(job) else "Non-Tech / Non-IT"


def priority_key(job: Job) -> tuple[int, int, int, str]:
    order = {
        "Hyderabad Walk-ins": 0,
        "Campus & Off-Campus Drives": 1,
        "MNC & Tech Roles": 2,
        "Virtual / Remote": 3,
        "Hiring News & Alerts": 4,
    }
    tech_rank = 0 if is_tech_role(job) else 1
    posted = parse_date(job.posted)
    return order.get(job_section(job), 5), tech_rank, -(posted.toordinal() if posted else 0), job.title.lower()


def db_connect(path: Path = DATABASE) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE IF NOT EXISTS first_seen (job_key TEXT PRIMARY KEY, first_seen TEXT NOT NULL)")
    connection.execute("CREATE TABLE IF NOT EXISTS sent_days (run_date TEXT NOT NULL, sent_at TEXT NOT NULL, recipient TEXT NOT NULL, PRIMARY KEY (run_date, recipient))")
    return connection


def save_to_mongo(jobs: list[Job], statuses: list[SourceResult], summary: str) -> tuple[bool, str]:
    if os.getenv("DISABLE_MONGO", "").lower() in {"1", "true", "yes"}:
        return False, "MongoDB disabled"
    uri = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017").strip()
    db_name = os.getenv("MONGO_DB", "job_assistant").strip()
    try:
        from pymongo import MongoClient, UpdateOne
        client = MongoClient(uri, serverSelectionTimeoutMS=2500)
        client.admin.command("ping")
        db = client[db_name]
        if jobs:
            ops = []
            for job in jobs:
                doc = asdict(job)
                doc["_id"] = job.key
                doc["section"] = job_section(job)
                doc["track"] = job_track(job)
                doc["run_date"] = date.today().isoformat()
                ops.append(UpdateOne({"_id": job.key}, {"$set": doc}, upsert=True))
            db.jobs.bulk_write(ops, ordered=False)
        db.runs.insert_one({
            "run_date": date.today().isoformat(),
            "ran_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "jobs_count": len(jobs),
            "llm_summary": summary,
            "sources": [asdict(s) for s in statuses],
        })
        client.close()
        return True, f"MongoDB saved {len(jobs)} job(s) to {db_name}.jobs"
    except Exception as exc:
        return False, f"MongoDB skipped ({str(exc)[:100]})"


def filter_new_jobs(jobs: list[Job], connection: sqlite3.Connection, include_seen: bool) -> list[Job]:
    fresh: list[Job] = []
    for job in jobs:
        row = connection.execute("SELECT 1 FROM first_seen WHERE job_key = ?", (job.key,)).fetchone()
        if include_seen or not row:
            fresh.append(job)
    return fresh


def record_seen(jobs: list[Job], connection: sqlite3.Connection) -> None:
    today = date.today().isoformat()
    connection.executemany(
        "INSERT OR IGNORE INTO first_seen(job_key, first_seen) VALUES (?, ?)",
        [(job.key, today) for job in jobs],
    )
    connection.commit()


def write_blocked_report(statuses: list[SourceResult], output_paths: list[Path]) -> list[SourceResult]:
    issues = [s for s in statuses if s.status in {"blocked", "login_or_bot", "js_only", "rate_limited", "failed"}]
    now_str = datetime.now().astimezone().strftime("%A, %d %B %Y %H:%M %Z")
    lines = [
        "# Blocked / Login-Gated / Unreadable Job Sources",
        "",
        f"Last updated: **{now_str}**",
        "",
        f"Out of **{len(statuses)}** configured sources, **{len(issues)}** could not be read automatically without login credentials, browser JS execution, or bypassing anti-bot protections.",
        "",
        "> **Policy Note:** This agent never creates fake/temporary accounts or bypasses logins, CAPTCHAs, or rate limits. For sites below, enable their official email job alerts or open the direct links manually in your browser.",
        "",
        "| Source | Status | Reason | Direct Link (Manual Check) | Recommended Alternative |",
        "| --- | --- | --- | --- | --- |",
    ]
    for s in issues:
        alt = s.alternative or "Enable email alerts or check manually in browser"
        reason = (s.detail or s.status).replace("|", "/")
        lines.append(f"| {s.name} | `{s.status}` | {reason} | [Open]({s.url}) | {alt} |")
    if not issues:
        lines.append("| (None) | `ok` | All configured sources responded cleanly | - | - |")
    content = "\n".join(lines) + "\n"
    for path in output_paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return issues


def _safe_link(url: str) -> str:
    canonical = canonical_url(url)
    return html.escape(canonical, quote=True) if canonical else "#"


def render_digest(
    jobs: list[Job],
    statuses: list[SourceResult],
    llm_summary: str = "",
    generated: datetime | None = None,
    sample: bool = False,
) -> tuple[str, str]:
    generated = generated or datetime.now().astimezone()
    date_label = generated.strftime("%A, %d %B %Y")
    section_order = [
        ("Hyderabad Walk-ins", "#b45309", "#fef3c7"),
        ("Campus & Off-Campus Drives", "#155e63", "#e6f4f1"),
        ("MNC & Tech Roles", "#1d4ed8", "#eff6ff"),
        ("Virtual / Remote", "#6d28d9", "#f5f3ff"),
        ("Hiring News & Alerts", "#475569", "#f1f5f9"),
    ]
    grouped: dict[str, list[Job]] = {name: [] for name, _, _ in section_order}
    for job in jobs:
        grouped.setdefault(job_section(job), []).append(job)

    ok_count = sum(1 for s in statuses if s.status in {"checked", "checked_no_matches"})
    blocked_count = sum(1 for s in statuses if s.status in {"blocked", "login_or_bot", "js_only", "rate_limited"})
    failed_count = sum(1 for s in statuses if s.status == "failed")
    tech_count = sum(1 for j in jobs if is_tech_role(j))
    nontech_count = len(jobs) - tech_count

    stats_html = (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 18px;border-collapse:separate;border-spacing:6px 0">'
        '<tr>'
        f'<td style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:10px;text-align:center"><div style="font-size:20px;font-weight:bold;color:#1d4ed8">{tech_count}</div><div style="font-size:11px;color:#475569">IT / Software</div></td>'
        f'<td style="background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;padding:10px;text-align:center"><div style="font-size:20px;font-weight:bold;color:#334155">{nontech_count}</div><div style="font-size:11px;color:#475569">Non-Tech</div></td>'
        f'<td style="background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:10px;text-align:center"><div style="font-size:20px;font-weight:bold;color:#b45309">{len(grouped.get("Hyderabad Walk-ins", []))}</div><div style="font-size:11px;color:#475569">Hyd Walk-ins</div></td>'
        f'<td style="background:#f0fdfa;border:1px solid #ccebe4;border-radius:8px;padding:10px;text-align:center"><div style="font-size:20px;font-weight:bold;color:#115e59">{len(jobs)}</div><div style="font-size:11px;color:#475569">Total (No Sales)</div></td>'
        '</tr></table>'
    )

    sections_html: list[str] = []
    plain_lines: list[str] = [f"Freshers Hiring Digest - {date_label}", f"IT / Software: {tech_count} | Non-Tech: {nontech_count} (Sales excluded)", "=" * 50]
    if llm_summary:
        plain_lines.extend(["", f"AI Highlights: {llm_summary}"])

    if jobs:
        for sec_name, accent, tint in section_order:
            items = grouped.get(sec_name, [])
            if not items:
                continue
            items.sort(key=priority_key)
            sections_html.append(
                f'<div style="margin:22px 0 8px;padding:8px 12px;background:{tint};border-left:4px solid {accent};border-radius:4px;'
                f'font-size:14px;font-weight:bold;color:{accent}">{html.escape(sec_name)} ({len(items)})</div>'
            )
            plain_lines.extend(["", f"## {sec_name} ({len(items)})"])
            last_track: str | None = None
            has_both = any(is_tech_role(x) for x in items) and any(not is_tech_role(x) for x in items)
            for job in items:
                track = job_track(job)
                if has_both and track != last_track:
                    last_track = track
                    sub_color = "#1d4ed8" if track == "IT / Software" else "#475569"
                    sections_html.append(
                        f'<div style="margin:10px 0 4px;font-size:11px;font-weight:700;text-transform:uppercase;color:{sub_color}">{html.escape(track)}</div>'
                    )
                    plain_lines.append(f"  -- {track} --")
                t_cls = "bt" if track == "IT / Software" else "bn"
                t_lbl = "IT / Software" if track == "IT / Software" else "Non-Tech"
                d_badge = ' <span class="bd">Degree OK</span>' if job.degree_eligible is True else ""
                bits = [
                    f"{k}: {v}"
                    for k, v in (
                        ("Type", job.hiring_type),
                        ("Loc", job.location),
                        ("Venue", job.address),
                        ("Elig", job.eligibility[:90] if job.eligibility else ""),
                        ("Exp", job.experience),
                        ("CTC", job.salary),
                        ("Posted", job.posted),
                        ("Drive", job.event_date),
                        ("Apply by", job.deadline),
                    )
                    if v and v != "Not stated"
                ]
                meta_line = " · ".join(html.escape(b) for b in bits)
                sections_html.append(
                    f'<div class="c"><div class="t">{html.escape(job.title)}</div>'
                    f'<div class="co"><b>{html.escape(job.company)}</b> · {html.escape(job.source)} '
                    f'<span class="{t_cls}">{t_lbl}</span>{d_badge}</div>'
                    f'<div class="m">{meta_line}</div>'
                    f'<a class="a" style="background:{accent}" href="{_safe_link(job.url)}">View / Apply →</a></div>'
                )
                plain_lines.append(
                    f"- [{track}] {job.title} | {job.company} | {job.location} | {job.hiring_type}\n"
                    f"  Venue: {job.address} | Salary: {job.salary} | Eligibility: {job.eligibility}\n"
                    f"  Posted: {job.posted} | Event: {job.event_date} | Apply by: {job.deadline}\n"
                    f"  Link: {job.url}"
                )
        body_inner = "".join(sections_html)
    else:
        body_inner = '<p style="padding:14px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;color:#475569">No active fresher openings matched this run. Check blocked_sources.md for login-gated portals.</p>'
        plain_lines.append("\nNo active fresher openings matched this run.")

    summary_box = (
        f'<div class="sm"><b>AI Daily Summary:</b> {html.escape(llm_summary)}</div>'
        if llm_summary
        else ""
    )
    heading = "Freshers Hiring Digest — SAMPLE PREVIEW" if sample else f'Freshers Hiring Digest · {generated.strftime("%d %b %Y")}'
    sub = "Fictional sample data only" if sample else f"IT / Software first · Non-Tech second (No Sales) · {date_label}"
    source_line = f"Sources: {len(statuses)} total · {ok_count} readable · {blocked_count} login/bot/JS-gated (see blocked_sources.md) · {failed_count} failed"

    html_body = (
        '<!doctype html><html><head><meta charset="utf-8"><style>'
        'body{margin:0;background:#f1f5f9;font-family:Segoe UI,Arial,sans-serif;color:#0f172a}'
        '.w{max-width:700px;margin:14px auto;background:#fff;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden}'
        '.hd{padding:20px 22px;background:#0f4c5c;color:#fff}'
        '.bdg{font-size:11px;text-transform:uppercase;letter-spacing:1px;color:#99f6e4}'
        '.bd-in{padding:16px 22px}'
        '.sm{margin:0 0 14px;padding:11px 13px;background:#f0f9ff;border:1px solid #bae6fd;border-radius:8px;font-size:13px;color:#0c4a6e;line-height:1.45}'
        '.c{margin:0 0 8px;padding:10px 12px;border:1px solid #e2e8f0;border-radius:7px;background:#fff}'
        '.t{font-size:14px;font-weight:700;color:#0f172a;margin:0 0 2px}'
        '.co{font-size:12px;color:#334155;margin:0 0 4px}'
        '.m{font-size:11.5px;color:#475569;line-height:1.4;margin:0 0 6px}'
        '.bt,.bn,.bd{display:inline-block;padding:1px 6px;border-radius:9px;font-size:10px;font-weight:600}'
        '.bt{background:#dbeafe;color:#1e40af}.bn{background:#f1f5f9;color:#334155}.bd{background:#dcfce7;color:#166534}'
        '.a{display:inline-block;padding:5px 11px;color:#fff;text-decoration:none;border-radius:4px;font-size:11px;font-weight:600}'
        '.ft{margin-top:16px;padding-top:12px;border-top:1px solid #e2e8f0;font-size:11px;color:#64748b}'
        '.sig{margin-top:12px;padding:11px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:7px;text-align:center;font-size:12px;color:#334155}'
        '</style></head><body><div class="w"><div class="hd">'
        '<div class="bdg">Daily Local Job Assistant · With <span style="color:#fda4af">&#10084;&#65039;</span> by Sreekanth</div>'
        f'<h1 style="margin:5px 0 3px;font-size:21px">{html.escape(heading)}</h1>'
        f'<div style="font-size:12px;color:#e0f2fe">{html.escape(sub)}</div></div>'
        + ('<div style="padding:8px 22px;background:#fef3c7;color:#92400e;font-size:12px;font-weight:bold">SAMPLE ONLY — fictional listings.</div>' if sample else '')
        + f'<div class="bd-in">{stats_html}{summary_box}{body_inner}'
        f'<div class="ft"><b>{html.escape(source_line)}</b><br>'
        'Always verify venue address, timings, and eligibility on the official employer link before travelling or applying.</div>'
        '<div class="sig">With <span style="color:#e11d48;font-size:14px">&#10084;&#65039;</span> by <b>Sreekanth</b></div>'
        '</div></div></body></html>'
    )
    plain_lines.extend(["", source_line, "", "With ❤️ by Sreekanth"])
    return html_body, "\n".join(plain_lines)


def create_sample_preview(output_dir: Path = OUTPUT_DIR) -> Path:
    today = date.today()
    jobs = [
        Job(
            title="SAMPLE ONLY - Graduate Engineer Walk-in", company="Example Systems (fictional)",
            url="https://example.com/sample-hyderabad", source="Sample Careers", location="Hyderabad, Telangana",
            hiring_type="Walk-in Drive", address="HITEC City, Hyderabad (sample venue)",
            eligibility="B.Tech / Any Degree", degree_eligible=True, experience="0-1 years",
            salary="INR 3.5-4.5 LPA", posted=today.isoformat(), event_date=(today + timedelta(days=1)).isoformat(),
            deadline=(today + timedelta(days=3)).isoformat(), description="Hyderabad walk-in for fresh graduates.",
            fit_note="Strong fresher fit (sample)", specific_listing=True,
        ),
        Job(
            title="SAMPLE ONLY - Graduate Trainee Off-campus", company="Example MNC (fictional)",
            url="https://example.com/sample-campus", source="Sample MNC Careers", location="Bengaluru / Chennai / Pan India",
            hiring_type="Off-campus Drive", eligibility="Any Bachelor's Degree", degree_eligible=True,
            experience="0-1 years", salary="INR 4.0 LPA", posted=today.isoformat(),
            deadline=(today + timedelta(days=5)).isoformat(), description="Graduate off-campus drive.",
            fit_note="Pan-India campus drive (sample)", specific_listing=True,
        ),
    ]
    statuses = [SourceResult("Example source (sample)", "https://example.com", "rss", "checked", len(jobs))]
    html_body, _ = render_digest(jobs, statuses, llm_summary="Sample preview showing Hyderabad walk-in and Pan-India off-campus sections.", sample=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "sample-email-preview.html"
    output_path.write_text(html_body, encoding="utf-8")
    return output_path


def send_email(subject: str, html_body: str, plain_body: str) -> None:
    host = os.getenv("SMTP_HOST", "").strip()
    recipient = os.getenv("MAIL_TO", "").strip()
    sender = os.getenv("MAIL_FROM", os.getenv("SMTP_USER", "")).strip()
    if not host or not recipient or not sender or host == "smtp.example.com":
        raise RuntimeError("Configure a real SMTP_HOST (e.g. smtp.gmail.com), MAIL_TO, MAIL_FROM, SMTP_USER, and SMTP_PASSWORD (App Password) in .env before using --send")
    port = int(os.getenv("SMTP_PORT", "587"))
    username = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    recipients = [r.strip() for r in recipient.split(",") if r.strip()]
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    message.set_content(plain_body)
    message.add_alternative(html_body, subtype="html")
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=context, timeout=30) as server:
            if username:
                server.login(username, password)
            server.send_message(message, to_addrs=recipients)
    else:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            if username:
                server.login(username, password)
            server.send_message(message, to_addrs=recipients)


def build_web_search_queries(today: date | None = None) -> list[tuple[str, str]]:
    today = today or date.today()
    month_year = today.strftime("%B %Y")
    return [
        ("walkin_hyd", f"today walk-in interview Hyderabad freshers {month_year}"),
        ("walkin_hyd", f"site:naukri.com freshers walk-in Hyderabad {month_year}"),
        ("walkin_hyd", f"site:naukri.com walk-in jobs Hyderabad {today.strftime('%b %Y')}"),
        ("walkin_hyd", f"site:glassdoor.co.in Hyderabad walk-in freshers {today.year}"),
        ("campus", f"B.Tech graduate fresher off campus drive {month_year} Hyderabad Bangalore Chennai"),
        ("mnc", f"HCLTech TCS Infosys Capgemini Cognizant Wipro fresher hiring {month_year}"),
        ("mnc", f"Persistent Coforge LTIMindtree Optum Sanofi Tech Mahindra fresher hiring {month_year}"),
        ("walkin_hyd", f"site:linkedin.com/jobs fresher walk-in Hyderabad {month_year}"),
    ]


def _guess_company_from_title(title: str) -> str:
    # e.g. "Data Marshall - AR Caller (Fresher)" or "Walk-in at Axis Bank"
    parts = re.split(r"\s[-–|:]\s", title, maxsplit=1)
    if len(parts) == 2 and 2 <= len(parts[0].strip()) <= 45 and not re.search(r"walk[\s-]?in|fresher|job|hiring|drive", parts[0], re.I):
        return parts[0].strip()
    m = re.search(r"\b(?:at|by|@)\s+([A-Z][A-Za-z0-9&.,\s]{2,35})", title)
    if m:
        return m.group(1).strip(" ,.-")
    return "Not stated"


def _jobs_from_search_items(items: list[dict[str, str]], source_label: str, category: str) -> list[Job]:
    now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
    jobs: list[Job] = []
    for item in items:
        title = clean_text(item.get("title", ""))
        url = canonical_url(item.get("url", ""))
        snippet = clean_text(item.get("snippet", ""))
        date_str = clean_text(item.get("date", ""))
        if not title or not url:
            continue
        combined = f"{title} {snippet}"
        if not ROLE_WORDS.search(combined):
            continue
        if SENIOR_EXCLUDE_WORDS.search(title) or SALES_EXCLUDE_WORDS.search(title):
            continue
        posted_d = parse_date(date_str) or parse_date(snippet)
        job = Job(
            title=title[:220],
            company=clean_text(item.get("company")) or _guess_company_from_title(title),
            url=url,
            source=source_label,
            source_category=category,
            posted=posted_d.isoformat() if posted_d else date.today().isoformat(),
            description=snippet[:2000],
            specific_listing=True,
            is_fresher=bool(FRESHER_WORDS.search(combined) or re.search(r"walk[\s.-]?in|fresher|graduate|b\.?tech|b\.?com", combined, re.I)),
            observed_at=now_iso,
        )
        jobs.append(enrich_from_text(job))
    return jobs


def fetch_serper(query: str, api_key: str) -> list[dict[str, str]]:
    payload = json.dumps({"q": query, "gl": "in", "hl": "en", "num": 10, "tbs": "qdr:m"}).encode("utf-8")
    raw, _ = fetch(
        "https://google.serper.dev/search",
        method="POST",
        data=payload,
        headers={"X-API-KEY": api_key, "Content-Type": "application/json", "Accept": "application/json"},
    )
    data = json.loads(raw.decode("utf-8", errors="replace"))
    return [
        {"title": r.get("title", ""), "url": r.get("link", ""), "snippet": r.get("snippet", ""), "date": r.get("date", "")}
        for r in data.get("organic", [])
    ]


def fetch_tavily(query: str, api_key: str) -> list[dict[str, str]]:
    payload = json.dumps({"api_key": api_key, "query": query, "search_depth": "basic", "max_results": 8, "days": 30}).encode("utf-8")
    raw, _ = fetch(
        "https://api.tavily.com/search",
        method="POST",
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    data = json.loads(raw.decode("utf-8", errors="replace"))
    return [
        {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", ""), "date": r.get("published_date", "")}
        for r in data.get("results", [])
    ]


def fetch_google_cse(query: str, api_key: str, cx: str) -> list[dict[str, str]]:
    params = urllib.parse.urlencode({"key": api_key, "cx": cx, "q": query, "gl": "in", "num": 10, "dateRestrict": "m1"})
    raw, _ = fetch(f"https://www.googleapis.com/customsearch/v1?{params}", headers={"Accept": "application/json"})
    data = json.loads(raw.decode("utf-8", errors="replace"))
    return [
        {"title": r.get("title", ""), "url": r.get("link", ""), "snippet": r.get("snippet", ""), "date": ""}
        for r in data.get("items", [])
    ]


def fetch_gemini_grounded(api_key: str, today: date) -> tuple[list[Job], SourceResult]:
    model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(api_key)}"
    prompt = (
        f"Today is {today.strftime('%A, %B %d, %Y')}. Search Google for active and upcoming fresher walk-in drives in Hyderabad "
        "and pan-India B.Tech/degree off-campus hiring drives (excluding sales roles). "
        "Return ONLY a JSON array of objects: "
        "[{\"title\":str,\"company\":str,\"url\":str,\"location\":str,\"hiring_type\":str,\"address\":str,"
        "\"eligibility\":str,\"salary\":str,\"event_date\":str,\"deadline\":str,\"snippet\":str}]. "
        "Only include real verified openings from search results; use \"Not stated\" if a field is missing."
    )
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.1},
    }).encode("utf-8")
    try:
        raw, _ = fetch(url, timeout=45, method="POST", data=payload, headers={"Content-Type": "application/json", "Accept": "application/json"})
        data = json.loads(raw.decode("utf-8", errors="replace"))
        cand = (data.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
        m = re.search(r"\[.*\]", text, re.S)
        rows = json.loads(m.group(0)) if m else []
        # Attach grounding source URLs if individual item lacks URL
        grounding_urls = [
            c.get("web", {}).get("uri", "")
            for c in cand.get("groundingMetadata", {}).get("groundingChunks", [])
            if c.get("web", {}).get("uri")
        ]
        fallback_url = grounding_urls[0] if grounding_urls else "https://www.naukri.com/freshers-walkins-jobs-in-hyderabad-secunderabad"
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        jobs: list[Job] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            title = clean_text(r.get("title"))
            if not title or SENIOR_EXCLUDE_WORDS.search(title) or SALES_EXCLUDE_WORDS.search(title):
                continue
            job = Job(
                title=title[:220],
                company=clean_text(r.get("company")) or "Not stated",
                url=canonical_url(clean_text(r.get("url")) or fallback_url),
                source="Google Gemini Search Grounding",
                source_category="walkin_hyd" if HYD_AREAS.search(f"{title} {r.get('location', '')}") else "campus",
                location=clean_text(r.get("location")) or "Hyderabad, Telangana",
                hiring_type=clean_text(r.get("hiring_type")) or "Walk-in Drive",
                address=clean_text(r.get("address")) or "Not stated",
                eligibility=clean_text(r.get("eligibility")) or "Not stated",
                salary=clean_text(r.get("salary")) or "Not stated",
                posted=today.isoformat(),
                event_date=clean_text(r.get("event_date")) or "Not stated",
                deadline=clean_text(r.get("deadline")) or "Not stated",
                description=clean_text(r.get("snippet"))[:2000],
                specific_listing=True,
                is_fresher=True,
                observed_at=now_iso,
            )
            jobs.append(enrich_from_text(job))
        return jobs, SourceResult("Google Gemini Search Grounding", "https://ai.google.dev/", "web_search", "checked" if jobs else "checked_no_matches", len(jobs))
    except Exception as exc:
        return [], SourceResult("Google Gemini Search Grounding", "https://ai.google.dev/", "web_search", "failed", 0, detail=str(exc)[:180])


def fetch_ddg_lite(query: str) -> list[dict[str, str]]:
    data = urllib.parse.urlencode({"q": query, "kl": "in-en"}).encode("utf-8")
    raw, _ = fetch(
        "https://lite.duckduckgo.com/lite/",
        method="POST",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Referer": "https://lite.duckduckgo.com/"},
    )
    txt = raw.decode("utf-8", errors="replace")
    links = re.findall(r"class='result-link'[^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>", txt, re.S)
    if not links:
        links = re.findall(r'class="result-link"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', txt, re.S)
    snippets = re.findall(r"class=['\"]result-snippet['\"][^>]*>(.*?)</td>", txt, re.S)
    items: list[dict[str, str]] = []
    for i, (href, t) in enumerate(links[:10]):
        url = html.unescape(href)
        m = re.search(r"uddg=([^&]+)", url)
        if m:
            url = urllib.parse.unquote(m.group(1))
        snip = clean_text(snippets[i]) if i < len(snippets) else ""
        items.append({"title": clean_text(t), "url": url, "snippet": snip, "date": ""})
    return items


def fetch_web_search_jobs(today: date | None = None) -> tuple[list[Job], list[SourceResult]]:
    today = today or date.today()
    serper_key = os.getenv("SERPER_API_KEY", "").strip()
    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    cse_key = os.getenv("GOOGLE_CSE_API_KEY", "").strip()
    cse_cx = os.getenv("GOOGLE_CSE_CX", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()

    all_jobs: list[Job] = []
    results: list[SourceResult] = []
    queries = build_web_search_queries(today)

    if gemini_key:
        gjobs, gres = fetch_gemini_grounded(gemini_key, today)
        all_jobs.extend(gjobs)
        results.append(gres)
        print(f"[{gres.status}] {gres.name}: {gres.jobs_found} listing(s)" + (f" - {gres.detail}" if gres.detail else ""))

    provider = ""
    if serper_key:
        provider = "Serper Google Search API"
    elif tavily_key:
        provider = "Tavily Web Search API"
    elif cse_key and cse_cx:
        provider = "Google Custom Search API"
    elif not gemini_key:
        provider = "DuckDuckGo Lite (no key)"

    if not provider:
        return all_jobs, results

    for cat, q in queries:
        try:
            if serper_key:
                items = fetch_serper(q, serper_key)
            elif tavily_key:
                items = fetch_tavily(q, tavily_key)
            elif cse_key and cse_cx:
                items = fetch_google_cse(q, cse_key, cse_cx)
            else:
                items = fetch_ddg_lite(q)
            found = _jobs_from_search_items(items, provider, cat)
            all_jobs.extend(found)
            status = "checked" if found else ("login_or_bot" if not (serper_key or tavily_key or (cse_key and cse_cx)) else "checked_no_matches")
            detail = "" if found else ("Add SERPER_API_KEY (2,500 free) or TAVILY_API_KEY (1,000 free/mo) or GEMINI_API_KEY in .env for Google-indexed Naukri/Glassdoor walk-ins" if status == "login_or_bot" else "")
            res = SourceResult(f"{provider}: {q[:45]}", f"https://www.google.com/search?q={urllib.parse.quote(q)}", "web_search", status, len(found), detail=detail, alternative="Set SERPER_API_KEY / TAVILY_API_KEY / GOOGLE_CSE_API_KEY / GEMINI_API_KEY in .env")
            results.append(res)
            print(f"[{res.status}] {res.name}: {res.jobs_found} listing(s)" + (f" - {res.detail}" if res.detail else ""))
        except Exception as exc:
            res = SourceResult(f"{provider}: {q[:45]}", f"https://www.google.com/search?q={urllib.parse.quote(q)}", "web_search", "failed", 0, detail=str(exc)[:160], alternative="Set SERPER_API_KEY / TAVILY_API_KEY / GOOGLE_CSE_API_KEY / GEMINI_API_KEY in .env")
            results.append(res)
            print(f"[{res.status}] {res.name}: 0 listing(s) - {res.detail}")
    return all_jobs, results


def run(args: argparse.Namespace) -> int:
    load_env()
    sources = load_sources(Path(args.sources))
    if args.list_sources:
        for source in sources:
            print(f"{source['name']}\t{source['type']}\t{source['url']}")
        return 0

    max_details = max(1, min(args.max_details, 20))
    workers = max(1, min(getattr(args, "workers", 6), 10))
    jobs: list[Job] = []
    statuses: list[SourceResult] = []
    print(f"Checking {len(sources)} source(s) with {workers} worker(s) (max {max_details} detail pages/HTML source)...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {pool.submit(fetch_source, src, max_details): src for src in sources}
        for future in concurrent.futures.as_completed(future_map):
            found, status = future.result()
            jobs.extend(found)
            statuses.append(status)
            print(f"[{status.status}] {status.name}: {status.jobs_found} listing(s)" + (f" - {status.detail}" if status.detail else ""))

    # Stable source order in report
    order_index = {s["name"]: i for i, s in enumerate(sources)}
    statuses.sort(key=lambda s: order_index.get(s.name, 9999))

    if not getattr(args, "no_search", False):
        print("\nRunning Web Search API layer (Google/Naukri/Glassdoor/LinkedIn walk-in queries)...")
        ws_jobs, ws_statuses = fetch_web_search_jobs()
        jobs.extend(ws_jobs)
        statuses.extend(ws_statuses)

    unique: dict[str, Job] = {}
    for job in jobs:
        if job.url and job.key not in unique:
            unique[job.key] = job
    candidates = [job for job in unique.values() if is_current(job)]
    print(f"\nCollected {len(unique)} unique listing(s); {len(candidates)} current/non-expired.")

    # Pre-filter senior, sales, non-India, and market-news items before sending to Ollama
    pre_filtered = [
        j for j in candidates
        if not SENIOR_EXCLUDE_WORDS.search(j.title)
        and not SALES_EXCLUDE_WORDS.search(j.title)
        and not (NEWS_ARTICLE_WORDS.search(j.title) and not re.search(r"walk[\s.-]?in|off[\s.-]?campus|job mela|recruitment drive", j.title, re.I))
        and not (NON_INDIA_LOCATIONS.search(j.location) and not INDIA_LOCATIONS.search(j.location))
        and is_in_current_hiring_window(j)
    ]
    pre_filtered.sort(key=priority_key)
    print(f"In current week/month window (India, no sales, fresher-relevant): {len(pre_filtered)}")

    llm_summary = ""
    if getattr(args, "no_ollama", False):
        fallback_classify(pre_filtered)
        model_note = "Ollama skipped (--no-ollama)"
    else:
        used_ollama, model_note, llm_summary = ollama_classify(pre_filtered)
        if not used_ollama:
            fallback_classify(pre_filtered)

    final_jobs = [
        job for job in pre_filtered
        if not SALES_EXCLUDE_WORDS.search(job.title)
        and (
            (job.is_fresher and job.is_active_hiring and job.degree_eligible is not False)
            or (job.is_news_alert and job.is_fresher and is_in_current_hiring_window(job))
        )
    ]
    final_jobs.sort(key=priority_key)
    llm_summary = build_executive_summary(final_jobs, llm_summary)

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    issues = write_blocked_report(statuses, [BLOCKED_REPORT, output_dir / "blocked_sources.md"])
    print(f"Blocked/login/JS-only/failed report: {BLOCKED_REPORT.resolve()} ({len(issues)} source(s))")

    if not getattr(args, "no_mongo", False):
        _, mongo_note = save_to_mongo(final_jobs, statuses, llm_summary)
        print(mongo_note)

    connection = db_connect(Path(args.database))
    today = date.today().isoformat()
    recipient = os.getenv("MAIL_TO", "preview").strip().lower()
    digest_jobs = filter_new_jobs(final_jobs, connection, include_seen=not args.new_only)
    tech_count = sum(1 for j in digest_jobs if is_tech_role(j))
    nontech_count = len(digest_jobs) - tech_count
    html_body, plain_body = render_digest(digest_jobs, statuses, llm_summary=llm_summary)
    output_path = output_dir / f"job-digest-{today}.html"
    output_path.write_text(html_body, encoding="utf-8")
    print(f"\n{len(final_jobs)} active fresher match(es) ({tech_count} IT/Software, {nontech_count} Non-Tech, sales excluded), {len(digest_jobs)} included; {model_note}")
    print(f"HTML preview: {output_path.resolve()}")

    if args.send:
        if not digest_jobs:
            print("No active fresher openings matched in this run; no email sent.")
            connection.close()
            return 0
        already_sent = connection.execute("SELECT 1 FROM sent_days WHERE run_date = ? AND recipient = ?", (today, recipient)).fetchone()
        if already_sent and not args.force:
            print("A digest was already sent to this recipient today. Use --force to send another.")
            connection.close()
            return 2
        try:
            send_email(f"Freshers Hiring Digest - {today} ({tech_count} IT + {nontech_count} Non-Tech)", html_body, plain_body)
        except (OSError, RuntimeError, smtplib.SMTPException, ValueError) as exc:
            connection.close()
            print(f"Email not sent: {exc}", file=sys.stderr)
            return 1
        record_seen(digest_jobs, connection)
        connection.execute("INSERT OR REPLACE INTO sent_days(run_date, sent_at, recipient) VALUES (?, ?, ?)", (today, datetime.now(timezone.utc).isoformat(), recipient))
        connection.commit()
        print(f"Digest sent to {recipient}")
    else:
        print("Preview only. No email was sent; rerun with --send after configuring SMTP in .env.")
    connection.close()
    return 0 if any(s.status in {"checked", "checked_no_matches"} for s in statuses) else 1


def self_test() -> int:
    assert canonical_url("HTTPS://Example.com/job/1/?utm_source=x&position_in_results=2&ref=a#apply") == "https://example.com/job/1?ref=a"
    assert parse_date("2026-12-20T12:00:00Z") == date(2026, 12, 20)
    assert parse_date("Sun, 20 Dec 2026 12:00:00 GMT") == date(2026, 12, 20)
    assert parse_date("December 18, 2026") == date(2026, 12, 18)
    rss = b"""<rss><channel><item><title>Graduate Engineer Walk-in Hyderabad</title><link>https://example.com/job/1</link><description>0-1 years B.Tech 3.5 LPA</description><pubDate>Sun, 20 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"""
    parsed = parse_rss(rss, "FreshersNow RSS")
    assert len(parsed) == 1 and parsed[0].title.startswith("Graduate Engineer")
    html_page = b'''<html><head><script type="application/ld+json">{"@type":"JobPosting","title":"Graduate Trainee","hiringOrganization":{"name":"Example Co"},"url":"https://example.com/role","datePosted":"2026-12-20","jobLocation":{"address":{"addressLocality":"Hyderabad"}}}</script></head></html>'''
    structured, wall = parse_html(html_page, "test", "https://example.com/jobs", 3)
    assert not wall and len(structured) == 1 and structured[0].company == "Example Co"
    bot_page = b"<html><head><title>Verify - AmbitionBox</title></head><body>Please verify</body></html>"
    bjobs, bwall = parse_html(bot_page, "AmbitionBox", "https://www.ambitionbox.com/jobs", 3)
    assert not bjobs and "Verify" in bwall
    unstop_payload = json.dumps({
        "data": {"data": [{
            "title": "Software Engineer Fresher",
            "public_url": "jobs/swe-fresher-123",
            "organisation": {"name": "Cipla"},
            "regnRequirements": {"start_regn_dt": date.today().isoformat(), "end_regn_dt": (date.today() + timedelta(days=10)).isoformat()},
            "jobDetail": {"locations": ["Hyderabad"], "type": "in_office", "min_experience": 0, "max_experience": 1},
            "filters": [{"name": "Fresher"}],
        }]}
    }).encode()
    ujobs = parse_unstop(unstop_payload, "Unstop", 5)
    assert len(ujobs) == 1 and ujobs[0].company == "Cipla" and ujobs[0].is_fresher
    today = date.today()
    confirmed = Job(title="Freshers B.Tech walk-in", url="https://example.com/c", posted=today.isoformat(), description="Hiring now in HITEC City.", specific_listing=True)
    fallback_classify([confirmed])
    assert confirmed.is_active_hiring and job_section(confirmed) == "Hyderabad Walk-ins"
    html_body, _ = render_digest([Job(title="<script>bad</script>", url="https://example.com/job")], [])
    assert "&lt;script&gt;" in html_body and "<script>bad" not in html_body
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        issues = write_blocked_report([SourceResult("AmbitionBox", "https://example.com", "html", "login_or_bot", 0, "Verify challenge", "Open manually")], [p / "blocked.md"])
        assert len(issues) == 1 and "AmbitionBox" in (p / "blocked.md").read_text(encoding="utf-8")
    ws_items = _jobs_from_search_items(
        [{"title": "Data Marshall - AR Caller (Fresher) Walk-in Hyderabad", "url": "https://www.naukri.com/job-listings-data-marshall", "snippet": "0 yrs, ₹2.25-2.75 LPA, walk-in Dec 18-25, 2026 in Hyderabad"}],
        "Serper Google Search API",
        "walkin_hyd",
    )
    assert len(ws_items) == 1 and ws_items[0].company == "Data Marshall" and ws_items[0].is_fresher
    assert "2.25" in ws_items[0].salary
    ws_sales = _jobs_from_search_items(
        [{"title": "Field Sales Executive Fresher Hyderabad", "url": "https://example.com/sales", "snippet": "Sales drive"}],
        "Serper Google Search API",
        "walkin_hyd",
    )
    assert ws_sales == []
    print("Self-test passed: URL/date parsing, RSS, HTML+JSON-LD, bot detection, Unstop API, Web Search layer, filtering, HTML safety, blocked report.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect public fresher job listings, analyze with Ollama, store in MongoDB/SQLite, and email a daily digest.")
    parser.add_argument("--sources", default=str(DEFAULT_SOURCES), help="Source registry JSON file")
    parser.add_argument("--database", default=str(DATABASE), help="Local SQLite history file")
    parser.add_argument("--output-dir", default=str(OUTPUT_DIR), help="Digest preview output folder")
    parser.add_argument("--max-details", type=int, default=6, help="Maximum listing detail pages to read per HTML source")
    parser.add_argument("--workers", type=int, default=6, help="Parallel fetch workers")
    parser.add_argument("--send", action="store_true", help="Send the email after building the preview")
    parser.add_argument("--force", action="store_true", help="Allow a second digest to the recipient on the same day")
    parser.add_argument("--new-only", action="store_true", help="Include only listings not sent on an earlier day")
    parser.add_argument("--no-ollama", action="store_true", help="Skip local Ollama classification")
    parser.add_argument("--no-mongo", action="store_true", help="Skip local MongoDB storage")
    parser.add_argument("--no-search", action="store_true", help="Skip the Web Search API layer")
    parser.add_argument("--list-sources", action="store_true", help="Print configured sources and exit")
    parser.add_argument("--sample-preview", action="store_true", help="Write a fictional HTML email preview without network or email")
    parser.add_argument("--self-test", action="store_true", help="Run built-in unit tests")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if args.sample_preview:
        print(f"Sample HTML preview: {create_sample_preview(Path(args.output_dir)).resolve()}")
        return 0
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())