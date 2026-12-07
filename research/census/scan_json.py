"""Scan xBRL-JSON document metadata for ESRS-family namespaces.

The archived 2026-07-28 population is ``filings_snapshot.csv`` next to this
script. ``in_census_scan=1`` selects the exact 25,308 distinct filings used by
the published run. Pass ``--all-json`` to include the 57 JSON URLs present in
the later platform snapshot but absent from that run (all are pre-2024).

The detector reads ``documentInfo.namespaces`` and ``documentInfo.taxonomy``.
Those fields precede the facts and therefore require only a small ranged read.
"""

import argparse
import csv
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = "https://filings.xbrl.org"
PREFIX = 32000
IDENT_CAP = 300000
WORKERS = 4
DELAY = 0.10

# Operational metadata only: changing this string does not change selection,
# parsing or detection. Set a contact-bearing value for a new network run.
UA = os.environ.get(
    "ESRSDATA_USER_AGENT",
    "esrsdata-census/1.0 (ESRS namespace study)",
)

_lock = threading.Lock()
_th = {"n429": 0, "stop": False}
FIELDS = [
    "id",
    "country",
    "period_end",
    "date_added",
    "entity_name",
    "entity_id",
    "json_url",
    "status",
    "note",
    "n_ns",
    "n_tax",
    "efrag_hit",
    "esrs_hit",
    "vsme_hit",
    "ns_blob",
    "tax_blob",
]


def load_index(index_path, all_json=False):
    """Load the committed CSV snapshot or a legacy JSON index harvest."""
    if index_path.lower().endswith(".json"):
        with open(index_path, encoding="utf-8") as fh:
            rows = json.load(fh)
    else:
        with open(index_path, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))

    # Historical inputs may contain duplicate filing rows; their operational
    # cause is not assumed here. One request per distinct filing is the intended
    # population.
    by_id = {}
    for row in rows:
        filing_id = str(row.get("id") or row.get("filing_id") or "")
        if filing_id.startswith("filings.xbrl.org:"):
            filing_id = filing_id.rsplit(":", 1)[-1]
        if not filing_id or not row.get("json_url"):
            continue
        if not all_json and "in_census_scan" in row and str(row["in_census_scan"]) != "1":
            continue
        by_id[filing_id] = {
            "id": filing_id,
            "country": row.get("country") or "",
            "period_end": row.get("period_end") or row.get("period_end_reported") or "",
            "date_added": row.get("date_added") or "",
            "entity_name": row.get("entity_name") or "",
            "entity_id": row.get("entity_id") or row.get("entity_identifier") or "",
            "json_url": row.get("json_url") or "",
        }
    return list(by_id.values())


def absolute_url(path):
    if path.startswith(("http://", "https://")):
        return urllib.parse.quote(path, safe=":/%?@&=+$,~()!*'")
    return HOST + urllib.parse.quote(path, safe="/%:@&=+$,~()!*'")


def fetch(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept-Encoding": "gzip",
            "Range": "bytes=0-%d" % (PREFIX - 1),
            "Accept": "application/json,*/*",
        },
    )
    response = urllib.request.urlopen(req, timeout=45)
    try:
        enc = (response.headers.get("Content-Encoding") or "").lower()
        if enc == "gzip":
            raw = response.read(PREFIX)
            try:
                text = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw)
            except zlib.error:
                text = b""
            note = "gzip"
        else:
            text = response.read(PREFIX if response.status == 206 else IDENT_CAP)
            note = "identity"
        return response.status, text, note
    finally:
        response.close()


def parse_docinfo(text):
    """Extract documentInfo.namespaces and taxonomy without the whole file."""
    i = text.find(b'"documentInfo"')
    if i < 0:
        return None, None, "no_documentInfo"
    end = text.find(b'"facts"')
    blob = text[i : end if end > i else len(text)]
    namespaces, taxonomy = {}, []
    j = blob.find(b'"namespaces"')
    if j >= 0:
        k = blob.find(b"{", j)
        depth, m = 0, k
        while m < len(blob):
            if blob[m : m + 1] == b"{":
                depth += 1
            elif blob[m : m + 1] == b"}":
                depth -= 1
                if depth == 0:
                    break
            m += 1
        try:
            namespaces = json.loads(blob[k : m + 1].decode("utf-8", "replace"))
        except Exception:
            namespaces = {}
    j = blob.find(b'"taxonomy"')
    if j >= 0:
        k = blob.find(b"[", j)
        m = blob.find(b"]", k)
        if k >= 0 and m > k:
            try:
                taxonomy = json.loads(blob[k : m + 1].decode("utf-8", "replace"))
            except Exception:
                taxonomy = []
    trunc = "" if end > i else ";truncated"
    return namespaces, taxonomy, "ok" + trunc


def one(row):
    url = absolute_url(row["json_url"])
    rec = {key: "" for key in FIELDS}
    rec.update(
        {
            "id": row["id"],
            "country": row["country"],
            "period_end": row["period_end"],
            "date_added": row["date_added"],
            "entity_name": row["entity_name"][:120],
            "entity_id": row["entity_id"],
            "json_url": url,
        }
    )
    last = ""
    for attempt in range(3):
        if _th["stop"]:
            rec["status"] = "aborted"
            return rec
        try:
            status, text, note = fetch(url)
            namespaces, taxonomy, parse_note = parse_docinfo(text)
            rec["status"] = str(status)
            rec["note"] = note + ";" + (parse_note or "")
            all_uris = " ".join(
                list((namespaces or {}).values()) + list(taxonomy or [])
            ).lower()
            rec["n_ns"] = len(namespaces or {})
            rec["n_tax"] = len(taxonomy or [])
            rec["efrag_hit"] = int("efrag" in all_uris)
            rec["esrs_hit"] = int("esrs" in all_uris)
            rec["vsme_hit"] = int("vsme" in all_uris)
            if rec["efrag_hit"] or rec["esrs_hit"] or rec["vsme_hit"]:
                rec["ns_blob"] = json.dumps(namespaces)[:2000]
                rec["tax_blob"] = json.dumps(taxonomy)[:2000]
            return rec
        except urllib.error.HTTPError as exc:
            last = "HTTP %s" % exc.code
            if exc.code in (429, 503):
                with _lock:
                    _th["n429"] += 1
                    if _th["n429"] > 25:
                        _th["stop"] = True
                time.sleep(5 * (attempt + 1) + random.random() * 3)
                continue
            if exc.code in (404, 403, 410):
                break
            time.sleep(2 * (attempt + 1))
        except Exception as exc:
            last = type(exc).__name__ + ":" + str(exc)[:70]
            time.sleep(2 * (attempt + 1))
    rec["status"] = "ERR"
    rec["note"] = last
    return rec


def main(index_path, out_path, all_json=False):
    rows = load_index(index_path, all_json=all_json)
    rows.sort(
        key=lambda row: (row["period_end"] or "", row["date_added"] or ""),
        reverse=True,
    )
    done = set()
    if os.path.exists(out_path):
        with open(out_path, encoding="utf-8", newline="") as existing:
            for row in csv.DictReader(existing):
                if row.get("status") not in (None, "", "ERR", "aborted"):
                    done.add(row["id"])
    todo = [row for row in rows if row["id"] not in done]
    print(
        "population with json_url=%d done=%d todo=%d"
        % (len(rows), len(done), len(todo))
    )
    new = not os.path.exists(out_path)
    output = open(out_path, "a", encoding="utf-8", newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS)
    if new:
        writer.writeheader()
    started, completed, hits = time.time(), 0, 0

    def work(row):
        time.sleep(DELAY * random.random() * 2)
        try:
            return one(row)
        except Exception as exc:
            return {
                **{key: "" for key in FIELDS},
                "id": row["id"],
                "status": "ERR",
                "note": str(exc)[:100],
                "json_url": absolute_url(str(row.get("json_url"))),
            }

    try:
        with ThreadPoolExecutor(max_workers=WORKERS) as executor:
            for rec in executor.map(work, todo):
                completed += 1
                with _lock:
                    writer.writerow(rec)
                    if completed % 50 == 0:
                        output.flush()
                if rec.get("efrag_hit") or rec.get("esrs_hit") or rec.get("vsme_hit"):
                    hits += 1
                    print(
                        "*** HIT %s %s %s | ns=%s tax=%s"
                        % (
                            rec["country"],
                            rec["entity_name"],
                            rec["json_url"],
                            rec["ns_blob"][:400],
                            rec["tax_blob"][:400],
                        )
                    )
                if completed % 500 == 0:
                    elapsed = time.time() - started
                    print(
                        "%d/%d %.1f req/s elapsed %.0fs hits=%d 429=%d"
                        % (
                            completed,
                            len(todo),
                            completed / elapsed,
                            elapsed,
                            hits,
                            _th["n429"],
                        )
                    )
                    sys.stdout.flush()
                if _th["stop"]:
                    print("THROTTLE STOP")
                    break
    finally:
        output.flush()
        output.close()
    print(
        "census scanned %d in %.0fs hits=%d 429=%d"
        % (completed, time.time() - started, hits, _th["n429"])
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--index",
        default=os.path.join(HERE, "filings_snapshot.csv"),
        help="committed CSV snapshot or legacy JSON index harvest",
    )
    parser.add_argument(
        "--output",
        default=os.path.join(HERE, "census-rerun.csv"),
        help="append-only scan output (use a new path for a clean rerun)",
    )
    parser.add_argument(
        "--all-json",
        action="store_true",
        help="scan all JSON URLs in the snapshot, not just the published population",
    )
    arguments = parser.parse_args()
    main(arguments.index, arguments.output, all_json=arguments.all_json)
