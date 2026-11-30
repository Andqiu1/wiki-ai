"""
Build the two downloadable editions of Wiki AI as zips in dist-release/:

  wiki-ai-2-keep-existing.zip   reuses an existing Wikipedia file and DeepSeek model
  wiki-ai-2-clean-install.zip   downloads everything from scratch

Each zip is a copy of this repository without the developer folders, with wikiai/edition.txt set to the
edition and a README.md made from release/readme_template.md. Run from anywhere:

  python release/package.py
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "dist-release"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from editions import editions  # noqa: E402

# Never shipped to users: developer folders and files, build output, caches
SKIP = shutil.ignore_patterns("__pycache__", ".venv", ".build-venv", "dist", "dist-release", "build-output",
                              ".git", ".pytest_cache", "release", "devtools", "docs", "CLAUDE.md", "LESSONS.md", ".gitignore", ".gitattributes",
                              ".DS_Store", "*.pyc", "*.zip", ".tools")


def main():
    tpl = (REPO / "release" / "readme_template.md").read_text("utf-8")
    version = re.search(r'__version__ = "([^"]+)"', (REPO / "wikiai" / "__init__.py").read_text()).group(1)
    OUT.mkdir(exist_ok=True)
    for edition, values in editions.items():
        folder = values["FOLDER"]
        dest = OUT / folder
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(REPO, dest, ignore=SKIP)
        (dest / "wikiai" / "edition.txt").write_text(edition + "\n")
        text = tpl.replace("{VERSION}", version)
        for key, val in values.items():
            text = text.replace("{" + key + "}", val)
        assert not re.search(r"\{(EDITION|FOLDER|MODEL_RM|VERSION)", text), "unfilled placeholder in the README"
        (dest / "README.md").write_text(text, "utf-8")
        for f in ("Start Wiki AI.command", "Install Wiki AI.command", "build/build_mac.sh"):
            os.chmod(dest / f, 0o755)
        for f in ("Start Wiki AI.bat", "Install Wiki AI.bat"):
            bat = (dest / f).read_bytes()
            assert b"\r\n" in bat and b"\n" not in bat.replace(b"\r\n", b""), f"{f} must keep CRLF endings"
        z = OUT / f"{folder}.zip"
        z.unlink(missing_ok=True)
        subprocess.run(["zip", "-qr", z.name, folder, "-x", "*/__pycache__/*"], cwd=OUT, check=True)
        print(f"{z}  {z.stat().st_size:,} bytes  (version {version}, edition {edition})")


if __name__ == "__main__":
    main()
