"""Verify the paired release archives against this checkout and signed resources."""
import argparse
import hashlib
import plistlib
import posixpath
import stat
import zipfile
from pathlib import Path, PurePosixPath

from dependencies import QBIT_SHA, ROOT, SOURCES, VLCKIT_SHA
from macho import inspect, slices
from package import PREFIX, SHARED, dependency_check, source_inputs


def require(condition, label):
    if not condition:
        raise ValueError("Verification failed: " + label)


def inventory(archive, prefix):
    entries = {}
    for entry in archive.infolist():
        path = entry.filename.removeprefix(prefix)
        require(entry.filename.startswith(prefix) and path and not path.startswith("/") and "\\" not in path and
                path == PurePosixPath(path).as_posix() and ".." not in PurePosixPath(path).parts, path)
        require(path not in entries and entry.create_system == 3, path)
        require(not path.endswith((".db", ".sqlite", ".log", ".pfx", ".key", ".cookie", ".pyc", ".pdb")), path)
        entries[path] = entry
    require(len({p.casefold() for p in entries}) == len(entries), "duplicate case-insensitive paths")
    return entries


def verify_app(filename, service=None):
    with zipfile.ZipFile(filename) as z:
        entries = inventory(z, PREFIX)
        def read(name):
            return z.read(entries[name])

        info = read("Info.plist")
        require(info == (ROOT/"Packaging/Info.plist").read_bytes(), "Info.plist")
        plist = plistlib.loads(info)
        require(plist["CFBundleIdentifier"] == "app.movienight.desktop" and
                plist["LSMinimumSystemVersion"] == "14.0", "app identity or deployment target")
        seal = read("_CodeSignature/CodeResources")
        manifest = plistlib.loads(seal)
        files = manifest["files2"]
        fw = "Frameworks/VLCKit.framework"
        main = fw + "/Versions/A/VLCKit"
        fw_seal = read(fw + "/Versions/A/_CodeSignature/CodeResources")
        fw_info = read(fw + "/Versions/A/Resources/Info.plist")
        for rel, item in plistlib.loads(fw_seal)["files2"].items():
            require(hashlib.sha256(read(fw + "/Versions/A/" + rel)).digest() == item["hash2"], rel)
        require(hashlib.sha256(read(main)).hexdigest() == VLCKIT_SHA, "VLCKit")
        require(hashlib.sha256(read("Helpers/qbittorrent-nox")).hexdigest() == QBIT_SHA, "qBittorrent")
        require(read("Resources/MovieNight.icns")[:4] == b"icns", "icon")
        require(read("Resources/read-source.js") == (ROOT/"Native/read-source.js").read_bytes(), "source bridge")
        require("Resources/Web/together.html" in entries, "Friends document")
        for parent in [ROOT/"Web", SHARED/"Web"]:
            for f in parent.rglob("*"):
                if f.is_file() and not f.name.startswith("."):
                    require(read("Resources/Web/"+f.relative_to(parent).as_posix()) == f.read_bytes(), f.name)
        links, binaries, sealed = 0, set(), set()
        for name, entry in entries.items():
            mode = entry.external_attr >> 16
            data = read(name)
            if stat.S_ISLNK(mode):
                require(name.startswith(fw+"/"), "unexpected link " + name)
                links += 1
                target = posixpath.normpath(posixpath.join(posixpath.dirname(name),data.decode()))
                target = target.replace("/Versions/Current/", "/Versions/A/")
                require(target.startswith(fw+"/Versions/A") and
                        (target in entries or any(n.startswith(target+"/") for n in entries)), name)
            else:
                require(stat.S_ISREG(mode), "unexpected file type " + name)
            if service and name.startswith("Helpers/service/"):
                original = service / name.removeprefix("Helpers/service/")
                require(original.read_bytes() == data, "published service differs " + name)
            if name in ("_CodeSignature/CodeResources", "Info.plist"):
                continue
            if name.startswith(fw+"/") and name != main:
                continue
            if name == "MacOS/movie-night":
                special = {1: info, 3: seal}
            elif name == main:
                special = {1: fw_info, 3: fw_seal}
            else:
                special = None
            local_id = plist["CFBundleIdentifier"] if name == "MacOS/movie-night" else None
            images = inspect(data, special, local_id) if slices(data) else []
            if images:
                require(mode & stat.S_IXUSR, "non-executable binary " + name)
                require(any(image["cpu"] == 0x0100000c for image in images), "missing arm64 " + name)
                for image in images:
                    dependency_check(name, image, entries)
                binaries.add(name)
            if name == "MacOS/movie-night":
                continue
            key = fw if name == main else name
            row = files[key]
            sealed.add(key)
            if images:
                hashes = [h for image in images for _,h in image["hashes"]]
                require(row["cdhash"] in hashes and any(h.hex() in row["requirement"] for h in hashes), key)
            else:
                require(hashlib.sha256(data).digest() == row["hash2"], key)
            if name.startswith("Resources/"):
                require(hashlib.sha1(data).digest() == manifest["files"][name], name)
        required = {"MacOS/movie-night", "Helpers/service/movie-night-service", "Helpers/qbittorrent-nox", main}
        require(required <= binaries, "native executables")
        require(sealed == set(files) and links == 6, "resource manifest or framework links")
        print(f"movie night {plist['CFBundleShortVersionString']} verified. {len(entries)} app entries, "
              f"{len(binaries)} Mach-O binaries, {links} framework links and {len(sealed)} sealed resources.")


def verify_source(filename):
    with zipfile.ZipFile(filename) as z:
        entries = inventory(z, "movie night source/")
        files = dict(source_inputs())
        require(set(entries) == set(files) | {"upstream-sources/" + n for n in SOURCES}, "source inventory")
        for name, path in files.items():
            require(z.read(entries[name]) == path.read_bytes(), name)
        for name, (_, expected) in SOURCES.items():
            with z.open(entries["upstream-sources/" + name]) as f:
                require(hashlib.file_digest(f, "sha256").hexdigest() == expected, name)
        require({"Shared/Watch/WatchHub.cs", "Shared/Web/together.html", "Service/packages.lock.json",
                 "Native/Together.m", "Native/Transport.h"} <= set(entries), "standalone source")
        print(f"Verified {len(entries)} source entries including {len(SOURCES)} pinned upstream source archives.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("directory", type=Path)
    cli.add_argument("--service", type=Path, help="Compare bundled files to this exact published service.")
    args = cli.parse_args()
    app = args.directory/"movie night - Apple silicon.zip"
    source = args.directory/"movie night - source.zip"
    verify_app(app, args.service)
    verify_source(source)
    for path in (app,source):
        with path.open("rb") as file:
            print(hashlib.file_digest(file, "sha256").hexdigest(), " ", path.name, sep="")
