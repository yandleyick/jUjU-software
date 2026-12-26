"""Check real app files and rejection cases in a disposable test directory.
On Windows the Mac link fixtures are read from the ZIP without following them.
This does not exercise Gatekeeper or claim that the Mac app was run.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath


def run(root, name, *args, reject=None, hook=None):
    cmd = ["node"]
    if hook:
        cmd.extend(["--import", hook.as_uri()])
    result = subprocess.run([*cmd, str(root / "verify.mjs"), *map(str, args)], capture_output=True, text=True)
    if reject is None:
        if result.returncode != 0 or "MATCH   " not in result.stdout:
            raise AssertionError((name, result.stdout, result.stderr))
    elif not result.returncode or reject not in result.stderr:
        raise AssertionError((name, result.stdout, result.stderr))
    print("PASS", name)


def mutate(path):
    with path.open("r+b") as out:
        original = out.read(1)
        out.seek(0)
        out.write(bytes([original[0] ^ 1]))


def test(folder, tmp):
    checks = folder / "Verification"
    manifest = json.loads((checks / "release.json").read_text(encoding="utf8"))
    win_zip, = [f["name"] for f in manifest["files"] if f["name"].startswith("Frame-win-x64-") and f["name"].endswith(".zip")]
    if win_zip not in ("Frame-win-x64-0.5.0.zip", "Frame-win-x64-0.5.1.zip"):
        raise ValueError("Unexpected Windows release.")
    if (checks / "verify.mjs").read_bytes() != Path(__file__).with_name("verify.mjs").read_bytes():
        raise ValueError("Unexpected verifier.")
    run(checks, "source downloads", folder / win_zip, folder / "movie night - Apple silicon.zip")
    for path in checks.iterdir():
        if path.is_file():
            shutil.copyfile(path, tmp / path.name)
    win = tmp / "Frame-win-x64"
    with zipfile.ZipFile(folder / win_zip) as z:
        z.extractall(tmp)
    run(tmp, "fresh Windows extraction", "--folder", win)
    item = win / "Frame.Core.dll"
    mutate(item)
    run(tmp, "changed DLL with same length", "--folder", win, reject="Content differs")
    mutate(item)
    extra = win / "zz-unexpected.txt"
    extra.write_bytes(b"unlisted")
    run(tmp, "extra file", "--folder", win, reject="Unexpected item")
    extra.unlink()
    missing = tmp / "held.dll"
    item.rename(missing)
    run(tmp, "missing DLL", "--folder", win, reject="Missing Frame.Core.dll")
    missing.rename(item)
    for name in ["installed-files.txt", "installed-files.txt.sig"]:
        mutate(tmp / name)
        run(tmp, "changed " + name, "--folder", win, reject="Invalid signature on installed-files.txt")
        mutate(tmp / name)
    run(tmp, "restored Windows extraction", "--folder", win)
    mac = tmp / "movie night.app"
    links = []
    with zipfile.ZipFile(folder / "movie night - Apple silicon.zip") as z:
        for info in z.infolist():
            path = tmp / info.filename
            assert mac in path.parents and ".." not in PurePosixPath(info.filename).parts
            path.parent.mkdir(exist_ok=True, parents=True)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                target = z.read(info).decode("ascii")
                links.append(path)
                if os.name == "nt":
                    path.write_bytes(target.encode("ascii"))
                else:
                    path.symlink_to(target)
            else:
                path.write_bytes(z.read(info))
                path.chmod(stat.S_IMODE(mode))
    assert len(links) == 6
    hook = None
    if os.name == "nt":
        # Windows may lack ordinary user symlinks. Model exactly six ZIP link entries.
        # All remaining paths stay real. First prove that flattened links are rejected.
        run(tmp, "Mac symlinks improperly flattened", "--folder", mac, reject="Expected a symbolic link")
        hook = tmp / "link-fixture.mjs"
        hook.write_text("""
import fs from 'node:fs/promises';
import {syncBuiltinESMExports} from 'node:module';
const links = new Set(""" + json.dumps(list(map(str, links))) + """);
const {lstat,readlink,readFile}=fs;
fs.lstat=async (p,...args)=>{
  const st=await lstat(p,...args);
  if(links.has(p))st.isSymbolicLink=()=>true;
  return st;
};
fs.readlink=async (p,...args)=>links.has(p)?readFile(p):readlink(p,...args);
syncBuiltinESMExports();
""", encoding="utf8")
    run(tmp, "Mac package entries and six link targets" + (" (ZIP fixtures)" if hook else ""), "--folder", mac, hook=hook)
    if hook:
        mutate(links[0])
    else:
        links[0].unlink()
        links[0].symlink_to("wrong")
    run(tmp, "changed framework target", "--folder", mac, reject="Content differs", hook=hook)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="FrameFolderCheck-") as directory:
        test(Path(sys.argv[1]).resolve(strict=True), Path(directory).resolve())
