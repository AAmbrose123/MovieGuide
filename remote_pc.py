"""Movie Guide's Windows travel mode. Only the connection form runs locally."""
import html
import http.client
import ipaddress
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

DEFAULT_HOST = ""
PORT = 47800

def destination(value):
    host, _, port = value.strip().partition(":")
    ip = ipaddress.IPv4Address(host)
    port = int(port or PORT)
    if ip not in ipaddress.ip_network("100.64.0.0/10") or not PORT <= port < PORT + 10:
        raise ValueError("Expected a Tailscale address and Movie Guide port")
    return f"http://{ip}:{port}"

def probe(url):
    conn = http.client.HTTPConnection(url.split("//")[1], timeout=6)
    try:
        conn.request("GET", "/remote/hello")
        response = conn.getresponse()
        if response.status != 200:
            return False
        info = json.loads(response.read(65536))
        return isinstance(info, dict) and info.get("app") == "MovieGuide" and not info.get("launcher")
    finally:
        conn.close()

FORM = """<!doctype html><meta charset=utf-8><title>Movie Guide</title>
<style>
*{box-sizing:border-box}body{margin:0;display:grid;place-items:center;min-height:100vh;background:radial-gradient(ellipse at 60% 0,#223450,transparent 70%),#0a0e16;color:#f6f8ff;font:16px/1.55 'Segoe UI',sans-serif}
main{width:min(490px,90vw);background:#151d2b;border:1px solid #364357;padding:36px 40px;border-radius:20px;box-shadow:0 20px 80px #0004}
header{font-size:13px;letter-spacing:2px;font-weight:700;color:#89ceff}h1{margin:14px 0 6px;font-size:32px}
p,small{color:#b6c4d9}p{margin:0 0 24px}small{display:block;margin-top:20px;font-size:14px}
label{font-weight:600;font-size:14px}input,button{display:block;width:100%;font:inherit;padding:12px 14px;border:1px solid #475570;border-radius:9px;margin-top:7px;background:#0c1421;color:white}
button{color:#081424;font-weight:700;background:#85d0ff;border:0;margin-top:16px;cursor:pointer}button:hover{background:#afe1ff}
button:disabled{opacity:.65}aside{color:#ffbd99;margin-top:12px;font-size:14px}
</style><main><header>▶ &nbsp; MOVIE GUIDE &nbsp; / &nbsp; REMOTE PC</header>
<h1>Watch from home</h1><p>Connect to your home library and play movies on this PC.</p>
<form method=post onsubmit="const b=this.querySelector('button');b.disabled=true;b.textContent='Connecting…'">
<label>Home PC’s Tailscale address<input name=address value="@HOST@" placeholder="100.x.x.x" required maxlength=22 autocomplete=off></label>
<aside role=alert>@ERROR@</aside><button>Connect to library</button></form>
<small>Keep Movie Guide open at home and Tailscale connected on both PCs. The first time, approve this PC on your home screen.</small></main>"""

# Adapt the existing remote player, including home PCs running the previous release.
DESKTOP = """
(() => {
 if (typeof S === 'undefined' || typeof setPage !== 'function' || window.desktopMode) return;
 window.desktopMode = true;
 setTv = function(on,bg) {
   $('#tvdot').classList.toggle('on',!!on || !!bg);
   $('#tvstate').textContent = on || bg ? 'Connected to home PC' : 'Reconnecting…';
 };
 $('#pcbtn').disabled=true;
 setTv(true,false);
 // Never fall back to a home LAN address on a hotel network.
 pcGone = function() {
   gone = true;
   $('#goneh').textContent = 'Home PC disconnected';
   $('#gonep').textContent = 'Check Tailscale and Movie Guide, then reconnect from the Connection menu.';
   $('#gone').classList.remove('hidden');
 };
 S.where = 'phone';
 store('mgwhere','phone');
 const style = document.createElement('style');
 style.textContent = 'nav button:not([data-p="browse"]),.where,#dopen,#dtrail,#vtv,#vtv2,#vext,#gonepick,#goneretry{display:none!important} #pcbtn{pointer-events:none} @media(min-width:900px){#grid:not(.plgrid2){grid-template-columns:repeat(auto-fill,minmax(165px,1fr))!important}}';
 document.head.append(style);
 function labels(el) {
   if(el.nodeType===3 && el.parentElement && !el.parentElement.closest('script,style,#grid,.card')) {
     const s=el.data.replace(/This phone/g,'This PC').replace(/this phone/g,'this PC').replace(/the phone/g,'this PC');
     if(s!==el.data) el.data=s;
   }
 }
 const observer=new MutationObserver(records=>records.forEach(r=>r.addedNodes.forEach(labels)));
 for(const id of ['pair','vsub','toast','gone','verr']){
   const el=document.getElementById(id);
   if(!el) continue;
   const w=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
   while(w.nextNode()) labels(w.currentNode);
   observer.observe(el,{childList:true,subtree:true});
 }
 const browse=()=>{if(S.token) setPage('browse'); else setTimeout(browse,100)};
 browse();
 const pair=document.getElementById('pair');
 if(pair) new MutationObserver(()=>{if(pair.classList.contains('hidden')) loadLib(true)}).observe(pair,{attributes:true,attributeFilter:['class']});
})();
"""

def run(folder):
    import webview
    from webview.menu import Menu, MenuAction
    folder.mkdir(parents=True, exist_ok=True)
    saved = folder / "home.txt"
    route = "/" + secrets.token_urlsafe(24)

    class FormHandler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def render(self, address, error=""):
            body = FORM.replace("@HOST@",html.escape(address,quote=True)).replace("@ERROR@",error).encode()
            self.send_response(200)
            self.send_header("Content-Type","text/html; charset=utf-8")
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","same-origin")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != route:
                return self.send_error(404)
            self.render(saved.read_text(encoding="utf8") if saved.exists() else DEFAULT_HOST)

        def do_POST(self):
            if self.path != route or self.headers.get("Origin") != origin:
                return self.send_error(403)
            data = self.rfile.read(min(256, int(self.headers.get("Content-Length",0))))
            value = parse_qs(data.decode("ascii","replace")).get("address",[""])[0]
            try:
                url = destination(value)
            except ValueError:
                return self.render(value,"Enter your home PC’s Tailscale IPv4 address (100.x.x.x).")
            try:
                ok = probe(url)
            except (OSError, ValueError, http.client.HTTPException):
                ok = False
            if not ok:
                return self.render(value,"Can’t reach Movie Guide. Check Tailscale on both PCs and the Away from home firewall setting on your home PC.")
            saved.write_text(value.strip(),encoding="utf8")
            self.server.target = url
            self.send_response(303)
            self.send_header("Location",url+"/remote/ui")
            self.send_header("Referrer-Policy","same-origin")
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1",0),FormHandler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        server.target = None
        threading.Thread(target=server.serve_forever,daemon=True).start()
        win = webview.create_window("Movie Guide   •   Remote PC",origin+route,width=1250,height=820,
                                    min_size=(740,540),background_color="#0a0e16")
        def adapt():
            if server.target and (win.get_current_url() or "").startswith(server.target+"/remote/"):
                win.run_js(DESKTOP)
        win.events.loaded += adapt
        menu = [Menu("Connection",[MenuAction("Disconnect / change PC",lambda: win.load_url(origin+route))])]
        webview.start(gui="edgechromium",private_mode=False,storage_path=str(folder/"Player"), menu=menu)
        server.shutdown()
