from __future__ import annotations

import re
from pathlib import Path


def test_all_env_vars_documented() -> None:
    root = Path(__file__).parent.parent
    src_dir = root / "src"
    readme_path = root / "README.md"

    # Find all ESRSDATA_[A-Z_]+ variables in src/
    found_vars: set[str] = set()
    env_var_re = re.compile(r"(ESRSDATA_[A-Z_]+)")

    for py_file in src_dir.rglob("*.py"):
        content = py_file.read_text("utf-8")
        found_vars.update(env_var_re.findall(content))

    # Read README.md
    readme_content = readme_path.read_text("utf-8")

    # Assert every found variable is mentioned in README.md
    missing_vars = [var for var in found_vars if var not in readme_content]

    assert not missing_vars, (
        f"The following environment variables are read in src/ but not documented in README.md: {', '.join(missing_vars)}"
    )
