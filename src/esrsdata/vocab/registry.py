"""Version-keyed access to the ESRS concept vocabulary.

The taxonomy is data, never code. EFRAG has committed to publishing an updated
XBRL taxonomy by December 2026, and the simplified ESRS adopted on 2026-07-03
cuts total datapoints by over 70%. Any concept mapping written into Python today
would need rewriting within months; a mapping shipped as a version-keyed JSON
file needs a new file next to the old one, and old datasets stay reproducible
because the version that produced them is still there.

Concepts are keyed by QName, which is the identifier that survives everything.
Each also carries a short ``key`` suitable for a column name, because
``esrs:GrossLocationBasedScope2GreenhouseGasEmissions`` is correct and unusable
as a header.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from importlib.resources.abc import Traversable

__all__ = ["DEFAULT_VERSION", "Concept", "Vocabulary", "available_versions", "load"]

#: The only ESRS taxonomy namespace that has ever existed. Both 2025-12-22 and
#: 2026-12-22 return 404 as of 2026-07-28.
DEFAULT_VERSION = "2023-12-22"

_DATA_PACKAGE = "esrsdata.vocab.data"


@dataclass(frozen=True)
class Concept:
    """One reportable ESRS concept."""

    qname: str
    key: str
    name: str
    label: str
    data_type: str
    period_type: str
    #: ``ghg_emissions`` or ``energy``: which family of units the value is in,
    #: and therefore which normaliser applies to it.
    unit_family: str


@dataclass(frozen=True)
class Vocabulary:
    """A frozen snapshot of one published taxonomy version."""

    version: str
    namespace: str
    prefix: str
    concepts: dict[str, Concept]
    #: Hashes of the schema and label files this was generated from, so a
    #: published dataset can name the exact taxonomy artefacts behind it.
    source_digests: dict[str, str]

    def __len__(self) -> int:
        return len(self.concepts)

    def __contains__(self, qname: object) -> bool:
        return qname in self.concepts

    def __getitem__(self, qname: str) -> Concept:
        return self.concepts[qname]

    @property
    def qnames(self) -> list[str]:
        return list(self.concepts)

    def by_key(self, key: str) -> Concept:
        for concept in self.concepts.values():
            if concept.key == key:
                return concept
        raise KeyError(f"no concept with key {key!r} in ESRS {self.version}")

    def by_family(self, unit_family: str) -> list[Concept]:
        return [c for c in self.concepts.values() if c.unit_family == unit_family]


def data_files() -> Traversable:
    """Where the shipped taxonomy files live.

    A named seam rather than an inline call: tests need to point the loader at a
    future taxonomy version to prove that adding one requires no code change,
    and that proof is worth an indirection.
    """
    return resources.files(_DATA_PACKAGE)


def available_versions() -> list[str]:
    """Taxonomy versions shipped with this package."""
    files = data_files()
    return sorted(
        entry.name.removeprefix("esrs-").removesuffix(".json")
        for entry in files.iterdir()
        if entry.name.startswith("esrs-") and entry.name.endswith(".json")
    )


@lru_cache(maxsize=8)
def load(version: str = DEFAULT_VERSION) -> Vocabulary:
    """Load a taxonomy version. Cached: the file is immutable once shipped."""
    resource = data_files() / f"esrs-{version}.json"
    if not resource.is_file():
        raise ValueError(
            f"ESRS vocabulary {version!r} is not shipped with this package; "
            f"available: {available_versions()}"
        )
    try:
        payload = json.loads(resource.read_text("utf-8"))
    except OSError as exc:
        raise RuntimeError(f"could not read taxonomy {version!r}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"taxonomy {version!r} is corrupted: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError(f"taxonomy {version!r} must be a JSON object")

    return Vocabulary(
        version=payload["version"],
        namespace=payload["namespace"],
        prefix=payload["prefix"],
        concepts={
            qname: Concept(qname=qname, **fields) for qname, fields in payload["concepts"].items()
        },
        source_digests=payload.get("source_digests", {}),
    )
