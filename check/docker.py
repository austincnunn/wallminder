"""Clean install, restart, update from the live version's layout, backup to another folder, restore. 

Build the image first. check/docker.py <folder with a copy of install/compose.yaml> <port> <a name for this run>"""
import json, re, subprocess, sys, time, http.client, os
from urllib.parse import quote
folder, port, arch = sys.argv[1], int(sys.argv[2]), sys.argv[3]
C = ["docker-compose", "-p", f"wm-{arch}"]
def sh(*a, ok=True):
    r = subprocess.run(a, cwd=folder, capture_output=True, text=True)
    if ok and r.returncode: sys.exit(f"{a}: {r.stdout}{r.stderr}")
    return r.stdout + r.stderr
jar = {}
def ask(method, path, body=None, raw=None, headers={}):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    c.request(method, path, raw if raw is not None else body is not None and json.dumps(body) or None, {"Cookie": "; ".join(f"{k}={v}" for k, v in jar.items()), "Content-Type": "application/octet-stream" if raw is not None else "application/json", **headers})
    r = c.getresponse(); data = r.read()
    for l in r.headers.get_all("Set-Cookie", []): k, v = l.split(";")[0].split("=", 1); jar[k] = v
    return r.status, json.loads(data) if data[:1] in b"[{" and data else data
def ready():
    for _ in range(90):
        try: return ask("GET", "/api/session")[1]
        except OSError: time.sleep(1)
        except http.client.HTTPException: time.sleep(1)
    sys.exit("never came up: " + sh(*C, "logs"))
def say(what, value): print(f"{arch}: {what}: {value}", flush=True)
sh(*C, "up", "-d"); say("clean install, needs setup", ready()["setup"])
log = sh(*C, "logs"); code = re.search(r"setup code: (\S+)", log)[1]
say("runs as", sh(*C, "exec", "-T", "board", "id", "-u").strip()); say("machine", sh(*C, "exec", "-T", "board", "uname", "-m").strip())
say("setup", ask("POST", "/api/setup", {"code": code, "name": "Sam", "password": "made-up test phrase"})[0])
say("time zone", ask("POST", "/api/settings", {"zone": "Asia/Calcutta", "clock": "24"})[0])
say("clock in the board", sh(*C, "exec", "-T", "board", "python", "-c", "import app,datetime; app.init(); print(datetime.datetime.now().astimezone().tzname())").strip())
ask("POST", "/api/items", {"name": "Dishes", "freq": "day"})
t = time.time(); sh(*C, "restart"); say("stop and start, seconds", round(time.time() - t, 1)); ready()
say("after a restart", [i["name"] for i in ask("GET", "/api/items")[1]])
for _ in range(45):
    h = sh("docker", "inspect", "-f", "{{.State.Health.Status}}", f"wm-{arch}-board-1").strip()
    if h != "starting": break
    time.sleep(1)
say("health", h)
# A few MB, since only a larger board needs a place for temporary files while it is backed up.
sh(*C, "exec", "-T", "board", "python", "-c", "import app; d=app.connect(); d.executemany('INSERT INTO travel VALUES (1, ?, 5)', ((str(i) + 'x' * 900,) for i in range(4000))); d.commit()")
s, about = ask("POST", "/api/backup/now", {}); say("backup", (s, about.get("folder"), len(about.get("files", []))))
saved = ask("POST", "/api/backup/download", {"copy": None, "password": "made-up test phrase"})[1]; open(os.path.join(folder, "saved.db"), "wb").write(saved)
# a board from before versions and accounts, then this image
sh(*C, "exec", "-T", "board", "python", "-c", "import app; d=app.connect(); d.execute('PRAGMA user_version = 0'); d.execute('ALTER TABLE items DROP COLUMN at'); d.execute('DROP TABLE travel'); d.execute('CREATE TABLE travel (title TEXT PRIMARY KEY, minutes INTEGER NOT NULL)'); d.execute('CREATE TABLE old (name TEXT PRIMARY KEY, value TEXT NOT NULL)'); d.execute('INSERT INTO old SELECT name, value FROM settings'); d.execute('DROP TABLE settings'); d.execute('ALTER TABLE old RENAME TO settings'); d.execute('ALTER TABLE items DROP COLUMN account'); d.execute('ALTER TABLE items DROP COLUMN shared'); d.execute(\"INSERT INTO settings SELECT 'password', password FROM accounts\"); d.execute('DROP TABLE accounts'); d.execute('ALTER TABLE devices DROP COLUMN account'); d.execute('ALTER TABLE codes DROP COLUMN account'); d.execute('ALTER TABLE devices DROP COLUMN alone'); d.execute('ALTER TABLE codes DROP COLUMN alone'); d.commit()")
sh(*C, "up", "-d", "--force-recreate"); ready()
say("after an update", [(i["name"], i["at"]) for i in ask("GET", "/api/items")[1]]); say("copy kept", sh(*C, "exec", "-T", "board", "ls", "data/copies").count(".db"))
say("the same password, and a name chosen now", ask("POST", "/api/login", {"name": "Alex", "password": "made-up test phrase"})[0])
say("restart policy", sh("docker", "inspect", "-f", "{{.HostConfig.RestartPolicy.Name}}", f"wm-{arch}-board-1").strip())
sh(*C, "down", "-v"); jar.clear(); sh(*C, "up", "-d"); ready()
code = re.search(r"setup code: (\S+)", sh(*C, "logs"))[1]; ask("POST", "/api/setup", {"code": code, "name": "Jo", "password": "another test phrase"})
say("restored on a new board", (ask("POST", "/api/restore", raw=saved, headers={"X-Password": quote("another test phrase", safe="")})[0], [i["name"] for i in ask("GET", "/api/items")[1]], ask("GET", "/api/settings")[1]["zone"]))
say("reset command", "setup code" in sh(*C, "exec", "-T", "board", "python", "app.py", "reset-password"))
say("signed out after it", ask("GET", "/api/items")[0])
sh(*C, "down", "-v")
