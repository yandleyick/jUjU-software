"""Exercise the published companion against an in-memory, loopback-only test relay.

Uses temporary profiles, generated local files and a seeded YouTube cache. No
real account, media download, Discord launch or qBittorrent process is needed.
"""
import argparse
from contextlib import ExitStack, closing
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import uuid

from sidecar_smoke import Sidecar


def check(condition, label):
    if not condition:
        raise AssertionError(label)
    print("PASS", label, flush=True)


class Proxy(BaseHTTPRequestHandler):
    """Simulate losing only the guest's connection, keeping host and relay alive."""
    def do_POST(self):
        if self.server.offline.is_set():
            self.send_error(503)
            return
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            data = b""
            while (size := int(self.rfile.readline().strip(), 16)):
                data += self.rfile.read(size)
                self.rfile.readline()
            self.rfile.readline()
        else:
            data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        headers = {k: v for k, v in self.headers.items() if k.lower() in ("x-frame-key", "content-type")}
        with closing(http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=4)) as conn:
            conn.request("POST", self.path, data, headers)
            response = conn.getresponse()
            body = response.read()
            self.send_response(response.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *args):
        pass


class Player:
    def __init__(self, commands, root, port, name):
        self.root = root / name
        self.root.mkdir(exist_ok=True)
        self.movies = self.root / "movies"
        self.movies.mkdir(exist_ok=True)
        os.environ["FRAME_TEST_RELAY"] = f"http://127.0.0.1:{port}/"
        self.pipe = Sidecar(commands, self.root)
        self.session = ""

    def call(self, method, **params):
        result = self.pipe.call(method, **params)
        if "error" in result:
            raise AssertionError(f"{method} failed: " + result["error"])
        return result["result"]

    def action(self, action, **args):
        reply = self.call("together", action=action, args=args)
        if reply["kind"] != "result":
            raise AssertionError("Unexpected native response type")
        return reply["value"]

    def rejected(self, action, **args):
        return "error" in self.pipe.call("together", action=action, args=args)

    def state(self):
        state = self.action("state")
        if str(self.root) in json.dumps(state, ensure_ascii=False).replace("\\\\", "\\"):
            raise AssertionError("A native path reached the panel")
        return state

    def media(self, **params):
        self.session = str(uuid.uuid4())
        return self.call("watchMedia", session=self.session, **params)

    def tick(self, position, paused=True, ready=True, duration=240):
        return self.call("watchTick", session=self.session, duration=duration,
                         position=position, paused=paused, ready=ready)

    def seed(self, video_id):
        directory = self.movies / "YouTube" / video_id.encode().hex().upper()
        directory.mkdir(parents=True)
        movie = directory / "video.mkv"
        movie.write_bytes(b"local test fixture" * 24000)
        metadata = {"Id": video_id, "Title": "A café in Montréal", "Length": movie.stat().st_size,
                    "ModifiedUtc": movie.stat().st_mtime_ns // 100 + 621355968000000000}
        (directory / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
        return movie


def wait_for(fn, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = fn()
        if result:
            return result
        time.sleep(.20)
    return None


def suite(commands, root, port):
    # No live network fallback if the seeded import or local relay is unavailable.
    os.environ.update(HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
                      NO_PROXY="127.0.0.1,localhost")
    with ExitStack() as stack:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        server.offline = threading.Event()
        server.port = port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.server_close)
        stack.callback(server.shutdown)
        def player(name, p=port):
            instance = Player(commands, root, p, name)
            stack.callback(instance.pipe.close)
            return instance

        host = player("Mac Host")
        guest = player("Mac Guest", server.server_port)
        check(not host.state()["signedIn"] and not host.state()["media"]["ready"], "fresh anonymous profile")
        check(host.call("watchBadge")["count"] == 0, "empty native badge")
        check(host.rejected("host"), "hosting requires a profile")
        check(host.rejected("import", url="not a video URL"), "invalid import rejected locally")
        check(host.rejected("watchMedia", path=str(host.root)), "panel cannot dispatch native playback calls")
        discord = host.call("together", action="discord", args={"url":"file:///private"})
        check(discord == {"kind":"discord", "url":"https://discord.com/channels/@me"},
              "only a typed Discord response can request the system browser")

        video = "AbCd_1234-z"
        movie = host.seed(video)
        imported = host.call("together", action="import", args={"url":"https://youtu.be/"+video})
        check(set(imported) == {"kind", "id"} and imported["kind"] == "imported",
              "cached import returns an opaque library ID")
        repeat = host.call("together", action="import", args={"url":video})
        check(imported == repeat and len(host.call("library")) == 1, "repeat import reuses the library record")
        row = host.call("library")[0]
        check(row["year"] == 0 and row["movieId"] == "yt:" + video and row["title"] == "A café in Montréal"
              and "path" not in row, "library preserves the Unicode title and canonical video ID")
        check(host.call("play", id=row["id"])["path"] == str(movie), "native play resolves the verified local video")
        host.media(id=row["id"])
        host.tick(37.625)
        check(wait_for(lambda: host.state()["media"]["youtube"]), "media match uses the YouTube ID")
        host.call("position", id=row["id"], position=37.625, duration=240)
        check(host.call("play", id=row["id"])["position"] == 37.625, "resume data uses seconds")
        previous = host.session
        path = host.movies/"Test film.mkv"
        path.write_bytes(b"same frames" * 30000)
        host.media(path=str(path))
        check("error" in host.pipe.call("watchTick", session=previous, duration=240, position=99, paused=False, ready=True),
              "late samples cannot control the replacement video")
        check("error" in host.pipe.call("watchTick", session=host.session, duration=240, position=-1, paused=False, ready=True),
              "negative playback timestamps rejected")
        host.tick(22.75)
        check(wait_for(lambda: host.state()["media"]["ready"]), "local media fingerprint finishes")
        check(host.state()["media"]["title"] == "Test film", "only the file stem appears in the panel")
        host.action("register", name="Mac Host")
        guest.action("register", name="Mac Guest")
        hm, gm = host.state()["me"], guest.state()["me"]
        check(hm and gm and hm["id"] != gm["id"], "two independent temporary profiles")
        guest.action("request", code=hm["code"])
        host.action("refresh")
        check(host.call("watchBadge")["count"] == 1, "incoming friend request reaches native badge")
        host.action("accept", person=gm["id"])
        guest.action("refresh")
        check(guest.state()["friends"][0]["status"] == "friend", "accepted relationship reaches both profiles")
        host.tick(22.75)
        host.action("host")
        room = host.state()["room"]["id"]
        check(host.call("watchBadge")["inRoom"] and not host.call("watchBadge")["guest"], "host transport role")
        check(guest.rejected("join", room=room), "a friend without an invitation cannot join")
        host.action("invite", person=gm["id"])
        guest.action("refresh")
        check(guest.call("watchBadge")["count"] == 1 and guest.state()["invites"][0]["id"] == room,
              "private invite appears in the guest profile")
        guest.action("join", room=room)
        check(guest.call("watchBadge")["guest"] and guest.call("watchBadge")["count"] == 0,
              "joining locks guest transport and clears the badge")
        wrong = guest.movies/"Wrong film.mkv"
        wrong.write_bytes(b"unrelated footage" * 22000)
        guest.media(path=str(wrong))
        command = guest.tick(0, paused=False)
        check(command["pause"] is True and command["seek"] is None, "wrong media pauses without a seek")
        guest.call("watchMedia")
        check(guest.call("watchBadge")["guest"], "guest remains invited while choosing another file")
        match = guest.movies/"Renamed local copy.mkv"
        match.write_bytes(path.read_bytes())
        guest.media(path=str(match))
        check(wait_for(lambda: guest.state()["room"]["match"]), "same bytes match across filenames")
        command = guest.tick(0)
        check(command["seek"] == 22.75, "guest receives an absolute paused seek")
        command = guest.tick(22.75)
        check(command["pause"] is None and command["seek"] is None, "matched paused player remains still")

        def sample_until(host_position, host_paused, guest_position, guest_paused, expected, seconds=4, guest_ready=True):
            start = time.monotonic()
            while time.monotonic() - start < seconds:
                dt = time.monotonic() - start
                host.tick(host_position + (0 if host_paused else dt), paused=host_paused)
                command = guest.tick(guest_position + (0 if guest_paused else dt), paused=guest_paused, ready=guest_ready)
                if expected(command):
                    return command
                time.sleep(.25)
            return None

        play = sample_until(57, False, 22.75, True, lambda c: c["pause"] is False and (c["seek"] or 0) >= 57)
        check(play, "host play and seek propagate to the guest")
        time.sleep(.25)
        check(guest.tick(play["seek"], paused=False, ready=False)["pause"] is None,
              "short decoder startup does not trigger alternating pause and play")
        paused = sample_until(60.25, True, 57, False, lambda c: c["pause"] is True and c["seek"] == 60.25)
        check(paused, "pause lands at the host's exact timestamp")
        guest.action("resync")
        check(guest.tick(45)["seek"] == 60.25, "manual resync corrects drift immediately")
        check(guest.tick(60.25, paused=True, ready=False)["seek"] is None, "buffering defers corrections")
        resumed = sample_until(70, False, 60.25, True, lambda c: c["pause"] is False)
        check(resumed, "play resumes after buffering")
        server.offline.set()
        stalled = sample_until(70, False, 70, False, lambda c: c["badge"]["status"] == "Reconnecting" and c["pause"] is True, 10)
        check(stalled, "guest pauses after missing host updates")
        server.offline.clear()
        restored = sample_until(117, False, 77, True, lambda c: c["pause"] is False and (c["seek"] or 0) >= 117, 7)
        check(restored, "reconnection re-aligns the guest before resuming")
        host.action("kick", person=gm["id"])
        check(wait_for(lambda: not guest.call("watchBadge")["inRoom"]), "host can remove a guest")
        check(guest.tick(120, paused=False)["pause"] is True, "removed guest pauses before regaining local control")
        host.media(id=row["id"])
        check(not host.call("watchBadge")["inRoom"], "switching host media ends the room")
        host.pipe.stop()
        restored_host = player("Mac Host")
        check(restored_host.state()["me"]["id"] == hm["id"] and not restored_host.state()["room"],
              "restart restores the profile without rejoining an old room")
        check(restored_host.call("play", id=row["id"])["position"] == 37.625,
              "saved YouTube item and progress survive a service restart")
        check(not any((client.root/"support"/"engine").exists() for client in (guest,host)), "no download engine started")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--relay-port", type=int, required=True, choices=range(1025,65536), metavar="PORT")
    cli.add_argument("--service", type=Path, required=True)
    cli.add_argument("--dotnet", type=Path)
    cli.add_argument("--temp-root", type=Path)
    args = cli.parse_args()
    command = [str(args.service.resolve())]
    if args.dotnet:
        command.insert(0,str(args.dotnet.resolve()))
    with tempfile.TemporaryDirectory(prefix="movie-night-rooms-",dir=args.temp_root) as tmp:
        suite(command,Path(tmp),args.relay_port)
