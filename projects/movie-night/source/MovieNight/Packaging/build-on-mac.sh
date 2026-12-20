#!/bin/sh
# Run on an Apple silicon Mac with Xcode Command Line Tools, .NET SDK 10.0.404,
# Python 3.11+ and apple-codesign (rcodesign 0.29.0) installed.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
build="$root/build"
mkdir -p "$build"
cd "$root"
if [ "$(uname -s)/$(uname -m)" != "Darwin/arm64" ]; then
    echo "Run this script on an Apple silicon Mac." >&2
    exit 1
fi
python3 Packaging/dependencies.py "$build/downloads" --source-cache "$root/upstream-sources"
dotnet publish Service/MovieNight.csproj -c Release -r osx-arm64 --self-contained true \
    -p:DebugSymbols=false -p:DebugType=None -o "$build/service"
xcrun --sdk macosx clang -arch arm64 -mmacosx-version-min=14.0 -fobjc-arc -fblocks -O2 \
    Native/*.m -framework Cocoa -framework WebKit -framework QuartzCore -framework UniformTypeIdentifiers -o "$build/movie-night"
python3 Packaging/package.py --host "$build/movie-night" --service "$build/service" \
    --rcodesign "$(command -v rcodesign)" --source-cache "$root/upstream-sources" --output "$root/dist"
python3 Packaging/verify_release.py "$root/dist"
echo "Built the app archive and source archive in $root/dist."
