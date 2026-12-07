"""Placeholder adapter for the European Single Access Point.

ESAP is not a usable source and will not be one for some time. This module
exists so that the fact is recorded in code, with its dates, rather than
rediscovered later.

What actually happened on 2026-07-10 was the *inbound* leg: collection bodies
began transmitting to ESMA under CIR (EU) 2025/1339, which specifies SFTP and
HTTPS transfer with ESMA-controlled access. The public platform is a separate
obligation: Regulation (EU) 2023/2859 Art. 1(1) requires ESMA to establish and
operate ESAP **by 2027-07-10**. As of 2026-07-28 there is no public host
(``esap.esma.europa.eu`` answers 403, ``esap.europa.eu`` does not resolve) and
no published API specification - CIR (EU) 2025/1338 Art. 1 describes the future
API in four bullets with no protocol, endpoint or schema.

Sustainability statements arrive later still: Art. 33a of Directive 2013/34/EU,
inserted by Art. 9 of Directive (EU) 2023/2864, applies **from 2028-01-10**.
Listed issuers leak in earlier through the Transparency Directive route, since
the annual financial report contains the management report which contains the
sustainability statement.

One further caveat worth remembering before assuming free bulk access: Art. 8(2)
of Regulation (EU) 2023/2859 permits cost-based fees for bulk search and
download.
"""

from __future__ import annotations

import pandas as pd

__all__ = ["Esap"]

PLATFORM_OPERATIONAL_BY = "2027-07-10"
SUSTAINABILITY_DATA_FROM = "2028-01-10"


class Esap:
    """Not implemented, deliberately. See the module docstring for the dates."""

    name = "esap"
    licence = "Unknown. Reg (EU) 2023/2859 Art. 8(2) permits cost-based fees for bulk access."

    def index(self, **_kwargs: object) -> pd.DataFrame:
        raise NotImplementedError(
            "ESAP has no public interface. The platform is due to be operational by "
            f"{PLATFORM_OPERATIONAL_BY} and CSRD sustainability statements enter it from "
            f"{SUSTAINABILITY_DATA_FROM} (Directive 2013/34/EU Art. 33a). "
            "Use source='filings.xbrl.org' instead."
        )
