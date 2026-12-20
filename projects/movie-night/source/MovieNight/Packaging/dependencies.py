"""Fetch pinned redistribution archives and prepare the two native engines."""
import argparse
import hashlib
import shutil
import stat
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VLC_PACKAGE = "VLCKit-3.7.3-319ed2c0-79128878.tar.xz"
QBIT_PACKAGE = "qbittorrent-nox-5.2.4-arm64.tar.gz"
SOURCES = {
    "qbittorrent-nox-5.2.4-source.tar": ("https://nagornyi.su/lizard/qbt/qbittorrent-nox-5.2.4-source.tar",
        "85a6bdfa6c6c286a65b73b62a2a0ab4453591c2c95469aaac1b40a7f28953461"),
    "VLCKit-319ed2c0.tar.gz": ("https://code.videolan.org/videolan/VLCKit/-/archive/319ed2c0/VLCKit-319ed2c0.tar.gz",
        "086c85c3a836e996b573c70eff97a7e392079e3d8ea7702052711811587416f4"),
    "vlc-79128878.tar.gz": ("https://code.videolan.org/videolan/vlc/-/archive/79128878/vlc-79128878.tar.gz",
        "7d41aa364f4f5e25d8e4b447f1a87caedfbd96973e071f642ba455e9f45df8cf"),
}
BINARIES = {
    VLC_PACKAGE: ("https://download.videolan.org/pub/cocoapods/prod/" + VLC_PACKAGE,
        "019afdae4e2e2d0f3ac325fac8f7ba0af25dca70b9d157df7d60db88e0be8e5d"),
    QBIT_PACKAGE: ("https://nagornyi.su/lizard/qbt/" + QBIT_PACKAGE,
        "fc65a68518cf3e4493f6d2d9c2524e98c77fe424fef6b31875eefea8a574de84"),
}
QBIT_SHA = "81170f084ebd2b9cbcd1aa0b5b30a836e528bd925ef9f766b1747254634fae39"
VLCKIT_SHA = "920dac24fa9fa31d03c3aae4b49bf605d2eec4fa6f35187c46b67242bca2f43a"


def verify_file(path, expected):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != expected:
        raise ValueError("SHA-256 mismatch: " + str(path))


def acquire(directory, archives):
    directory.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in archives.items():
        target = directory / name
        if not target.exists():
            temp = target.with_suffix(".part")
            with urllib.request.urlopen(url, timeout=90) as response, temp.open("wb") as output:
                shutil.copyfileobj(response, output)
            verify_file(temp, digest)
            temp.replace(target)
        verify_file(target, digest)


def prepare(cache):
    acquire(cache, BINARIES)
    path = ROOT / "vendor/qbit/qbittorrent-nox"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(cache / QBIT_PACKAGE) as archive, path.open("wb") as output:
        shutil.copyfileobj(archive.extractfile("qbittorrent-nox"), output)
    verify_file(path, QBIT_SHA)
    path.chmod(0o755)
    prefix = "VLCKit - binary package/VLCKit.xcframework/macos-arm64_x86_64/"
    with tarfile.open(cache / VLC_PACKAGE) as source, zipfile.ZipFile(
            ROOT / "vendor/player/VLCKit.framework.zip","w",zipfile.ZIP_DEFLATED) as out:
        for member in source:
            if not member.name.startswith(prefix+"VLCKit.framework/") or member.isdir():
                continue
            attr = zipfile.ZipInfo(member.name[len(prefix):])
            attr.create_system = 3
            attr.external_attr = ((stat.S_IFLNK if member.issym() else stat.S_IFREG) | member.mode) << 16
            content = member.linkname.encode() if member.issym() else source.extractfile(member).read()
            out.writestr(attr, content, compress_type=zipfile.ZIP_DEFLATED)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("cache", type=Path)
    cli.add_argument("--source-cache", type=Path)
    args = cli.parse_args()
    prepare(args.cache)
    if args.source_cache:
        acquire(args.source_cache,SOURCES)
