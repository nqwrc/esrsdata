"""Positive controls for the detector used in scan.py.

Control 1 (live, real): EFRAG's own voluntarily-filed sustainability statement,
tagged with the EFRAG VSME XBRL taxonomy, fetched over the exact same prefix-read
code path used for the population scan.

Control 2 (synthetic): a minimal iXBRL root element using the ESRS Set 1 taxonomy,
to prove the ESRS-specific markers (xmlns:esrs, esrs_cor, ESRSCorporate) fire.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scan import fetch_prefix, MARKERS

CTRL = "https://xbrl.efrag.org/downloads/efrag-sustainability-report-2025/EFRAG_2025_XBRL_Report_viewer.html"

print("=== CONTROL 1: live EFRAG VSME iXBRL, same fetch path as the scan ===")
status, n, text, note = fetch_prefix(CTRL)
print("status=%s prefix_bytes=%d note=%s" % (status, n, note))
counts = {name: text.count(pat) for name, pat in MARKERS}
for k, v in counts.items():
    print("  %-20s %d" % (k, v))
fired1 = counts["xbrl_efrag_org"] > 0 and counts["vsme"] > 0
print("CONTROL 1 %s (umbrella marker xbrl.efrag.org and VSME marker present)"
      % ("FIRES" if fired1 else "*** DID NOT FIRE ***"))

print()
print("=== CONTROL 2: synthetic ESRS Set 1 iXBRL root element ===")
synth = (b'<?xml version="1.0" encoding="utf-8"?>\n'
         b'<html xmlns="http://www.w3.org/1999/xhtml" '
         b'xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" '
         b'xmlns:esrs="https://xbrl.efrag.org/taxonomy/esrs/2023-12-22/esrs" '
         b'xmlns:efrag="https://xbrl.efrag.org/taxonomy/esrs/2023-12-22/efrag">'
         b'<head><ix:header><ix:references>'
         b'<link:schemaRef xlink:href="https://xbrl.efrag.org/taxonomy/esrs/2023-12-22/'
         b'common/esrs_cor.xsd"/>'
         b'<link:schemaRef xlink:href="https://xbrl.efrag.org/taxonomy/esrs/2023-12-22/'
         b'entrypoints/esrs_all-ESRSCorporate.xsd"/>'
         b'</ix:references></ix:header></head><body/></html>')
c2 = {name: synth.count(pat) for name, pat in MARKERS}
for k, v in c2.items():
    print("  %-20s %d" % (k, v))
fired2 = all(c2[k] > 0 for k in ("xbrl_efrag_org", "xmlns_esrs", "esrs_cor",
                                 "ESRSCorporate", "xmlns_efrag", "esrs_slash"))
print("CONTROL 2 %s (all ESRS-specific markers present)"
      % ("FIRES" if fired2 else "*** DID NOT FIRE ***"))

print()
print("=== NEGATIVE CONTROL: a plain ESEF financial report ===")
neg = ("https://filings.xbrl.org/549300UWB1AIR85BM957/2025-12-31/ESEF/FI/3/"
       "549300UWB1AIR85BM957-2025-12-31-2-en/reports/"
       "549300UWB1AIR85BM957-2025-12-31-2-en.xhtml")
status, n, text, note = fetch_prefix(neg)
c3 = {name: text.count(pat) for name, pat in MARKERS}
print("status=%s prefix_bytes=%d %s" % (status, n, c3))

print()
print("DETECTOR VALID:", fired1 and fired2)
