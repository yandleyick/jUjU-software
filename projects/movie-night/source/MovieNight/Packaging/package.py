"""Build macOS ZIPs on Windows or macOS, preserving the vendor framework link layout."""
import argparse
import hashlib
import os
import plistlib
import posixpath
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path

from dependencies import ROOT, SOURCES, QBIT_SHA, VLCKIT_SHA, verify_file
from macho import inspect, slices

PREFIX = "movie night.app/Contents/"
SHARED = ROOT/"Shared" if (ROOT/"Shared/Watch").is_dir() else ROOT.parent/"Shared"
REG = stat.S_IFREG | 0o644
EXE = stat.S_IFREG | 0o755


def signed_nested(images):
    # Pin the exact CodeDirectory identities across all slices of this embedded item.
    best = [max(image["hashes"], key=lambda value: value[0])[1] for image in images]
    return {"cdhash": best[0], "requirement": " or ".join('cdhash H"'+h.hex()+'"' for h in best)}


def seal(contents, images):
    legacy, modern = {}, {}
    for name, (_, data) in contents.items():
        if name in ("MacOS/movie-night","Info.plist") or name.startswith("Frameworks/"):
            continue
        if name.startswith("Resources/"):
            legacy[name] = hashlib.sha1(data).digest()
        modern[name] = signed_nested(images[name]) if name in images else {"hash2": hashlib.sha256(data).digest()}
    fw = "Frameworks/VLCKit.framework"
    modern[fw] = signed_nested(images[fw+"/Versions/A/VLCKit"])
    rules = {"^Resources/": True, "^version.plist$": True}
    rules2 = {"^.*": True, "^[^/]+$": {"nested": True,"weight": 10},
        "^(Frameworks|SharedFrameworks|PlugIns|Plug-ins|XPCServices|Helpers|MacOS|Library/(Automator|Spotlight|LoginItems))/": {"nested":True,"weight":10},
        "^Info\\.plist$": {"omit":True,"weight":20}, "^PkgInfo$": {"omit":True,"weight":20},
        "^Resources/": {"weight":20}, "^version\\.plist$": {"weight":20},
        "^(.*/)?\\.DS_Store$": {"omit":True,"weight":2000}}
    return plistlib.dumps({"files":legacy,"files2":modern,"rules":rules,"rules2":rules2})


def zip_entry(archive, name, mode, data):
    info = zipfile.ZipInfo(name, (2026,12,20,0,0,0))
    info.create_system = 3
    info.external_attr = mode << 16
    archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=5)


def sign(rcodesign, file, *args):
    subprocess.run([str(rcodesign.resolve()), "sign", *map(str,args), file.name], cwd=file.parent, check=True)


def dependency_check(name, image, contents):
    if image["minimum"] is None or image["minimum"] > (14<<16):
        raise ValueError("macOS minimum exceeds target: " + name)
    loader = posixpath.dirname(name)
    def expand(path):
        return posixpath.normpath(path.replace("@loader_path",loader).replace("@executable_path","MacOS"))
    for dep in image["dependencies"]:
        if dep.startswith(("/usr/lib/","/System/Library/")):
            continue
        chances = [expand(dep)]
        if dep.startswith("@rpath/"):
            chances = [expand(r+"/"+dep[7:]) for r in image["paths"]]
        if not any(location in contents for location in chances):
            raise ValueError(f"Unresolved library {dep} for {name}")


def build_app(args, target, scratch):
    entries = {}
    def add(name, source, mode=REG):
        if name in entries or source.is_symlink():
            raise ValueError("Duplicated or linked app input " + name)
        entries[name] = (mode, source.read_bytes())
    add("Info.plist", ROOT/"Packaging/Info.plist")
    add("MacOS/movie-night", args.host, EXE)
    add("Resources/MovieNight.icns", ROOT/"Packaging/MovieNight.icns")
    add("Resources/read-source.js", ROOT/"Native/read-source.js")
    add("Resources/LICENSE", ROOT/"LICENSE")
    for root in [ROOT/"Web", SHARED/"Web", ROOT/"Licenses"]:
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.name.startswith("."):
                add("Resources/"+root.name+"/"+path.relative_to(root).as_posix(),path)
    add("Resources/Licenses/THIRD-PARTY-NOTICES.txt",ROOT/"Packaging/THIRD-PARTY-NOTICES.txt")
    add("Resources/Licenses/YouTubeTools.md",SHARED/"YouTubeTools/README.md")
    if not all("Resources/Web/together."+kind in entries for kind in ("html", "css", "js")):
        raise ValueError("The Friends panel is missing.")
    qbit = ROOT/"vendor/qbit/qbittorrent-nox"
    verify_file(qbit,QBIT_SHA)
    add("Helpers/qbittorrent-nox",qbit,EXE)
    for file in sorted(args.service.rglob("*")):
        if file.is_file() and file.suffix not in (".pdb",".dbg"):
            data = file.read_bytes()
            entries["Helpers/service/"+file.relative_to(args.service).as_posix()] = (EXE if slices(data) else REG,data)
    with zipfile.ZipFile(ROOT/"vendor/player/VLCKit.framework.zip") as z:
        for item in z.infolist():
            if item.is_dir(): continue
            if not item.filename.startswith("VLCKit.framework/") or ".." in item.filename.split("/"):
                raise ValueError("Unexpected framework entry " + item.filename)
            entries["Frameworks/"+item.filename] = (item.external_attr>>16, z.read(item))
    framework = "Frameworks/VLCKit.framework/Versions/A/VLCKit"
    if hashlib.sha256(entries[framework][1]).hexdigest() != VLCKIT_SHA:
        raise ValueError("VLCKit framework binary mismatch")
    versioned = "Frameworks/VLCKit.framework/Versions/A/"
    framework_seal = entries[versioned+"_CodeSignature/CodeResources"][1]
    inspect(entries[framework][1], {1:entries[versioned+"Resources/Info.plist"][1],3:framework_seal})
    for rel, values in plistlib.loads(framework_seal)["files2"].items():
        if hashlib.sha256(entries[versioned+rel][1]).digest() != values["hash2"]:
            raise ValueError("Invalid framework resource: " + rel)
    info = plistlib.loads(entries["Info.plist"][1])
    if info["CFBundleExecutable"] != "movie-night" or info["LSMinimumSystemVersion"] != "14.0":
        raise ValueError("Unexpected host or target in Info.plist")
    images = {}
    for name, (mode,data) in list(entries.items()):
        if not slices(data): continue
        try:
            slices_info = inspect(data)
        except ValueError:
            if not name.startswith("Helpers/service/"): raise
            repair = scratch/Path(name).name
            repair.write_bytes(data)
            sign(args.rcodesign,repair)
            data = repair.read_bytes()
            slices_info = inspect(data)
            entries[name] = (mode,data)
        if not any(image["cpu"] == 0x0100000c for image in slices_info):
            raise ValueError("Apple silicon slice is missing in " + name)
        for image in slices_info: dependency_check(name,image,entries)
        images[name] = slices_info
    for required in ("MacOS/movie-night","Helpers/service/movie-night-service","Helpers/qbittorrent-nox",framework):
        if required not in images: raise ValueError("Missing native binary " + required)
    codes = seal(entries,images)
    codes_file = scratch/"CodeResources"
    codes_file.write_bytes(codes)
    host = scratch/"movie-night"
    host.write_bytes(entries["MacOS/movie-night"][1])
    (scratch/"Info.plist").write_bytes(entries["Info.plist"][1])
    # Relative paths avoid rcodesign interpreting a Windows drive colon as a signing scope.
    sign(args.rcodesign,host,"--binary-identifier",info["CFBundleIdentifier"],
         "--info-plist-file","Info.plist","--code-resources-file","CodeResources")
    host_data = host.read_bytes()
    inspect(host_data,{1:entries["Info.plist"][1],3:codes},info["CFBundleIdentifier"])
    entries["MacOS/movie-night"] = (EXE,host_data)
    entries["_CodeSignature/CodeResources"] = (REG,codes)
    with zipfile.ZipFile(target,"w") as z:
        for name,(mode,data) in sorted(entries.items()): zip_entry(z,PREFIX+name,mode,data)
    with zipfile.ZipFile(target) as z:
        if z.testzip() is not None: raise ValueError("Corrupt app ZIP")
        for item in z.infolist():
            mode,data = entries[item.filename[len(PREFIX):]]
            if item.create_system != 3 or item.external_attr>>16 != mode or z.read(item) != data:
                raise ValueError("Archive changed content or permissions: "+item.filename)
    print(f"Verified {len(entries)} app entries, {len(images)} Mach-O files and {sum(stat.S_ISLNK(m) for m,_ in entries.values())} framework links")


def source_inputs():
    """The source ZIP is standalone in both a checkout and a standalone rebuild."""
    yield "README.md", ROOT/"README.md"
    yield "LICENSE", ROOT/"LICENSE"
    excluded = {"bin","obj","__pycache__","node_modules"}
    valid = {".m",".h",".c",".cs",".csproj",".css",".js",".mjs",".html",".py",".sh",".icns",".plist",
             ".svg",".woff2",".txt",".md"}
    for name in ("Core","Engine","Licenses","Native","Packaging","Service","Tests","Web"):
        for path in sorted((ROOT/name).rglob("*")):
            rel = path.relative_to(ROOT)
            if not path.is_file() or path.name.startswith(".") or set(rel.parts)&excluded:
                continue
            if name == "Licenses" or path.suffix.lower() in valid or path.name == "packages.lock.json":
                yield rel.as_posix(), path
    for name in ("Watch", "Web"):
        for path in sorted((SHARED/name).rglob("*")):
            rel = path.relative_to(SHARED)
            if path.is_file() and path.suffix.lower() in valid and not set(rel.parts)&excluded:
                yield "Shared/"+rel.as_posix(), path
    yield "Shared/YouTubeTools/README.md", SHARED/"YouTubeTools/README.md"


def build_source(source_dir, target):
    with zipfile.ZipFile(target,"w") as z:
        for rel,path in source_inputs():
            if path.is_symlink(): raise ValueError("Unexpected source link: "+rel)
            zip_entry(z,"movie night source/"+rel,EXE if path.suffix == ".sh" else REG,path.read_bytes())
        for name,(_,digest) in SOURCES.items():
            file = source_dir/name
            verify_file(file,digest)
            zip_entry(z,"movie night source/upstream-sources/"+name,REG,file.read_bytes())
    with zipfile.ZipFile(target) as z:
        if z.testzip() is not None: raise ValueError("Corrupt source ZIP")


if __name__ == "__main__":
    cmd = argparse.ArgumentParser()
    cmd.add_argument("--host",type=Path,required=True)
    cmd.add_argument("--service",type=Path,required=True)
    cmd.add_argument("--rcodesign",type=Path,required=True)
    cmd.add_argument("--source-cache",type=Path,required=True)
    cmd.add_argument("--output",type=Path,required=True)
    args=cmd.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output) as temp:
        scratch=Path(temp)
        app=scratch/"movie night - Apple silicon.zip"
        src=scratch/"movie night - source.zip"
        build_app(args,app,scratch)
        build_source(args.source_cache,src)
        for file in (app,src):
            os.replace(file,args.output/file.name)
