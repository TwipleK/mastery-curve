"""Tiny control panel for the home-server crawler: see crawler status and paste a new Riot API key.

Binds ONLY to the Tailscale interface (tailscale0), so it is reachable from your own tailnet devices
(phone, laptop, PC: http://<server-name>:8765) and never from the LAN or the internet.
Runs in the mastery-keypanel container (network_mode: host). Never prints or logs the key.
"""
import asyncio
import fcntl
import html
import os
import re
import socket
import struct
import time
from pathlib import Path

import aiohttp
from aiohttp import web

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
LOG = ROOT / "data" / "crawl.log"
STOP_NOW = ROOT / "data" / "STOP_NOW"
IFACE = os.environ.get("KEYPANEL_IFACE", "tailscale0")
PORT = int(os.environ.get("KEYPANEL_PORT", "8765"))
SITE_URL = os.environ.get("KEYPANEL_SITE_URL", "https://twiplek.github.io/mastery-curve/")
KEY_RE = re.compile(r"^RGAPI-[0-9a-fA-F-]{36}$")
STATS_RE = re.compile(r"^\[(?P<ts>[^\]]+)\] samples (?P<samples>[\d,]+) \(\+[\d,]+ run, (?P<rate>[\d,]+)/h.*?"
                      r"games done (?P<done>[\d,]+) live (?P<live>[\d,]+)")
_key_check: dict = {"at": 0.0, "key_mtime": None, "status": None}


NTFY_TOPIC_FILE = ROOT / "data" / "secrets" / "ntfy_topic"
PANEL_URL = os.environ.get("KEYPANEL_PUBLIC_URL", "http://cleme:8765")
_notified: dict = {}                     # event -> .env mtime it was sent for


async def notify(event: str, title: str, message: str, tags: str, priority: str = "default") -> None:
    """Push notification via ntfy.sh (topic kept in data/secrets/ntfy_topic). Never includes the key."""
    if not NTFY_TOPIC_FILE.exists():
        return
    topic = NTFY_TOPIC_FILE.read_text().strip()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
            await s.post(f"https://ntfy.sh/{topic}", data=message.encode(),
                         headers={"Title": title, "Tags": tags, "Priority": priority, "Click": PANEL_URL})
        print(f"notified: {event}", flush=True)
    except Exception as e:
        print(f"notify failed ({event}): {type(e).__name__}", flush=True)


async def watchdog() -> None:
    """Every minute: push once when the key stops working, and once ~2 h before a dev key expires."""
    while True:
        try:
            ks = await key_state()
            mtime = ks.get("set_at")
            if not ks.get("present"):
                if _notified.get("missing") != "none":
                    _notified["missing"] = "none"
                    await notify("missing", "Riot key missing", "No API key set - crawler paused. Tap to set one.",
                                 "warning", "high")
            elif ks["status"] in (401, 403):
                if _notified.get("expired") != mtime:
                    _notified["expired"] = mtime
                    await notify("expired", "Riot key expired", "Crawler paused until you save a new key. Tap to open the panel.",
                                 "warning", "high")
            elif ks["status"] == 200:
                if time.time() - mtime > 22 * 3600 and _notified.get("reminder") != mtime:
                    _notified["reminder"] = mtime
                    await notify("reminder", "Riot key expires soon", "Your dev key is ~22 h old and expires in about 2 h.",
                                 "hourglass")
        except Exception as e:
            print(f"watchdog error: {type(e).__name__}", flush=True)
        await asyncio.sleep(60)


def iface_ipv4(name: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        packed = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))  # SIOCGIFADDR
        return socket.inet_ntoa(packed[20:24])
    finally:
        s.close()


def read_key() -> str | None:
    if not ENV.exists():
        return None
    for line in ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.strip().startswith("RIOT_API_KEY") and "=" in line:
            return line.split("=", 1)[1].strip().strip('"').strip("'") or None
    return None


async def riot_status(key: str) -> int:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
            async with s.get("https://euw1.api.riotgames.com/lol/status/v4/platform-data",
                             headers={"X-Riot-Token": key}) as r:
                return r.status
    except Exception:
        return -1


async def key_state(force: bool = False) -> dict:
    """Cached (60 s) check of the current key against Riot."""
    key = read_key()
    mtime = ENV.stat().st_mtime if ENV.exists() else None
    if not key:
        return {"present": False}
    now = time.time()
    if force or _key_check["key_mtime"] != mtime or now - _key_check["at"] > 60:
        _key_check.update(at=now, key_mtime=mtime, status=await riot_status(key))
    return {"present": True, "status": _key_check["status"], "set_at": mtime,
            "masked": key[:10] + "…" + key[-4:]}


def crawler_state() -> dict:
    if not LOG.exists():
        return {}
    lines = LOG.read_text(encoding="utf-8", errors="ignore").splitlines()[-400:]
    last = None
    for line in reversed(lines):
        m = STATS_RE.match(line)
        if m:
            last = m.groupdict()
            break
    tail = [l for l in lines if not l.startswith("[") or "  " not in l[:40]][-10:]
    out = {"tail": tail, "mtime": LOG.stat().st_mtime}
    if last:
        out.update(last)
    waiting = any("waiting for a new key" in l or "API key missing/expired" in l for l in lines[-5:])
    fatal = any("FATAL" in l and "key" in l.lower() for l in lines[-5:])
    out["key_problem"] = waiting or fatal
    return out


def ago(ts: float | None) -> str:
    if not ts:
        return "?"
    s = int(time.time() - ts)
    if s < 90:
        return f"{s}s ago"
    if s < 5400:
        return f"{s // 60} min ago"
    return f"{s / 3600:.1f} h ago"


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Mastery Curve · crawler</title>
<style>
:root{{--bg:#0b0b0b;--panel:#151515;--line:#262626;--text:#e6e6ea;--muted:#8a8a93;--ok:#a3e635;--bad:#ff7f7f;--warn:#ffdf80}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}}
main{{max-width:640px;margin:0 auto;padding:28px 18px 60px}}h1{{font-size:28px;letter-spacing:-.03em;margin:0 0 4px}}
.sub{{color:var(--muted);margin:0 0 22px}}.card{{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:14px}}
.lbl{{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);font-weight:600;margin-bottom:8px}}
.row{{display:flex;gap:10px;flex-wrap:wrap}}.stat{{flex:1 1 120px}}.big{{font-size:24px;font-weight:650;font-variant-numeric:tabular-nums}}
.ok{{color:var(--ok)}}.bad{{color:var(--bad)}}.warn{{color:var(--warn)}}.muted{{color:var(--muted);font-size:13px}}
input{{width:100%;background:#0f0f0f;border:1px solid var(--line);border-radius:10px;color:var(--text);padding:13px 12px;font:15px ui-monospace,monospace}}
input:focus{{outline:2px solid #7fbfff;outline-offset:1px}}button{{margin-top:10px;width:100%;padding:13px;border:0;border-radius:10px;
background:#e6e6ea;color:#0b0b0b;font-weight:650;font-size:15px;cursor:pointer}}button:active{{transform:translateY(1px)}}
.msg{{padding:12px 14px;border-radius:10px;margin-bottom:14px;border:1px solid var(--line)}}pre{{margin:0;white-space:pre-wrap;word-break:break-word;
font:12px/1.5 ui-monospace,monospace;color:#b9b9c2}}a{{color:#7fbfff}}</style></head><body><main>
<h1>Mastery Curve crawler</h1><p class="sub">Home-server control panel · only reachable over Tailscale · <a href="{site}">open site ↗</a></p>
{msg}
<div class="card"><div class="lbl">Riot API key</div>{keyinfo}</div>
<div class="card"><div class="lbl">Crawler</div>{crawl}</div>
<div class="card"><div class="lbl">Set a new key</div>
<form method="post" action="key" autocomplete="off"><input name="key" placeholder="RGAPI-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
 spellcheck="false" autocapitalize="off" autocorrect="off" required><button type="submit">Save key &amp; restart crawler</button></form>
<p class="muted">Get a fresh development key at developer.riotgames.com (they expire 24 h after you generate them).
The crawler restarts with the new key within about a minute; nothing collected so far is lost.</p></div>
<div class="card"><div class="lbl">Recent log</div><pre>{tail}</pre></div>
<p class="muted">Page refreshes every 60 s.</p></main>
<script>setTimeout(()=>{{if(!document.activeElement||document.activeElement.tagName!=='INPUT')location.replace(location.pathname)}},60000)</script>
</body></html>"""

MESSAGES = {
    "saved_ok": ("ok", "Key saved and accepted by Riot. The crawler is restarting with it."),
    "saved_pending": ("warn", "Key saved. Riot does not recognise it yet (new keys can take a minute) — the crawler keeps retrying."),
    "saved_bad": ("bad", "Key saved, but Riot rejected it. Double-check you copied the newest key."),
    "invalid": ("bad", "That does not look like a Riot API key (RGAPI- followed by 36 characters)."),
}


async def index(request: web.Request) -> web.Response:
    ks = await key_state()
    cs = crawler_state()
    msg = ""
    code = request.query.get("m")
    if code in MESSAGES:
        cls, text = MESSAGES[code]
        msg = f'<div class="msg {cls}">{html.escape(text)}</div>'
    if not ks.get("present"):
        keyinfo = '<div class="big bad">No key set</div>'
    else:
        st = ks["status"]
        verdict = ('<span class="ok">✓ valid</span>' if st == 200 else
                   f'<span class="bad">✗ rejected (HTTP {st})</span>' if st in (401, 403) else
                   f'<span class="warn">? Riot unreachable ({st})</span>')
        age_h = (time.time() - ks["set_at"]) / 3600
        left = 24 - age_h
        exp = (f"dev keys expire 24 h after generation → roughly {left:.0f} h left if it was generated when saved"
               if left > 0 else "older than 24 h — a dev key would have expired by now")
        keyinfo = (f'<div class="big">{verdict}</div><div class="muted">{html.escape(ks["masked"])} · saved '
                   f'{ago(ks["set_at"])}<br>{exp}</div>')
    if cs.get("samples"):
        fresh = time.time() - cs["mtime"] < 180
        state = ('<span class="bad">waiting for a new key</span>' if cs.get("key_problem") else
                 '<span class="ok">running</span>' if fresh else '<span class="warn">no report for a while</span>')
        crawl = (f'<div class="row"><div class="stat"><div class="big">{cs["samples"]}</div><div class="muted">usable samples</div></div>'
                 f'<div class="stat"><div class="big">{cs["rate"]}/h</div><div class="muted">this run</div></div>'
                 f'<div class="stat"><div class="big">{cs["live"]}</div><div class="muted">live games</div></div></div>'
                 f'<div class="muted" style="margin-top:8px">{state} · last report {html.escape(cs["ts"])}</div>')
    else:
        crawl = '<div class="muted">No progress reported yet.</div>'
    tail = html.escape("\n".join(l[:240] for l in cs.get("tail", [])))
    body = PAGE.format(site=html.escape(SITE_URL), msg=msg, keyinfo=keyinfo, crawl=crawl, tail=tail)
    return web.Response(text=body, content_type="text/html",
                        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


async def set_key(request: web.Request) -> web.Response:
    form = await request.post()
    key = re.sub(r"\s+", "", str(form.get("key", "")))
    if not KEY_RE.match(key):
        raise web.HTTPSeeOther("./?m=invalid")
    tmp = ENV.with_name(".env.tmp")
    tmp.write_text(f"RIOT_API_KEY={key}\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, ENV)
    STOP_NOW.touch()                     # crawler saves state and exits; its wrapper restarts it with the new key
    ks = await key_state(force=True)
    st = ks.get("status")
    if st == 200:
        _notified["expired"] = ks.get("set_at")       # a fresh valid key: no "expired" push for it
        await notify("accepted", "New Riot key accepted", "Crawler is running again.", "white_check_mark", "low")
    raise web.HTTPSeeOther("./?m=" + ("saved_ok" if st == 200 else "saved_pending" if st == 401 else "saved_bad"))


async def main() -> None:
    app = web.Application(client_max_size=4096)
    app.router.add_get("/", index)
    app.router.add_post("/key", set_key)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    while True:                          # tailscale0 may come up after docker on boot: retry until it exists
        try:
            ip = iface_ipv4(IFACE)
            await web.TCPSite(runner, ip, PORT).start()
            print(f"key panel listening on http://{ip}:{PORT} ({IFACE} only)", flush=True)
            break
        except OSError as e:
            print(f"waiting for {IFACE}: {e}", flush=True)
            await asyncio.sleep(10)
    await watchdog()


if __name__ == "__main__":
    asyncio.run(main())
