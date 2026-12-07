"""Scan iXBRL reports on filings.xbrl.org for ESRS / VSME taxonomy markers.

Strategy: HTTP Range request for the first PREFIX bytes of each report_url.
The server (Apache with content negotiation) honours Range only when we send
Accept-Encoding: gzip (it then serves the pre-compressed .gz variant and returns
206 + Content-Range). Otherwise it decompresses on the fly and ignores Range,
returning chunked 200 -- in that case we cap the read and abort the connection.

Namespace declarations for an inline XBRL document live on the root <html>
element, i.e. in the first few KB, so a prefix read is sufficient.
"""
import csv, io, json, os, random, socket, sys, threading, time, zlib
import contextlib
import urllib.request, urllib.error, urllib.parse
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
# Operational metadata only: changing this string does not change selection,
# parsing or detection. Set a contact-bearing value for a new network run.
UA = os.environ.get(
    "ESRSDATA_USER_AGENT",
    "esrsdata-census/1.0 (ESRS namespace study)",
)
HOST = "https://filings.xbrl.org"
PREFIX = 200000          # bytes requested
IDENT_CAP = 400000       # cap when the server ignores Range (uncompressed)
WORKERS = 4
DELAY = 0.12             # per-request politeness delay inside each worker

MARKERS = [
    ("xbrl_efrag_org", b"xbrl.efrag.org"),
    ("xmlns_esrs", b"xmlns:esrs"),
    ("esrs_cor", b"esrs_cor"),
    ("ESRSCorporate", b"ESRSCorporate"),
    ("xmlns_efrag", b"xmlns:efrag"),
    ("vsme", b"vsme"),
    ("efrag_org_taxonomy", b"efrag.org/taxonomy"),
    ("esrs_slash", b"/esrs/"),
]

_lock = threading.Lock()
_throttle = {"n429": 0, "stop": False}


def fetch_prefix(url, timeout=45):
    """Return (status, nbytes_text, text_bytes, note). Raises on hard failure."""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept-Encoding": "gzip",
        "Range": "bytes=0-%d" % (PREFIX - 1),
        "Accept": "application/xhtml+xml,text/html,*/*",
    })
    r = urllib.request.urlopen(req, timeout=timeout)
    try:
        status = r.status
        enc = (r.headers.get("Content-Encoding") or "").lower()
        cr = r.headers.get("Content-Range") or ""
        if enc == "gzip":
            raw = r.read(PREFIX)
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            try:
                text = d.decompress(raw)
            except zlib.error as e:
                return status, 0, b"", "gzip_error:%s" % e
            note = "gzip;range=%s;raw=%d" % ("yes" if status == 206 else "no", len(raw))
        else:
            raw = r.read(PREFIX if status == 206 else IDENT_CAP)
            text = raw
            note = "identity;range=%s" % ("yes" if status == 206 else "no")
        if cr:
            note += ";total=" + cr.split("/")[-1]
        return status, len(text), text, note
    finally:
        with contextlib.suppress(Exception):
            r.close()


def scan_one(row):
    # report_url paths may contain spaces and other characters that must be percent-encoded
    url = HOST + urllib.parse.quote(row["report_url"], safe="/%:@&=+$,~()!*'")
    rec = {
        "id": row["id"], "country": row["country"], "period_end": row["period_end"],
        "date_added": row["date_added"], "entity_name": (row["entity_name"] or "")[:120],
        "entity_id": row["entity_id"], "url": url,
    }
    for name, _ in MARKERS:
        rec[name] = 0
    last_err = ""
    for attempt in range(3):
        if _throttle["stop"]:
            rec["status"] = "aborted_throttle"
            rec["bytes"] = 0
            rec["note"] = ""
            return rec
        try:
            status, n, text, note = fetch_prefix(url)
            for name, pat in MARKERS:
                rec[name] = text.count(pat)
            rec["status"] = str(status)
            rec["bytes"] = n
            rec["note"] = note
            return rec
        except urllib.error.HTTPError as e:
            last_err = "HTTP %s" % e.code
            if e.code == 429 or e.code == 503:
                with _lock:
                    _throttle["n429"] += 1
                    if _throttle["n429"] > 25:
                        _throttle["stop"] = True
                time.sleep(5 * (attempt + 1) + random.random() * 3)
                continue
            if e.code in (404, 403, 410):
                break
            time.sleep(2 * (attempt + 1))
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
            last_err = type(e).__name__ + ":" + str(e)[:80]
            time.sleep(2 * (attempt + 1))
    rec["status"] = "ERR"
    rec["bytes"] = 0
    rec["note"] = last_err
    return rec


FIELDS = (["id", "country", "period_end", "date_added", "entity_name", "entity_id",
           "url", "status", "bytes", "note"] + [m[0] for m in MARKERS])


def main(sample_path, out_path):
    with open(sample_path, encoding="utf-8") as fh:
        sample = json.load(fh)
    done = set()
    if os.path.exists(out_path):
        with open(out_path, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                if r.get("status") not in (None, "", "ERR", "aborted_throttle"):
                    done.add(r["id"])
    todo = [r for r in sample if r["id"] not in done]
    print("sample=%d already_done=%d todo=%d" % (len(sample), len(done), len(todo)))

    new_file = not os.path.exists(out_path)
    fh = open(out_path, "a", encoding="utf-8", newline="")
    w = csv.DictWriter(fh, fieldnames=FIELDS)
    if new_file:
        w.writeheader()

    t0 = time.time()
    n = 0
    hits = 0

    def work(row):
        time.sleep(DELAY * random.random() * 2)
        try:
            return scan_one(row)
        except Exception as e:  # never let one bad row kill the pool
            rec = {k: 0 for k, _ in MARKERS}
            rec.update({"id": row["id"], "country": row["country"],
                        "period_end": row["period_end"], "date_added": row["date_added"],
                        "entity_name": (row["entity_name"] or "")[:120],
                        "entity_id": row["entity_id"],
                        "url": HOST + str(row["report_url"]), "status": "ERR",
                        "bytes": 0, "note": type(e).__name__ + ":" + str(e)[:120]})
            return rec

    try:
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            for rec in ex.map(work, todo):
                n += 1
                with _lock:
                    w.writerow(rec)
                    if n % 25 == 0:
                        fh.flush()
                if rec["xbrl_efrag_org"] or rec["xmlns_esrs"] or rec["esrs_cor"] or rec["ESRSCorporate"] or rec["xmlns_efrag"]:
                    hits += 1
                    print("*** HIT %s %s %s" % (rec["country"], rec["entity_name"], rec["url"]))
                if n % 100 == 0:
                    el = time.time() - t0
                    print("%d/%d  %.1f req/s  elapsed %.0fs  hits=%d  429s=%d"
                          % (n, len(todo), n / el, el, hits, _throttle["n429"]))
                    sys.stdout.flush()
                if _throttle["stop"]:
                    print("THROTTLE STOP triggered")
                    break
    finally:
        fh.flush()
        fh.close()
    print("scanned %d in %.0fs; hits=%d; 429s=%d" % (n, time.time() - t0, hits, _throttle["n429"]))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
