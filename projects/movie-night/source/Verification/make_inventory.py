"""Build a deterministic, signable inventory of both already verified app ZIPs."""
import hashlib
import json
import stat
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath


def digest(data):
    return hashlib.sha256(data).hexdigest()


def describe(folder, entry, mac):
    archive = folder / entry["name"]
    top = "movie night.app" if mac else "Frame-win-x64"
    items = {}
    names = set()
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != entry["sha256"]:
            raise ValueError("Archive changed since signature verification.")
        stream.seek(0)
        with zipfile.ZipFile(stream) as z:
            for info in z.infolist():
                name = info.filename.removeprefix(top + "/")
                path = PurePosixPath(name)
                if (name == info.filename or not name or not name.isascii() or
                        not name.isprintable() or "\\" in name or ":" in name or
                        path.is_absolute() or path.as_posix() != name or
                        ".." in path.parts or name.casefold() in names or info.is_dir()):
                    raise ValueError("Unexpected path " + name)
                names.add(name.casefold())
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    if not mac:
                        raise ValueError("Unexpected link in Windows ZIP.")
                    kind = "link"
                elif stat.S_ISREG(mode) or (not mac and not mode):
                    kind = "exec" if mac and mode & 0o111 else "file"
                else:
                    raise ValueError("Unexpected file type " + name)
                data = z.read(info)
                if kind == "link":
                    target = PurePosixPath(data.decode("ascii"))
                    if target.is_absolute() or ".." in target.parts:
                        raise ValueError("Unexpected link target " + name)
                items[name] = [kind, len(data), digest(data)]
    if not items or any(str(d) in items for n in items for d in PurePosixPath(n).parents):
        raise ValueError("Empty package or path collision.")
    print(f"{top}   {len(items)} entries, {sum(x[0]=='link' for x in items.values())} links")
    return {"archive": entry["name"], "sha256": entry["sha256"], "folder": top, "entries": items}


def main(folder):
    checks = folder / "Verification"
    verifier = checks / "verify.mjs"
    if verifier.read_bytes() != Path(__file__).with_name("verify.mjs").read_bytes():
        raise ValueError("Use the trusted copy of verify.mjs alongside the release list.")
    data = (checks / "release.json").read_bytes()
    subprocess.run(["node", str(verifier)], check=True)
    if (checks / "release.json").read_bytes() != data:
        raise ValueError("The release list changed during verification.")
    entries = json.loads(data)["files"]
    windows, = (x for x in entries if x["name"].startswith("Frame-win-x64-") and x["name"].endswith(".zip"))
    apple, = (x for x in entries if x["name"] == "movie night - Apple silicon.zip")
    result = {"schema": 1, "release": digest(data),
              "apps": [describe(folder, windows, False), describe(folder, apple, True)]}
    raw = (json.dumps(result, ensure_ascii=True, separators=(",", ":"), sort_keys=True) + "\n").encode("ascii")
    if len(raw) > 131072:
        raise ValueError("Inventory is too large to sign as a text report.")
    output = checks / "installed-files.txt"
    if output.exists():
        if output.read_bytes() != raw:
            raise ValueError("Existing inventory differs. Use a fresh folder.")
        print("Existing inventory reproduced byte for byte.")
    else:
        with output.open("xb") as dst:
            dst.write(raw)
        print("Inventory ready for signing.")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
