# WebView2 在程式開著的時候換了版本（Windows 在背景自動更新 WebView2 就是這樣）之後，程式還能不能建立新的網頁元件：
# 瀏覽器視窗（工具列＋網頁）、新分頁、選單、計時器浮動視窗、右下角的通知。
# 做法：測試機上另外裝一份版本不同的 WebView2（微軟官方的 Edge Beta，裡面帶著預覽版的 WebView2），
# 程式照平常用正式版的 WebView2 開起來之後，才用測試機的登錄檔原則把「之後新建立的」改成用 Beta 那一份——
# 和正式版自動更新之後的狀況一樣：舊版的還在跑，新建立的會找到新版。
# 四輪：
#   1. 換版本的時候沒有開著瀏覽器視窗（使用者遇到的狀況）；順便看平常「關掉馬上再開」照常
#   2. 換版本的時候瀏覽器視窗開著
#   3. 程式一打開就換版本（選單、通知都是換版本之後才第一次建立）
#   4. 用查問題的開關（MAOBOO_FRESH_ENV）關掉「沿用」，讓建立真的失敗，看失敗之後有沒有收乾淨、訊息有沒有講怎麼處理
# 結果寫到 uitest-out/（log.txt、summary.txt、截圖）
import ctypes
import ctypes.wintypes as wt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.request

from PIL import Image, ImageGrab

try:
    import websocket
except Exception:
    websocket = None

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.abspath("uitest-out")
os.makedirs(OUT, exist_ok=True)
EXE = os.path.abspath(sys.argv[1])

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    user32.SetProcessDPIAware()

HWND = ctypes.c_void_p
user32.GetForegroundWindow.restype = HWND
user32.GetParent.restype = HWND
user32.GetParent.argtypes = [HWND]
for f in ("IsWindowVisible", "IsWindow", "GetWindowTextLengthW", "SetForegroundWindow"):
    getattr(user32, f).argtypes = [HWND]
user32.GetWindowTextW.argtypes = [HWND, ctypes.c_wchar_p, ctypes.c_int]
user32.GetClassNameW.argtypes = [HWND, ctypes.c_wchar_p, ctypes.c_int]
user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowThreadProcessId.argtypes = [HWND, ctypes.POINTER(wt.DWORD)]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, HWND, ctypes.c_void_p)
user32.EnumWindows.argtypes = [EnumProc, ctypes.c_void_p]
user32.EnumChildWindows.argtypes = [HWND, EnumProc, ctypes.c_void_p]

LOGF = open(os.path.join(OUT, "log.txt"), "w", encoding="utf-8")
RESULTS = []
T_START = time.time()


def log(*a):
    s = f"[{time.time() - T_START:7.2f}] " + " ".join(str(x) for x in a)
    try:
        print(s, flush=True)
    except Exception:
        pass
    LOGF.write(s + "\n")
    LOGF.flush()


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    log(("PASS" if ok else "FAIL"), name, detail)


_shot = [0]


def shot(name):
    _shot[0] += 1
    path = os.path.join(OUT, f"{_shot[0]:02d}_{name}.png")
    try:
        ImageGrab.grab(all_screens=True, include_layered_windows=True).convert("RGB").convert("P", palette=Image.ADAPTIVE, colors=256).save(path, optimize=True)
    except Exception as e:
        log("screenshot failed", e)


def H(h):
    return int(h or 0)


def proc_name(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    buf = ctypes.create_unicode_buffer(1024)
    size = wt.DWORD(1024)
    ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
    kernel32.CloseHandle(h)
    return os.path.basename(buf.value) if ok else ""


def title(h):
    n = user32.GetWindowTextLengthW(h)
    b = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(h, b, n + 1)
    return b.value


def cls(h):
    b = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(h, b, 256)
    return b.value


def wrect(h):
    r = wt.RECT()
    user32.GetWindowRect(h, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom)


def pid_of(h):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return pid.value


def top_windows():
    res = []
    user32.EnumWindows(EnumProc(lambda h, l: res.append(H(h)) or True), None)
    return res


def app_windows():
    exe = os.path.basename(EXE).lower()
    return [h for h in top_windows() if proc_name(pid_of(h)).lower() == exe]


def children(h):
    res = []
    user32.EnumChildWindows(h, EnumProc(lambda c, l: res.append(H(c)) or True), None)
    return [c for c in res if H(user32.GetParent(c)) == h]


def fg():
    return H(user32.GetForegroundWindow())


def wait_for(fn, timeout=10.0, step=0.2):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return fn()


def focus(h):
    """把一個視窗叫到最前面（先點一下 Alt，系統才肯讓別的程式切換前景視窗）"""
    for _ in range(6):
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(h)
        time.sleep(0.35)
        if fg() == h:
            return True
    return False



F13 = 0x7C


def kdown(vk):
    user32.keybd_event(vk, 0, 0, 0)


def kup(vk):
    user32.keybd_event(vk, 0, 2, 0)


def ps(cmd, timeout=90):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    return (r.stdout or "") + (r.stderr or "")


def reg_set(policy, value):
    r = subprocess.run(["reg", "add", rf"HKLM\Software\Policies\Microsoft\Edge\WebView2\{policy}", "/v", os.path.basename(EXE), "/t", "REG_SZ", "/d", value, "/f"], capture_output=True, text=True)
    return r.returncode


def reg_del(policy):
    subprocess.run(["reg", "delete", rf"HKLM\Software\Policies\Microsoft\Edge\WebView2\{policy}", "/v", os.path.basename(EXE), "/f"], capture_output=True, text=True)


def ver_key(v):
    try:
        return [int(x) for x in v.split(".")]
    except Exception:
        return [0]


def installed(root):
    """某個安裝資料夾底下的版本（有 msedgewebview2.exe 的才算）"""
    out = []
    for d in glob.glob(os.path.join(root, "*")):
        if os.path.isfile(os.path.join(d, "msedgewebview2.exe")):
            out.append(os.path.basename(d))
    return sorted(out, key=ver_key)


PF86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
STABLE_ROOT = os.path.join(PF86, "Microsoft", "EdgeWebView", "Application")
BETA_ROOT = os.path.join(PF86, "Microsoft", "Edge Beta", "Application")


def wv_browsers():
    """程式的 WebView2「瀏覽器程序」（每個資料夾一個）：[(版本資料夾, 哪個資料夾, pid)]"""
    raw = ps("Get-CimInstance Win32_Process -Filter \"Name='msedgewebview2.exe'\" | Select-Object ProcessId,ExecutablePath,CommandLine | ConvertTo-Json -Compress").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        log("  （讀不到程序清單）", raw[:300])
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for p in data or []:
        cmd = p.get("CommandLine") or ""
        if "--type=" in cmd or os.path.basename(EXE).lower() not in cmd.lower():
            continue
        path = p.get("ExecutablePath") or ""
        if not path:
            m0 = re.match(r'"?([^"]+?msedgewebview2\.exe)', cmd, re.I)
            path = m0.group(1) if m0 else "?"
        m = re.search(r'--user-data-dir="?([^"]+?)"?(\s--|$)', cmd)
        udf = m.group(1) if m else "?"
        kind = "網頁（web-profile）" if "web-profile" in udf else "程式自己的頁面"
        chan = "Beta" if "Edge Beta" in path else "正式版"
        out.append((f"{chan} {os.path.basename(os.path.dirname(path))}", kind, p.get("ProcessId")))
    return sorted(out, key=lambda x: x[1])


# ---------- 使用統計不要送到作者的後台（這台測試機不該出現在那裡） ----------
try:
    src_ = open(os.path.join(HERE, "..", "..", "src-tauri", "src", "stats.rs"), encoding="utf-8").read()
    host = src_.split('STATS_URL: &str = "https://')[1].split('"')[0].split("/")[0]
    with open(os.path.join(os.environ["SystemRoot"], "System32", "drivers", "etc", "hosts"), "a") as f:
        f.write(f"\r\n0.0.0.0 {host}\r\n")
    subprocess.run(["ipconfig", "/flushdns"], capture_output=True)
    log("stats host blocked")
except Exception as e:
    log("hosts 寫入失敗", e)

try:
    import hashlib
    log("受測的程式", EXE, os.path.getsize(EXE), "sha256", hashlib.sha256(open(EXE, "rb").read()).hexdigest())
except Exception as e:
    log("讀不到受測的程式", e)

# ---------- 另外裝一份版本不同的 WebView2：微軟官方的 Edge Beta（只裝在這台測試機） ----------
log("正式版 WebView2：", installed(STABLE_ROOT), "；Edge Beta：", installed(BETA_ROOT))


def install_beta():
    import hashlib
    api = "https://edgeupdates.microsoft.com/api/products?view=enterprise"
    with urllib.request.urlopen(api, timeout=90) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    beta = next(p for p in data if p.get("Product") == "Beta")
    rels = [r for r in beta["Releases"] if r.get("Platform") == "Windows" and r.get("Architecture") == "x64" and any(a.get("ArtifactName") == "msi" for a in r.get("Artifacts", []))]
    rels.sort(key=lambda r: ver_key(r["ProductVersion"]), reverse=True)
    have = installed(STABLE_ROOT)
    rel = next((r for r in rels if r["ProductVersion"] not in have), rels[0])
    art = next(a for a in rel["Artifacts"] if a["ArtifactName"] == "msi")
    log("下載 Edge Beta", rel["ProductVersion"], art["Location"], art.get("SizeInBytes"))
    msi = os.path.join(os.environ.get("RUNNER_TEMP", os.environ.get("TEMP", ".")), "edge_beta.msi")
    h = hashlib.sha256()
    t = time.time()
    with urllib.request.urlopen(art["Location"], timeout=120) as r, open(msi, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
    ok = h.hexdigest().upper() == (art.get("Hash") or "").upper()
    log(f"下載好了 {os.path.getsize(msi)} bytes，{time.time() - t:.0f}s，雜湊和微軟公布的{'一樣' if ok else '不一樣'}")
    if not ok:
        return False
    t = time.time()
    r = subprocess.run(["msiexec", "/i", msi, "/qn", "/norestart"], capture_output=True, text=True, timeout=900)
    log(f"安裝 Edge Beta：{r.returncode}，{time.time() - t:.0f}s", (r.stdout + r.stderr).strip()[:200])
    return True


try:
    if not installed(BETA_ROOT):
        install_beta()
        wait_for(lambda: installed(BETA_ROOT), 60, 2)
except Exception:
    log(traceback.format_exc())
stable, beta = installed(STABLE_ROOT), installed(BETA_ROOT)
log("正式版 WebView2：", stable, "；Edge Beta：", beta)
check("測試機上有兩個版本不同的 WebView2（正式版＋Edge Beta）", bool(stable and beta and beta[-1] not in stable), f"{stable} / {beta}")
BETA_DIR = os.path.join(BETA_ROOT, beta[-1]) if beta else ""

# ---------- 程式資料：一支計時器（F13），沒有瀏覽器視窗 ----------
data_dir = os.path.join(os.environ["APPDATA"], "com.toolbox.desktop")
shutil.rmtree(data_dir, ignore_errors=True)
os.makedirs(data_dir, exist_ok=True)
with open(os.path.join(data_dir, "timers.json"), "w", encoding="utf-8") as f:
    json.dump({"game_only": True, "master_on": True, "next_id": 5,
               "prefs": {"notify": "short", "sound": "beep1", "sound_file": "", "volume": 0, "overlay": {"show": True, "locked": True, "bg": 0.8, "x": 40, "y": 60, "w": 300, "h": 120}},
               "timers": [{"id": "t1", "name": "T1", "builtin": False, "duration_ms": 600000, "cooldown_ms": 0, "mode": "key", "repeat": 0, "keys": ["F13"], "overflow_comp": False, "hold_restart": False, "enabled": True}]}, f, ensure_ascii=False)

GAME_LOG = os.path.join(OUT, "game_keys.txt")
open(GAME_LOG, "w").close()
game_proc = subprocess.Popen([sys.executable, os.path.join(HERE, "game.py"), GAME_LOG])
game = wait_for(lambda: next((h for h in top_windows() if title(h) == "MapleStory" and user32.IsWindowVisible(h)), 0), 15)

# 偵錯埠（讀主畫面、工具列用；只在這台測試機）。換版本用的原則先清掉：程式要照平常用正式版開起來
for pol in ("ChannelSearchKind", "ReleaseChannels", "BrowserExecutableFolder"):
    reg_del(pol)
log("測試機的登錄檔（偵錯埠）", reg_set("AdditionalBrowserArguments", "--remote-debugging-port=0 --remote-allow-origins=*"))
os.environ["MAOBOO_DEBUG"] = "1"
APP_ERR_PATH = os.path.join(OUT, "app_stderr.txt")
APP_ERR = open(APP_ERR_PATH, "w", encoding="utf-8", errors="replace")
app_proc = None


def start_app(extra_env=None):
    global app_proc
    env = dict(os.environ)
    env.update(extra_env or {})
    app_proc = subprocess.Popen([EXE], stdout=APP_ERR, stderr=APP_ERR, env=env)
    main = wait_for(lambda: next((h for h in app_windows() if title(h) == "工具箱" and user32.IsWindowVisible(h)), 0), 60)
    time.sleep(4.0)
    return main


def stop_app():
    subprocess.run(["taskkill", "/IM", os.path.basename(EXE), "/F"], capture_output=True)
    wait_for(lambda: not wv_browsers(), 20, 1)
    time.sleep(1.0)


def err_mark():
    """程式的偵錯輸出目前寫到哪裡（之後只看這之後的）"""
    try:
        return os.path.getsize(APP_ERR_PATH)
    except Exception:
        return 0


def err_lines(since=0):
    try:
        with open(APP_ERR_PATH, "rb") as f:
            f.seek(since)
            return [l.strip() for l in f.read().decode("utf-8", "replace").splitlines() if l.strip()]
    except Exception:
        return []


def cdp_ports():
    res = []
    for root in (data_dir, os.path.join(os.environ.get("LOCALAPPDATA", ""), "com.toolbox.desktop")):
        for f in glob.glob(os.path.join(root, "**", "DevToolsActivePort"), recursive=True):
            try:
                res.append(int(open(f).read().split()[0]))
            except Exception:
                pass
    return res


class Page:
    """用偵錯埠接程式的某個頁面（主畫面、瀏覽器視窗的工具列），在裡面執行一小段程式"""

    def __init__(self, want, avoid=()):
        self.ws = None
        self.n = 0
        self.url = ""
        for port in cdp_ports():
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
                    targets = json.loads(r.read().decode("utf-8", "replace"))
            except Exception:
                continue
            for t in targets:
                u = t.get("url", "")
                if t.get("type") == "page" and "tauri.localhost" in u and want(u) and u not in avoid and t.get("webSocketDebuggerUrl"):
                    try:
                        self.ws = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=40, suppress_origin=True)
                        self.url = u
                        return
                    except Exception as e:
                        log("  連不上", u, e)

    def js(self, expr, wait=40):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": "Runtime.evaluate", "params": {"expression": expr, "returnByValue": True, "awaitPromise": True}}))
        end = time.time() + wait
        while time.time() < end:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.n:
                res = m.get("result", {}).get("result", {})
                if "value" not in res:
                    log("  （頁面回傳）", json.dumps(m, ensure_ascii=False)[:500])
                    return None
                return json.loads(res["value"])
        return None

    def invoke(self, cmd, args=None, wait=40):
        """叫程式的指令：回傳 (成功?, 結果或錯誤訊息)"""
        expr = "(async () => { try { const r = await window.__TAURI__.core.invoke(%s, %s); return JSON.stringify({ ok: r === undefined ? null : r }); } catch (e) { return JSON.stringify({ err: String(e) }); } })()" % (json.dumps(cmd), json.dumps(args or {}))
        try:
            r = self.js(expr, wait)
        except Exception as e:
            return False, f"（沒有回應：{e!r}）"
        if r is None:
            return False, "（沒有回應）"
        return ("err" not in r), (r.get("err") if "err" in r else r.get("ok"))


def find_page(want, timeout):
    def once():
        p = Page(want)
        return p if p.ws else None

    return wait_for(once, timeout, 1)


def main_page():
    return find_page(lambda u: not any(x in u for x in ("overlay.html", "notify.html", "web")), 30)


def bar_page():
    """某個瀏覽器視窗的工具列"""
    return find_page(lambda u: "web.html" in u, 20)


def wins(mp):
    ok, r = mp.invoke("web_list")
    return [(w["id"], w.get("open"), len(w.get("tabs", []))) for w in (r or {}).get("wins", [])] if ok else []


NOT_BROWSER = ("工具箱", "計時器浮動視窗", "瀏覽器選單", "工具箱通知", "")


def browser_windows():
    """程式開著的瀏覽器視窗（不算主視窗、浮動視窗、選單、通知、防止重複開啟用的隱形視窗）：[(hwnd, 標題, 裡面有幾個網頁元件的外框)]"""
    out = []
    for h in app_windows():
        t = title(h)
        if not user32.IsWindowVisible(h) or t in NOT_BROWSER or t.endswith("-siw"):
            continue
        kids = [c for c in children(h) if cls(c) == "WRY_WEBVIEW"]
        out.append((h, t, len(kids)))
    return out


def named_windows(name):
    """程式的某一種小視窗（選單、通知…，藏起來的也算）：[裡面有幾個網頁元件的外框]"""
    return [len([c for c in children(h) if cls(c) == "WRY_WEBVIEW"]) for h in app_windows() if title(h) == name]


def tab_titles(mp):
    ok, r = mp.invoke("web_list")
    return [t.get("title", "") for w in (r or {}).get("wins", []) for t in w.get("tabs", [])] if ok else []


FRIENDLY = ("連不上瀏覽器元件", "結束工具箱")


def friendly(msg):
    return all(x in str(msg) for x in FRIENDLY)


def switch_to_beta():
    """之後新建立的網頁元件改用 Beta 那一份（等於正式版在背景更新了：舊的還在跑，新建立的找到新版）"""
    a = reg_set("ChannelSearchKind", "1")
    b = reg_set("ReleaseChannels", "0,1")
    log("換版本：新建立的改用 Edge Beta", beta[-1] if beta else "?", "（登錄檔原則）", a, b)


def total_tabs(mp):
    return sum(w[2] for w in wins(mp))


def open_tabs(tag, mp, k, expect_ok=True):
    """從某個瀏覽器視窗的工具列連開 k 個新分頁（和在網址列輸入網址、開在新分頁一樣）。回傳每一次的結果"""
    bp = bar_page()
    if not bp:
        check(f"{tag}：接得上工具列", False)
        return []
    n0 = total_tabs(mp)
    res = []
    for i in range(k):
        ok, r = bp.invoke("web_go", {"input": f"https://example.com/?n={i}", "newTab": True})
        res.append("成功" if ok else f"失敗：{str(r)[:260]}")
        time.sleep(2.0)
    time.sleep(2.0)
    n1 = total_tabs(mp)
    bw = browser_windows()
    log(f"  [{tag}] 連開 {k} 個新分頁：", res, f"分頁總數 {n0} → {n1}", [(t, n) for _, t, n in bw])
    shot(f"{tag}_new_tabs")
    if expect_ok:
        check(f"{tag}：連開 {k} 個新分頁都開得了", all(x == "成功" for x in res) and n1 == n0 + k, f"{res} 分頁總數 {n0} → {n1}")
    return res


def open_checks(tag, mp):
    """開一個新的瀏覽器視窗，再連開幾個新分頁。回傳新視窗的編號"""
    ok, r = mp.invoke("web_add")
    time.sleep(3.0)
    log(f"  [{tag}] 開新視窗：", "成功" if ok else "失敗", json.dumps(r, ensure_ascii=False)[:400] if not ok else (r or {}).get("id"))
    bw = browser_windows()
    log(f"  [{tag}] 瀏覽器視窗：", [(t, n) for _, t, n in bw], "；程序：", wv_browsers())
    shot(f"{tag}_new_window")
    check(f"{tag}：開得了新的瀏覽器視窗（工具列＋網頁都建立了）", ok and any(n >= 2 for _, _, n in bw), str(r)[:300] if not ok else str([(t, n) for _, t, n in bw]))
    if not ok:
        check(f"{tag}：建立失敗時沒有留下空的視窗", not any(n < 2 for _, _, n in bw), str([(t, n) for _, t, n in bw]))
        return None
    open_tabs(tag, mp, 4)
    return (r or {}).get("id")


def quick_reopen(tag, mp, wid, others=()):
    """把瀏覽器視窗全部關掉之後馬上（不等它的瀏覽器元件結束）再打開一個"""
    for o in others:
        mp.invoke("web_close", {"id": o})
    mp.invoke("web_close", {"id": wid})
    time.sleep(0.15)
    ok, r = mp.invoke("web_open", {"id": wid})
    time.sleep(3.5)
    bw = browser_windows()
    log(f"  [{tag}] 關掉馬上再開：", "成功" if ok else f"失敗 {str(r)[:300]}", [(t, n) for _, t, n in bw], wv_browsers())
    check(f"{tag}：視窗關掉馬上再開，打得開（工具列＋網頁）", ok and len(bw) == 1 and bw[0][2] >= 2, str(r)[:300] if not ok else str([(t, n) for _, t, n in bw]))


def close_all(mp, ids):
    for i in ids:
        mp.invoke("web_close", {"id": i})
    gone = wait_for(lambda: not any("web-profile" in x[1] for x in wv_browsers()) and not browser_windows(), 25, 1)
    log("  瀏覽器視窗全部關掉之後：", wv_browsers(), "網頁那一份的程序結束了" if gone else "網頁那一份的程序還在")
    time.sleep(1.0)
    return gone


def reset_policies():
    for pol in ("ChannelSearchKind", "ReleaseChannels", "BrowserExecutableFolder"):
        reg_del(pol)


def app_part(b):
    return [x for x in b if x[1] == "程式自己的頁面"]


def web_part(b):
    return [x for x in b if x[1] != "程式自己的頁面"]


def run():
    # ===== 第一輪：換版本的時候沒有開著瀏覽器視窗（使用者遇到的狀況） =====
    m0 = err_mark()
    main = start_app()
    check("程式打開了", bool(main))
    mp = main_page()
    check("接得上主畫面", bool(mp))
    if not mp:
        return
    b0 = wv_browsers()
    log("一開始的程序：", b0)
    check("程式是用正式版的 WebView2 開起來的", bool(b0) and all(x[0].startswith("正式版") for x in b0), str(b0))
    seen = [l for l in err_lines(m0) if "[env] App" in l and "記下來沿用" in l]
    check("程式一啟動就記下主視窗那一份瀏覽器元件（之後建立的都沿用它）", bool(seen), str(seen[:1]))
    # 先確認平常開得起來
    ok, r = mp.invoke("web_add")
    time.sleep(3.0)
    w1 = (r or {}).get("id") if ok else None
    log("換版本之前開視窗：", "成功" if ok else "失敗", str(r)[:300] if not ok else w1, wv_browsers())
    check("換版本之前：開得了瀏覽器視窗", ok and any(n >= 2 for _, _, n in browser_windows()), str(r)[:300] if not ok else "")
    if not w1:
        return
    # 平常的用法：關掉馬上再開（兩次）
    quick_reopen("平常（沒有換版本）", mp, w1)
    quick_reopen("平常（沒有換版本）第二次", mp, w1)
    close_all(mp, [w1])

    switch_to_beta()
    time.sleep(1.0)

    # 重新打開剛才那個視窗（在主程式的清單點它）
    ok, r = mp.invoke("web_open", {"id": w1})
    time.sleep(3.0)
    bw = browser_windows()
    b1 = wv_browsers()
    log("換版本之後重新打開原本的視窗：", "成功" if ok else "失敗", str(r)[:400], [(t, n) for _, t, n in bw], b1)
    shot("after_switch_reopen")
    check("換版本之後：原本的瀏覽器視窗打得開（工具列＋網頁）", ok and any(n >= 2 for _, _, n in bw), str(r)[:300] if not ok else str([(t, n) for _, t, n in bw]))
    if not ok:
        check("換版本之後：打不開時沒有留下空的視窗", not any(n < 2 for _, _, n in bw), str([(t, n) for _, t, n in bw]))
    check("換版本之後：程式自己的頁面還是原本那一份（正式版），網頁那一份只有一個程序", len(app_part(b1)) == 1 and app_part(b1)[0][0].startswith("正式版") and len(web_part(b1)) == 1, str(b1))
    w2 = open_checks("換版本之後", mp)
    # 新分頁真的載入了網頁（標題是網站給的）
    got = wait_for(lambda: [t for t in tab_titles(mp) if "Example Domain" in t], 20, 1)
    log("  分頁標題：", tab_titles(mp))
    check("換版本之後：新分頁的網頁真的載入了（標題是網站給的）", len(got) >= 1, f"{len(got)} 個分頁的標題是 Example Domain")

    # 計時器浮動視窗（換版本之後才第一次建立）
    if game:
        focus(game)
        time.sleep(1.2)
        kdown(F13)
        time.sleep(0.05)
        kup(F13)
        ov = wait_for(lambda: next((h for h in app_windows() if title(h) == "計時器浮動視窗" and user32.IsWindowVisible(h)), 0), 12, 0.5)
        time.sleep(1.0)
        shot("after_switch_overlay")
        kids = [c for c in children(ov) if cls(c) == "WRY_WEBVIEW"] if ov else []
        check("換版本之後：計時器浮動視窗建立得了", bool(ov) and len(kids) >= 1, f"hwnd={ov} 網頁元件={len(kids)}")
    # 換版本之後：全部關掉馬上再開；全部關掉、等網頁那一份結束之後再開
    quick_reopen("換版本之後", mp, w1, [w2] if w2 else [])
    close_all(mp, [w1])
    ok, r = mp.invoke("web_open", {"id": w1})
    time.sleep(3.0)
    bw = browser_windows()
    check("換版本之後：全部關掉、過一陣子再打開，打得開", ok and len(bw) == 1 and bw[0][2] >= 2, str(r)[:300] if not ok else str([(t, n) for _, t, n in bw]))
    b1 = wv_browsers()
    log("第一輪結束時的程序：", b1)
    check("程式自己的頁面一直用同一份 WebView2（沒有另外開一個新版的）", len(app_part(b1)) == 1 and app_part(b1)[0][0].startswith("正式版"), str(b1))
    check("程式沒有當掉", app_proc.poll() is None, f"exit={app_proc.poll()}")
    errs = [l for l in err_lines(m0) if "建立失敗" in l or "建立不起來" in l or "0x8001" in l or "0x8007" in l]
    for l in errs[:10]:
        log("  程式記下的錯誤：", l[:300])
    check("第一輪：程式自己沒有記下任何建立失敗", not errs, f"{len(errs)} 筆，第一筆：{errs[0][:200] if errs else ''}")

    # ===== 第二輪：換版本的時候瀏覽器視窗開著 =====
    stop_app()
    reset_policies()
    try:
        os.remove(os.path.join(data_dir, "web.json"))
    except Exception:
        pass
    m0 = err_mark()
    main = start_app()
    mp = main_page()
    check("第二輪：程式打開了、接得上主畫面", bool(main and mp))
    if not mp:
        return
    ok, r = mp.invoke("web_add")
    time.sleep(6.0)
    b2 = wv_browsers()
    f0 = [n for _, _, n in browser_windows()]
    log("第二輪，換版本之前開著一個視窗：", "成功" if ok else "失敗", str(r)[:300] if not ok else (r or {}).get("id"), b2, f0)
    check("第二輪：換版本之前開著一個瀏覽器視窗，兩份都是正式版", ok and len(b2) == 2 and all(x[0].startswith("正式版") for x in b2), str(b2))
    seen = [l for l in err_lines(m0) if "[env] Profile" in l and "記下來沿用" in l]
    check("第二輪：開了瀏覽器視窗之後，記下網頁那一份瀏覽器元件", bool(seen), str(seen[:1]))
    switch_to_beta()
    time.sleep(1.0)
    # 在開著的那個視窗連開新分頁
    if ok:
        open_tabs("視窗開著時換版本（原本的視窗）", mp, 4)
        f1 = [n for _, _, n in browser_windows()]
        check("視窗開著時換版本：新分頁的網頁元件真的加進視窗了", len(f1) == 1 and len(f0) == 1 and f1[0] >= f0[0] + 4, f"{f0} → {f1}")
        got = wait_for(lambda: [t for t in tab_titles(mp) if "Example Domain" in t], 20, 1)
        check("視窗開著時換版本：新分頁的網頁真的載入了（標題是網站給的）", len(got) >= 1, f"{len(got)} 個分頁的標題是 Example Domain")
    open_checks("視窗開著時換版本", mp)
    # 通知（換版本之後才第一次建立）
    mp.invoke("notify_test")
    nt = wait_for(lambda: [n for n in named_windows("工具箱通知") if n >= 1], 10, 0.5)
    shot("after_switch_notify")
    check("視窗開著時換版本：右下角的通知建立得了", bool(nt), str(named_windows("工具箱通知")))
    b3 = wv_browsers()
    log("第二輪結束時的程序：", b3)
    check("視窗開著時換版本：兩份都還是原本的正式版（沒有另外開新版的）", len(b3) == 2 and all(x[0].startswith("正式版") for x in b3), str(b3))
    check("第二輪：程式沒有當掉", app_proc.poll() is None, f"exit={app_proc.poll()}")
    errs = [l for l in err_lines(m0) if "建立失敗" in l or "建立不起來" in l or "0x8001" in l or "0x8007" in l]
    for l in errs[:10]:
        log("  程式記下的錯誤：", l[:300])
    check("第二輪：程式自己沒有記下任何建立失敗", not errs, f"{len(errs)} 筆，第一筆：{errs[0][:200] if errs else ''}")

    # ===== 第三輪：程式一打開就換版本（換版本之前什麼都沒開過） =====
    stop_app()
    reset_policies()
    try:
        os.remove(os.path.join(data_dir, "web.json"))
    except Exception:
        pass
    m0 = err_mark()
    main = start_app()
    mp = main_page()
    check("第三輪：程式打開了、接得上主畫面", bool(main and mp))
    if not mp:
        return
    switch_to_beta()
    time.sleep(1.0)
    ok, r = mp.invoke("web_add")
    time.sleep(6.0)
    bw = browser_windows()
    b4 = wv_browsers()
    log("第三輪，換版本之後才第一次開瀏覽器視窗：", "成功" if ok else "失敗", str(r)[:300] if not ok else (r or {}).get("id"), [(t, n) for _, t, n in bw], b4)
    shot("round3_window")
    check("第三輪：換版本之後第一次開瀏覽器視窗，打得開（工具列＋網頁）", ok and any(n >= 2 for _, _, n in bw), str(r)[:300] if not ok else str([(t, n) for _, t, n in bw]))
    menus = wait_for(lambda: len([n for n in named_windows("瀏覽器選單") if n >= 1]) >= 2 and named_windows("瀏覽器選單"), 15, 1) or named_windows("瀏覽器選單")
    check("第三輪：瀏覽器的選單（換版本之後才第一次建立）建立得了", len([n for n in menus if n >= 1]) >= 2, str(menus))
    mp.invoke("notify_test")
    nt = wait_for(lambda: [n for n in named_windows("工具箱通知") if n >= 1], 10, 0.5)
    check("第三輪：右下角的通知建立得了", bool(nt), str(named_windows("工具箱通知")))
    if ok:
        open_tabs("第三輪", mp, 3)
    b4 = wv_browsers()
    log("第三輪結束時的程序：", b4)
    check("第三輪：程式自己的頁面還是原本那一份（正式版），網頁那一份只有一個程序", len(app_part(b4)) == 1 and app_part(b4)[0][0].startswith("正式版") and len(web_part(b4)) == 1, str(b4))
    check("第三輪：程式沒有當掉", app_proc.poll() is None, f"exit={app_proc.poll()}")
    errs = [l for l in err_lines(m0) if "建立失敗" in l or "建立不起來" in l or "0x8001" in l or "0x8007" in l]
    for l in errs[:10]:
        log("  程式記下的錯誤：", l[:300])
    check("第三輪：程式自己沒有記下任何建立失敗", not errs, f"{len(errs)} 筆，第一筆：{errs[0][:200] if errs else ''}")

    # ===== 第四輪：故意關掉「沿用」（查問題用的開關），讓建立真的失敗，看失敗之後有沒有收乾淨 =====
    stop_app()
    reset_policies()
    try:
        os.remove(os.path.join(data_dir, "web.json"))
    except Exception:
        pass
    m0 = err_mark()
    main = start_app({"MAOBOO_FRESH_ENV": "1"})
    mp = main_page()
    check("第四輪：程式打開了、接得上主畫面", bool(main and mp))
    if not mp:
        return
    ok, r = mp.invoke("web_add")
    time.sleep(7.0)
    w1 = (r or {}).get("id") if ok else None
    f0 = [n for _, _, n in browser_windows()]
    n_wins = len(wins(mp))
    log("第四輪，換版本之前開著一個視窗：", "成功" if ok else "失敗", w1, wv_browsers(), "外框", f0, "視窗記錄", n_wins)
    check("第四輪：換版本之前開得了瀏覽器視窗", bool(w1) and len(f0) == 1 and f0[0] >= 2, str(f0))
    if not w1:
        return
    switch_to_beta()
    time.sleep(1.0)
    res = open_tabs("第四輪（不沿用）", mp, 2, expect_ok=False)
    time.sleep(1.5)
    f1 = [n for _, _, n in browser_windows()]
    check("第四輪：不沿用的話，換版本之後新分頁就開不了（跟修正之前一樣，確認這一輪測得到失敗的狀況）", bool(res) and all(x.startswith("失敗") for x in res), str(res)[:300])
    check("第四輪：開不了時的訊息有講怎麼處理（把工具箱整個結束再重開）", bool(res) and all(friendly(x) for x in res), str(res[:1])[:300])
    check("第四輪：新分頁開不了時，沒有在視窗裡留下空的外框（不會蓋住原本的網頁）", f1 == f0, f"{f0} → {f1}")
    ok, r = mp.invoke("web_add")
    time.sleep(3.0)
    bw = browser_windows()
    n2 = len(wins(mp))
    log("  [第四輪] 開新視窗：", "成功" if ok else f"失敗 {str(r)[:300]}", [(t, n) for _, t, n in bw], "視窗記錄", n2)
    shot("round4_new_window_failed")
    check("第四輪：新視窗開不了時的訊息有講怎麼處理", (not ok) and friendly(r), str(r)[:300])
    check("第四輪：新視窗開不了時，沒有留下空的視窗", len(bw) == 1, str([(t, n) for _, t, n in bw]))
    check("第四輪：新視窗開不了時，主程式的清單沒有多一筆打不開的記錄", n2 == n_wins, f"{n_wins} → {n2}")
    close_all(mp, [w1])
    ok, r = mp.invoke("web_open", {"id": w1})
    time.sleep(3.0)
    bw = browser_windows()
    ws = wins(mp)
    log("  [第四輪] 重新打開原本的視窗：", "成功" if ok else f"失敗 {str(r)[:300]}", [(t, n) for _, t, n in bw], ws)
    shot("round4_reopen_failed")
    check("第四輪：原本的視窗打不開時的訊息有講怎麼處理", (not ok) and friendly(r), str(r)[:300])
    check("第四輪：原本的視窗打不開時，沒有留下空的視窗", not bw, str([(t, n) for _, t, n in bw]))
    check("第四輪：原本的視窗打不開時，它的記錄還在（之後可以再開）", any(i == w1 for i, _, _ in ws), str(ws))
    check("第四輪：程式沒有當掉", app_proc.poll() is None, f"exit={app_proc.poll()}")

    # ===== 第五輪：瀏覽器視窗開著的時候換版本，然後把視窗關掉、隔很短的時間就再打開 =====
    # （原本那一版的網頁程序可能還在結束，這時候重新找會找到新版）每種間隔各重開一次程式來試
    for gap in (0.1, 0.3, 0.8, 2.0):
        stop_app()
        reset_policies()
        try:
            os.remove(os.path.join(data_dir, "web.json"))
        except Exception:
            pass
        m0 = err_mark()
        main = start_app()
        mp = main_page()
        if not (main and mp):
            check(f"第五輪（隔 {gap} 秒）：程式打開了、接得上主畫面", False)
            continue
        ok, r = mp.invoke("web_add")
        time.sleep(5.0)
        w1 = (r or {}).get("id") if ok else None
        if not w1:
            check(f"第五輪（隔 {gap} 秒）：換版本之前開得了瀏覽器視窗", False, str(r)[:200])
            continue
        switch_to_beta()
        time.sleep(1.0)
        mp.invoke("web_close", {"id": w1})
        time.sleep(gap)
        t0 = time.time()
        ok, r = mp.invoke("web_open", {"id": w1})
        took = time.time() - t0
        time.sleep(3.5)
        bw = browser_windows()
        b = wv_browsers()
        notes = [l for l in err_lines(m0) if "[env]" in l or "建立失敗" in l]
        log(f"  [第五輪 隔 {gap} 秒] 關掉再開：", "成功" if ok else f"失敗 {str(r)[:300]}", f"花了 {took:.1f} 秒", [(t, n) for _, t, n in bw], b)
        for l in notes[-6:]:
            log("    程式記下的：", l[:200])
        check(f"第五輪：視窗開著時換版本，關掉之後隔 {gap} 秒再開，打得開", ok and len(bw) == 1 and bw[0][2] >= 2, (str(r)[:200] if not ok else str([(t, n) for _, t, n in bw])) + f"；{b}")
        if not ok:
            # 打不開的話：過一下再開一次應該就好了（原本那一版的網頁程序結束了）
            time.sleep(2.0)
            ok2, r2 = mp.invoke("web_open", {"id": w1})
            time.sleep(3.5)
            bw = browser_windows()
            check(f"第五輪（隔 {gap} 秒）：第一次打不開的話，過兩秒再開就打得開", ok2 and len(bw) == 1 and bw[0][2] >= 2, str(r2)[:200] if not ok2 else str([(t, n) for _, t, n in bw]))


try:
    run()
except Exception:
    log(traceback.format_exc())
    check("檢查過程沒有出錯", False, traceback.format_exc().strip().splitlines()[-1])
    shot("error")

kup(F13)
reset_policies()
log("\n===== 結果 =====")
for name, ok, detail in RESULTS:
    log(("PASS" if ok else "FAIL"), name, detail)
log(f"{sum(1 for r in RESULTS if r[1])}/{len(RESULTS)} passed")
fails = [r for r in RESULTS if not r[1]]
with open(os.path.join(OUT, "summary.txt"), "w", encoding="utf-8") as f:
    f.write(f"{sum(1 for r in RESULTS if r[1])}/{len(RESULTS)} passed\n")
    for name, ok, detail in fails:
        f.write(f"FAIL {name} :: {detail}\n")
subprocess.run(["taskkill", "/IM", os.path.basename(EXE), "/F"], capture_output=True)
game_proc.kill()
os._exit(0)
