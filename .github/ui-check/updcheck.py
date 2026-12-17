# 自動更新真的跑一次：受測的是測試版（dev 分支編出來的），正式版（v1.0.0）是同一份程式、編譯編號比較新。
# 在程式裡按「檢查更新」→「立即更新」：下載正式版的 MAOBOO.zip、驗證、換掉執行檔、重新開啟。
# 之後確認：磁碟上的 MAOBOO.exe 和正式版公布的雜湊值一樣、重新開起來的是新的編譯編號、再檢查一次已經是最新。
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

data_dir = os.path.join(os.environ["APPDATA"], "com.toolbox.desktop")
shutil.rmtree(data_dir, ignore_errors=True)
os.makedirs(data_dir, exist_ok=True)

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



def sha(path):
    import hashlib
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "ui-check"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def run():
    before = sha(EXE)
    want = fetch("https://github.com/MAOBOO2240/toolbox/releases/download/v1.0.0/MAOBOO.sha256").decode("utf-8", "replace").split()[0].lower()
    log("更新前的執行檔", before, "；正式版公布的雜湊值", want)
    check("測試的前提：受測的程式和正式版不是同一個檔案", before != want)
    main = start_app()
    check("程式打開了", bool(main))
    mp = main_page()
    check("接得上主畫面", bool(mp))
    if not mp:
        return
    old_pid = app_proc.pid
    ok, info = mp.invoke("update_info")
    log("更新前：", info)
    run0 = (info or {}).get("run", "")
    # 檢查更新（測試機共用的 IP 有時會被 GitHub 限制查詢次數：多試幾次）
    r = None
    for i in range(6):
        ok, r = mp.invoke("update_check", wait=90)
        log(f"檢查更新（第 {i + 1} 次）：", "成功" if ok else "失敗", r)
        if ok:
            break
        time.sleep(20)
    check("檢查更新：查得到正式版，而且比受測的新", ok and bool((r or {}).get("has_update")), str(r)[:200])
    if not (ok and (r or {}).get("has_update")):
        return
    # 照使用者的操作：設定頁按「檢查更新」，跳出視窗後按「立即更新」
    mp.js("""(() => { window.__upd = []; window.__TAURI__.event.listen("update-progress", (e) => window.__upd.push(e.payload)); document.querySelector("#updCheck").click(); return JSON.stringify(true); })()""")
    shown = wait_for(lambda: mp.js("""JSON.stringify(document.querySelector("#updBackdrop").classList.contains("show"))"""), 90, 1)
    shot("offer")
    check("按「檢查更新」之後跳出「發現新版本」", bool(shown), str(mp.js("""JSON.stringify(document.querySelector("#updStatus").textContent)""")))
    if not shown:
        return
    mp.js("""(() => { document.querySelector("#updNow").click(); return JSON.stringify(true); })()""")
    t0 = time.time()
    seen, events = [], 0
    while time.time() - t0 < 300:
        try:
            s = mp.js("""JSON.stringify([document.querySelector("#updStatus").textContent, window.__upd.length, window.__upd[window.__upd.length - 1] || null])""", wait=5)
        except Exception:
            break
        if s is None:
            break
        if not seen or seen[-1] != s[0]:
            seen.append(s[0])
        events = max(events, s[1])
        if app_proc.poll() is not None:
            break
        time.sleep(0.05)
    took = time.time() - t0
    log(f"按下「立即更新」之後 {took:.1f} 秒舊的程式結束；設定頁顯示過：", seen, f"；進度通知 {events} 次")
    check("下載中設定頁有顯示進度或「下載新版本中」", any("下載新版本中" in x for x in seen), str(seen)[:300])
    check("沒有出現下載失敗", not any("失敗" in x for x in seen), str(seen)[:300])
    gone = wait_for(lambda: app_proc.poll() is not None, 120, 0.5)
    check("下載、換檔完成後舊的程式自己結束", bool(gone), f"exit={app_proc.poll()}")
    # 新的程式自己開起來
    def new_main():
        for h in app_windows():
            if title(h) == "工具箱" and user32.IsWindowVisible(h) and pid_of(h) != old_pid:
                return h
        return 0
    nm = wait_for(new_main, 60, 0.5)
    time.sleep(5.0)
    shot("after_update")
    check("新版本自己重新開起來", bool(nm), f"hwnd={nm}")
    after = sha(EXE)
    log("更新後的執行檔", after)
    check("磁碟上的執行檔換成正式版了（和正式版公布的雜湊值一樣）", after == want, f"{after} / {want}")
    mp2 = main_page() if nm else None
    check("接得上新版本的主畫面", bool(mp2))
    if mp2:
        ok, info2 = mp2.invoke("update_info")
        log("更新後：", info2)
        run1 = (info2 or {}).get("run", "")
        check("重新開起來的是比較新的編譯編號", run1.isdigit() and run0.isdigit() and int(run1) > int(run0), f"{run0} → {run1}")
        for i in range(6):
            ok, r = mp2.invoke("update_check", wait=90)
            log(f"更新後再檢查（第 {i + 1} 次）：", "成功" if ok else "失敗", r)
            if ok:
                break
            time.sleep(20)
        check("更新後再檢查：已經是最新版本", ok and not (r or {}).get("has_update"), str(r)[:200])
    errs = [l for l in err_lines(0) if "panic" in l.lower()]
    check("程式沒有記下當掉", not errs, str(errs[:1])[:200])


try:
    run()
except Exception:
    log(traceback.format_exc())
    check("檢查過程沒有出錯", False, traceback.format_exc().strip().splitlines()[-1])
    shot("error")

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
os._exit(0)
