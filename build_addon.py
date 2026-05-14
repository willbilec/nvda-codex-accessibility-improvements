"""Build the Codex Accessibility NVDA add-on package."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"


def read_manifest() -> dict[str, str]:
	manifest = {}
	for line in (ROOT / "manifest.ini").read_text(encoding="utf-8").splitlines():
		line = line.strip()
		if not line or line.startswith("#"):
			continue
		key, separator, value = line.partition("=")
		if not separator:
			continue
		manifest[key.strip()] = value.strip()
	return manifest


def build() -> Path:
	manifest = read_manifest()
	name = manifest["name"]
	version = manifest["version"]
	output = DIST / f"{name}-{version}.nvda-addon"

	DIST.mkdir(exist_ok=True)
	if output.exists():
		output.unlink()

	packageFiles = {
		ROOT / "manifest.ini": "manifest.ini",
		ROOT / "COPYING.txt": "COPYING.txt",
		ROOT / "addon" / "globalPlugins" / "codexAccessibility.py": "globalPlugins/codexAccessibility.py",
		ROOT / "doc" / "en" / "readme.html": "doc/en/readme.html",
	}

	with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
		for path, archiveName in packageFiles.items():
			archive.write(path, archiveName)

	return output


if __name__ == "__main__":
	print(build())
