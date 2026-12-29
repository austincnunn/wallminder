"""A copy to try by hand, with made-up chores, a pretend sign-in service and a pretend calendar account (user jo, password test).

check/try.py <port> <port for the pretend services> <addresses to answer on, with commas> <database file>
With READY=1 in front, it makes an account and prints a key for curl."""
import base64, hashlib, html, json, os, secrets, socket, sys, threading, time
from urllib.parse import parse_qsl, urlencode, unquote, urlsplit
port, sport = int(sys.argv[1]), int(sys.argv[2]); bind = sys.argv[3]
os.environ.update(DB_PATH=sys.argv[4], PORT=str(port), FASTMAIL_USER="", FASTMAIL_APP_PASSWORD="")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, auth
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
URL = f"http://127.0.0.1:{sport}"; codes = {}
class Fake(BaseHTTPRequestHandler):
    def out(self, data, kind="application/json", status=200, **h):
        data = data.encode() if isinstance(data, str) else json.dumps(data).encode()
        self.send_response(status); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(data)))
        for k, v in h.items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        p = urlsplit(self.path); q = dict(parse_qsl(p.query))
        if p.path.startswith("/.well-known"): return self.out({"issuer": URL, "authorization_endpoint": URL+"/auth", "token_endpoint": URL+"/token", "userinfo_endpoint": URL+"/userinfo", "scopes_supported": ["openid","profile","email","groups"]})
        if p.path == "/auth":
            if q.get("user"):
                c = secrets.token_hex(8); codes[c] = q
                return self.out("", status=302, Location=q["redirect_uri"]+"?"+urlencode({"code": c, "state": q["state"]}))
            links = "".join(f'<p><a style="font-size:24px" href="/auth?{html.escape(p.query)}&user={u}">Continue as {u}</a></p>' for u in ("sam", "robin", "stranger"))
            return self.out(f"<title>Pretend service</title><body style='font-family:system-ui;padding:40px'><h1>Pretend sign-in service</h1><p>For testing. Sam is on the board's list, the others are not. Under People, you can say who robin is.</p>{links}", "text/html")
        if p.path != "/userinfo": return self.send_error(404)
        u = self.headers["Authorization"].split()[1]; self.out({"sub": u, "preferred_username": u, "groups": []})
    def do_POST(self):
        f = dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode())); q = codes.pop(f["code"])
        assert base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).decode().rstrip("=") == q["code_challenge"]
        c = {"iss": URL, "aud": q["client_id"], "sub": q["user"], "exp": time.time()+60, "nonce": q["nonce"]}
        self.out({"access_token": q["user"], "id_token": "x."+base64.urlsafe_b64encode(json.dumps(c).encode()).decode()+".x"})
    def log_message(self, *a): pass
# A pretend calendar server at <service port + 1>: user "jo", password "test"
import datetime as dt
class Cal(BaseHTTPRequestHandler):
    def do(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers["Authorization"] != "Basic " + base64.b64encode(b"jo:test").decode(): return self.say(401, "")
        p = self.path
        if p in ("/", "/.well-known/caldav"): return self.say(207, '<response><href>/</href><propstat><prop><c:calendar-home-set><href>/cals/</href></c:calendar-home-set></prop></propstat></response>')
        if p == "/cals/": return self.say(207, "".join(f"<response><href>/cals/{n}/</href><propstat><prop><displayname>{n}</displayname><resourcetype><collection/><c:calendar/>{x}</resourcetype></prop></propstat></response>" for n, x in (("Home", ""), ("Robin", "<s:shared/>"))))
        now = dt.datetime.now(dt.timezone.utc); f = lambda d: f"{d:%Y%m%dT%H%M%SZ}"
        ev = lambda u, t, d, r="", l="": f"BEGIN:VEVENT\nUID:{u}\nSUMMARY:{t}\nDTSTART:{f(d)}\nDURATION:PT1H\n{r}LOCATION:{l}\nEND:VEVENT\n"
        text = ev("a", "Dentist", now + dt.timedelta(hours=3), l="Lange Str. 9\\n10243 Berlin") + ev("b", "Choir", now - dt.timedelta(days=69, hours=2), "RRULE:FREQ=WEEKLY\n") if "Home" in p else ev("c", "Robin's swimming", now + dt.timedelta(hours=5))
        self.say(207, f"<response><propstat><prop><c:calendar-data>{text}</c:calendar-data></prop></propstat></response>")
    do_PROPFIND = do_REPORT = do
    def say(self, status, inside):
        d = f'<multistatus xmlns="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:s="http://calendarserver.org/ns/">{inside}</multistatus>'.encode()
        self.send_response(status); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
    def log_message(self, *a): pass
threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", sport + 1), Cal).serve_forever, daemon=True).start()
threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", sport), Fake).serve_forever, daemon=True).start()
app.init()
with app.connect() as d:
    d.person = auth.owner(d)["id"]
    if not d.execute("select 1 from items").fetchone():
        for n, f in (("Dishes","day"),("Walk the dog","day"),("Laundry","week"),("Filter","month"),("Call the bank","once")): app.add(d, {"name": n, "freq": f})
    keep, auth.verify_password, auth.confirm = (auth.verify_password, auth.confirm), lambda *a: None, lambda *a: None
    auth.set_sso(d, {"name": "Pretend service", "address": URL, "client": "wall", "secret": "made-up", "board": f"http://127.0.0.1:{port}", "people": ["sam"], "groups": []}, {"id": 0})
    auth.verify_password, auth.confirm = keep
    if os.environ.get("READY") and not auth.owner(d)["password"]:
        account = auth.first_account(d, "sam", "made-up test phrase")
        print("Name: sam. Password: made-up test phrase\nFor curl: -H 'Authorization: Bearer " + auth.add_device(d, {}, "code", account, name="curl") + "'", flush=True)
    print(auth.start(d) or "This board is set up", flush=True)
threading.Thread(target=app.keep_fresh, daemon=True).start()
threading.Thread(target=app.keep_proxies, daemon=True).start()
threading.Thread(target=app.keep_alerting, daemon=True).start()
app.web_server().run(sockets=[socket.create_server((b, port), backlog=1024) for b in bind.split(",")])
