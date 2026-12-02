"""Build a portable executable containing just the game and its collector."""
import shutil
import tempfile
import zipapp
from pathlib import Path

from house import ASSETS

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "dist" / "warden-house.pyz"


def build():
    OUTPUT.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for name in (*ASSETS, "house.py", "discovery.py", "agent_bridge.py",
                      "importer.py", "hostapd_importer.py", "LICENSE", "PHASER-LICENSE.md", "README.md"):
            shutil.copyfile(ROOT/name, Path(tmp)/name)
        zipapp.create_archive(tmp, OUTPUT, interpreter="/usr/bin/env python3", main="house:main", compressed=True)
    print(OUTPUT)


if __name__ == "__main__":
    build()
