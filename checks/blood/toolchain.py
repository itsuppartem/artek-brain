"""Fetch only on request. Check every cached file before use in a fresh workspace."""

import hashlib
import platform
import subprocess
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = "0.0.28"
VERIFY_REV = "c3b7430d145ebedb7248e0b92a86780d14c8c211"
ARCHIVES = {
    ("Darwin", "arm64"): ("macos-arm64", "67037f4b13d6e8eacfd9f320dac2a02f9f6fe393263bed06d02ba281db2d9ee1"),
    ("Linux", "x86_64"): ("linux-x86_64", "6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b"),
    ("Linux", "aarch64"): ("linux-arm64", "657610f36a2c0b04148a651f2f1308f58ef304e11f2991a4b7e0ad2207db1bce"),
}


def checked(path: Path, digest: str, url: str, fetch: bool) -> Path:
    def validate(file: Path) -> None:
        with file.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                raise SystemExit(f"SHA-256 mismatch: {path}. Remove the cached file and retry --fetch.")

    if path.exists():
        validate(path)
        return path
    if not fetch:
        raise SystemExit(f"Missing {path}. Run with --fetch once to populate this cache.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        part = Path(tmp) / "download"
        subprocess.run(
            ["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "2",
             "--max-time", "300", "-o", str(part), url],
            check=True,
        )
        validate(part)
        part.replace(path)
    return path


def prepare(work: Path, cache: Path, fetch: bool) -> Path:
    host = platform.system(), platform.machine()
    if host not in ARCHIVES:
        raise SystemExit(f"No pinned Blood archive for {host}")
    target, digest = ARCHIVES[host]
    name = f"blood-{VERSION}-{target}.tar.gz"
    url = f"https://github.com/anomalyco/blood/releases/download/v{VERSION}/{name}"
    archive = checked(cache / name, digest, url, fetch)
    with tarfile.open(archive, "r:gz") as package:
        package.extractall(work / "toolchain", filter="data")

    base = f"https://raw.githubusercontent.com/anomalyco/blood/{VERIFY_REV}/pkg/verify"
    for line in (HERE / "verify.sha256").read_text().splitlines():
        sha, relative = line.split()
        src = checked(cache / VERIFY_REV / relative, sha, f"{base}/{relative}", fetch)
        dest = work / "workspace" / "verify" / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(src.read_bytes())
    return work / "toolchain" / "blood"
