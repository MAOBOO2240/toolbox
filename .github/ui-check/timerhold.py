# 計時器「按住重新計時」的實機檢查（在 GitHub 的 Windows 測試機上執行，entry.txt 指到這支時才跑）
# 開一個假的遊戲視窗（標題 MapleStory），把測試版程式打開，用模擬的按鍵／滑鼠側鍵按住、放開指派按鍵，
# 讀「計時器浮動視窗」上每支計時器的剩餘時間：
#   開著「按住重新計時」的：按住的時候一直是滿的，放開才開始倒數；有 CD 的每次 CD 結束才重新計時一次
#   關著的：按住只算按一下（和以前一樣）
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
import threading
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


# ---------- 按鍵、滑鼠側鍵 ----------
F13, F14, F15, LCTRL = 0x7C, 0x7D, 0x7E, 0xA2


def kdown(vk):
    user32.keybd_event(vk, 0, 0, 0)


def kup(vk):
    user32.keybd_event(vk, 0, 2, 0)


class Repeater(threading.Thread):
    """真的鍵盤按住時會一直重送「按下」：半秒後開始，每 33 毫秒一次"""

    def __init__(self, vk):
        super().__init__(daemon=True)
        self.vk = vk
        self.stop = threading.Event()
        self.sent = 0

    def run(self):
        if self.stop.wait(0.5):
            return
        while not self.stop.wait(0.033):
            user32.keybd_event(self.vk, 0, 0, 0)
            self.sent += 1

    def end(self):
        self.stop.set()
        self.join(2)


def async_down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


# ---------- 使用統計不要送到作者的後台（這台測試機不該出現在那裡） ----------
try:
    src = open(os.path.join(HERE, "..", "..", "src-tauri", "src", "stats.rs"), encoding="utf-8").read()
    host = src.split('STATS_URL: &str = "https://')[1].split('"')[0].split("/")[0]
    with open(os.path.join(os.environ["SystemRoot"], "System32", "drivers", "etc", "hosts"), "a") as f:
        f.write(f"\r\n0.0.0.0 {host}\r\n")
    subprocess.run(["ipconfig", "/flushdns"], capture_output=True)
    log("stats host blocked")
except Exception as e:
    log("hosts 寫入失敗", e)

# ---------- 準備程式資料：六支計時器（都是 10 分鐘，檢查期間不會時間到） ----------
DUR = 600
CD = 8.0
data_dir = os.path.join(os.environ["APPDATA"], "com.toolbox.desktop")
shutil.rmtree(data_dir, ignore_errors=True)
os.makedirs(data_dir, exist_ok=True)


def tm(i, name, keys, hold, cd=0):
    return {"id": f"t{i}", "name": name, "builtin": False, "duration_ms": DUR * 1000, "cooldown_ms": int(cd * 1000), "mode": "key", "repeat": 0,
            "keys": keys, "overflow_comp": False, "hold_restart": hold, "enabled": True}


timers_json = {
    "game_only": True, "master_on": True, "next_id": 10,
    "prefs": {"notify": "short", "sound": "beep1", "sound_file": "", "volume": 0,
              "overlay": {"show": True, "locked": True, "bg": 0.8, "x": 40, "y": 60, "w": 430, "h": 330}},
    "timers": [
        tm(1, "HOLD", ["F13"], True),
        tm(2, "TAP", ["F13"], False),
        tm(3, "HOLDCD", ["F13"], True, CD),
        tm(4, "HOLD2", ["F14"], True),
        tm(5, "COMBO", ["Ctrl+F15"], True),
        tm(6, "MOUSE", ["Mouse4"], True),
    ],
}
with open(os.path.join(data_dir, "timers.json"), "w", encoding="utf-8") as f:
    json.dump(timers_json, f, ensure_ascii=False)

# ---------- 開假的遊戲、另一個不是遊戲的視窗、開程式 ----------
GAME_LOG = os.path.join(OUT, "game_keys.txt")
open(GAME_LOG, "w").close()
game_proc = subprocess.Popen([sys.executable, os.path.join(HERE, "game.py"), GAME_LOG])
game = wait_for(lambda: next((h for h in top_windows() if title(h) == "MapleStory" and user32.IsWindowVisible(h)), 0), 15)
log("game hwnd", game, wrect(game) if game else None)
other_proc = subprocess.Popen([sys.executable, "-c",
                               "import tkinter as tk\nr = tk.Tk()\nr.title('Other window')\nr.geometry('420x260+560+420')\ntk.Label(r, text='NOT THE GAME', font=('Arial', 20)).pack(expand=True)\nr.mainloop()\n"])
other = wait_for(lambda: next((h for h in top_windows() if title(h) == "Other window" and user32.IsWindowVisible(h)), 0), 15)
log("other hwnd", other, wrect(other) if other else None)

# 讀浮動視窗、主畫面的內容用：打開瀏覽器元件的偵錯埠（只在這台測試機上、這次執行；程式本身不會做這件事）。
# 環境變數對程式的主畫面沒有用，要用這台測試機的登錄檔原則才行（和 run.py 的 extprobe 一樣）
os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = "--remote-debugging-port=0 --remote-allow-origins=*"
os.environ["MAOBOO_DEBUG"] = "1"
r_ = subprocess.run(["reg", "add", r"HKLM\Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments", "/v", os.path.basename(EXE), "/t", "REG_SZ",
                     "/d", "--remote-debugging-port=0 --remote-allow-origins=*", "/f"], capture_output=True, text=True)
log("測試機的登錄檔（偵錯埠）", r_.returncode, (r_.stdout + r_.stderr).strip()[:120])
try:
    import hashlib
    log("受測的程式", EXE, os.path.getsize(EXE), "sha256", hashlib.sha256(open(EXE, "rb").read()).hexdigest())
except Exception as e:
    log("讀不到受測的程式", e)
APP_ERR = open(os.path.join(OUT, "app_stderr.txt"), "w", encoding="utf-8", errors="replace")
app_proc = subprocess.Popen([EXE], stdout=APP_ERR, stderr=APP_ERR)
main = wait_for(lambda: next((h for h in app_windows() if title(h) == "工具箱" and user32.IsWindowVisible(h)), 0), 60)
log("main hwnd", main, wrect(main) if main else None)
check("程式打開了", bool(main))
time.sleep(4.0)
shot("start")


# ---------- 讀浮動視窗 ----------
ROWS_JS = "JSON.stringify([...document.querySelectorAll('#ov .row')].map(r => [r.querySelector('.name').textContent, r.querySelector('.time').textContent]))"
TIME_RE = re.compile(r"^\+?\d+:\d\d(:\d\d)?$")


def secs(text):
    """"09:57" → 597；超時的 "+00:03" → -3"""
    neg = text.startswith("+")
    parts = [int(x) for x in text.lstrip("+").split(":")]
    v = 0
    for p in parts:
        v = v * 60 + p
    return -v if neg else v


class OverlayReader:
    def __init__(self):
        self.ws = None
        self.n = 0
        self.mode = None
        self.auto = None
        self.seen = set()
        self.glitches = 0

    def cdp_ports(self):
        res = []
        for root in (data_dir, os.path.join(os.environ.get("LOCALAPPDATA", ""), "com.toolbox.desktop")):
            for f in glob.glob(os.path.join(root, "**", "DevToolsActivePort"), recursive=True):
                try:
                    res.append((f, int(open(f).read().split()[0])))
                except Exception as e:
                    log("  讀不到", f, e)
        return res

    def connect_cdp(self, verbose=False):
        if websocket is None:
            return False
        for f, port in self.cdp_ports():
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
                    targets = json.loads(r.read().decode("utf-8", "replace"))
            except Exception as e:
                if verbose:
                    log(f"  偵錯埠 {port} 讀不到：{e}")
                continue
            if verbose:
                log(f"  偵錯埠 {port}（{f}）：", [(t.get("type"), t.get("url")) for t in targets])
            for t in targets:
                if "overlay.html" in t.get("url", "") and t.get("webSocketDebuggerUrl"):
                    try:
                        self.ws = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=8, suppress_origin=True)
                        self.mode = "cdp"
                        return True
                    except Exception as e:
                        log("  連不上浮動視窗的偵錯連線", e)
        return False

    def read_cdp(self):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": "Runtime.evaluate", "params": {"expression": ROWS_JS, "returnByValue": True}}))
        end = time.time() + 5
        while time.time() < end:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.n:
                return json.loads(m["result"]["result"]["value"])
        return None

    def overlay_hwnd(self):
        return next((h for h in app_windows() if title(h) == "計時器浮動視窗"), 0)

    def read_uia(self):
        """沒有偵錯埠時：用 Windows 的協助工具介面讀浮動視窗上的文字"""
        if self.auto is None:
            import uiautomation as auto
            self.auto = auto
        top = self.overlay_hwnd()
        if not top:
            return None
        rhs = []

        def rec(h, d):
            for c in children(h):
                if cls(c) == "Chrome_RenderWidgetHostHWND":
                    rhs.append(c)
                elif d < 6:
                    rec(c, d + 1)

        rec(top, 0)
        if not rhs:
            return None
        texts = []

        def walk(c, depth):
            try:
                if c.ControlTypeName == "TextControl" and c.Name:
                    texts.append(c.Name.strip())
                if depth < 30:
                    for ch in c.GetChildren():
                        walk(ch, depth + 1)
            except Exception:
                pass

        pane = self.auto.ControlFromHandle(rhs[0])
        for c in pane.GetChildren():
            if c.ControlTypeName == "DocumentControl":
                walk(c, 0)
        rows = []
        for i, t in enumerate(texts):
            if TIME_RE.match(t) and i > 0 and not TIME_RE.match(texts[i - 1]):
                rows.append([texts[i - 1], t])
        return rows

    def read_once(self):
        try:
            rows = self.read_cdp() if self.mode == "cdp" else self.read_uia()
        except Exception as e:
            log("  （讀浮動視窗失敗）", repr(e))
            return None
        if rows is None:
            return None
        out = {}
        for name, t in rows:
            if TIME_RE.match(t or ""):
                out[name] = secs(t)
        return out

    def read(self):
        """回傳 {計時器名稱: 剩餘秒數}；讀不到回傳 None。
        計時器開始跑之後就一直在浮動視窗上（這個檢查裡不會停）：少讀到一支是剛好讀在畫面更新數字的那一瞬間，馬上再讀一次"""
        out = self.read_once()
        for _ in range(3):
            if out is not None and all(k in out for k in self.seen):
                break
            self.glitches += 1
            time.sleep(0.03)
            out = self.read_once()
        if out:
            self.seen.update(out.keys())
        return out


ov = OverlayReader()


def sample(dur, t0, step=0.25, until=None):
    """每隔 step 秒讀一次浮動視窗，共 dur 秒；回傳 [(離 t0 幾秒, {名稱: 剩餘秒數})]"""
    out = []
    end = time.time() + dur
    while time.time() < end:
        a = time.time()
        r = ov.read()
        b = time.time()
        if r is not None:
            # 讀的那一刻算在送出與收到的中間
            out.append(((a + b) / 2 - t0, r))
        left = step - (time.time() - a)
        if left > 0:
            time.sleep(min(left, max(0.0, end - time.time())))
    return out


def fmt(samples, name):
    return " ".join(f"{e:.1f}s={r.get(name, '-')}" for e, r in samples)


TOL = 1.5


def expect_full(tag, samples, name, lo, hi):
    """lo～hi 秒之間每一次讀到的都是滿的（10:00）"""
    got = [(e, r.get(name)) for e, r in samples if lo <= e <= hi]
    ok = len(got) >= 3 and all(v == DUR for _, v in got)
    check(tag, ok, f"{name}: " + " ".join(f"{e:.1f}s={v}" for e, v in got))


def expect_from(tag, samples, name, restart_at, lo, hi=1e9, skip=()):
    """lo～hi 秒之間每一次讀到的都是「從 restart_at 那一刻開始倒數」的剩餘時間（差在 TOL 秒內）；skip：不看的時段 [(a, b)]"""
    got = [(e, r.get(name)) for e, r in samples if lo <= e <= hi and not any(a <= e <= b for a, b in skip)]
    bad = [(e, v) for e, v in got if v is None or abs(v - (DUR - (e - restart_at))) > TOL]
    check(tag, len(got) >= 3 and not bad, f"{name}（從 {restart_at:.1f}s 起算）: " + " ".join(f"{e:.1f}s={v}" for e, v in got) + (f"  不對的：{bad}" if bad else ""))


def run():
    check("假的遊戲視窗、另一個視窗都開好了", bool(game and other))
    ok = focus(game)
    log("遊戲視窗在最前面", ok, "fg", fg(), title(fg()))
    check("遊戲視窗叫到最前面", ok)
    time.sleep(1.5)  # 程式每秒看一次需不需要聽按鍵（沒有計時器在跑的時候）

    # ---- 0. 先按一下 F13：計時器開始跑，浮動視窗出現 ----
    kdown(F13)
    time.sleep(0.05)
    kup(F13)
    t_warm = time.time()
    got = wait_for(lambda: ov.overlay_hwnd() and user32.IsWindowVisible(ov.overlay_hwnd()), 20, 0.3)
    log("浮動視窗", ov.overlay_hwnd(), "看得到", bool(got), wrect(ov.overlay_hwnd()) if ov.overlay_hwnd() else None, f"（按下後 {time.time() - t_warm:.1f}s）")
    check("按一下指派按鍵（F13）之後浮動視窗出現", bool(got))
    ok = wait_for(lambda: ov.connect_cdp(), 12, 0.5)
    if not ok:
        ov.connect_cdp(verbose=True)
        log("偵錯埠連不到浮動視窗，改用協助工具介面讀")
        ov.mode = "uia"
    log("讀浮動視窗的方式", ov.mode)
    first = wait_for(lambda: ov.read(), 15, 0.5)
    log("浮動視窗內容", first)
    shot("warmup")
    check("浮動視窗讀得到三支 F13 的計時器（HOLD、TAP、HOLDCD）", bool(first) and all(k in first for k in ("HOLD", "TAP", "HOLDCD")), str(first))
    if not first:
        return
    e = time.time() - t_warm
    check("按一下之後三支都從按下的那一刻開始倒數", all(abs(first[k] - (DUR - e)) <= TOL for k in ("HOLD", "TAP", "HOLDCD")), f"{e:.1f}s 後：{first}")
    time.sleep(max(0.0, CD + 1.0 - (time.time() - t_warm)))  # 等 HOLDCD 的 CD 過了再開始

    # ---- 1. 按住 F13（像真的鍵盤一樣會一直重送）7.4 秒，再放開 ----
    HOLD_S = 7.4
    rep = Repeater(F13)
    t0 = time.time()
    kdown(F13)
    rep.start()
    s1 = sample(3.0, t0)
    log("  按住時系統回報 F13 按著", async_down(F13))
    shot("hold_f13_3s")
    s1 += sample(HOLD_S - (time.time() - t0), t0)
    rep.end()
    kup(F13)
    up = time.time() - t0
    log(f"  放開 F13：{up:.2f}s，重送了 {rep.sent} 次；系統回報 F13 按著", async_down(F13))
    s1 += sample(4.6, t0)
    shot("after_f13")
    log("  HOLD  ", fmt(s1, "HOLD"))
    log("  TAP   ", fmt(s1, "TAP"))
    log("  HOLDCD", fmt(s1, "HOLDCD"))
    expect_full("開著：按住 F13 的時候一直是滿的（10:00）", s1, "HOLD", 0.6, up - 0.3)
    expect_from("開著：放開之後才開始倒數", s1, "HOLD", up, up + 0.6)
    expect_from("關著：按住只算按一下，從按下的那一刻一路倒數（和以前一樣）", s1, "TAP", 0.0, 0.6)
    # 有 CD（8 秒，比按住的 7.4 秒還長）：按住的時候不看 CD，和沒有 CD 的一樣一直是滿的；放開才開始倒數
    expect_full("開著＋CD 8 秒：按住的時候不看 CD，一直是滿的", s1, "HOLDCD", 0.6, up - 0.3)
    expect_from("開著＋CD 8 秒：放開之後才開始倒數", s1, "HOLDCD", up, up + 0.6)
    t_cd = t0 + up  # HOLDCD 最後一次重新計時（放開的那一刻）

    # ---- 1b. CD 只擋「很快按一下」：CD 內按一下不重新計時；CD 內按住照樣直接重新計時 ----
    time.sleep(max(0.0, CD + 0.6 - (time.time() - t_cd)))  # 等 HOLDCD 的 CD 過了
    t0 = time.time()
    kdown(F13)  # 第一下：CD 已經過了，三支都重新計時
    time.sleep(0.04)
    kup(F13)
    sb = sample(2.5, t0)
    t2 = time.time() - t0
    kdown(F13)  # 第二下：在 HOLDCD 的 CD（8 秒）內
    time.sleep(0.04)
    kup(F13)
    sb += sample(1.5, t0)
    t3 = time.time() - t0
    rep = Repeater(F13)
    kdown(F13)  # 還在 CD 內：按住 2.6 秒
    rep.start()
    sb += sample(2.6, t0)
    rep.end()
    kup(F13)
    up = time.time() - t0
    sb += sample(3.4, t0)
    log(f"  第二下 {t2:.2f}s，按住 {t3:.2f}s～{up:.2f}s（CD 到 {CD:.0f}s 才結束）")
    log("  HOLDCD", fmt(sb, "HOLDCD"))
    log("  HOLD  ", fmt(sb, "HOLD"))
    expect_from("開著＋CD：CD 過了之後很快按一下，照常重新計時", sb, "HOLDCD", 0.0, 0.5, t2 - 0.05)
    expect_from("開著＋CD：CD 內很快按一下不重新計時（CD 照舊擋「按一下」）", sb, "HOLDCD", 0.0, t2 + 0.4, t3 - 0.05)
    expect_from("同一下：沒有 CD 的 HOLD 有重新計時", sb, "HOLD", t2, t2 + 0.4, t3 - 0.05)
    check("按住的這段時間都還在 CD 內", up < CD - 0.3, f"放開 {up:.2f}s，CD {CD:.0f}s")
    expect_full("開著＋CD：CD 內按住，不看 CD 直接重新計時（一直是滿的）", sb, "HOLDCD", t3 + 0.6, up - 0.3)
    expect_from("開著＋CD：CD 內按住之後，放開才開始倒數", sb, "HOLDCD", up, up + 0.6)
    last_f13_cd = t0 + up

    # ---- 2. F14 很快按一下就放開（40 毫秒）：只算按一下，不會卡在「按住」 ----
    t0 = time.time()
    kdown(F14)
    time.sleep(0.04)
    kup(F14)
    s2 = sample(4.2, t0)
    log("  HOLD2 ", fmt(s2, "HOLD2"))
    expect_from("開著：很快按一下就放開，從那一刻開始倒數（沒有卡在按住）", s2, "HOLD2", 0.0, 0.8)

    # ---- 3. 按住 F14 不重送（只送一次按下）4.2 秒，再放開 ----
    t0 = time.time()
    kdown(F14)
    s3 = sample(4.2, t0)
    kup(F14)
    up = time.time() - t0
    s3 += sample(3.6, t0)
    log("  HOLD2 ", fmt(s3, "HOLD2"))
    expect_full("開著：只收到一次按下（沒有重送）也算按住", s3, "HOLD2", 0.6, up - 0.3)
    expect_from("開著：放開之後開始倒數（F14）", s3, "HOLD2", up, up + 0.6)
    t_f14 = t0 + up

    # ---- 4. 不是遊戲的視窗在最前面時按住 F14：不算（只在新楓之谷時生效） ----
    ok = focus(other)
    log("另一個視窗在最前面", ok, title(fg()))
    time.sleep(0.5)
    rep = Repeater(F14)
    kdown(F14)
    rep.start()
    time.sleep(4.0)
    shot("hold_in_other_window")
    rep.end()
    kup(F14)
    ok2 = focus(game)
    time.sleep(1.0)
    r = ov.read() or {}
    e = time.time() - t_f14
    check("別的視窗在最前面時按住 4 秒：計時器沒有被重新計時", ok and ok2 and r.get("HOLD2") is not None and abs(r["HOLD2"] - (DUR - e)) <= TOL,
          f"HOLD2={r.get('HOLD2')}，照上次放開算應該是 {DUR - e:.1f}")

    # ---- 5. 滑鼠側鍵（Mouse4）按住 4.2 秒 ----
    gx, gy = (wrect(game)[0] + wrect(game)[2]) // 2, wrect(game)[3] - 80
    user32.SetCursorPos(gx, gy)
    time.sleep(0.3)
    t0 = time.time()
    user32.mouse_event(0x0080, 0, 0, 1, 0)  # 側鍵按下
    s5 = sample(2.0, t0)
    log("  按住時系統回報側鍵按著", async_down(0x05))
    s5 += sample(4.2 - (time.time() - t0), t0)
    user32.mouse_event(0x0100, 0, 0, 1, 0)  # 側鍵放開
    up = time.time() - t0
    s5 += sample(3.6, t0)
    log("  MOUSE ", fmt(s5, "MOUSE"))
    expect_full("滑鼠側鍵：按住的時候一直是滿的", s5, "MOUSE", 1.0, up - 0.3)
    expect_from("滑鼠側鍵：放開之後開始倒數", s5, "MOUSE", up, up + 0.6)
    t_mouse = t0 + up

    # ---- 6. 組合鍵 Ctrl+F15：按住 4.2 秒；之後只按住 F15（沒有 Ctrl）不算 ----
    kdown(LCTRL)
    time.sleep(0.15)
    rep = Repeater(F15)
    t0 = time.time()
    kdown(F15)
    rep.start()
    s6 = sample(4.2, t0)
    rep.end()
    kup(F15)
    up = time.time() - t0
    kup(LCTRL)
    s6 += sample(3.6, t0)
    log("  COMBO ", fmt(s6, "COMBO"))
    expect_full("組合鍵 Ctrl+F15：按住的時候一直是滿的", s6, "COMBO", 1.0, up - 0.3)
    expect_from("組合鍵 Ctrl+F15：放開之後開始倒數", s6, "COMBO", up, up + 0.6)
    t_combo = t0 + up
    rep = Repeater(F15)
    t1 = time.time()
    kdown(F15)
    rep.start()
    s7 = sample(3.2, t_combo)
    rep.end()
    kup(F15)
    s7 += sample(1.0, t_combo)
    log("  COMBO ", fmt(s7, "COMBO"), f"（只按 F15：{t1 - t_combo:.1f}s 起 3.2 秒）")
    expect_from("只按住 F15（沒有 Ctrl）：組合鍵的計時器不受影響，繼續倒數", s7, "COMBO", 0.0, 0.0)

    # ---- 7. 全部放開之後：每一支都在正常倒數（沒有哪個鍵卡在按住） ----
    time.sleep(0.5)
    a = ov.read() or {}
    ta = time.time()
    time.sleep(3.0)
    b = ov.read() or {}
    dt = time.time() - ta
    names = ["HOLD", "TAP", "HOLDCD", "HOLD2", "COMBO", "MOUSE"]
    drop = {k: (a.get(k), b.get(k)) for k in names}
    check("全部放開之後，六支計時器都在倒數", all(a.get(k) is not None and b.get(k) is not None and abs((a[k] - b[k]) - dt) <= 1.2 for k in names), f"{dt:.1f}s 前後：{drop}")
    e = time.time()
    exp = {"HOLD2": DUR - (e - t_f14), "MOUSE": DUR - (e - t_mouse), "COMBO": DUR - (e - t_combo), "HOLDCD": DUR - (e - last_f13_cd)}
    check("每一支的剩餘時間都對得上最後一次重新計時的時刻", all(b.get(k) is not None and abs(b[k] - v) <= TOL + 0.3 for k, v in exp.items()),
          " ".join(f"{k}={b.get(k)}（應該 {v:.1f}）" for k, v in exp.items()))
    shot("end")
    log("讀浮動視窗時重讀的次數", ov.glitches)
    check("程式沒有當掉", app_proc.poll() is None, f"exit={app_proc.poll()}")


MAIN_JS = """JSON.stringify({
  rec: ['gacha', 'beauty', 'comet', 'star'].map((t) => { const r = OfficialPools._rec(t); return [t, !!r.hash, r.summary || '', r.period || null, r.checked || 0, r.tried || 0, r.held || null, r.foundDay || null]; }),
  status: [...document.querySelectorAll('.off-main small')].map((e) => e.textContent),
  gift: [!!document.querySelector('#fFengPer10E'), !!document.querySelector('#fFengPerE'), (document.querySelector('#fFengPer10E') || {}).value || '',
         ((document.querySelector('#fFengPer10E') || {}).parentElement || {}).textContent || ''],
  now: Date.now(), href: location.href,
})"""


class MainPage:
    """主畫面（用偵錯埠接）：在主畫面裡執行一小段程式，拿回結果"""

    def __init__(self):
        self.ws = None
        self.n = 0

    def connect(self):
        if self.ws:
            return True
        if ov.mode != "cdp":
            return False
        for f, port in ov.cdp_ports():
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
                    targets = json.loads(r.read().decode("utf-8", "replace"))
            except Exception:
                continue
            log("  偵錯埠", port, [(t.get("type"), t.get("url")) for t in targets])
            for t in targets:
                u = t.get("url", "")
                if t.get("type") == "page" and "tauri.localhost" in u and not any(x in u for x in ("overlay.html", "notify.html", "web-")) and t.get("webSocketDebuggerUrl"):
                    self.ws = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=15, suppress_origin=True)
                    return True
        return False

    def js(self, expr, wait=15):
        """expr 的結果要是 JSON 字串（可以是 Promise）"""
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": "Runtime.evaluate", "params": {"expression": expr, "returnByValue": True, "awaitPromise": True}}))
        end = time.time() + wait
        while time.time() < end:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.n:
                res = m.get("result", {}).get("result", {})
                if "value" not in res:
                    log("  （主畫面回傳）", json.dumps(m, ensure_ascii=False)[:600])
                    return None
                return json.loads(res["value"])
        return None


mainpage = MainPage()
TIMERS_JS = "(async () => JSON.stringify((await window.__TAURI__.core.invoke('get_timers')).timers.map((t) => [t.name, t.hold_restart, t.mode, t.keys, t.cooldown_ms])))()"
SET_HOLD_JS = """(async () => {
  const f = await window.__TAURI__.core.invoke('get_timers');
  const t = f.timers.find((x) => x.name === '%s');
  await window.__TAURI__.core.invoke('update_timer', { timer: { ...t, hold_restart: %s } });
  return JSON.stringify('ok');
})()"""


def switch_check():
    """開關本身：用畫面上切換開關時走的同一個指令把 TAP 的「按住重新計時」打開，不用重開程式馬上生效，而且有存檔"""
    if not mainpage.connect():
        log("沒有偵錯埠，開關的檢查跳過")
        return
    cur = mainpage.js(TIMERS_JS)
    log("  程式裡的計時器", cur)
    want = {"HOLD": True, "TAP": False, "HOLDCD": True, "HOLD2": True, "COMBO": True, "MOUSE": True}
    check("程式讀進來的「按住重新計時」開關和存檔的一樣（只有 TAP 是關的）", bool(cur) and {x[0]: x[1] for x in cur} == want, str(cur and {x[0]: x[1] for x in cur}))
    r = mainpage.js(SET_HOLD_JS % ("TAP", "true"))
    check("把 TAP 的開關打開（update_timer 指令）", r == "ok", str(r))
    focus(game)
    time.sleep(0.5)
    rep = Repeater(F13)
    t0 = time.time()
    kdown(F13)
    rep.start()
    s8 = sample(3.4, t0)
    rep.end()
    kup(F13)
    up = time.time() - t0
    s8 += sample(3.4, t0)
    log("  TAP   ", fmt(s8, "TAP"))
    expect_full("開關打開之後馬上生效：按住 F13 時 TAP 也一直是滿的", s8, "TAP", 0.6, up - 0.3)
    expect_from("開關打開之後：TAP 放開才開始倒數", s8, "TAP", up, up + 0.6)
    time.sleep(1.5)  # 設定改過之後不到 1 秒會存檔
    try:
        saved = {t["name"]: t.get("hold_restart") for t in json.load(open(os.path.join(data_dir, "timers.json"), encoding="utf-8"))["timers"]}
    except Exception as e:
        saved = repr(e)
    check("開關有存進 timers.json（TAP 變成開的，其他不變）", saved == {**want, "TAP": True}, str(saved))
    # 再關掉：按住又只算按一下
    r = mainpage.js(SET_HOLD_JS % ("TAP", "false"))
    time.sleep(0.3)
    rep = Repeater(F13)
    t0 = time.time()
    kdown(F13)
    rep.start()
    s9 = sample(3.4, t0)
    rep.end()
    kup(F13)
    log("  TAP   ", fmt(s9, "TAP"))
    expect_from("開關再關掉：按住 F13 時 TAP 又只算按一下（從按下那一刻倒數）", s9, "TAP", 0.0, 0.6)
    expect_full("開關再關掉時，開著的 HOLD 照樣一直是滿的", s9, "HOLD", 0.6, 3.0)


def main_page_check():
    """主畫面（用偵錯埠讀）：官網獎池第一次開啟程式有沒有去讀官網並套用；送禮買賣的欄位是不是新的"""
    if not mainpage.connect():
        log("沒有偵錯埠，主畫面的檢查跳過")
        return
    js = mainpage.js

    # 開程式 5 秒後開始讀官網，四個工具一個一個讀；最多再等 60 秒
    d = None
    end = time.time() + 60
    while time.time() < end:
        d = js(MAIN_JS)
        if d and all(x[5] and (x[1] or x[4] or time.time() * 1000 - x[5] > 20000) for x in d["rec"]):
            break
        time.sleep(2)
    if not d:
        check("主畫面讀得到官網獎池的紀錄", False)
        return
    for x, st in zip(d["rec"], d["status"] + [""] * 4):
        log(f"  {x[0]}: 套用={x[1]} {x[2]!r} 活動時間={x[3]} 讀到={x[4]} 試過={x[5]} 保留={x[6]} 換新日={x[7]}")
        log(f"      狀態文字：{st}")
    check("官網獎池：第一次開啟程式，四個工具都去讀了官網（今天不一定是週三）", all(x[5] for x in d["rec"]), str([(x[0], bool(x[5])) for x in d["rec"]]))
    check("官網獎池：四個工具都從真的官網讀到並套用了獎池", all(x[1] and x[2] for x in d["rec"]), " | ".join(f"{x[0]}:{x[2] or '沒套用'}" for x in d["rec"]) + " ‖ " + " | ".join(d["status"]))
    check("官網獎池：都讀到活動時間", all(x[3] for x in d["rec"]), str([(x[0], (x[3] or {}).get("start"), (x[3] or {}).get("end")) for x in d["rec"]]))
    check("官網獎池：沒有哪個工具卡在「機率加總差太多，沒有自動套用」", all(not x[6] for x in d["rec"]), str([(x[0], x[6]) for x in d["rec"]]))
    g = d["gift"]
    check("送禮買賣：欄位是「10 億楓幣 = 40 楓點」（舊的 1 億欄位不在了）", g[0] and not g[1] and g[2] == "40" and "10 億楓幣" in g[3], str(g))
    # 更新道具的髮型、臉型頭像要配左下角那隻角色：這台測試機沒有綁定角色、也沒有遊戲，只看那幾個函式在真的程式裡叫得動、沒有角色時回傳空的
    lk = js("(async () => JSON.stringify({ fns: [typeof window.SideDoll.look, typeof window.Beauty.headLook, typeof window.Beauty.charHeadLook], look: await window.SideDoll.look(), head: window.Beauty.headLook() }))()")
    log("  左下角角色的造型", lk)
    check("更新道具的頭像：查左下角角色造型的函式都在，沒有綁定角色時是空的", bool(lk) and lk["fns"] == ["function"] * 3 and lk["look"] is None and lk["head"] is None, str(lk))


try:
    run()
except Exception:
    log(traceback.format_exc())
    check("檢查過程沒有出錯", False, traceback.format_exc().strip().splitlines()[-1])
    shot("error")
try:
    switch_check()
except Exception:
    log(traceback.format_exc())
    check("開關的檢查沒有出錯", False, traceback.format_exc().strip().splitlines()[-1])
try:
    main_page_check()
except Exception:
    log(traceback.format_exc())
    check("主畫面的檢查沒有出錯", False, traceback.format_exc().strip().splitlines()[-1])

for vk in (F13, F14, F15, LCTRL):
    kup(vk)
log("\n===== 結果 =====")
for name, ok, detail in RESULTS:
    log(("PASS" if ok else "FAIL"), name, detail)
log(f"{sum(1 for r in RESULTS if r[1])}/{len(RESULTS)} passed")
fails = [r for r in RESULTS if not r[1]]
with open(os.path.join(OUT, "summary.txt"), "w", encoding="utf-8") as f:
    f.write(f"{sum(1 for r in RESULTS if r[1])}/{len(RESULTS)} passed\n")
    for name, ok, detail in fails:
        f.write(f"FAIL {name} :: {detail}\n")
try:
    shutil.copy(os.path.join(data_dir, "timers.json"), os.path.join(OUT, "data-timers.json"))
except Exception:
    pass
try:
    log("\n----- game keys -----\n" + open(GAME_LOG, encoding="utf-8").read())
except Exception:
    pass
subprocess.run(["taskkill", "/IM", os.path.basename(EXE), "/F"], capture_output=True)
game_proc.kill()
other_proc.kill()
os._exit(0)
