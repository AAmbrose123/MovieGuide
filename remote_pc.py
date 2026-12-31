"""Desktop client for the existing Movie Guide home server. No remote HTML or scripts."""
import http.client
from offline_video import Downloads
import ipaddress
import json
import re
import secrets
import socket
from urllib.parse import urlencode, urlsplit


def endpoint(value):
    host, _, port = value.strip().partition(":")
    ip = ipaddress.IPv4Address(host)
    port = int(port or 47800)
    if ip not in ipaddress.ip_network("100.64.0.0/10") or not 47800 <= port <= 47809:
        raise ValueError("Invalid Movie Guide address")
    return f"{ip}:{port}"


class HomePC:
    def __init__(self, folder, start_remote=False):
        self.folder = folder
        self.downloads = Downloads(self, folder / "Downloads")
        self.start_remote = start_remote
        self.client = None
        self.pending = None
        self.media = {}
        self.prefix = "/home-media/" + secrets.token_urlsafe(24) + "/"
        self.saved = folder / "home.txt"
        self.auto = folder / "reconnect"
        self.address = self.saved.read_text(encoding="utf8").strip() if self.saved.exists() else ""

    def connect(self, address):
        return http.client.HTTPConnection(address, timeout=15)

    def request(self, client, name, data=None):
        address, key = client
        conn = self.connect(address)
        try:
            if name == "hello":
                conn.timeout = 6
                conn.request("GET", "/remote/hello")
            else:
                body = json.dumps(dict(data or {}, device="Windows PC · " + socket.gethostname()))
                conn.request("POST", "/remote/" + name, body,
                             {"X-MG-Token": key, "Content-Type": "application/json"})
            res = conn.getresponse()
            if res.status in (401, 403):
                return {"error": "Pairing expired. Reconnect and approve this PC at home."}
            if res.status != 200:
                raise OSError("Home server unavailable")
            return json.load(res)
        finally:
            conn.close()

    def call(self, op, args):
        try:
            return self._call(op, args)
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            return {"error": "Can’t reach Movie Guide. Check Tailscale on both PCs, the home app and its Away from home firewall setting."}

    def _call(self, op, args):
        if op.startswith("downloads_"):
            try:
                return self.downloads.call(op[10:], args)
            except OSError:
                return {"error":"Movie Guide couldn’t access the download folder. Check free space and close any open copy."}
        if op == "info":
            return {"address": self.address, "active": bool(self.client),
                    "auto": self.auto.exists(), "prompt": self.start_remote, "prefix": self.prefix}
        if op == "disconnect":
            self.client = self.pending = None
            self.media.clear()
            self.start_remote = False
            self.auto.unlink(missing_ok=True)
            return {"ok": True}
        if op in ("connect", "status"):
            if op == "connect":
                try:
                    address = endpoint(args.get("address", ""))
                except ValueError:
                    return {"error": "Enter your home PC’s Tailscale IPv4 address (100.x.x.x)."}
                hello = self.request((address, ""), "hello")
                if hello.get("app") != "MovieGuide" or hello.get("launcher"):
                    return {"error": "Open Movie Guide on the home PC first."}
                self.folder.mkdir(parents=True, exist_ok=True)
                keyfile = self.folder / ("desktop-" + address.replace(":", "-") + ".key")
                if not keyfile.exists():
                    keyfile.write_text(secrets.token_urlsafe(32), encoding="ascii")
                self.pending = (address, keyfile.read_text(encoding="ascii"))
            client = self.pending
            if not client:
                return {"error": "Connect again to start pairing."}
            result = self.request(client, "trust_request" if op == "connect" else "trust_status",
                                  {"key": client[1]})
            if client != self.pending:
                return {"error": "Connection cancelled."}
            if result.get("state") == "trusted":
                self.address = client[0].removesuffix(":47800")
                self.saved.write_text(self.address, encoding="utf8")
                if args.get("auto"):
                    self.auto.touch()
                else:
                    self.auto.unlink(missing_ok=True)
                self.client, self.pending = client, None
                self.media.clear()
            return result
        client = self.client
        if not client:
            return {"error": "Reconnect to your home PC."}
        if op in ("library", "season", "episodes", "rate", "ratings", "clock", "receiver"):
            return self.request(client, op, args)
        if op == "play":
            data = self.request(client, "stream_url", args)
            if not data.get("url"):
                return {"error": data.get("error") or "The home PC couldn’t open this movie."}
            paths = {}
            out = {"duration": data.get("dur") or 0, "compatible": bool(data.get("fixAudio") or data.get("hevc"))}
            for field, kind in (("url", "stream"), ("small", "small")):
                path = data.get(field)
                if not path:
                    continue
                if not path.startswith("/remote/" + kind + "/"):
                    raise ValueError("Invalid media path")
                ticket = secrets.token_urlsafe(24)
                paths[ticket] = path
                out[field] = self.prefix + ticket
            out.update(audio=data.get("audio"), tracks=data.get("tracks") or [], subs=[])
            for sub in data.get("subs") or []:
                sid = sub.get("id", "")
                if not re.fullmatch(r"[sx]\d{1,3}", sid):
                    continue
                item = {k: sub.get(k) for k in ("title", "lang", "kind", "forced", "sdh", "file", "i")}
                if item["kind"] == "text":
                    ticket = secrets.token_urlsafe(24)
                    paths[ticket] = "/remote/subs?" + urlencode({"p": args["path"], "s": sid})
                    item["url"] = self.prefix + ticket
                elif item["kind"] != "pic" or not out.get("small"):
                    continue
                out["subs"].append(item)
            self.media = paths
            return out
        return {"error": "Unsupported request"}

    def serve(self, handler):
        """Only forward posters and issued stream tickets. Keep pairing credentials out of the UI."""
        u = urlsplit(handler.path)
        client = self.client
        if not client or not u.path.startswith(self.prefix):
            return handler.send_error(404)
        name = u.path[len(self.prefix):]
        if re.fullmatch(r"poster/[\w-]+\.jpg", name):
            path = "/remote/" + name
        else:
            path = self.media.get(name)
            if not path:
                return handler.send_error(404)
            if path.startswith("/remote/subs?"):
                if not re.fullmatch(r"ss=\d{1,7}", u.query):
                    return handler.send_error(400)
                path += "&" + u.query + "&d=300"
            elif path.startswith("/remote/small/"):
                if not re.fullmatch(r"q=(480|720|1080)&ss=\d{1,7}(\.\d{1,3})?(&a=\d{1,4})?(&sb=\d{1,4})?", u.query):
                    return handler.send_error(400)
                path += "&" + u.query
        conn = self.connect(client[0])
        conn.timeout = 45
        started = False
        try:
            headers = {"X-MG-Token": client[1]}
            if handler.headers.get("Range") and "/remote/stream/" in path:
                headers["Range"] = handler.headers["Range"]
            conn.request("GET", path, headers=headers)
            r = conn.getresponse()
            if r.status not in (200, 206):
                return handler.send_error(r.status if r.status in (404, 416) else 502)
            mime = r.getheader("Content-Type", "").split(";")[0].lower()
            if not re.fullmatch(r"(image/(jpeg|webp|png)|video/[a-z0-9.+-]+|application/octet-stream|text/vtt)", mime):
                mime = "application/octet-stream"
            handler.send_response(r.status)
            handler.send_header("Content-Type", mime)
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.send_header("Cache-Control", "private, max-age=3600" if name.startswith("poster/") else "no-store")
            for header in ("Content-Length", "Content-Range", "Accept-Ranges"):
                if r.getheader(header):
                    handler.send_header(header, r.getheader(header))
            handler.send_header("Connection", "close")
            handler.close_connection = True
            handler.end_headers()
            started = True
            while chunk := r.read1(65536):
                handler.wfile.write(chunk)
        except (OSError, http.client.HTTPException):
            if not started:
                handler.send_error(502)
        finally:
            conn.close()
