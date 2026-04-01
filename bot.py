import os, json, time, logging, threading, subprocess, platform, socket
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime
import requests

BOT_TOKEN      = "8458748509:AAGol-9rMu3288OuuQWtcdxMjYalP4topiA"
CHAT_ID        = "7771458047"
CHECK_INTERVAL = 50
MAX_RETRIES    = 5
DATA_FILE      = "/tmp/targets.json"

logging.basicConfig(level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

targets_lock = threading.Lock()
state = {}
state_lock = threading.Lock()

def load_targets():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE) as f: return json.load(f)
        except: pass
    return {}

def save_targets(t):
    with open(DATA_FILE, "w") as f: json.dump(t, f, indent=2)

def ensure_state(name):
    with state_lock:
        if name not in state:
            state[name] = {"status": "unknown", "fail_count": 0, "down_since": None}

def check_url(url):
    try:
        requests.get(url, timeout=6, verify=False,
            headers={"User-Agent": "CCTVBot/3.0"})
        return True
    except: return False

def check_ping(host):
    cmd = ["ping","-n","1","-w","3000",host] if platform.system().lower()=="windows" \
          else ["ping","-c","1","-W","3",host]
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        return r.returncode == 0
    except: return False

def parse_target(s):
    s = s.strip()
    if s.startswith("http://") or s.startswith("https://"):
        return {"type":"url","url":s,"display":s}
    if ":" in s:
        h,p = s.rsplit(":",1)
        try:
            return {"type":"url_port","host":h,"port":int(p),
                    "url":f"http://{h}:{p}","display":f"{h}:{p}"}
        except: pass
    return {"type":"ping","host":s,"display":s}

def do_check(name, target):
    t = target.get("type","url")
    if t in ("url","url_port"): return check_url(target["url"])
    return check_ping(target["host"])

TGAPI = f"https://api.telegram.org/bot{BOT_TOKEN}"

def tg(chat_id, text):
    try:
        requests.post(f"{TGAPI}/sendMessage",
            json={"chat_id":chat_id,"text":text,"parse_mode":"HTML"}, timeout=10)
    except Exception as e: log.error(f"TG error: {e}")

def get_updates(offset=0):
    try:
        r = requests.get(f"{TGAPI}/getUpdates",
            params={"offset":offset,"timeout":30,"allowed_updates":["message"]}, timeout=35)
        if r.status_code == 200: return r.json().get("result",[])
    except: pass
    return []

def fmt(s):
    s=int(s)
    if s<60: return f"{s}s"
    if s<3600: return f"{s//60}m {s%60}s"
    return f"{s//3600}h {(s%3600)//60}m"

def handle_cmd(cid, text):
    p = text.strip().split()
    cmd = p[0].lower().split("@")[0]
    args = p[1:]

    if cmd == "/add":
        if len(args) < 2:
            tg(cid,"❌ Format:\n<code>/add NVR-Main 150.107.210.114:8081</code>"); return
        name = args[0]; target = parse_target(" ".join(args[1:]))
        with targets_lock:
            ts = load_targets()
            if name in ts: tg(cid, f"⚠️ {name} already hai! Pehle /remove {name}"); return
            ts[name] = target; save_targets(ts)
        ensure_state(name)
        tg(cid, f"✅ <b>{name}</b> add ho gaya!\n📍 <code>{target['display']}</code>\n⏱ Har {CHECK_INTERVAL}s me check hoga.")

    elif cmd == "/remove":
        name = " ".join(args)
        with targets_lock:
            ts = load_targets()
            if name not in ts: tg(cid, f"❌ {name} nahi mila. /list dekho."); return
            del ts[name]; save_targets(ts)
        with state_lock: state.pop(name, None)
        tg(cid, f"🗑 <b>{name}</b> remove ho gaya.")

    elif cmd == "/list":
        with targets_lock: ts = load_targets()
        if not ts: tg(cid,"📋 Koi device nahi.\n<code>/add NVR 150.107.210.114:8081</code>"); return
        lines = [f"📋 <b>Devices ({len(ts)})</b>"]
        for n,t in ts.items():
            with state_lock: s = state.get(n,{})
            ico = {"up":"🟢","down":"🔴"}.get(s.get("status","unknown"),"⚪")
            lines.append(f"{ico} <b>{n}</b> — <code>{t['display']}</code>")
        tg(cid, "\n".join(lines))

    elif cmd == "/status":
        with targets_lock: ts = load_targets()
        if not ts: tg(cid,"📋 Koi device nahi."); return
        lines = [f"📊 <b>Live Status</b> — {datetime.now().strftime('%d-%m %H:%M')}"]
        for n,t in ts.items():
            with state_lock: s = state.get(n,{"status":"unknown","down_since":None})
            if s["status"]=="up": st="🟢 ONLINE"
            elif s["status"]=="down":
                dur = fmt(time.time()-s["down_since"]) if s.get("down_since") else "?"
                st=f"🔴 OFFLINE ({dur})"
            else: st="⚪ Checking..."
            lines.append(f"{st}\n   <b>{n}</b> <code>{t['display']}</code>")
        tg(cid, "\n".join(lines))

    elif cmd in ("/help","/start"):
        tg(cid,
            "🤖 <b>CCTV Monitor Bot</b>\n\n"
            "➕ /add NVR-Main 150.107.210.114:8081\n"
            "➕ /add Site https://mysite.com\n"
            "🗑 /remove NVR-Main\n"
            "📋 /list\n"
            "📊 /status\n\n"
            f"⏱ Check: {CHECK_INTERVAL}s | Retries: {MAX_RETRIES}")
    else:
        tg(cid, "❓ /help dekho.")

def polling_thread():
    log.info("Telegram polling started")
    offset = 0
    while True:
        try:
            for upd in get_updates(offset):
                offset = upd["update_id"] + 1
                msg = upd.get("message",{})
                text = msg.get("text","").strip()
                cid = str(msg.get("chat",{}).get("id",""))
                if not text or not cid: continue
                if cid != CHAT_ID: tg(cid,"⛔ Unauthorized"); continue
                handle_cmd(cid, text)
        except Exception as e:
            log.error(f"Polling: {e}"); time.sleep(5)

def monitor_thread():
    log.info("Monitor started")
    while True:
        with targets_lock: ts = dict(load_targets())
        for name, target in ts.items():
            ensure_state(name)
            try: up = do_check(name, target)
            except: up = False
            with state_lock:
                s = state[name]
                if up:
                    if s["status"] == "down":
                        dur = fmt(time.time()-s["down_since"]) if s.get("down_since") else "?"
                        tg(CHAT_ID,
                            f"🟢 <b>BACK ONLINE!</b>\n"
                            f"📹 <b>{name}</b> — <code>{target['display']}</code>\n"
                            f"⏱ Down tha: <b>{dur}</b>\n"
                            f"⏰ {datetime.now().strftime('%d-%m-%Y %H:%M:%S')}")
                    s.update({"status":"up","fail_count":0,"down_since":None})
                else:
                    s["fail_count"] += 1
                    log.warning(f"{name} fail #{s['fail_count']}/{MAX_RETRIES}")
                    if s["fail_count"] >= MAX_RETRIES and s["status"] != "down":
                        s["status"] = "down"
                        s["down_since"] = time.time()
                        tg(CHAT_ID,
                            f"🔴 <b>DOWN ALERT!</b>\n"
                            f"📹 <b>{name}</b> — <code>{target['display']}</code>\n"
                            f"🔁 {MAX_RETRIES} retries fail\n"
                            f"⏰ {datetime.now().strftime('%d-%m-%Y %H:%M:%S')}\n"
                            f"⚠️ Check karo!")
        log.info(f"Check done | {len(ts)} devices | next in {CHECK_INTERVAL}s")
        time.sleep(CHECK_INTERVAL)

# Railway ke liye HTTP health server (port bind karna zaroori hai)
class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        with targets_lock: ts = load_targets()
        self.wfile.write(f"Bot running | Devices: {len(ts)}".encode())
    def log_message(self, *args): pass

def web_thread():
    port = int(os.environ.get("PORT", 8080))
    HTTPServer(("0.0.0.0", port), Health).serve_forever()

if __name__ == "__main__":
    with targets_lock: ts = load_targets()
    for n in ts: ensure_state(n)

    tg(CHAT_ID,
        f"🚀 <b>CCTV Monitor Bot Started!</b>\n"
        f"📋 Devices: <b>{len(ts)}</b>\n"
        f"⏱ Check: har <b>{CHECK_INTERVAL}s</b>\n"
        f"⏰ {datetime.now().strftime('%d-%m-%Y %H:%M:%S')}\n"
        f"📲 /add /remove /list /status /help")
    log.info(f"Bot started | {len(ts)} devices")

    for t,d in [(web_thread,True),(monitor_thread,True),(polling_thread,False)]:
        threading.Thread(target=t, daemon=d).start()

    threading.Event().wait()
