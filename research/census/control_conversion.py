"""Reproduce the controls for the xBRL-JSON conversion blind spot.

Control A is local and offline: Arelle converts a fact from a synthetic custom
taxonomy that is not bundled with Arelle, and the resulting xBRL-JSON must
contain both its namespace and concept QName.

Control B is live: a hash-pinned filing package contains facts in the filer's
``http://www.ovs.it/20260131`` extension namespace, and filings.xbrl.org's
xBRL-JSON for the same filing must emit that namespace. Source filing bytes
remain only in the local content-addressed cache.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import httpx

from esrsdata.corpus.package import open_package
from esrsdata.corpus.store import CorpusStore

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "unknown-taxonomy-control.xbrl"
OUTPUT = HERE / "conversion_control.json"
CONTROL_URI = "https://example.invalid/taxonomy/esrs-unknown-control/2026"
CONTROL_CONCEPT = "ctrl:SyntheticMetric"

LIVE_FILING_ID = "filings.xbrl.org:24972"
LIVE_PACKAGE_URL = (
    "https://filings.xbrl.org/8156001A772766DCAA71/2026-01-31/ESEF/IT/0/"
    "8156001A772766DCAA71-2026-01-31.zip"
)
LIVE_PACKAGE_SHA256 = "16577e043961ca362d6ff5ac33ddc642d29b5b2ec947369ff2c0f690778c7455"
LIVE_JSON_URL = (
    "https://filings.xbrl.org/8156001A772766DCAA71/2026-01-31/ESEF/IT/0/"
    "ovsspa-2026-01-31-it.json"
)
LIVE_PREFIX = "ovsspa"
LIVE_URI = "http://www.ovs.it/20260131"
ABOUT_URL = "https://filings.xbrl.org/docs/about"
JSON_PREFIX_LIMIT = 1 << 20


def _parse_docinfo(payload: bytes) -> tuple[dict[str, str], list[str]]:
    marker = payload.find(b'"facts"')
    if marker < 0:
        raise ValueError("xBRL-JSON facts key not found within bounded prefix")
    prefix = payload[:marker].rstrip(b", \r\n") + b"}"
    parsed = json.loads(prefix)
    docinfo = parsed["documentInfo"]
    return docinfo["namespaces"], docinfo["taxonomy"]


def run_arelle_control() -> dict[str, object]:
    if importlib.util.find_spec("arelle") is None:
        return {
            "result": "error",
            "error": "Arelle not installed; run uv sync --extra xbrl",
        }

    with tempfile.TemporaryDirectory(prefix="esrsdata-arelle-control-") as temporary:
        temp = Path(temporary)
        output = temp / "control.json"
        config = temp / "config"
        command = [
            sys.executable,
            "-m",
            "arelle.CntlrCmdLine",
            "--plugins",
            "saveLoadableOIM",
            "--file",
            str(FIXTURE),
            "--saveLoadableOIM",
            str(output),
            "--xdgConfigHome",
            str(config),
            "--disablePersistentConfig",
            "--internetConnectivity",
            "offline",
        ]
        process = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if process.returncode != 0 or not output.exists():
            return {
                "result": "error",
                "arelle_version": importlib.metadata.version("arelle-release"),
                "returncode": process.returncode,
                "error": (process.stderr or process.stdout)[-2000:],
            }
        converted = json.loads(output.read_text("utf-8"))

    namespaces = converted["documentInfo"]["namespaces"]
    facts = converted["facts"]
    concepts = {
        fact.get("dimensions", {}).get("concept")
        for fact in facts.values()
        if isinstance(fact, dict)
    }
    namespace_survives = CONTROL_URI in namespaces.values()
    concept_survives = CONTROL_CONCEPT in concepts
    return {
        "result": "fires" if namespace_survives and concept_survives else "failed",
        "arelle_version": importlib.metadata.version("arelle-release"),
        "fixture": str(FIXTURE.relative_to(HERE)),
        "custom_namespace": CONTROL_URI,
        "namespace_survives": namespace_survives,
        "concept": CONTROL_CONCEPT,
        "concept_survives": concept_survives,
        "fact_count": len(facts),
    }


def _read_bounded_json(client: httpx.Client) -> tuple[int, bytes]:
    payload = bytearray()
    with client.stream(
        "GET",
        LIVE_JSON_URL,
        headers={"Range": f"bytes=0-{JSON_PREFIX_LIMIT - 1}"},
    ) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            remaining = JSON_PREFIX_LIMIT - len(payload)
            if remaining <= 0:
                break
            payload.extend(chunk[:remaining])
            if len(payload) >= JSON_PREFIX_LIMIT:
                break
        return response.status_code, bytes(payload)


def run_live_control(cache_dir: Path, timeout: float) -> dict[str, object]:
    user_agent = os.environ.get(
        "ESRSDATA_USER_AGENT",
        "esrsdata-census/1.0 (xBRL-JSON conversion control)",
    )
    store = CorpusStore(cache_dir)
    suffix = ".zip"
    was_cached = store.contains(LIVE_PACKAGE_SHA256, suffix)
    with httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": user_agent},
    ) as client:
        blob = store.fetch(
            client,
            LIVE_PACKAGE_URL,
            expected_sha256=LIVE_PACKAGE_SHA256,
            suffix=suffix,
            rehash_cached=True,
        )
        report = open_package(blob.path)
        source = report.read_report()
        namespace_pattern = re.compile(
            rb"""xmlns:"""
            + re.escape(LIVE_PREFIX.encode())
            + rb"""\s*=\s*["']"""
            + re.escape(LIVE_URI.encode())
            + rb"""["']""",
            re.IGNORECASE,
        )
        fact_pattern = re.compile(
            rb"""<ix:(?:nonnumeric|nonfraction|fraction)\b[^>]{0,8192}
                 \bname\s*=\s*["']"""
            + re.escape(LIVE_PREFIX.encode())
            + rb""":""",
            re.IGNORECASE | re.VERBOSE,
        )
        namespace_in_source = bool(namespace_pattern.search(source))
        extension_fact_count = len(fact_pattern.findall(source))
        json_status, json_prefix = _read_bounded_json(client)

    namespaces, taxonomy = _parse_docinfo(json_prefix)
    namespace_in_json = LIVE_URI in namespaces.values()
    passed = namespace_in_source and extension_fact_count > 0 and namespace_in_json
    return {
        "result": "fires" if passed else "failed",
        "filing_id": LIVE_FILING_ID,
        "package_url": LIVE_PACKAGE_URL,
        "package_sha256": blob.sha256,
        "package_bytes": blob.size,
        "package_fetch": "cache_verified" if was_cached else "downloaded_2xx_verified",
        "report_member": report.member,
        "report_bytes": report.member_size,
        "source_prefix": LIVE_PREFIX,
        "custom_namespace": LIVE_URI,
        "namespace_in_source": namespace_in_source,
        "extension_fact_count": extension_fact_count,
        "json_url": LIVE_JSON_URL,
        "json_http_status": json_status,
        "json_prefix_bytes": len(json_prefix),
        "namespace_in_json": namespace_in_json,
        "json_prefix_for_namespace": next(
            (prefix for prefix, uri in namespaces.items() if uri == LIVE_URI),
            None,
        ),
        "taxonomy": taxonomy,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path.home() / ".cache" / "esrsdata",
    )
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="run only the self-contained Arelle control",
    )
    args = parser.parse_args()

    artifact: dict[str, object] = {
        "observed_at_utc": datetime.now(UTC).isoformat(),
        "operator_about_url": ABOUT_URL,
        "operator_statement": "xBRL-JSON outputs are provided by the Arelle XBRL processor",
        "local_arelle": run_arelle_control(),
    }
    if args.offline:
        artifact["live_service"] = {"result": "skipped"}
    else:
        try:
            artifact["live_service"] = run_live_control(args.cache_dir, args.timeout)
        except (httpx.HTTPError, OSError, ValueError) as exc:
            artifact["live_service"] = {
                "result": "error",
                "error": f"{type(exc).__name__}: {str(exc)[:1000]}",
            }

    args.output.write_text(
        json.dumps(artifact, indent=2, ensure_ascii=False) + "\n",
        "utf-8",
    )
    print(json.dumps(artifact, indent=2, ensure_ascii=False))
    local_ok = artifact["local_arelle"].get("result") == "fires"  # type: ignore[union-attr]
    live_ok = artifact["live_service"].get("result") in {"fires", "skipped"}  # type: ignore[union-attr]
    return 0 if local_ok and live_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
