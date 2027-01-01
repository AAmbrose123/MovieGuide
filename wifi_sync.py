"""Phone-directed playback groups on a private IPv4 LAN."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import http.client
import ipaddress
import json
import secrets
import socket
import threading
import time
import wake_lan

# Internal owner label only. A different random, receiver-approved key signs each invitation.
DESKTOP = "local-desktop"

NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def local(ip):
    try:
        addr = ipaddress.IPv4Address(ip)
        return str(addr) == ip and any(addr in network for network in NETWORKS)
    except ValueError:
        return False


def sign(key, purpose, *fields):
    msg = json.dumps(["MovieGuide WiFi 1", purpose, *fields], separators=(",", ":"))
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()


def exchange(ip, port, route, data, timeout=1.5):
    if not local(ip) or not 47800 <= port <= 47809:
        raise ValueError("Not a local Movie Guide endpoint")
    conn = http.client.HTTPConnection(ip, port, timeout=timeout)
    try:
        conn.request("POST", "/remote/" + route, json.dumps(data), {"Content-Type":"application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Update Movie Guide on this PC")
        return json.loads(response.read(8192))
    finally:
        conn.close()


def discover(saved, own):
    """Use the app's existing discovery protocol, plus saved addresses for filtered broadcasts."""
    found = {}
    for row in saved[:12]:
        if not isinstance(row, dict):
            continue
        port = row.get("port", 47800)
        if not isinstance(port, int) or not 47800 <= port <= 47809:
            continue
        for ip in [row.get("ip"), *(row.get("ips") or [])[:4]]:
            if local(ip) and ip not in own:
                found[ip] = (port, str(row.get("name") or ip)[:60])
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(.18)
            for _ in range(2):
                sock.sendto(b"MOVIEGUIDE?", ("255.255.255.255", 47801))
                end = time.monotonic()+.45
                while time.monotonic()<end and len(found)<48:
                    try:
                        data, (ip, _) = sock.recvfrom(1024)
                        if ip in own or not local(ip) or not data.startswith(b"MOVIEGUIDE "):
                            continue
                        item = json.loads(data[11:])
                        port = int(item["port"])
                        if item["app"] == "MovieGuide" and 47800 <= port <= 47809:
                            found[ip] = (port, str(item["name"])[:60])
                    except (ValueError, TypeError, KeyError, socket.timeout):
                        continue
    except OSError:
        pass
    return found


class Group:
    def __init__(self, records=None, persist=None):
        self.records = records if isinstance(records, dict) else {}
        self.persist = persist
        self.lock = threading.RLock()
        self.pending = {}
        self.choices = {}
        self.members = {}
        self.links = {}
        self.incoming = None
        self.generation = secrets.token_hex(12)

    def handshake(self, route, data, ip, tokens, mode, start, adapter_ip=None):
        """Both PCs must already trust the same phone. Never forward its permanent token."""
        if not local(ip) or not isinstance(data, dict):
            return {"error":"Local network only"}
        now = time.monotonic()
        if route == "wifi_probe":
            nonce = data.get("nonce")
            if not isinstance(nonce, str) or len(nonce)!=32:
                return {"error":"Invalid request"}
            proof = data.get("proof")
            if not isinstance(proof, str) or not proof.isascii():
                return {"error":"Invalid request"}
            key = next((t for t in list(tokens) if hmac.compare_digest(sign(t,"find",nonce), proof)), None)
            if not key:
                return {"error":"Pair this phone first"}
            challenge = secrets.token_hex(16)
            with self.lock:
                self.pending = {k:v for k,v in self.pending.items() if v[0]>now}
                self.pending[challenge] = (now+12, ip, key)
            name = socket.gethostname()
            result = dict(native=True, name=name, mode=mode, challenge=challenge,
                          proof=sign(key,"found",nonce,challenge,name,mode))
            if adapter_ip and data.get("wake"):
                mac = wake_lan.adapter_mac(adapter_ip)
                if mac:
                    result.update(mac=mac, wakeProof=sign(key,"wake",nonce,challenge,mac))
            return result
        challenge, port = data.get("challenge"), data.get("port")
        if not isinstance(challenge,str) or not isinstance(port,int) or not 47800<=port<=47809:
            return {"error":"Invalid invitation"}
        with self.lock:
            expiry, sender, key = self.pending.pop(challenge, (0,None,None))
            proof = data.get("proof")
            if not isinstance(proof, str) or not proof.isascii():
                return {"error":"Invalid invitation"}
            if (expiry<now or sender!=ip or key not in tokens or
                    not hmac.compare_digest(sign(key,"invite",challenge,port),proof)):
                return {"error":"Invitation expired"}
            if mode == "start":
                start()
                return {"starting":True}
            if mode != "ready":
                return {"error":"PC is busy"}
            ticket = sign(key,"stream",challenge,port)
            self.incoming = (ip+":"+str(port),ticket,key,now+20)
            return {"ok":True}

    def take(self, tokens):
        with self.lock:
            item, self.incoming = self.incoming, None
            if item and item[2] in tokens and item[3]>time.monotonic():
                return item[:3]

    def probe(self, key, ip, port):
        nonce = secrets.token_hex(16)
        r = exchange(ip, port, "wifi_probe", dict(nonce=nonce,proof=sign(key,"find",nonce),wake=True))
        if r.get("error"):
            return r
        proof = sign(key,"found",nonce,r["challenge"],r["name"],r["mode"])
        if not hmac.compare_digest(proof, r["proof"]):
            raise ValueError("Unknown device")
        mac = r.get("mac")
        if not wake_lan.usable(mac) or sign(key,"wake",nonce,r["challenge"],mac)!=r.get("wakeProof"):
            r.pop("mac", None)
        return r

    def prune(self, tokens):
        with self.lock:
            now = time.monotonic()
            self.members = {t:m for t,m in self.members.items() if (m["key"]==DESKTOP or m["key"] in tokens) and m["until"]>now}

    def scan(self, key, saved, own):
        peers = discover(saved, own)
        owner = sign(key,"wake-list")
        with self.lock:
            known = self.records.get(owner, {})
            if not isinstance(known, dict):
                known = {}
            for ip,row in known.items():
                if local(ip) and ip not in own and isinstance(row,dict) and wake_lan.usable(row.get("mac")):
                    peers.setdefault(ip,(row.get("port",47800),row.get("name",ip)))
            active = {v["ip"]:v for v in self.members.values() if v["key"]==key}
            for ip,m in active.items():
                peers[ip] = (m["port"],m["name"])

        def check(ip):
            port,name = peers[ip]
            item = {"id":sign(key,"id",ip)[:24],"name":name,"ip":ip,"port":port}
            wire = (self.links.get(ip, {}).get("key") or secrets.token_urlsafe(32)) if key==DESKTOP else key
            for p in dict.fromkeys([port,47800,47803]):
                try:
                    reply = self.probe(wire, ip, p)
                    if reply.get("error"):
                        item["error"]=reply["error"]
                        if key==DESKTOP:
                            item.update(port=p, pairable=p!=47803, error="Pair this PC" if p!=47803 else "Open Movie Guide to pair")
                        break
                    item.update(name=reply["name"],port=p,mode=reply["mode"])
                    if reply["mode"]=="missing":
                        item["error"]="Install VLC on this PC"
                    elif not reply.get("native"):
                        item["error"]="Update Movie Guide"
                    if reply.get("mac"):
                        item["mac"] = reply["mac"]
                    break
                except (OSError,ValueError,TypeError,KeyError,http.client.HTTPException):
                    continue
            if ip in active and item.get("mode"):
                item.update(selected=True,mode="joined" if active[ip].get("playing") else "waiting")
            elif not item.get("mode") and not item.get("error") and ip in known:
                row = known[ip]
                if isinstance(row,dict) and wake_lan.usable(row.get("mac")):
                    item.update(mode="wake",name=row.get("name",ip),mac=row["mac"],port=row.get("port",47800))
            if not item.get("mode"):
                item.setdefault("error","Offline or needs update")
            return item

        with ThreadPoolExecutor(max_workers=12) as pool:
            results=list(pool.map(check,peers))
        # Remove stale addresses when DHCP moves a known adapter.
        live = {r["mac"] for r in results if r.get("mac") and r["mode"]!="wake"}
        results = [r for r in results if not (r.get("mode")=="wake" and r["mac"] in live)]
        updated = {r["ip"]:{k:r[k] for k in ("name","port","mac")}
                   for r in results if r.get("mac")}
        with self.lock:
            if updated != known:
                self.records[owner] = updated
                if self.persist:
                    try:
                        self.persist(self.records)
                    except OSError:
                        pass
            self.choices[key]=(time.monotonic()+(900 if key==DESKTOP else 180),{r["id"]:r for r in results})
        # Keep hardware addresses on the source PC.
        return {"pcs":[dict({k:v for k,v in r.items() if k!="mac"}, remembered="mac" in r)
                       for r in results]}

    def apply(self, key, ids, port, target=None):
        with self.lock:
            expiry, options = self.choices.get(key,(0,{}))
            if ids and (expiry<time.monotonic() or any(i not in options for i in ids)):
                return {"error":"Refresh the PC list and try again."}
            if key==DESKTOP and any(options[i].get("error") or options[i]["ip"] not in self.links for i in ids):
                return {"error":"Pair each selected PC before playing."}
            keep = {options[i]["ip"] for i in ids if options[i].get("mode")!="wake"}
            self.members = {t:m for t,m in self.members.items() if m["key"]!=key or m["ip"] in keep}
            active = {m["ip"] for m in self.members.values() if m["key"]==key}
            add = [options[i] for i in set(ids) if options[i]["ip"] not in active]
            self.generation = generation = secrets.token_hex(12)

        def invite(item):
            ip,p = item["ip"], item["port"]
            wire = self.links[ip]["key"] if key==DESKTOP else key
            launched=False
            waking = item.get("mode")=="wake"
            if waking and not wake_lan.wake(ip,item["mac"]):
                return item["name"]+" · Couldn’t send a wake request. Check the local network."
            end=time.monotonic()+(75 if waking else 24)
            ports=list(dict.fromkeys([p,47800,47803]))
            attempt=0
            ticket=None
            while time.monotonic()<end:
                if generation!=self.generation:
                    return "Selection changed"
                if waking and not launched:
                    p=ports[attempt % len(ports)]
                    attempt+=1
                try:
                    reply=self.probe(wire,ip,p)
                    if reply.get("error"):
                        return item["name"]+" · "+reply["error"]
                    if waking and reply.get("mac")!=item["mac"]:
                        return item["name"]+" · Network adapter changed. Refresh while the PC is awake."
                    if reply["mode"]=="busy":
                        return item["name"]+" is busy"
                    if reply["mode"]=="missing":
                        return item["name"]+" needs VLC installed"
                    if not reply.get("native"):
                        return "Update Movie Guide on "+item["name"]
                    c=reply["challenge"]
                    if reply["mode"]=="ready":
                        ticket=sign(wire,"stream",c,port)
                        with self.lock:
                            if generation!=self.generation:
                                return "Selection changed"
                            self.members[ticket]=dict(ip=ip,port=p,key=key,name=reply["name"],until=time.monotonic()+35,expected=target,generation=generation)
                    result=exchange(ip,p,"wifi_join",dict(challenge=c,port=port,proof=sign(wire,"invite",c,port)))
                    if result.get("ok") and ticket:
                        return None
                    if result.get("starting"):
                        launched=True
                        p=47800
                    else:
                        break
                except (OSError,ValueError,KeyError,TypeError,http.client.HTTPException):
                    if ticket or not (launched or waking):
                        break
                time.sleep(.8)
            with self.lock:
                self.members.pop(ticket,None)
            if waking:
                return item["name"]+" didn’t reconnect. Check Wake-on-LAN and the phone launcher."
            return item["name"]+" could not join"

        with ThreadPoolExecutor(max_workers=16) as pool:
            errors=[e for e in pool.map(invite,add) if e]
        if target and errors:
            with self.lock:
                self.members = {t:m for t,m in self.members.items() if m.get("generation")!=generation}
        return dict(self.status(key),errors=errors)

    def status(self,key):
        with self.lock:
            return {"members":[{"name":m["name"],"playing":m.get("playing",False)}
                               for m in self.members.values() if m["key"]==key]}

    def authorize(self, ticket, ip, tokens, path=None, clock=False):
        with self.lock:
            m=self.members.get(ticket)
            if not m or m["ip"]!=ip or (m["key"]!=DESKTOP and m["key"] not in tokens) or m["until"]<time.monotonic():
                return False
            if clock:
                m["until"]=time.monotonic()+25
                return True
            return bool(path and m.get("path")==path)

    def leave(self, ticket):
        with self.lock:
            self.members.pop(ticket, None)
        return {"ended":True}

    def track(self,ticket,state,playing):
        with self.lock:
            m=self.members.get(ticket)
            if not m:
                return {"ended":True}
            # A new receiver must not open the previous title while the source switches files.
            if m.get("expected"):
                if state.get("path")==m["expected"]:
                    m.pop("expected")
                else:
                    state={}
            if not state.get("path"):
                if not m.get("path"):
                    m.setdefault("deadline",time.monotonic()+120)
                    if m["deadline"]>time.monotonic():
                        return {"waitingForPlay":True}
                elif m.get("misses",0)<3:
                    m["misses"]=m.get("misses",0)+1
                    return {"error":"Waiting for the source PC"}
                self.members.pop(ticket,None)
                return {"ended":True}
            m.update(path=state["path"],playing=bool(playing),misses=0)
            return state
