"""The output shown in the README must be what the code prints."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


def run(*args: str) -> str:
    command = [sys.executable, "-X", "utf8", *args]
    return subprocess.run(command, capture_output=True, encoding="utf-8", check=True, timeout=20).stdout


def test_readme_example():
    match = re.search(r"```python\n(.*?)```\n\nOutput:\n\n```\n(.*?)```", README, re.DOTALL)
    assert run("-c", match[1]) == match[2]


def test_summarise_page_example():
    assert f"summarise_page.py\n{run(str(ROOT / 'examples' / 'summarise_page.py'))}```" in README
