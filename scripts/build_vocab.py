"""Generate the shipped ESRS vocabulary from EFRAG's published taxonomy.

Run this once per taxonomy version. It writes a JSON file that the library then
treats as immutable; nothing resolves the taxonomy at runtime, so no user needs
network access or an XBRL processor to get a concept label.

    python scripts/build_vocab.py --fetch
    python scripts/build_vocab.py --schema esrs_cor.xsd --labels lab_esrs-en.xml

**Concepts are selected by datatype, not by a hand-written list.** Every concept
declared as ``ghgEmissionsItemType`` or ``energyItemType`` is in, which today is
36 concepts. A hand-written list would silently omit whatever EFRAG adds in the
December 2026 taxonomy; a datatype rule picks it up and shows it in the diff.

The digests of both source files are recorded in the output, so a published
dataset can name the exact taxonomy artefacts behind every concept it uses.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx
from lxml import etree

BASE_URL = os.environ.get("ESRSDATA_EFRAG_URL", "https://xbrl.efrag.org/taxonomy/esrs")
SCHEMA_PATH = "common/esrs_cor.xsd"
LABELS_PATH = "common/labels/lab_esrs-en.xml"

XSD = "{http://www.w3.org/2001/XMLSchema}"
XBRLI = "{http://www.xbrl.org/2003/instance}"
LINK = "{http://www.xbrl.org/2003/linkbase}"
XLINK = "{http://www.w3.org/1999/xlink}"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
STANDARD_LABEL = "http://www.xbrl.org/2003/role/label"

#: Datatype -> the family of units values of that type are expressed in. This
#: is what tells the normaliser whether it is looking at tonnes of CO2
#: equivalent or at megawatt-hours.
UNIT_FAMILIES = {
    "dtr-types:ghgEmissionsItemType": "ghg_emissions",
    "dtr-types:energyItemType": "energy",
}

#: Short, stable column keys for the concepts users actually ask for. Everything
#: else gets a mechanical snake_case key. These are frozen: they end up as
#: column names in published datasets and renaming one breaks every notebook.
KEY_ALIASES = {
    "GrossScope1GreenhouseGasEmissions": "scope1",
    "GrossLocationBasedScope2GreenhouseGasEmissions": "scope2_location",
    "GrossMarketBasedScope2GreenhouseGasEmissions": "scope2_market",
    "GrossScope3GreenhouseGasEmissions": "scope3",
    "GrossGreenhouseGasEmissions": "ghg_total",
    "EnergyConsumptionRelatedToOwnOperations": "energy_total",
    "EnergyConsumptionFromFossilSources": "energy_fossil",
    "EnergyConsumptionFromNuclearSources": "energy_nuclear",
    "EnergyConsumptionFromRenewableSources": "energy_renewable",
}

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def snake_key(name: str) -> str:
    return _CAMEL_BOUNDARY.sub("_", name).lower()


def fetch(version: str, path: str, destination: Path) -> Path:
    url = f"{BASE_URL}/{version}/{path}"
    print(f"  GET {url}")
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        response = client.get(url, headers={"User-Agent": "esrsdata (vocabulary build)"})
        response.raise_for_status()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(response.content)
    return destination


def read_labels(path: Path) -> dict[str, str]:
    """Map concept id (``esrs_Foo``) to its English standard label.

    The linkbase is a three-hop structure: a locator points at the concept, an
    arc joins the locator to a resource, and the resource holds the text. Only
    the standard label role is taken - total, net and documentation labels are
    different statements about the same concept and would collide.
    """
    root = etree.parse(str(path)).getroot()
    labels: dict[str, str] = {}
    for label_link in root.findall(f"{LINK}labelLink"):
        locators = {
            loc.get(f"{XLINK}label"): (loc.get(f"{XLINK}href") or "").rsplit("#", 1)[-1]
            for loc in label_link.findall(f"{LINK}loc")
        }
        resources: dict[str, str] = {}
        for resource in label_link.findall(f"{LINK}label"):
            if (
                resource.get(f"{XLINK}role") == STANDARD_LABEL
                and resource.get(XML_LANG) == "en"
                and (key := resource.get(f"{XLINK}label"))
            ):
                resources[key] = (resource.text or "").strip()
        for arc in label_link.findall(f"{LINK}labelArc"):
            concept_id = locators.get(arc.get(f"{XLINK}from"))
            text = resources.get(arc.get(f"{XLINK}to"))
            if concept_id and text:
                labels[concept_id] = text
    return labels


def read_concepts(path: Path, labels: dict[str, str]) -> dict[str, dict[str, Any]]:
    root = etree.parse(str(path)).getroot()
    namespace = root.get("targetNamespace")
    if not namespace:
        raise SystemExit(f"{path} declares no targetNamespace")

    concepts: dict[str, dict[str, Any]] = {}
    for element in root.findall(f"{XSD}element"):
        data_type = element.get("type") or ""
        family = UNIT_FAMILIES.get(data_type)
        if family is None or element.get("abstract") == "true":
            continue
        name = element.get("name") or ""
        concept_id = element.get("id") or ""
        concepts[f"esrs:{name}"] = {
            "key": KEY_ALIASES.get(name, snake_key(name)),
            "name": name,
            "label": labels.get(concept_id, ""),
            "data_type": data_type,
            "period_type": element.get(f"{XBRLI}periodType") or "",
            "unit_family": family,
        }
    return concepts


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="2023-12-22", help="taxonomy namespace date")
    parser.add_argument("--schema", type=Path, help="local esrs_cor.xsd")
    parser.add_argument("--labels", type=Path, help="local lab_esrs-en.xml")
    parser.add_argument("--fetch", action="store_true", help="download from xbrl.efrag.org")
    parser.add_argument("--cache", type=Path, default=Path("data/taxonomy"))
    parser.add_argument("-o", "--output-dir", type=Path, default=Path("src/esrsdata/vocab/data"))
    args = parser.parse_args()

    if args.fetch or not (args.schema and args.labels):
        print(f"fetching ESRS {args.version} taxonomy:")
        schema = fetch(args.version, SCHEMA_PATH, args.cache / args.version / "esrs_cor.xsd")
        label_file = fetch(args.version, LABELS_PATH, args.cache / args.version / "lab_esrs-en.xml")
    else:
        schema, label_file = args.schema, args.labels

    labels = read_labels(label_file)
    concepts = read_concepts(schema, labels)
    namespace = etree.parse(str(schema)).getroot().get("targetNamespace")

    unlabelled = [q for q, c in concepts.items() if not c["label"]]
    if unlabelled:
        print(f"WARNING: {len(unlabelled)} concept(s) have no English label: {unlabelled[:5]}")

    payload = {
        "version": args.version,
        "namespace": namespace,
        "prefix": "esrs",
        "selection_rule": f"datatype in {sorted(UNIT_FAMILIES)}, excluding abstract concepts",
        "source_digests": {
            "esrs_cor.xsd": digest(schema),
            "lab_esrs-en.xml": digest(label_file),
        },
        "concepts": dict(sorted(concepts.items())),
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    out = args.output_dir / f"esrs-{args.version}.json"
    out.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", "utf-8")

    by_family: dict[str, int] = {}
    for concept in concepts.values():
        by_family[concept["unit_family"]] = by_family.get(concept["unit_family"], 0) + 1
    print(
        f"\n{len(concepts)} concepts: "
        + ", ".join(f"{n} {f}" for f, n in sorted(by_family.items()))
    )
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
