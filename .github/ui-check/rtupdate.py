# WebView2 在程式開著的時候換了版本（Windows 在背景自動更新 WebView2 就是這樣）之後，程式還能不能建立新的網頁元件：
# 瀏覽器視窗（工具列＋網頁）、新分頁、計時器浮動視窗。
# 做法：測試機上另外裝一份版本不同的 WebView2（微軟官方的 Edge Beta，裡面帶著預覽版的 WebView2），
# 程式照平常用正式版的 WebView2 開起來之後，才用測試機的登錄檔原則把「之後新建立的」改成用 Beta 那一份——
# 和正式版自動更新之後的狀況一樣：舊版的還在跑，新建立的會找到新版。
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
APP_ERR = open(os.path.join(OUT, "app_stderr.txt"), "w", encoding="utf-8", errors="replace")
app_proc = None


def start_app():
    global app_proc
    app_proc = subprocess.Popen([EXE], stdout=APP_ERR, stderr=APP_ERR)
    main = wait_for(lambda: next((h for h in app_windows() if title(h) == "工具箱" and user32.IsWindowVisible(h)), 0), 60)
    time.sleep(4.0)
    return main


def stop_app():
    subprocess.run(["taskkill", "/IM", os.path.basename(EXE), "/F"], capture_output=True)
    wait_for(lambda: not wv_browsers(), 20, 1)
    time.sleep(1.0)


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


def browser_windows():
    """程式開著的瀏覽器視窗（不算主視窗、浮動視窗、選單）：[(hwnd, 標題, 裡面有幾個網頁元件)]"""
    out = []
    for h in app_windows():
        if not user32.IsWindowVisible(h) or title(h) in ("工具箱", "計時器浮動視窗", ""):
            continue
        kids = [c for c in children(h) if cls(c) == "WRY_WEBVIEW"]
        out.append((h, title(h), len(kids)))
    return out


def switch_to_beta():
    """之後新建立的網頁元件改用 Beta 那一份（等於正式版在背景更新了：舊的還在跑，新建立的找到新版）"""
    a = reg_set("ChannelSearchKind", "1")
    b = reg_set("ReleaseChannels", "0,1")
    log("換版本：新建立的改用 Edge Beta", beta[-1] if beta else "?", "（登錄檔原則）", a, b)


def total_tabs(mp):
    return sum(w[2] for w in wins(mp))


def open_tabs(tag, mp, k):
    """從某個瀏覽器視窗的工具列連開 k 個新分頁（和在網址列輸入網址、開在新分頁一樣）。
    程式會預先準備 2 個空白網頁，開新分頁時先拿來用；連開 4 個，後面的才是真的現場建立"""
    bp = bar_page()
    if not bp:
        check(f"{tag}：接得上工具列", False)
        return
    n0 = total_tabs(mp)
    res = []
    for i in range(k):
        ok, r = bp.invoke("web_go", {"input": f"https://example.com/?n={i}", "newTab": True})
        res.append("成功" if ok else f"失敗：{str(r)[:200]}")
        time.sleep(2.0)
    time.sleep(2.0)
    n1 = total_tabs(mp)
    bw = browser_windows()
    log(f"  [{tag}] 連開 {k} 個新分頁：", res, f"分頁總數 {n0} → {n1}", [(t, n) for _, t, n in bw])
    shot(f"{tag}_new_tabs")
    check(f"{tag}：連開 {k} 個新分頁都開得了", all(x == "成功" for x in res) and n1 == n0 + k, f"{res} 分頁總數 {n0} → {n1}")


def open_checks(tag, mp):
    """開一個新的瀏覽器視窗，再連開幾個新分頁"""
    ok, r = mp.invoke("web_add")
    time.sleep(3.0)
    log(f"  [{tag}] 開新視窗：", "成功" if ok else "失敗", json.dumps(r, ensure_ascii=False)[:400] if not ok else (r or {}).get("id"))
    bw = browser_windows()
    log(f"  [{tag}] 瀏覽器視窗：", [(t, n) for _, t, n in bw], "；程序：", wv_browsers())
    shot(f"{tag}_new_window")
    check(f"{tag}：開得了新的瀏覽器視窗（工具列＋網頁都建立了）", ok and any(n >= 2 for _, _, n in bw), str(r)[:300] if not ok else str([(t, n) for _, t, n in bw]))
    if not ok:
        check(f"{tag}：建立失敗時沒有留下空的視窗", not any(n < 2 for _, _, n in bw), str([(t, n) for _, t, n in bw]))
        return
    open_tabs(tag, mp, 4)


def run():
    # ===== 第一輪：換版本的時候沒有開著瀏覽器視窗（使用者遇到的狀況） =====
    main = start_app()
    check("程式打開了", bool(main))
    mp = main_page()
    check("接得上主畫面", bool(mp))
    if not mp:
        return
    b0 = wv_browsers()
    log("一開始的程序：", b0)
    check("程式是用正式版的 WebView2 開起來的", bool(b0) and all(x[0].startswith("正式版") for x in b0), str(b0))
    # 先確認平常開得起來，再關掉（瀏覽器那一份的程序會結束）
    ok, r = mp.invoke("web_add")
    time.sleep(3.0)
    w1 = (r or {}).get("id") if ok else None
    log("換版本之前開視窗：", "成功" if ok else "失敗", str(r)[:300] if not ok else w1, wv_browsers())
    check("換版本之前：開得了瀏覽器視窗", ok and any(n >= 2 for _, _, n in browser_windows()), str(r)[:300] if not ok else "")
    if w1:
        mp.invoke("web_close", {"id": w1})
        gone = wait_for(lambda: not any("web-profile" in x[1] for x in wv_browsers()) and not browser_windows(), 25, 1)
        log("關掉視窗之後：", wv_browsers(), "瀏覽器的程序結束了" if gone else "瀏覽器的程序還在")
        time.sleep(1.0)

    switch_to_beta()
    time.sleep(1.0)

    # 重新打開剛才那個視窗（在主程式的清單點它）
    if w1:
        ok, r = mp.invoke("web_open", {"id": w1})
        time.sleep(3.0)
        bw = browser_windows()
        log("換版本之後重新打開原本的視窗：", "成功" if ok else "失敗", str(r)[:400], [(t, n) for _, t, n in bw], wv_browsers())
        shot("after_switch_reopen")
        check("換版本之後：原本的瀏覽器視窗打得開（工具列＋網頁）", ok and any(n >= 2 for _, _, n in bw), str(r)[:300] if not ok else str([(t, n) for _, t, n in bw]))
        if not ok:
            check("換版本之後：打不開時沒有留下空的視窗", not any(n < 2 for _, _, n in bw), str([(t, n) for _, t, n in bw]))
    open_checks("換版本之後", mp)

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
    b1 = wv_browsers()
    log("第一輪結束時的程序：", b1)
    check("程式自己的頁面一直用同一份 WebView2（沒有另外開一個新版的）", len([x for x in b1 if x[1] == "程式自己的頁面"]) == 1 and [x for x in b1 if x[1] == "程式自己的頁面"][0][0].startswith("正式版"), str(b1))
    check("程式沒有當掉", app_proc.poll() is None, f"exit={app_proc.poll()}")

    # ===== 第二輪：換版本的時候瀏覽器視窗開著 =====
    stop_app()
    for pol in ("ChannelSearchKind", "ReleaseChannels", "BrowserExecutableFolder"):
        reg_del(pol)
    try:
        os.remove(os.path.join(data_dir, "web.json"))
    except Exception:
        pass
    main = start_app()
    mp = main_page()
    check("第二輪：程式打開了、接得上主畫面", bool(main and mp))
    if not mp:
        return
    ok, r = mp.invoke("web_add")
    time.sleep(3.0)
    b2 = wv_browsers()
    log("第二輪，換版本之前開著一個視窗：", "成功" if ok else "失敗", str(r)[:300] if not ok else (r or {}).get("id"), b2)
    check("第二輪：換版本之前開著一個瀏覽器視窗，兩份都是正式版", ok and len(b2) == 2 and all(x[0].startswith("正式版") for x in b2), str(b2))
    switch_to_beta()
    time.sleep(1.0)
    # 在開著的那個視窗連開新分頁
    if ok:
        open_tabs("視窗開著時換版本（原本的視窗）", mp, 4)
    open_checks("視窗開著時換版本", mp)
    b3 = wv_browsers()
    log("第二輪結束時的程序：", b3)
    check("視窗開著時換版本：兩份都還是原本的正式版（沒有另外開新版的）", len(b3) == 2 and all(x[0].startswith("正式版") for x in b3), str(b3))
    check("第二輪：程式沒有當掉", app_proc.poll() is None, f"exit={app_proc.poll()}")


try:
    run()
except Exception:
    log(traceback.format_exc())
    check("檢查過程沒有出錯", False, traceback.format_exc().strip().splitlines()[-1])
    shot("error")

kup(F13)
for pol in ("ChannelSearchKind", "ReleaseChannels", "BrowserExecutableFolder"):
    reg_del(pol)
try:
    APP_ERR.flush()
    errs = [l.strip() for l in open(os.path.join(OUT, "app_stderr.txt"), encoding="utf-8", errors="replace") if "建立失敗" in l or "0x8001" in l or "0x8007" in l]
    for l in errs[:20]:
        log("  程式記下的錯誤：", l[:300])
    check("程式自己沒有記下任何「建立失敗」", not errs, f"{len(errs)} 筆，第一筆：{errs[0][:200] if errs else ''}")
except Exception as e:
    log("讀不到程式的錯誤記錄", e)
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
