"""Smoke test the published .NET companion over its actual JSONL protocol.

Pass --service PATH to its apphost, or --service PATH.dll --dotnet PATH.
The only live network traffic is the companion's public catalog metadata. Tracker
searches use in-memory synthetic HTML, and no torrent or engine is provided.
"""
import argparse
from datetime import date
from html import escape
import json

from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit, unquote_to_bytes


class Sidecar:
    def __init__(self, command, root):
        self.command = command
        self.root = root
        self.counter = 0
        self.incoming = queue.Queue()
        self.pending = {}
        self.events = []
        self.fetch_count = 0
        self.stderr = []
        self.process = subprocess.Popen([*command, str(root / "support"), str(root / "movies"),
                                        str(root / "no-engine-installed")],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding="utf-8", bufsize=1)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.errors = threading.Thread(target=lambda: self.stderr.extend(self.process.stderr), daemon=True)
        self.errors.start()

    def _read(self):
        try:
            for line in self.process.stdout:
                self.incoming.put(json.loads(line))
        finally:
            self.incoming.put(None)

    def send(self, value):
        self.process.stdin.write(json.dumps(value, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def request(self, method, **params):
        self.counter += 1
        key = f"smoke-{self.counter}"
        self.send({"id": key, "method": method, "params": params})
        return key

    def next(self, timeout=60):
        try:
            item = self.incoming.get(timeout=timeout)
        except queue.Empty as ex:
            raise AssertionError("Timed out waiting for sidecar output") from ex
        if item is None:
            raise AssertionError(f"Sidecar exited unexpectedly ({self.process.poll()}). " + "".join(self.stderr)[-1200:])
        if "fetchId" in item:
            self.fetch_count += 1
            uri = urlsplit(item["url"])
            assert uri.scheme == "https" and uri.netloc == "rutracker.org", uri
            assert uri.path in ("/forum/tracker.php", "/forum/viewtopic.php"), uri
            assert item["bytes"] is False, "Unexpected request for torrent bytes"
        return item

    def wait(self, key, fetch=None, timeout=60):
        deadline = time.monotonic() + timeout
        while key not in self.pending:
            item = self.next(max(0.01, deadline - time.monotonic()))
            if "fetchId" in item:
                if fetch is None:
                    raise AssertionError("Unexpected tracker fetch: " + item["url"])
                self.send({"fetchId": item["fetchId"], **fetch(item)})
            elif "eventName" in item:
                self.events.append(item)
            else:
                assert item["id"] not in self.pending, "Duplicate request reply"
                self.pending[item["id"]] = item
        return self.pending.pop(key)

    def call(self, method, fetch=None, **params):
        return self.wait(self.request(method, **params), fetch)

    def hold(self):
        deadline = time.monotonic() + 60
        while True:
            item = self.next(max(0.01, deadline - time.monotonic()))
            if "fetchId" in item:
                return item
            if "eventName" in item:
                self.events.append(item)
            else:
                self.pending[item["id"]] = item

    def stop(self):
        if self.process.poll() is None:
            self.request("shutdown")
            self.process.stdin.close()
        self.process.wait(timeout=12)
        self.reader.join(timeout=1)
        self.errors.join(timeout=1)
        assert self.process.returncode == 0, "".join(self.stderr)[-1000:]

    def close(self):
        if self.process.poll() is None:
            try:
                self.stop()
            finally:
                if self.process.poll() is None:
                    self.process.kill()
                    self.process.wait(timeout=5)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            stream.close()


ZERO = ("<html><title>Tracker</title><p>Результатов поиска: <b>0</b> (max: 500)</p>"
        "<table id='tor-tbl'><thead><tr><th>Тема</th></tr></thead>"
        "<tbody><tr><td>Страница 1</td></tr></tbody></table></html>")


def query_value(uri, field):
    arg = next(v.split("=", 1)[1] for v in uri.query.split("&") if v.startswith(field + "="))
    raw = unquote_to_bytes(arg.replace("+", " "))
    # The provider encodes English and Cyrillic in cp1251, and uses UTF-8
    # when the title cannot be represented in that charset.
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1251")


class TrackerFixture:
    def __init__(self, mode):
        self.mode = mode
        self.titles = {}
        self.topics = {}
        self.proven = set()
        self.topic_reads = 0
        self.zeros = 0
        self.unrelated = 0

    def __call__(self, item):
        uri = urlsplit(item["url"])
        if uri.path.endswith("tracker.php"):
            title = query_value(uri, "nm")
            if title not in self.titles:
                self.titles[title] = len(self.titles)
            pos = self.titles[title]
            mode = ("zero", "unrelated", "match", "match")[pos % 4] if self.mode == "mixed" else self.mode
            if mode == "zero":
                self.zeros += 1
                return {"data": ZERO}
            if mode == "error":
                return {"error": "Synthetic transport outage"}
            if mode == "sign-in":
                return {"error": "Sign in to RuTracker."}
            if mode == "unrelated":
                title = "Fabricated Unrelated Quarry 42861"
                self.unrelated += 1
            explicit = {"The Matrix": [1999], "Inception": [2010, 2020], "Blade Runner 2049": [2017]}
            years = explicit[title] if title in explicit else [date.today().year, date.today().year - 1]
            rows = []
            for year in years:
                topic = str(710000 + len(self.topics))
                name = escape(title)
                self.topics[topic] = (title, year)
                rows.append(f"<tr><td><a href='tracker.php?f=10'>Фильмы</a></td><td class='t-title-col'>"
                            f"<a class='tLink' href='viewtopic.php?t={topic}'>{name} [{year}, Drama, WEB-DL 1080p]</a></td>"
                            "<td class='seedmed'>0</td></tr>")
            return {"data": "<table id='tor-tbl'>" + "".join(rows) + "</table>"}
        topic = query_value(uri, "t")
        title, year = self.topics[topic]
        self.topic_reads += 1
        self.proven.add((title, year))
        return {"data": f"<h1 id='topic-title'>{escape(title)} [{year}, Drama, WEB-DL 1080p]</h1>"
                        f"<div class='post_body'><b>Год выпуска:</b> {year}<br><b>Жанр:</b> Drama<br>"
                        "<b>Видео:</b> AVC, 1920x1080<br></div>"
                        f"<table class='attach'><tr><td><a href='dl.php?t={topic}'>fixture</a></td></tr></table>"}


def run(command, root):
    checks = 0
    def test(condition, name):
        nonlocal checks
        if not condition:
            raise AssertionError(name)
        checks += 1
        print("PASS", name, flush=True)

    client = Sidecar(command, root)
    try:
        client.process.stdin.write("{broken\n[]\nnull\n")
        client.send({"fetchId": 19, "error": "malformed id"})
        test(client.call("jobs")["result"] == [], "malformed JSON, non-object records and wrong-type fetch IDs leave IPC usable")
        test("Sign in" in client.call("shelf", filter="newest", query="", reset=True)["error"], "signed-out shelf rejects before source fetch")
        test(client.call("jobs")["result"] == [] and client.call("library")["result"] == [], "fresh database returns empty jobs and library")
        test("current catalog" in client.call("download", id="unknown")["error"], "unknown movie cannot begin a transfer")
        test("not be found" in client.call("cancel", id="unknown")["error"], "unknown job cancellation reports an error")
        test("not in your library" in client.call("play", id="unknown")["error"], "play requires a verified local library item")
        test("Unknown action" in client.call("not-a-method")["error"], "unknown IPC method returns request-scoped error")
        test(client.call("session", account="synthetic-account-A")["result"] == {}, "synthetic signed-in session established")

        happy = TrackerFixture("match")
        google = client.call("shelf", happy, filter="newest", query="The Matrix 1999", reset=True)["result"]
        test(len(google["cards"]) == 1 and google["cards"][0]["title"] == "The Matrix" and google["cards"][0]["year"] == 1999,
             "live public catalog returns exact selected title and year through real sidecar")
        matrix = google["cards"][0]
        test(matrix["poster"].startswith("https://") and happy.proven == {("The Matrix",1999)}, "title search poster is exposed only after fixture topic verification")
        exhausted = client.call("shelf", filter="newest", query="The Matrix 1999", reset=False)["result"]
        test(exhausted == {"cards": [], "more": False}, "exhausted title shelf has no repeating page")
        numeric = client.call("shelf", TrackerFixture("match"), filter="newest", query="Blade Runner 2049", reset=True)["result"]["cards"]
        test(len(numeric) == 1 and numeric[0]["title"] == "Blade Runner 2049" and numeric[0]["year"] == 2017,
             "a four-digit title suffix preserves Blade Runner 2049 (2017)")
        again = client.call("shelf", TrackerFixture("match"), filter="newest", query="The Matrix 1999", reset=True)["result"]["cards"]
        test(again and again[0]["id"] == matrix["id"], "the same verified film keeps its ID after a different search and reset")
        zero = TrackerFixture("zero")
        missing = client.call("shelf", zero, filter="newest", query="Inception 2010", reset=True)["result"]
        test(missing == {"cards": [], "more": False} and zero.zeros == 1 and zero.topic_reads == 0,
             "native zero-result counter excludes a real catalog movie before any topic read")
        nonsensical = client.call("shelf", zero, filter="newest", query="Vexolun Astral Zyxquartz 729801", reset=True)["result"]
        test(nonsensical == {"cards": [], "more": False}, "invented movie query produces no posters")

        mixed = TrackerFixture("mixed")
        accumulated = []
        for page in range(3):
            reply = client.call("shelf", mixed, filter="newest", query="", reset=(page == 0))["result"]
            test(reply["more"] and len(reply["cards"]) > 0, f"live Newest page {page+1} returns new verified cards")
            accumulated.extend(reply["cards"])
        test(all((c["title"], c["year"]) in mixed.proven and c["poster"].startswith("https://") for c in accumulated)
             and mixed.zeros > 0 and mixed.unrelated > 0,
             "no zero-result or unrelated tracker candidate leaks into the wall")
        test(all(c["date"] and c["date"] <= date.today().isoformat() for c in accumulated) and
             accumulated == sorted(accumulated, key=lambda c: c["date"], reverse=True) and
             len({c["id"] for c in accumulated}) == len(accumulated), "newest wall stays dated, ordered and unique across real IPC batches")

        client.call("session", account="synthetic-account-B")
        slow_query = client.request("shelf", filter="newest", query="The Matrix 1999", reset=True)
        slow_fetch = client.hold()
        assert query_value(urlsplit(slow_fetch["url"]),"nm") == "The Matrix"
        good = TrackerFixture("match")
        replacement = client.request("shelf", filter="newest", query="Inception 2010", reset=True)
        current = client.wait(replacement, good)["result"]["cards"][0]
        stale_reply = client.wait(slow_query)
        test("interrupted" in stale_reply["error"] and current["title"] == "Inception" and current["year"] == 2010, "reset cancels in-flight old listing and renders only replacement results")
        client.send({"fetchId": slow_fetch["fetchId"], "data": ZERO})
        test("current catalog" in client.call("download", id=matrix["id"])["error"], "late reply and previous account movie ID cannot authorize a download")

        download = client.request("download", id=current["id"])
        held = client.hold()
        finding = client.call("jobs")["result"]
        test(len(finding)==1 and finding[0]["status"]=="finding" and finding[0]["canCancel"],"in-flight source search persists and exposes a cancellable local job")
        cancel = client.request("cancel", id=finding[0]["id"])
        test(client.wait(cancel)["result"] == {} and "interrupted" in client.wait(download)["error"],"cancel completes a held search without a transfer")
        client.send({"fetchId": held["fetchId"],"data": ZERO})
        test(client.call("jobs")["result"][0]["status"] == "cancelled","cancelled job stays cancelled after delayed fetch reply")
        failure = client.call("download", TrackerFixture("zero"), id=current["id"])
        statuses = {j["status"] for j in client.call("jobs")["result"]}
        test("No matching version" in failure["error"] and statuses=={"cancelled","error"}, "unavailable retry persists error with no false active transfer")
        test(client.call("library")["result"]==[] and not client.events, "no file or ready event is published before real completion")

        client.call("session", account="synthetic-account-C")
        outage = client.call("shelf", TrackerFixture("error"), filter="newest", query="The Matrix 1999", reset=True)
        test("Synthetic transport outage" in outage["error"], "tracker transport failure is visible and is not cached as absence")
        incomplete = client.call("shelf", lambda _: {}, filter="newest", query="The Matrix 1999", reset=False)
        test("incomplete response" in incomplete["error"], "missing fetch data fails the request and preserves the service")
        recovered = client.call("shelf", TrackerFixture("match"), filter="newest", query="The Matrix 1999", reset=False)
        test(recovered["result"]["cards"][0]["title"]=="The Matrix", "same cursor retries the failed verification batch")
        client.call("session", account="")
        test("Sign in" in client.call("shelf", filter="newest", query="", reset=False)["error"] and
             "current catalog" in client.call("download",id=current["id"])["error"], "sign-out immediately discards verified catalog IDs")

        client.call("session", account="synthetic-account-D")
        client.request("shelf",filter="newest",query="The Matrix 1999",reset=True)
        client.hold()
        started = time.monotonic()
        client.stop()
        test(time.monotonic()-started < 10, "graceful shutdown interrupts pending native fetch and exits cleanly")
    finally:
        client.close()

    restarted = Sidecar(command,root)
    try:
        test({j["status"] for j in restarted.call("jobs")["result"]}=={"cancelled","error"} and restarted.call("library")["result"]==[],
             "real SQLite job records and empty library survive a service restart")
        test("Sign in" in restarted.call("shelf",filter="popular",query="",reset=True)["error"],"restart requires a fresh native auth session")
    finally:
        restarted.close()
    test(not (root/"support"/"engine").exists() and not (root/"movies").exists(), "no native engine profile or payload files created")
    print(f"{checks} sidecar integration checks passed.", flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--service",type=Path,required=True)
    parser.add_argument("--dotnet",type=Path)
    parser.add_argument("--temp-root",type=Path)
    args=parser.parse_args()
    command=[str(args.service.resolve())]
    if args.dotnet: command.insert(0,str(args.dotnet.resolve()))
    with tempfile.TemporaryDirectory(prefix="movie-night-sidecar-",dir=args.temp_root) as d:
        run(command,Path(d))


