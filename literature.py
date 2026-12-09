"""Literature metadata (no Streamlit imports). METADATA ONLY — full texts are never accessed, summarised or verified here.

Rules: never fabricate titles, authors, DOIs, PMIDs, years, journals or findings (a missing field stays None and is omitted from exports);
every record keeps its source(s) and access date; HTTP failures return an explicit error string instead of raising or inventing results;
the HTTP client is injectable so behaviour can be tested without network access.

NOTE: response parsers follow the services' public documentation (PubMed E-utilities, Europe PMC REST, Crossref REST, OpenAlex). They have been tested
only against synthetic fixtures with that shape, NOT against live responses. Respect each service's terms of use; do not bulk-harvest.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping, Sequence

HttpGet = Callable[[str, Mapping[str, Any]], "tuple[int, str]"]
SOURCES = ("pubmed", "europepmc", "crossref", "openalex")
NOTICE = "Metadata only: titles/authors/identifiers as returned by the service. Full text was not accessed and no claim in any paper has been verified."
_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_TAG_RE = re.compile(r"<[^>]+>")


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class LitRecord:
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    journal: str | None = None
    doi: str | None = None
    pmid: str | None = None
    url: str | None = None
    record_type: str | None = None
    sources: list[str] = field(default_factory=list)
    accessed_utc: str = field(default_factory=utc_now)
    metadata_only: bool = True
    full_text_verified: bool = False


def normalize_doi(s: str | None) -> str | None:
    if not s:
        return None
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", s.strip(), flags=re.I).strip().lower()
    return d if _DOI_RE.match(d) else None


def _clean(s: Any) -> str | None:
    if not isinstance(s, str):
        return None
    t = re.sub(r"\s+", " ", _TAG_RE.sub("", s)).strip()
    return t or None


def _year(v: Any) -> int | None:
    m = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", str(v)) if v is not None else None
    return int(m.group(1)) if m else None


def _pmid(v: Any) -> str | None:
    return str(v) if v is not None and re.fullmatch(r"\d{1,9}", str(v)) else None


def dedupe_key(r: LitRecord) -> str:
    if r.doi:
        return f"doi:{r.doi}"
    if r.pmid:
        return f"pmid:{r.pmid}"
    t = re.sub(r"[^a-z0-9]+", " ", (r.title or "").lower()).strip()
    return f"title:{hashlib.sha1(t.encode()).hexdigest()[:16]}:{r.year or ''}"


def merge_records(records: Sequence[LitRecord]) -> list[LitRecord]:
    """Deduplicate by DOI, PMID or (normalised title + year). Records sharing any identifier are merged; existing values are never overwritten, only filled."""
    out: list[LitRecord] = []
    for r in records:
        match = next((o for o in out if (r.doi and o.doi == r.doi) or (r.pmid and o.pmid == r.pmid) or (not r.doi and not r.pmid and not o.doi and not o.pmid and dedupe_key(o) == dedupe_key(r))), None)
        if match is None:
            out.append(LitRecord(**{**asdict(r), "sources": list(r.sources), "authors": list(r.authors)}))
            continue
        for f in ("title", "year", "journal", "doi", "pmid", "url", "record_type"):
            if getattr(match, f) in (None, "") and getattr(r, f) not in (None, ""):
                setattr(match, f, getattr(r, f))
        if not match.authors and r.authors:
            match.authors = list(r.authors)
        match.sources = sorted(set(match.sources) | set(r.sources))
    return out


# ---------------------------------------------------------------------------
# parsers (never invent: absent -> None)
# ---------------------------------------------------------------------------
def parse_crossref(payload: Mapping[str, Any]) -> list[LitRecord]:
    msg = payload.get("message", {}) if isinstance(payload, Mapping) else {}
    items = msg.get("items") if isinstance(msg.get("items"), list) else ([msg] if msg.get("DOI") else [])
    out = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        authors = [" ".join(x for x in (a.get("given"), a.get("family")) if x) for a in it.get("author", []) if isinstance(a, Mapping)]
        dp = (it.get("issued") or {}).get("date-parts") or [[None]]
        doi = normalize_doi(it.get("DOI"))
        out.append(LitRecord(title=_clean((it.get("title") or [None])[0]), authors=[a for a in authors if a], year=_year(dp[0][0] if dp and dp[0] else None),
                             journal=_clean((it.get("container-title") or [None])[0]), doi=doi, url=f"https://doi.org/{doi}" if doi else None,
                             record_type=it.get("type"), sources=["crossref"]))
    return out


def parse_pubmed_summary(payload: Mapping[str, Any]) -> list[LitRecord]:
    res = payload.get("result", {}) if isinstance(payload, Mapping) else {}
    out = []
    for uid in res.get("uids", []):
        it = res.get(uid)
        if not isinstance(it, Mapping):
            continue
        doi = next((normalize_doi(a.get("value")) for a in it.get("articleids", []) if isinstance(a, Mapping) and a.get("idtype") == "doi"), None)
        pm = _pmid(uid)
        out.append(LitRecord(title=_clean(it.get("title")), authors=[a["name"] for a in it.get("authors", []) if isinstance(a, Mapping) and a.get("name")],
                             year=_year(it.get("pubdate")), journal=_clean(it.get("fulljournalname") or it.get("source")), doi=doi, pmid=pm,
                             url=f"https://pubmed.ncbi.nlm.nih.gov/{pm}/" if pm else None, record_type=None, sources=["pubmed"]))
    return out


def parse_europepmc(payload: Mapping[str, Any]) -> list[LitRecord]:
    out = []
    for it in ((payload.get("resultList") or {}).get("result") or []) if isinstance(payload, Mapping) else []:
        if not isinstance(it, Mapping):
            continue
        doi, pm = normalize_doi(it.get("doi")), _pmid(it.get("pmid"))
        auth = [a.strip() for a in (it.get("authorString") or "").rstrip(".").split(",") if a.strip()]
        out.append(LitRecord(title=_clean(it.get("title")), authors=auth, year=_year(it.get("pubYear")), journal=_clean(it.get("journalTitle")), doi=doi, pmid=pm,
                             url=f"https://doi.org/{doi}" if doi else (f"https://europepmc.org/article/{it.get('source')}/{it.get('id')}" if it.get("id") and it.get("source") else None),
                             record_type=it.get("pubType"), sources=["europepmc"]))
    return out


def parse_openalex(payload: Mapping[str, Any]) -> list[LitRecord]:
    out = []
    for it in (payload.get("results") or []) if isinstance(payload, Mapping) else []:
        if not isinstance(it, Mapping):
            continue
        doi = normalize_doi(it.get("doi"))
        src = ((it.get("primary_location") or {}).get("source") or {}).get("display_name")
        pm = _pmid(str((it.get("ids") or {}).get("pmid", "")).rsplit("/", 1)[-1]) if (it.get("ids") or {}).get("pmid") else None
        out.append(LitRecord(title=_clean(it.get("title") or it.get("display_name")), authors=[a["author"]["display_name"] for a in it.get("authorships", []) if isinstance(a, Mapping) and (a.get("author") or {}).get("display_name")],
                             year=_year(it.get("publication_year")), journal=_clean(src), doi=doi, pmid=pm, url=f"https://doi.org/{doi}" if doi else None, record_type=it.get("type"), sources=["openalex"]))
    return out


# ---------------------------------------------------------------------------
# HTTP (injectable)
# ---------------------------------------------------------------------------
def default_http_get(url: str, params: Mapping[str, Any], timeout: int = 15) -> tuple[int, str]:
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    contact = os.environ.get("ONCO_CONTACT_EMAIL", "").strip()
    req = urllib.request.Request(f"{url}?{q}" if q else url, headers={"User-Agent": "OncoResearch/1.1 (metadata lookup" + (f"; mailto:{contact}" if contact else "") + ")"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https hosts only)
            return r.status, r.read(3_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""


def _get_json(http_get: HttpGet, url: str, params: Mapping[str, Any]) -> tuple[Any | None, str | None]:
    try:
        status, body = http_get(url, params)
    except Exception as exc:  # noqa: BLE001
        return None, f"The service could not be reached ({type(exc).__name__}). No results were generated."
    if status != 200:
        return None, f"The service returned HTTP {status}. No results were generated."
    try:
        return json.loads(body), None
    except ValueError:
        return None, "The service returned a response that is not valid JSON. No results were generated."


def search(source: str, query: str, limit: int = 10, http_get: HttpGet | None = None) -> tuple[list[LitRecord], str | None]:
    """Search one service. Never raises; returns (records, error). Records get the access time of this call."""
    http_get = http_get or default_http_get
    query, limit = (query or "").strip(), max(1, min(int(limit), 25))
    if not query:
        return [], "Enter a search query."
    if source == "crossref":
        data, err = _get_json(http_get, "https://api.crossref.org/works", {"query": query, "rows": limit})
        recs = parse_crossref(data) if data is not None else []
    elif source == "europepmc":
        data, err = _get_json(http_get, "https://www.ebi.ac.uk/europepmc/webservices/rest/search", {"query": query, "format": "json", "pageSize": limit})
        recs = parse_europepmc(data) if data is not None else []
    elif source == "openalex":
        data, err = _get_json(http_get, "https://api.openalex.org/works", {"search": query, "per-page": limit})
        recs = parse_openalex(data) if data is not None else []
    elif source == "pubmed":
        base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
        data, err = _get_json(http_get, base + "esearch.fcgi", {"db": "pubmed", "term": query, "retmax": limit, "retmode": "json"})
        recs = []
        if data is not None:
            ids = [i for i in ((data.get("esearchresult") or {}).get("idlist") or []) if _pmid(i)]
            if ids:
                data2, err = _get_json(http_get, base + "esummary.fcgi", {"db": "pubmed", "id": ",".join(ids), "retmode": "json"})
                recs = parse_pubmed_summary(data2) if data2 is not None else []
    else:
        return [], f"Unknown source '{source}'."
    now = utc_now()
    for r in recs:
        r.accessed_utc = now
    return recs, err


def search_all(query: str, limit: int = 8, http_get: HttpGet | None = None) -> tuple[list[LitRecord], list[str]]:
    all_recs: list[LitRecord] = []
    errors: list[str] = []
    for s in SOURCES:
        recs, err = search(s, query, limit, http_get)
        all_recs += recs
        if err:
            errors.append(f"{s}: {err}")
    return merge_records(all_recs), errors


def fetch_by_doi(doi: str, http_get: HttpGet | None = None) -> tuple[LitRecord | None, str | None]:
    d = normalize_doi(doi)
    if not d:
        return None, "That is not a valid DOI (expected something like 10.1000/xyz123)."
    data, err = _get_json(http_get or default_http_get, f"https://api.crossref.org/works/{urllib.parse.quote(d, safe='/')}", {})
    if data is None:
        return None, err
    recs = parse_crossref(data)
    if not recs:
        return None, "The service returned no metadata for this DOI."
    recs[0].accessed_utc = utc_now()
    return recs[0], None


# ---------------------------------------------------------------------------
# exports (fields that are not available are omitted, never filled in)
# ---------------------------------------------------------------------------
def _bib_key(r: LitRecord) -> str:
    fam = re.sub(r"[^A-Za-z]", "", (r.authors[0].split()[-1] if r.authors else "ref"))
    return f"{fam or 'ref'}{r.year or ''}_{hashlib.sha1(dedupe_key(r).encode()).hexdigest()[:4]}"


def _bib(s: str) -> str:
    return s.replace("{", "(").replace("}", ")").replace("\n", " ")


def to_bibtex(records: Sequence[LitRecord]) -> str:
    out = []
    for r in records:
        f = []
        if r.title: f.append(f"  title = {{{_bib(r.title)}}}")
        if r.authors: f.append("  author = {" + " and ".join(_bib(a) for a in r.authors) + "}")
        if r.journal: f.append(f"  journal = {{{_bib(r.journal)}}}")
        if r.year: f.append(f"  year = {{{r.year}}}")
        if r.doi: f.append(f"  doi = {{{r.doi}}}")
        if r.pmid: f.append(f"  pmid = {{{r.pmid}}}")
        f.append(f"  note = {{Metadata retrieved {r.accessed_utc} UTC from {', '.join(r.sources) or 'unknown'}; full text not verified}}")
        out.append("@article{" + _bib_key(r) + ",\n" + ",\n".join(f) + "\n}")
    return "\n\n".join(out) + ("\n" if out else "")


def to_ris(records: Sequence[LitRecord]) -> str:
    out = []
    for r in records:
        lines = ["TY  - JOUR"]
        lines += [f"AU  - {a}" for a in r.authors]
        if r.title: lines.append(f"TI  - {r.title}")
        if r.journal: lines.append(f"JO  - {r.journal}")
        if r.year: lines.append(f"PY  - {r.year}")
        if r.doi: lines.append(f"DO  - {r.doi}")
        if r.pmid: lines.append(f"AN  - PMID:{r.pmid}")
        if r.url: lines.append(f"UR  - {r.url}")
        lines.append(f"N1  - Metadata retrieved {r.accessed_utc} UTC from {', '.join(r.sources) or 'unknown'}; full text not verified")
        lines.append("ER  - ")
        out.append("\n".join(lines))
    return "\n".join(out) + ("\n" if out else "")


CSV_HEADER = ["title", "authors", "year", "journal", "doi", "pmid", "url", "record_type", "sources", "accessed_utc", "metadata_only", "full_text_verified"]


def to_csv(records: Sequence[LitRecord]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_HEADER)
    for r in records:
        row = [r.title, "; ".join(r.authors), r.year, r.journal, r.doi, r.pmid, r.url, r.record_type, "; ".join(r.sources), r.accessed_utc, r.metadata_only, r.full_text_verified]
        w.writerow([("'" + c if isinstance(c, str) and c.startswith(("=", "+", "-", "@")) else ("" if c is None else c)) for c in row])
    return "\ufeff" + buf.getvalue()
