"""Independently verify the ESRS namespace census and its controls.

This verifier is offline. It re-derives the published counts from the committed
scan, platform snapshot and no-JSON package audit; runs the archived Pass-2
detector; and reruns a self-contained Arelle custom-taxonomy conversion control.

    uv run --no-dev --extra xbrl python scripts/verify_census.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import pandas as pd

DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
MANIFEST_LINE_RE = re.compile(r"([0-9a-f]{64})  ([^\r\n]+)")
DEFAULT_ARCHIVE = Path("dist/esrs-namespace-census-filings-xbrl-org-2026-07-28-v1.0.0.zip")
DEFAULT_MANIFEST = Path("dist/SHA256SUMS.txt")
EXPECTED_MANIFEST_ARTIFACTS = 6
HIT_COLUMNS = ("efrag_hit", "esrs_hit", "vsme_hit")
PACKAGE_MARKER_COLUMNS = (
    "xbrl_efrag_org",
    "xmlns_esrs",
    "esrs_cor",
    "esrs_corporate",
    "xmlns_efrag",
    "efrag_org_taxonomy",
    "esrs_slash",
    "target_namespace_binding",
    "target_schema_ref",
)

EXPECTED = {
    "platform_filings": 25_640,
    "platform_with_json": 25_365,
    "selected_for_json_scan": 25_308,
    "json_not_selected": 57,
    "retrieved": 25_247,
    "never_read": 61,
    "countries": 28,
    "attempted_entities": 7_093,
    "retrieved_entities": 7_055,
    "namespace_entries": 160_146,
    "json_window": 5_073,
    "no_json": 275,
    "no_json_window": 14,
    "audited_window": 5_087,
}


def section(title: str) -> None:
    print(f"\n{title}\n{'-' * len(title)}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def read_sha256_manifest(path: Path) -> dict[str, str]:
    """Parse the release's strict GNU sha256sum-format manifest."""
    raw = path.read_bytes()
    if not raw.endswith(b"\n"):
        raise ValueError("manifest must end with LF")
    if b"\r" in raw:
        raise ValueError("manifest must use LF, not CRLF")
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as error:
        raise ValueError("manifest must be ASCII") from error

    entries: dict[str, str] = {}
    for line_number, line in enumerate(text.splitlines(), start=1):
        match = MANIFEST_LINE_RE.fullmatch(line)
        if match is None:
            raise ValueError(f"manifest line {line_number} is not GNU sha256sum format")
        digest, name = match.groups()
        if name in entries:
            raise ValueError(f"manifest contains duplicate name: {name}")
        entries[name] = digest
    return entries


def validate_release_manifest(
    path: Path,
    artifacts: dict[str, Path],
) -> tuple[bool, list[str]]:
    """Validate exact manifest membership and hashes for the public artifacts."""
    errors: list[str] = []
    if len(artifacts) != EXPECTED_MANIFEST_ARTIFACTS:
        errors.append(
            "internal artifact map must contain "
            f"{EXPECTED_MANIFEST_ARTIFACTS} unique names, got {len(artifacts)}"
        )
    try:
        entries = read_sha256_manifest(path)
    except (OSError, ValueError) as error:
        return False, [str(error), *errors]

    expected_names = set(artifacts)
    actual_names = set(entries)
    if missing := sorted(expected_names - actual_names):
        errors.append(f"manifest is missing: {missing}")
    if extra := sorted(actual_names - expected_names):
        errors.append(f"manifest has unexpected entries: {extra}")
    for name, artifact in artifacts.items():
        if not artifact.is_file():
            errors.append(f"artifact is missing: {artifact}")
            continue
        expected_hash = entries.get(name)
        actual_hash = sha256(artifact)
        if expected_hash is not None and expected_hash != actual_hash:
            errors.append(
                f"hash mismatch for {name}: manifest={expected_hash} actual={actual_hash}"
            )
    return not errors, errors


def package_hash_matches(
    missing_scan: pd.DataFrame,
    no_json_window: pd.DataFrame,
) -> tuple[pd.Series, pd.Series]:
    """Compare audited package hashes with both fetched bytes and the snapshot."""
    registry_by_id = no_json_window.drop_duplicates("id", keep="last").set_index("id")[
        "sha256_reported"
    ]
    registry_hashes = missing_scan["filing_id"].map(registry_by_id)
    expected_hashes = missing_scan["expected_sha256"].fillna("").str.lower()
    fetched_hashes = missing_scan["fetched_sha256"].fillna("").str.lower()
    return expected_hashes.eq(registry_hashes.fillna("").str.lower()), fetched_hashes.eq(
        expected_hashes
    )


def read_index(path: Path) -> pd.DataFrame:
    if path.suffix.lower() == ".parquet":
        index = pd.read_parquet(path)
        filing_id = index["filing_id"].astype(str).str.rsplit(":", n=1).str[-1]
        return pd.DataFrame(
            {
                "id": filing_id,
                "country": index["country"],
                "period_end": index["period_end_reported"],
                "entity_name": index["entity_name"],
                "entity_id": index["entity_identifier"],
                "package_url": index["package_url"],
                "json_url": index["json_url"],
                "sha256_reported": index["sha256_reported"],
                # A current parquet index cannot reconstruct the exact historical
                # selection. Use the archived snapshot for publication checks.
                "in_census_scan": pd.NA,
            }
        )
    return pd.read_csv(path, dtype={"id": str, "entity_id": str})


def _detector_fires(payload: bytes) -> bool:
    """Run the archived Pass-2 detector over a payload."""
    sys.path.insert(0, str(Path("research/census").resolve()))
    from scan_json import parse_docinfo  # type: ignore[import-not-found]

    namespaces, taxonomy, _note = parse_docinfo(payload)
    joined = " ".join(list((namespaces or {}).values()) + list(taxonomy or [])).lower()
    return any(marker in joined for marker in ("efrag", "esrs", "vsme"))


def _run_arelle_control() -> dict[str, Any]:
    sys.path.insert(0, str(Path("research/census").resolve()))
    from control_conversion import run_arelle_control  # type: ignore[import-not-found]

    return run_arelle_control()


def _successful_distinct(census: pd.DataFrame) -> pd.DataFrame:
    ranked = census.assign(
        _ok=census["status"].astype(str).str.startswith("2").astype(int)
    ).sort_values(["id", "_ok"])
    return ranked.drop_duplicates("id", keep="last").drop(columns="_ok")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--census", type=Path, default=Path("research/census/census.csv"))
    parser.add_argument(
        "--index",
        type=Path,
        default=Path("research/census/filings_snapshot.csv"),
    )
    parser.add_argument(
        "--missing-json",
        type=Path,
        default=Path("research/census/missing_json_scan.csv"),
    )
    parser.add_argument(
        "--conversion-control",
        type=Path,
        default=Path("research/census/conversion_control.json"),
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument(
        "--skip-arelle-control",
        action="store_true",
        help="trust the archived control result instead of rerunning Arelle",
    )
    args = parser.parse_args()

    census = pd.read_csv(args.census, dtype={"id": str, "entity_id": str})
    index = read_index(args.index)
    missing_scan = pd.read_csv(
        args.missing_json,
        dtype={"filing_id": str, "entity_id": str},
    )
    conversion = json.loads(args.conversion_control.read_text("utf-8"))

    checks: dict[str, bool] = {}
    ok_rows = census[census["status"].astype(str).str.startswith("2")]
    failed_rows = census[~census["status"].astype(str).str.startswith("2")]
    distinct = _successful_distinct(census)
    distinct_ok = distinct[distinct["status"].astype(str).str.startswith("2")]
    retrieved = len(distinct_ok)
    attempted = len(distinct)
    never_read = sorted(set(failed_rows["id"]) - set(ok_rows["id"]))

    section("Included evidence")
    for label, path in (
        ("census scan", args.census),
        ("platform snapshot", args.index),
        ("no-JSON package audit", args.missing_json),
        ("conversion controls", args.conversion_control),
    ):
        print(f"  {label:<24} {path}  sha256={sha256(path)}")

    manifest_artifacts = {
        args.census.name: args.census,
        args.index.name: args.index,
        args.missing_json.name: args.missing_json,
        args.conversion_control.name: args.conversion_control,
        Path("CENSUS.md").name: Path("CENSUS.md"),
        args.archive.name: args.archive,
    }
    manifest_ok, manifest_errors = validate_release_manifest(
        args.manifest,
        manifest_artifacts,
    )
    section("Release manifest")
    print(f"  manifest                            {args.manifest}")
    if manifest_ok:
        print(
            "  exact membership and hashes         "
            f"{EXPECTED_MANIFEST_ARTIFACTS}/{EXPECTED_MANIFEST_ARTIFACTS} PASS"
        )
    else:
        print("  exact membership and hashes         FAIL")
        for error in manifest_errors:
            print(f"  manifest error                       {error}")
    checks["manifest"] = manifest_ok

    section("Platform snapshot and historical selection")
    index_ids_unique = index["id"].nunique() == len(index)
    with_json_mask = index["json_url"].notna() & index["json_url"].astype(str).ne("")
    with_json = int(with_json_mask.sum())
    no_json = len(index) - with_json
    has_selection = index["in_census_scan"].notna().all()
    selected_ids = set(
        index.loc[index["in_census_scan"].astype(str).eq("1"), "id"]
        if has_selection
        else distinct["id"]
    )
    selected = len(selected_ids)
    json_not_selected = index[with_json_mask & ~index["id"].isin(selected_ids)].copy()
    omitted_periods = pd.to_datetime(json_not_selected["period_end"], errors="coerce")
    omitted_window = json_not_selected[
        omitted_periods.ge("2024-01-01") & json_not_selected["country"].ne("UA")
    ]
    print(f"  distinct platform filings             {len(index):,}")
    print(f"  duplicate ids in snapshot             {len(index) - index['id'].nunique():,}")
    print(f"  filings with xBRL-JSON                {with_json:,}")
    print(f"  filings without xBRL-JSON             {no_json:,}")
    print(f"  selected for archived JSON scan       {selected:,}")
    print(f"  JSON URLs outside archived scan       {len(json_not_selected):,}")
    print(f"  of those in the CSRD window           {len(omitted_window):,}")
    checks["snapshot"] = (
        index_ids_unique
        and len(index) == EXPECTED["platform_filings"]
        and with_json == EXPECTED["platform_with_json"]
        and no_json == EXPECTED["no_json"]
        and selected == EXPECTED["selected_for_json_scan"]
        and len(json_not_selected) == EXPECTED["json_not_selected"]
        and len(omitted_window) == 0
        and selected_ids == set(distinct["id"])
    )

    section("xBRL-JSON scan coverage")
    print(f"  rows in census.csv                    {len(census):,}")
    print(f"  duplicate rows                        {len(census) - attempted:,}")
    print(f"  distinct filings attempted            {attempted:,}")
    print(f"  distinct filings retrieved and parsed {retrieved:,}")
    print(f"  attempted but never read              {len(never_read):,}")
    print(f"  coverage of JSON population           {retrieved / with_json:.2%}")
    print(f"  coverage of whole platform            {retrieved / len(index):.2%}")
    if never_read:
        unread = census[census["id"].isin(never_read)]
        unread_periods = pd.to_datetime(unread["period_end"], errors="coerce")
        unread_window = unread[unread_periods.ge("2024-01-01") & unread["country"].ne("UA")]
        print(f"  never read by country                 {dict(unread['country'].value_counts())}")
        print(f"  unread inside CSRD window             {len(unread_window):,}")
    else:
        unread = census.iloc[0:0]
        unread_window = unread
    checks["coverage"] = (
        attempted == EXPECTED["selected_for_json_scan"]
        and retrieved == EXPECTED["retrieved"]
        and len(never_read) == EXPECTED["never_read"]
        and set(unread["country"]) == {"UA"}
        and len(unread_window) == 0
    )

    section("Pass-2 detector controls and outcome")
    namespaces = pd.to_numeric(distinct_ok["n_ns"], errors="coerce").fillna(0)
    blind = int((namespaces == 0).sum())
    thin = int((namespaces <= 4).sum())
    synthetic = (
        b'{"documentInfo":{"namespaces":{'
        b'"esrs":"https://xbrl.efrag.org/taxonomy/esrs/2023-12-22/esrs"},'
        b'"taxonomy":["https://xbrl.efrag.org/taxonomy/esrs/2023-12-22/common/esrs_cor.xsd"]},'
        b'"facts":{}}'
    )
    detector_fires = _detector_fires(synthetic)
    total_hits = int(distinct[list(HIT_COLUMNS)].fillna(0).to_numpy().sum())
    print(f"  filings where no namespace was read   {blind:,}")
    print(f"  at/below boilerplate floor (<=4)      {thin:,}")
    print(
        "  namespaces per filing                "
        f"min {int(namespaces.min())}, median {int(namespaces.median())}, "
        f"max {int(namespaces.max())}"
    )
    print(f"  namespace entries examined            {int(namespaces.sum()):,}")
    print(f"  synthetic ESRS JSON fires             {detector_fires}")
    for column in HIT_COLUMNS:
        print(f"  {column:<36} {int(distinct[column].fillna(0).sum()):,}")
    checks["json_detector"] = (
        blind == 0
        and int(namespaces.sum()) == EXPECTED["namespace_entries"]
        and detector_fires
        and total_hits == 0
    )

    section("No-xBRL-JSON package audit")
    periods = pd.to_datetime(index["period_end"], errors="coerce")
    no_json_window = index[
        ~with_json_mask & periods.ge("2024-01-01") & index["country"].ne("UA")
    ].copy()
    expected_missing_ids = set(no_json_window["id"])
    audited_ids = set(missing_scan["filing_id"])
    expected_hashes_match_registry, fetched_hashes_match_expected = package_hash_matches(
        missing_scan, no_json_window
    )
    urls_match = (
        missing_scan.set_index("filing_id")["package_url"]
        .sort_index()
        .eq(no_json_window.set_index("id")["package_url"].sort_index())
        .all()
    )
    marker_hits = int(missing_scan[list(PACKAGE_MARKER_COLUMNS)].fillna(0).to_numpy().sum())
    loose_vsme = int(missing_scan["vsme_loose"].fillna(0).sum())
    errors = int(missing_scan["result"].eq("error").sum())
    clean_packages = int(missing_scan["result"].eq("clean").sum())
    print(f"  selected from snapshot                {len(no_json_window):,}")
    print(f"  distinct audit rows                   {missing_scan['filing_id'].nunique():,}")
    print(f"  expected hashes matched snapshot     {int(expected_hashes_match_registry.sum()):,}")
    print(f"  fetched hashes matched expected      {int(fetched_hashes_match_expected.sum()):,}")
    print(f"  compressed bytes fetched              {int(missing_scan['fetched_bytes'].sum()):,}")
    print(
        "  decompressed bytes scanned           "
        f"{int(missing_scan['uncompressed_bytes_scanned'].sum()):,}"
    )
    print(f"  taxonomy-shaped marker hits           {marker_hits:,}")
    print(f"  loose 'vsme' diagnostics              {loose_vsme:,}")
    print(f"  clean packages / errors               {clean_packages:,} / {errors:,}")
    checks["missing_json"] = (
        len(no_json_window) == EXPECTED["no_json_window"]
        and len(missing_scan) == EXPECTED["no_json_window"]
        and missing_scan["filing_id"].nunique() == EXPECTED["no_json_window"]
        and expected_missing_ids == audited_ids
        and bool(expected_hashes_match_registry.all())
        and bool(fetched_hashes_match_expected.all())
        and bool(urls_match)
        and marker_hits == 0
        and clean_packages == EXPECTED["no_json_window"]
        and errors == 0
    )

    section("Arelle and live-service conversion controls")
    archived_local = conversion.get("local_arelle", {})
    archived_live = conversion.get("live_service", {})
    print(
        "  archived local custom taxonomy       "
        f"{archived_local.get('result')} (Arelle {archived_local.get('arelle_version')})"
    )
    print(
        "  archived live filer extension        "
        f"{archived_live.get('result')} ({archived_live.get('custom_namespace')})"
    )
    print(
        "  source extension facts / JSON URI    "
        f"{archived_live.get('extension_fact_count')} / "
        f"{archived_live.get('namespace_in_json')}"
    )
    archived_controls_ok = (
        archived_local.get("result") == "fires"
        and archived_local.get("namespace_survives") is True
        and archived_local.get("concept_survives") is True
        and archived_live.get("result") == "fires"
        and archived_live.get("namespace_in_source") is True
        and int(archived_live.get("extension_fact_count", 0)) > 0
        and archived_live.get("namespace_in_json") is True
        and archived_live.get("package_sha256")
        == "16577e043961ca362d6ff5ac33ddc642d29b5b2ec947369ff2c0f690778c7455"
    )
    if args.skip_arelle_control:
        reproduced_arelle_ok = True
        print("  local Arelle rerun                   SKIPPED by request")
    else:
        reproduced = _run_arelle_control()
        reproduced_arelle_ok = reproduced.get("result") == "fires"
        print(
            "  local Arelle rerun                   "
            f"{reproduced.get('result')} (Arelle {reproduced.get('arelle_version')})"
        )
        if not reproduced_arelle_ok:
            print(f"  control error                         {reproduced.get('error')}")
    checks["conversion_controls"] = archived_controls_ok and reproduced_arelle_ok

    section("CSRD-window stratum")
    census_periods = pd.to_datetime(distinct["period_end"], errors="coerce")
    json_window = distinct[census_periods.ge("2024-01-01") & distinct["country"].ne("UA")]
    json_window_hits = int(json_window[list(HIT_COLUMNS)].fillna(0).to_numpy().sum())
    audited_window = len(json_window) + len(no_json_window)
    print(f"  xBRL-JSON filings                    {len(json_window):,}")
    print(f"  package-only filings                 {len(no_json_window):,}")
    print(f"  total filings exhaustively audited   {audited_window:,}")
    print(f"  JSON namespace hits                  {json_window_hits:,}")
    print(f"  package taxonomy-marker hits         {marker_hits:,}")
    checks["window"] = (
        len(json_window) == EXPECTED["json_window"]
        and len(no_json_window) == EXPECTED["no_json_window"]
        and audited_window == EXPECTED["audited_window"]
        and json_window_hits == 0
        and marker_hits == 0
    )

    section("Reach and incidental period cross-check")
    countries = distinct_ok["country"].nunique()
    attempted_entities = distinct["entity_id"].nunique()
    retrieved_entities = distinct_ok["entity_id"].nunique()
    print(f"  countries                            {countries}")
    print(f"  distinct entities attempted          {attempted_entities:,}")
    print(f"  distinct entities retrieved          {retrieved_entities:,}")
    file_date = census["json_url"].astype(str).str.extract(r"-(\d{4}-\d{2}-\d{2})[^/]*\.json$")[0]
    comparable = census.assign(file_date=file_date).dropna(subset=["file_date", "period_end"])
    disagree = comparable[comparable["file_date"] != comparable["period_end"].astype(str)]
    print(f"  filename-period comparisons           {len(comparable):,}")
    print(
        "  period_end disagreements             "
        f"{len(disagree):,} ({len(disagree) / max(len(comparable), 1):.2%})"
    )
    checks["reach"] = (
        countries == EXPECTED["countries"]
        and attempted_entities == EXPECTED["attempted_entities"]
        and retrieved_entities == EXPECTED["retrieved_entities"]
    )

    section("Verdict")
    for name, passed in checks.items():
        print(f"  {name:<24} {'PASS' if passed else 'FAIL'}")
    clean = all(checks.values())
    if clean:
        print("\n  Verified: among the 5,087 non-UA filings with period_end >= 2024-01-01 in")
        print("  the archived filings.xbrl.org snapshot, no xBRL-JSON namespace or full-package")
        print("  byte scan exposed an EFRAG, ESRS or VSME taxonomy marker.")
        print("  The Arelle and live extension controls reduce, but do not eliminate, the")
        print(
            "  remaining operator-version/configuration risk; operator confirmation "
            "is still pending."
        )
    else:
        print("\n  DO NOT PUBLISH until every failed check above is resolved.")
    return 0 if clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
