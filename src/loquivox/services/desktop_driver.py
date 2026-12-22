"""
The one version of Cua Driver the desktop plugin runs, and how it gets there.

Standard library only: fetching it starts nothing else of Loquivox.

    python -m loquivox.services.desktop_driver --install
"""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Callable

VERSION = "0.84.1"
URL = (f"https://github.com/trycua/cua/releases/download/cua-driver-rs-v{VERSION}/"
       f"cua-driver-rs-{VERSION}-linux-x86_64-binary.tar.gz")
ARCHIVE_SHA256 = "264a2e629ecb3d3b5217d361f604f043cba6883fafc439c0deb0a02d48b40a3a"
BINARY_SHA256 = "a2c1c2de1b92851b8a90d68b5a36c6731638a1ce0b6b6557e81b4b77a7112e23"


def driver_path() -> Path:
    override = os.environ.get("LOQUIVOX_CUA_DRIVER")     # the bench's copy; same checksum
    if override:
        return Path(override)
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "loquivox" / f"cua-driver-{VERSION}" / "cua-driver"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def install(log: Callable[[str], None] = print) -> Path:
    """Fetch the pinned release, check it, keep the one binary. An explicit gesture."""
    if platform.machine() != "x86_64":
        raise RuntimeError(f"no pinned Cua Driver for {platform.machine()}")
    target = driver_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "driver.tar.gz"
        log(f"⬇️  {URL}")
        with urllib.request.urlopen(URL, timeout=60) as response, open(archive, "wb") as out:
            shutil.copyfileobj(response, out)
        if sha256(archive) != ARCHIVE_SHA256:
            raise RuntimeError("the download does not match the pinned checksum: nothing installed")
        with tarfile.open(archive) as tar:
            member = next(m for m in tar.getmembers() if Path(m.name).name == "cua-driver" and m.isfile())
            binary = Path(tmp) / "cua-driver"
            binary.write_bytes(tar.extractfile(member).read())
        if sha256(binary) != BINARY_SHA256:
            raise RuntimeError("the binary does not match the pinned checksum: nothing installed")
        binary.chmod(0o755)
        binary.replace(target)
    log(f"✓ Cua Driver {VERSION}: {target}")
    return target


if __name__ == "__main__":
    if sys.argv[1:] == ["--install"]:
        install()
    else:
        print("usage: python -m loquivox.services.desktop_driver --install")
