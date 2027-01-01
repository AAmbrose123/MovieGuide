"""Original-file LAN playback. Each session owns only its dedicated VLC processes."""
import base64
import http.client
import json
import secrets
import socket
import subprocess
import threading
import time
import urllib.parse

now = time.monotonic


class Player:
    def __init__(self, exe, target, start=0):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        password = secrets.token_hex(20)
        self.auth = "Basic " + base64.b64encode((":" + password).encode()).decode()
        self.proc = subprocess.Popen([
            exe, "--no-one-instance", "--extraintf=http", "--http-host=127.0.0.1",
            f"--http-port={self.port}", "--http-password=" + password,
            "--fullscreen", "--no-play-and-exit", "--no-qt-privacy-ask", "--qt-continue=0",
            "--file-caching=1000", "--network-caching=1000", f"--start-time={int(start)}",
            "--no-repeat", "--no-loop", "--play-and-stop", "--start-paused", target],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def request(self, params=None):
        if self.proc.poll() is not None:
            raise OSError("VLC closed")
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=1)
        try:
            c.request("GET", "/requests/status.json?" + urllib.parse.urlencode(params or {}),
                      headers={"Authorization": self.auth})
            return json.load(c.getresponse())
        finally:
            c.close()

    def hold(self):
        state = self.request()
        if state.get("state") == "playing":
            self.request({"command":"pl_forcepause"})
            return False
        return state.get("state") == "paused" and state.get("length", 0) > 0

    def resume(self):
        return self.request({"command":"pl_forceresume"})

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()


def position(s):
    return s.get("position", 0) * s.get("length", 0) or s.get("time", 0)


class Room:
    def __init__(self, exe, files, peers, on_start, finish):
        self.exe, self.files, self.peers = exe, files, peers
        self.on_start, self.finish = on_start, finish
        self.stop = threading.Event()
        self.started = threading.Event()
        self.lock = threading.Lock()
        self.error = None
        self.player = None
        self.start_at = 0
        self.local_port = None
        self.index = 0
        self.jump = None
        self.generation = None
        self.live = False

    def clock(self, ticket, report):
        with self.lock:
            if self.stop.is_set() or ticket not in self.peers:
                return {"ended":True}
            if not self.generation:
                return {"waitingForPlay":True}
            if report.get("generation") == self.generation:
                if report.get("failed"):
                    self.error = self.peers[ticket] + " couldn’t load the video in VLC."
                    self.stop.set()
                if report.get("ready"):
                    self.ready[ticket] = now()
                    if self.deadline and report.get("armed"):
                        self.armed.add(ticket)
                elif not self.live:
                    self.ready.pop(ticket, None)
                    self.armed.discard(ticket)
            result = dict(path=self.path, generation=self.generation, native=True, start=self.start_at)
            if self.live:
                return dict(result, **self.sample, age=now()-self.sample_time)
            if self.deadline:
                result["confirmed"] = len(self.armed) == len(self.peers)
                result["delay"] = self.deadline-now()
            return result

    def stage(self):
        with self.lock:
            self.path = self.files[self.index]
            self.ready, self.armed = {}, set()
            self.generation = secrets.token_hex(12)
            self.deadline = None
            self.live = False
        target = self.path
        if self.local_port:
            target = f"http://127.0.0.1:{self.local_port}/sync-original/{self.generation}"
        self.player = Player(self.exe, target, self.start_at)
        limit = now()+32
        while not self.stop.is_set():
            try:
                loaded = self.player.hold()
            except (OSError, ValueError, http.client.HTTPException):
                loaded = False
            with self.lock:
                missing = [name for t,name in self.peers.items() if now()-self.ready.get(t, -10) > 1]
                if now() > limit:
                    raise RuntimeError("VLC wasn’t ready on " + (", ".join(missing) if loaded else "this PC"))
                if loaded and not missing and not self.deadline:
                    self.deadline = now()+1.5
                if self.deadline and self.deadline-now() < .35:
                    if missing or not loaded or len(self.armed) != len(self.peers):
                        raise RuntimeError("A PC lost connection before the shared start.")
                    break
            self.stop.wait(.10)
        if self.stop.is_set() or self.stop.wait(max(0, self.deadline-now())):
            return
        self.record(self.player.resume())
        self.started.set()
        self.on_start(self.index)

    def record(self, state):
        with self.lock:
            self.sample = dict(state=state["state"], time=position(state), rate=state.get("rate", 1))
            self.sample_time = now()
            self.live = True

    def run(self):
        try:
            while self.index < len(self.files) and not self.stop.is_set():
                self.stage()
                remaining, previous, checked = float("inf"), None, now()
                while not self.stop.wait(.14):
                    s = self.player.request()
                    if self.jump is not None:
                        self.index, self.jump = max(0, self.index+self.jump), None
                        break
                    if s.get("state") == "stopped":
                        if remaining > .85:
                            return
                        self.index += 1
                        break
                    # VLC can stop updating its position while the final buffer drains.
                    current = position(s)
                    if s.get("length") and previous != current:
                        remaining = s["length"] - current
                    elif remaining <= 4 and s.get("state") == "playing":
                        remaining -= (now()-checked)*s.get("rate", 1)
                    previous, checked = current, now()
                    self.record(s)
                with self.lock:
                    self.generation = None
                    self.live = False
                self.start_at = 0
                self.player.close()
                self.player = None
        except Exception as exc:
            if not self.stop.is_set():
                self.error = str(exc) or "VLC stopped."
        finally:
            self.stop.set()
            if self.player:
                self.player.close()
            self.finish(self)
            self.started.set()


def correct(player, state, latency, last_seek):
    local = player.request()
    if local["state"] == "stopped":
        return last_seek
    playing = state["state"] == "playing"
    rate = state.get("rate", 1)
    target = state["time"] + ((state["age"]+latency)*rate if playing else 0)
    delta = target-position(local)
    if local["length"] and abs(delta) > (.65 if playing else .25) and now()-last_seek > 1.5:
        player.request({"command":"seek", "val":"%.5f%%" % min(100, max(0, target*100/local["length"]))})
        last_seek = now()
    if playing != (local["state"] == "playing"):
        player.request({"command":"pl_forceresume" if playing else "pl_forcepause"})
    adjustment = max(-.04, min(.04, delta*.1)) if playing and abs(delta) > .18 else 0
    if abs(local.get("rate",1)-rate-adjustment) > .009:
        player.request({"command":"rate", "val":round(rate+adjustment, 3)})
    return last_seek


def receive(exe, client, port, valid):
    """Return a countdown relative to each request, independent of PC wall clocks."""
    player = generation = deadline = None
    ready = running = False
    last_seek = 0
    try:
        while valid():
            start = now()
            s = client.call("clock", dict(generation=generation, ready=ready,
                            armed=deadline is not None, playing=running, failed=not exe))
            latency = (now()-start)/2
            if s.get("ended") or s.get("error") or not valid():
                return
            if s.get("waitingForPlay"):
                time.sleep(.15)
                continue
            if not s.get("native") or not exe:
                generation = s.get("generation")
                raise RuntimeError()
            if generation != s["generation"]:
                if player:
                    player.close()
                generation = s["generation"]
                ready = running = False
                deadline = None
                url = client.call("play", {"path":s["path"], "original":True})["url"]
                player = Player(exe, f"http://127.0.0.1:{port}" + url, int(s.get("start", 0)))
                client.sync_player = player
                last_seek = 0
            if s.get("state"):
                running = True
                last_seek = correct(player, s, latency, last_seek)
            elif not running:
                try:
                    ready = player.hold()
                except (OSError, ValueError, http.client.HTTPException):
                    ready = False
                if ready and "delay" in s:
                    if deadline is None:
                        deadline = start+latency+s["delay"]
                    if s.get("confirmed") and deadline-now() < .18:
                        time.sleep(max(0, deadline-now()))
                        if valid():
                            player.resume()
                            running = True
            time.sleep(.23 if running else .08)
    except Exception:
        if valid():
            client.call("clock", {"generation":generation, "failed":True})
    finally:
        if player:
            player.close()
        client.sync_player = None
