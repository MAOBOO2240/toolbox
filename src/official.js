"use strict";

/* ==========================================================
 * 官網獎池：黃金蘋果、美容美髮、閃亮彗星、星光錦囊
 * - 官網的機率頁是固定的活動頁（換獎池時直接更新同一頁）
 * - 自動檢查：四個工具各算各的（一個工具換好了，不影響其他工具繼續檢查），同一個工具最多每小時查一次
 *   · 每週三（官網通常週三換獎池）00:00～18:00 每 1 小時檢查一次；這個工具當天換成新獎池之後就不再檢查
 *   · 這個工具上週三有換新獎池時，這週三只在 12:00～18:00 檢查
 *   · 目前獎池的活動時間已經結束：不分星期幾，每 1 小時檢查一次，直到換成新的獎池
 *     （結束超過 3 天官網還是沒換，就回到只在週三檢查；開啟程式時一天最多再查一次）
 *   · 官網換了獎池、但機率加總差太多沒有自動套用：開啟程式時、和剛發現的 3 天內每小時再看一次
 *   · 還沒讀過官網的工具（第一次使用）：不分星期幾先讀一次
 *   · 按「從官網更新」隨時可以手動檢查
 * - 頁面轉成文字的方式和「全選複製貼上」一樣，再用各工具原本的解析
 * - 內容和上次套用的不同才換獎池；自動檢查時機率加總和 100% 差超過 1% 就保留原本的獎池並提醒
 *   （只差一點點是官網自己的數字，例如 100.16%，照樣套用；按「從官網更新」一定套用）
 * ========================================================== */

const OfficialPools = (() => {
  const SITE = "https://maplestory-event.beanfun.com";
  // words：官網「活動」公告標題裡要找的名稱
  const PAGES = {
    gacha: { id: 8369, name: "黃金蘋果", words: ["黃金蘋果"] },
    beauty: { id: 8372, name: "皇家美容院", words: ["皇家美容院", "皇家美髮", "皇家整形"] },
    comet: { id: 8368, name: "閃亮彗星", words: ["閃亮彗星", "璀璨彗星"] },
    star: { id: 8370, name: "星光錦囊", words: ["星光錦囊"] },
  };
  const KEY = "official-pools-v1";
  const HOUR = 3600 * 1000;
  const DAY = 24 * HOUR;
  /** 自動檢查時，機率加總和 100% 差超過這麼多（百分點）就不自動套用 */
  const HOLD_TOL = 1;
  /** 差超過這麼多就在訊息裡提一下 */
  const NOTE_TOL = 0.1;
  /** 活動結束後這幾天內每小時檢查，直到換成新的獎池 */
  const EXPIRED_DAYS = 3;
  /** 官網讀不到（連不上、格式不對）時，隔這麼久再試 */
  const RETRY = 15 * 60 * 1000;
  /** 每 5 分鐘看一次要不要檢查，每次都會晚個幾秒：差不到一分鐘就算到時間了，才不會變成 65 分鐘查一次 */
  const SLACK = 60 * 1000;
  const inApp = () => typeof TAURI !== "undefined" && !!TAURI;
  let st = (() => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (_) { return {}; } })();
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (_) {} };
  const rec = (tool) => (st[tool] ||= { auto: true });
  const tools = {};
  const busy = {};

  /** 簡單的雜湊，用來比較獎池內容有沒有變 */
  function hashOf(obj) {
    const s = JSON.stringify(obj);
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
    return `${(h >>> 0).toString(16)}-${s.length}`;
  }

  /**
   * HTML 轉成文字：放進看不見的框裡排版後取 innerText（和全選複製一樣，表格每格之間是 Tab）
   * 不執行官網的程式、不載入圖片；withCss = false 時連樣式也不載入（有些內容要靠程式切換才看得到）
   */
  function htmlText(html, withCss) {
    return new Promise((resolve) => {
      let clean = String(html)
        .replace(/<script\b[\s\S]*?<\/script>/gi, "")
        .replace(/<noscript\b[\s\S]*?<\/noscript>/gi, "")
        .replace(/<(iframe|video|audio|object)\b[\s\S]*?<\/\1>/gi, "")
        .replace(/<(img|source|embed|iframe|video|audio)\b[^>]*>/gi, "");
      if (!withCss) clean = clean.replace(/<style\b[\s\S]*?<\/style>/gi, "").replace(/<link\b[^>]*>/gi, "");
      clean = /<head[^>]*>/i.test(clean) ? clean.replace(/<head([^>]*)>/i, `<head$1><base href="${SITE}/">`) : `<base href="${SITE}/">${clean}`;
      const f = document.createElement("iframe");
      f.setAttribute("sandbox", "allow-same-origin");
      f.setAttribute("aria-hidden", "true");
      f.tabIndex = -1;
      f.style.cssText = "position:fixed;left:-30000px;top:0;width:1280px;height:900px;opacity:0;pointer-events:none;border:0";
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        let t = "";
        try { t = f.contentDocument?.body?.innerText || ""; } catch (_) {}
        f.remove();
        resolve(t);
      };
      f.addEventListener("load", () => setTimeout(finish, 60));
      setTimeout(finish, 15000);
      f.srcdoc = clean;
      document.body.appendChild(f);
    });
  }

  /** 活動時間：2026/10/07 09:00 ~ 2026/10/20 23:59 */
  function periodOf(text) {
    const m = /活動時間[^\d]{0,40}?(\d{4}\/\d{1,2}\/\d{1,2})(?:\s+\d{1,2}:\d{2})?\s*[~～\-－至]\s*(\d{4}\/\d{1,2}\/\d{1,2})(?:\s+(\d{1,2}:\d{2}))?/.exec(text || "");
    return m ? { start: m[1], end: m[2], endTime: m[3] || "23:59" } : null;
  }
  const count = (parsed) => Object.values(parsed || {}).reduce((a, l) => a + (Array.isArray(l) ? l.length : 0), 0);

  /** 有樣式的版本為主；樣式藏起來的獎池（例如要切換分頁才看得到）用沒有樣式的版本補上 */
  function merge(a, b) {
    const out = { ...a };
    for (const [k, v] of Object.entries(b || {})) if (Array.isArray(v) && v.length && !(out[k] && out[k].length)) out[k] = v;
    return out;
  }

  const fmtTime = (ms) => { const d = new Date(ms); return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };

  function renderStatus(tool, extra) {
    const t = tools[tool];
    if (!t) return;
    const r = rec(tool);
    t.auto.checked = r.auto !== false;
    const parts = [];
    if (extra) parts.push(extra);
    else {
      if (r.period) parts.push(`活動時間 ${r.period.start} ~ ${r.period.end}`);
      if (r.summary) parts.push(`官網獎池：${r.summary}`);
      if (r.checked) parts.push(`${fmtTime(r.checked)} 檢查`);
      if (r.held) parts.push(`官網機率加總 ${r.held.sum}%，沒有自動套用（按「從官網更新」可以套用）`);
      const over = expired(r);
      if (r.auto === false) parts.push(`${over ? "活動已結束，" : ""}自動更新已關閉，可以按「從官網更新」`);
      else if (over && justExpired(r)) parts.push("活動已結束，每小時自動檢查新獎池");
      else parts.push(`${over ? "活動已結束，" : ""}每週三 ${weekStartHour(tool)}:00～18:00 自動檢查`);
    }
    t.status.textContent = parts.join("・");
    t.btn.disabled = !!busy[tool];
  }

  /** 每個獎池的機率加總；有和 100% 差超過 tol 的就回傳那個加總（四捨五入到小數 2 位），都正常回傳 null */
  function sumsOff(parsed, tol = NOTE_TOL) {
    for (const v of Object.values(parsed || {})) {
      if (!Array.isArray(v) || !v.length) continue;
      const sum = v.reduce((a, it) => a + (Number(it.prob) || 0), 0);
      if (Math.abs(sum - 100) > tol) return +sum.toFixed(2);
    }
    return null;
  }

  /** 回傳這次有沒有換成新的獎池 */
  async function sync(tool, manual) {
    const t = tools[tool];
    if (!t || busy[tool]) return false;
    let found = false;
    if (!inApp()) { if (manual) toast("預覽模式無法讀取官網"); return false; }
    busy[tool] = true;
    renderStatus(tool, "從官網讀取中…");
    const r = rec(tool);
    // 什麼時候試過（不管有沒有成功）：官網讀不到時，隔一陣子再試，不會每次都重讀
    r.tried = Date.now();
    let note = "";
    try {
      const html = await invoke("pool_page", { id: PAGES[tool].id });
      const text = await htmlText(html, true);
      let parsed = t.parse(text);
      const plain = await htmlText(html, false);
      parsed = merge(parsed, t.parse(plain));
      if (!count(parsed)) throw new Error("官網頁面讀不到機率（可能改版了），可以先用下面的貼上解析");
      r.period = periodOf(text) || periodOf(plain) || r.period || null;
      r.checked = Date.now();
      const h = hashOf(parsed);
      if (manual || h !== r.hash) {
        const off = sumsOff(parsed);
        const far = manual ? null : sumsOff(parsed, HOLD_TOL);
        if (far) {
          // 機率加總和 100% 差太多（頁面可能還沒放完整）：自動檢查時保留原本的獎池並提醒，之後照常再檢查
          if (!r.held || r.held.hash !== h) toast(`${PAGES[tool].name}：官網機率加總 ${far}%，和 100% 差太多，先保留原本的獎池（要套用請到解析頁按「從官網更新」）`);
          r.held = { hash: h, sum: far, at: (r.held && r.held.hash === h && r.held.at) || Date.now() };
        } else {
          // 跟之前套用過的獎池不一樣 = 官網換獎池了（第一次讀取不算）
          const changed = !!r.hash && h !== r.hash;
          const msg = t.apply(parsed);
          if (!msg) throw new Error("官網頁面讀不到機率（可能改版了），可以先用下面的貼上解析");
          r.held = null;
          r.hash = h;
          r.summary = msg;
          if (changed) {
            // 這個工具今天已經換成新的獎池：今天不用再查，下週三從中午開始查
            r.foundDay = tw(Date.now()).ymd;
            found = true;
          }
          toast(`${PAGES[tool].name}已依官網更新獎池：${msg}${off ? `（官網機率加總 ${off}%，不是 100%）` : ""}`);
        }
      } else if (r.held) {
        // 官網的內容又和現在套用的一樣了：之前「沒有自動套用」的那一版已經不在
        r.held = null;
      }
    } catch (e) {
      note = String(e?.message || e);
      if (manual) toast(note);
    } finally {
      busy[tool] = false;
      save();
      renderStatus(tool, note || null);
    }
    return found;
  }

  /* ---------- 自動檢查：每個工具各算各的 ---------- */
  /** 台灣時間的日期（YYYY-MM-DD）、星期、小時 */
  const tw = (ms) => { const d = new Date(ms + 8 * HOUR); return { ymd: d.toISOString().slice(0, 10), day: d.getUTCDay(), hour: d.getUTCHours() }; };
  /** 這個工具這週三（今天是週三就是今天，不然是下一個週三）從幾點開始查：它上週三有換新獎池就從 12 點，否則從 0 點 */
  function weekStartHour(tool, now = Date.now()) {
    const ahead = (3 - tw(now).day + 7) % 7;
    const prevWed = tw(now + (ahead - 7) * DAY).ymd;
    return rec(tool).foundDay === prevWed ? 12 : 0;
  }
  /** 活動結束的時間（毫秒）；沒有活動時間時為 0 */
  function periodEnd(p) {
    if (!p || !p.end) return 0;
    const [y, m, d] = String(p.end).split("/").map(Number);
    const [hh, mm] = String(p.endTime || "23:59").split(":").map(Number);
    if (!y || !m || !d) return 0;
    return Date.UTC(y, m - 1, d, hh || 0, mm || 0) - 8 * HOUR;
  }
  /** 目前獎池的活動時間是不是已經結束（官網頁面上沒有活動時間時不算） */
  function expired(r, now = Date.now()) {
    const end = periodEnd(r.period);
    return !!end && now >= end;
  }
  /** 活動剛結束（EXPIRED_DAYS 天內）：這段時間每小時檢查，直到換成新的獎池 */
  const justExpired = (r, now = Date.now()) => expired(r, now) && now - periodEnd(r.period) < EXPIRED_DAYS * DAY;

  /** 這個工具現在要不要自動檢查；launch：剛開啟程式 */
  function due(tool, now = Date.now(), launch = false) {
    const r = rec(tool);
    if (r.auto === false) return false;
    const ok = r.checked || 0;
    // 上次是什麼時候開始查的（舊版的紀錄只有查完的時間）、那次有沒有讀到
    const last = Math.max(r.tried || 0, ok), failed = (r.tried || 0) > ok;
    // 同一個工具最多每小時查一次；上次沒讀到（連不上、格式不對）的話 15 分鐘後再試
    // （時間被往回調過、紀錄的時間在未來時不算）
    if (last <= now && now - last < (failed ? RETRY : HOUR) - SLACK) return false;
    // 這個工具還沒讀過官網（第一次使用）：不分星期幾先讀一次，讀到為止
    if (!r.hash && !r.held) return true;
    if (r.held) {
      // 官網換了獎池、但機率加總差太多還沒套用：開啟程式時再看一次；剛發現的幾天內每小時看一次（官網可能會改正）
      if (launch) return true;
      if (r.held.at && r.held.at <= now && now - r.held.at < EXPIRED_DAYS * DAY) return true;
    }
    if (expired(r, now)) {
      // 活動剛結束：不分星期幾，每小時檢查到換成新的獎池為止
      if (justExpired(r, now)) return true;
      // 結束很久官網都沒換：開啟程式時一天最多再查一次，其他照每週三的時間
      if (launch && !(ok <= now && now - ok < DAY)) return true;
    }
    const t = tw(now);
    if (t.day !== 3 || t.hour >= 18 || t.hour < weekStartHour(tool, now)) return false;
    return r.foundDay !== t.ymd; // 今天已經換成新的就不再查
  }

  let checking = false, launchLater = false;
  /** 把該檢查的工具各檢查一次；launch：剛開啟程式 */
  async function autoCheck(launch = false) {
    if (!inApp()) return;
    if (checking) {
      // 正在檢查（例如一開程式就打開某個工具）：開啟程式時的那一輪等這一輪做完再補做，不會漏掉
      if (launch) launchLater = true;
      return;
    }
    checking = true;
    try {
      for (;;) {
        for (const tool of Object.keys(tools)) {
          if (due(tool, Date.now(), launch)) await sync(tool, false);
        }
        if (!launchLater) break;
        launchLater = false;
        launch = true;
      }
    } finally {
      checking = false;
    }
  }
  // 開啟程式 5 秒後檢查一次；開著的時候每 5 分鐘看一次有沒有該檢查的（沒有就什麼都不做）
  setTimeout(() => autoCheck(true), 5000);
  setInterval(() => autoCheck(false), 5 * 60 * 1000);
  // 視窗從右下角叫出來時也看一次
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") autoCheck(false); });
  /** 打開工具時：更新狀態文字，該檢查的話現在就檢查（規則和上面一樣，不會多查） */
  function onOpen(id) {
    if (!tools[id]) return;
    if (!busy[id]) renderStatus(id);
    autoCheck(false);
  }

  /**
   * 工具註冊：在解析頁的「文字解析」卡片上方加一列「官網獎池」
   * opts = { card, parse(text) → 各獎池, apply(parsed) → 套用說明文字或 null }
   */
  function register(tool, opts) {
    const bar = document.createElement("div");
    bar.className = "off-bar";
    bar.innerHTML = `<div class="off-main"><b>官網獎池</b><small class="muted"></small></div>` +
      `<label class="off-auto" title="自動檢查官網（每週三，以及目前獎池的活動時間結束之後），有換獎池就自動換成新的"><span>自動更新</span><span class="switch sm"><input type="checkbox" /><span class="slider"></span></span></label>` +
      `<button class="cbtn c-teal small solid">從官網更新</button>`;
    const h3 = opts.card.querySelector("h3");
    h3 ? h3.after(bar) : opts.card.prepend(bar);
    const t = { ...opts, status: bar.querySelector("small"), auto: bar.querySelector("input"), btn: bar.querySelector("button") };
    tools[tool] = t;
    t.auto.addEventListener("change", () => {
      rec(tool).auto = t.auto.checked;
      save();
      renderStatus(tool);
      if (t.auto.checked) autoCheck(false);
    });
    t.btn.addEventListener("click", () => sync(tool, true));
    renderStatus(tool);
  }

  return { register, onOpen, sync, autoCheck, periodOf, periodEnd, due, weekStartHour, sumsOff, PAGES, _rec: rec };
})();

if (typeof module !== "undefined") module.exports = OfficialPools;
