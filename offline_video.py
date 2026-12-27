"""Local downloads for the desktop player. Credentials and home URLs stay out of manifests."""
import hashlib
import http.client
import json
import re
import secrets
import shutil
import threading
import time
from urllib.parse import urlencode, urlsplit

RESERVE = 256 * 1024 * 1024


class DownloadError(Exception):
    pass


class Downloads:
    def __init__(self, home, root):
        self.home, self.root = home, root
        self.prefix = "/download-media/" + secrets.token_urlsafe(24) + "/"
        self.jobs = {}
        self.lock = threading.RLock()
        self.worker = None
        if root.exists():
            for f in root.glob("*.json"):
                if not re.fullmatch("[0-9a-f]{32}", f.stem):
                    continue
                try:
                    item = json.loads(f.read_text(encoding="utf8"))
                    if not isinstance(item, dict) or item.get("id") != f.stem or not {"added", "server", "source", "title", "subs", "state", "size"} <= item.keys():
                        continue
                    video = self.file(item, "video")
                    if item["state"] != "ready" or not item.get("mime") or not video.is_file() or video.stat().st_size != item["size"]:
                        item.update(state="error", error="Download interrupted. Connect to your home PC and retry.")
                    self.jobs[f.stem] = item
                except (ValueError, OSError, TypeError, KeyError):
                    continue

    def file(self, item, suffix):
        return self.root / (item["id"] + "." + suffix)

    def save(self, item):
        tmp = self.file(item, "tmp")
        tmp.write_text(json.dumps(item), encoding="utf8")
        tmp.replace(self.file(item, "json"))

    def status(self):
        with self.lock:
            rows = []
            for item in sorted(self.jobs.values(), key=lambda x: -x["added"]):
                row = {k: item.get(k) for k in ("id","title","detail","state","size","done","error","episode")}
                if self.file(item, "cover").is_file():
                    row["cover"] = self.prefix + item["id"] + "/cover"
                row["source"] = item["source"] if self.home.client and self.home.client[0] == item["server"] else None
                rows.append(row)
            return {"items": rows, "free": shutil.disk_usage(self.root).free if self.root.is_dir() else None}

    def call(self, op, args):
        with self.lock:
            client = self.home.client
            if op == "list":
                return self.status()
            if op == "add":
                if not client:
                    return {"error":"Connect to your home PC to download."}
                source = str(args["path"])
                key = hashlib.sha256((client[0]+"\0"+source).encode()).hexdigest()[:32]
                if key in self.jobs:
                    return self.status()
                self.root.mkdir(parents=True, exist_ok=True)
                item = dict(id=key, source=source, server=client[0], added=time.time(),
                            title=str(args["title"])[:300], detail=str(args.get("detail",""))[:300],
                            imdb=str(args.get("imdb") or ""), episode=bool(args.get("episode")))
            else:
                item = self.jobs.get(args.get("id"))
                if not item:
                    return {"error":"Download not found."}
                key = item["id"]
            if op in ("add","retry"):
                if not client or client[0] != item["server"]:
                    return {"error":"Reconnect to the original home PC to retry."}
                if op == "retry" and item["state"] != "error":
                    return self.status()
                if op == "retry":
                    self.file(item,"part").unlink(missing_ok=True)
                item.update(state="queued", size=0, done=0, error="", subs=[])
                self.save(item)
                self.jobs[key] = item
                if self.worker is None:
                    self.worker = threading.Thread(target=self.run, daemon=True)
                    self.worker.start()
            elif op == "remove":
                if item["state"] in ("saving","stopping"):
                    item["state"] = "stopping"
                else:
                    self.remove(item)
            elif op == "play":
                if item["state"] != "ready" or not self.file(item,"video").is_file():
                    return {"error":"The download is not available."}
                url = self.prefix + key + "/"
                return {"url":url+"video", "subs":[dict(s, url=url+"cc"+str(n), file=True)
                        for n,s in enumerate(item["subs"])]}
            else:
                return {"error":"Unknown download command."}
            return self.status()

    def remove(self, item):
        for name in ("part","video","cover","tmp",*("cc"+str(i) for i in range(12)),"json"):
            self.file(item,name).unlink(missing_ok=True)
        self.jobs.pop(item["id"], None)

    def run(self):
        while True:
            with self.lock:
                item = next((j for j in self.jobs.values() if j["state"] == "queued"), None)
                if not item:
                    self.worker = None
                    return
                item["state"] = "saving"
                client = self.home.client
            try:
                if not client or client[0] != item["server"]:
                    raise DownloadError("Connect to your home PC and retry.")
                self.fetch(item, client)
                with self.lock:
                    if item["state"] != "stopping":
                        self.file(item,"part").replace(self.file(item,"video"))
                        item["state"] = "ready"
                        self.save(item)
            except Exception as exc:
                with self.lock:
                    if item["state"] != "stopping":
                        message = str(exc) if isinstance(exc, DownloadError) else "Download interrupted. Check your connection and free space, then retry."
                        item.update(state="error",error=message)
            finally:
                with self.lock:
                    try:
                        self.file(item,"part").unlink(missing_ok=True)
                        if item["state"] == "stopping":
                            self.remove(item)
                    except OSError:
                        item.update(state="error",error="Close the player and remove this copy again.")

    def extra(self, client, path, dest, mime):
        conn = self.home.connect(client[0])
        try:
            conn.request("GET",path,headers={"X-MG-Token":client[1]})
            r=conn.getresponse()
            if r.status != 200 or not r.getheader("Content-Type","").startswith(mime):
                return False
            data=r.read(8*1024*1024+1)
            if not data or len(data)>8*1024*1024:
                return False
            dest.write_bytes(data)
            return True
        except (OSError, http.client.HTTPException):
            return False
        finally:
            conn.close()

    def fetch(self, item, client):
        info = self.home.request(client,"stream_url",{"path":item["source"]})
        if not info.get("url","").startswith("/remote/stream/"):
            raise DownloadError(info.get("error") or "The home PC cannot open this file.")
        conn = self.home.connect(client[0])
        try:
            conn.timeout=35
            conn.request("GET",info["url"],headers={"X-MG-Token":client[1]})
            r=conn.getresponse()
            size=int(r.getheader("Content-Length") or 0)
            if r.status!=200 or size<=0 or (info.get("size") and size!=info["size"]):
                raise DownloadError("The source video is unavailable or changed. Retry the download.")
            item["size"]=size
            item["mime"]=r.getheader("Content-Type","").split(";")[0]
            if shutil.disk_usage(self.root).free < size+RESERVE:
                raise DownloadError("Not enough space on this PC. Free up space and retry.")
            with self.file(item,"part").open("wb") as out:
                while item["done"] < size:
                    if item["state"]=="stopping":
                        return
                    chunk=r.read1(min(1024*1024,size-item["done"]))
                    if not chunk:
                        raise DownloadError("Transfer ended early. Reconnect and retry.")
                    out.write(chunk)
                    item["done"]+=len(chunk)
        finally:
            conn.close()
        if re.fullmatch(r"tt\d+",item["imdb"]):
            self.extra(client,"/remote/poster/"+item["imdb"]+"_M.jpg",self.file(item,"cover"),"image/")
        for sub in info.get("subs") or []:
            if item["state"]=="stopping" or len(item["subs"])>=12:
                break
            if not sub.get("file") or not re.fullmatch(r"x\d{1,3}",sub.get("id","")):
                continue
            q=urlencode({"p":item["source"],"s":sub["id"]})
            dest=self.file(item,"cc"+str(len(item["subs"])))
            if self.extra(client,"/remote/subs?"+q,dest,"text/vtt"):
                item["subs"].append({k:sub.get(k) for k in ("lang","title","forced","sdh","kind")})

    def serve(self,h):
        path=urlsplit(h.path).path
        match=re.fullmatch(r"([a-f0-9]{32})/(video|cover|cc\d{1,2})",path[len(self.prefix):]) if path.startswith(self.prefix) else None
        item=self.jobs.get(match[1]) if match else None
        if not item or item["state"]!="ready":
            return h.send_error(404)
        name=match[2]
        mime=item["mime"] if name=="video" else "image/jpeg" if name=="cover" else "text/vtt; charset=utf-8"
        if name=="video" and not re.fullmatch("video/[a-z0-9.+-]+",mime):
            mime="application/octet-stream"
        try:
            f=self.file(item,name).open("rb")
        except OSError:
            return h.send_error(404)
        with f:
            size=f.seek(0,2)
            start,end=0,size-1
            rng=re.fullmatch(r"bytes=(\d*)-(\d*)",h.headers.get("Range",""))
            if rng:
                if rng[1]:
                    start=int(rng[1])
                    if rng[2]:
                        end=min(end,int(rng[2]))
                elif rng[2]:
                    start=max(0,size-int(rng[2]))
                if start>end:
                    h.send_response(416)
                    h.send_header("Content-Range",f"bytes */{size}")
                    h.send_header("Content-Length","0")
                    h.end_headers()
                    return
            h.send_response(206 if rng else 200)
            if rng:
                h.send_header("Content-Range",f"bytes {start}-{end}/{size}")
            h.send_header("Content-Type",mime)
            h.send_header("Accept-Ranges","bytes")
            h.send_header("Content-Length",str(end-start+1))
            h.send_header("Cache-Control","no-store")
            h.send_header("X-Content-Type-Options","nosniff")
            h.end_headers()
            f.seek(start)
            try:
                while start<=end:
                    chunk=f.read(min(1024*1024,end-start+1))
                    if not chunk:break
                    h.wfile.write(chunk)
                    start+=len(chunk)
            except OSError:
                pass
