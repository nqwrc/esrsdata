from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from esrsdata.sources import SOURCES

logger = logging.getLogger(__name__)


def _cmd_sources(args: argparse.Namespace) -> int:
    if args.output:
        import json

        out = Path(args.output)
        data = [
            {"name": name, "licence": registered.licence}
            for name, registered in sorted(SOURCES.items())
        ]
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.suffix == ".csv":
                import pandas as pd

                pd.DataFrame(data).to_csv(out, index=False)
            else:
                with out.open("w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
            print(f"wrote {out}", file=sys.stderr)
        except OSError as exc:
            logger.error("Failed to write sources", exc_info=exc)
            print(f"Could not write sources to {out}: {exc}", file=sys.stderr)
            return 1
    else:
        for name, registered in sorted(SOURCES.items()):
            print(f"{name}\n  licence: {registered.licence}\n")
    return 0
