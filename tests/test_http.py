import pytest

import esrsdata
from esrsdata._http import user_agent


def test_user_agent_custom_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ESRSDATA_USER_AGENT", "custom-agent")
    assert user_agent() == "custom-agent"


def test_user_agent_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ESRSDATA_USER_AGENT", raising=False)
    monkeypatch.setattr(esrsdata, "__version__", "1.2.3")
    assert user_agent() == "esrsdata/1.2.3"
