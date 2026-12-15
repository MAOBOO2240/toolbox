"use strict";

/* ==========================================================
 * 更新道具
 * - 程式記下遊戲裡所有道具的編號，遊戲改版後列出新增了哪些道具（例如 v282 → v283）
 * - 大改版之後的小更新新增的道具也算在這次大改版裡，下一次大改版才整個換掉
 * - 程式一開啟就在背景檢查（遊戲檔沒變就不會重新讀）
 * - 點道具圖示：顯示遊戲裡的名稱與說明，和詳細數值（屬性、能力值、要求、商城售價、遊戲資料裡的全部數值）
 * - 髮型、臉型也列（同一個造型的不同顏色只算一筆）：小圖是只畫頭的頭像，下面寫名稱
 * ========================================================== */
if (typeof document !== "undefined") (() => {
  const CATS = [
    { id: "", name: "全部", color: "c-silver" },
    { id: "eqp", name: "裝備", color: "c-blue" },
    { id: "outfit", name: "點裝", color: "c-pink" },
    { id: "hair", name: "髮型", color: "c-teal", style: true },
    { id: "face", name: "臉型", color: "c-indigo", style: true },
    { id: "use", name: "消耗", color: "c-red" },
    { id: "setup", name: "裝飾", color: "c-green" },
    { id: "etc", name: "其他", color: "c-amber" },
    { id: "cash", name: "特殊", color: "c-purple" },
  ];
  const HAIR = "Character/Hair", FACE = "Character/Face";
  const isStyle = (folder) => folder === HAIR || folder === FACE;
  /** 髮型、臉型的性別（照編號的千位數，和美容美髮一樣）："M"、"F"、""（共用） */
  function styleGender(folder, id) {
    const d = Math.floor(id / 1000) % 10;
    const [male, female] = folder === HAIR ? [[0, 3, 5, 6], [1, 4, 7, 8]] : [[0, 3, 5, 7], [1, 4, 6, 8]];
    return male.includes(d) ? "M" : female.includes(d) ? "F" : "";
  }
  const catOf = (it) => {
    if (it.folder === HAIR) return "hair";
    if (it.folder === FACE) return "face";
    if (it.folder.startsWith("Character/")) return it.cash ? "outfit" : "eqp";
    if (it.folder === "Item/Consume") return "use";
    if (it.folder === "Item/Install") return "setup";
    if (it.folder === "Item/Etc") return "etc";
    return "cash"; // Item/Cash、Item/Pet
  };
  const catName = (c) => (CATS.find((x) => x.id === c) || CATS[0]).name;
  const nf = new Intl.NumberFormat("zh-TW");
  const gameDir = () => { try { return JSON.parse(localStorage.getItem("beauty-v1"))?.gamePath || null; } catch (_) { return null; } };
  const fmtDay = (ms) => { const d = new Date(ms); return `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()}`; };
  const verText = (r) => (r.from === r.to ? `v${r.to}` : `v${r.from} → v${r.to}`);
  const recSig = (d) => (d?.records || []).map((r) => `${r.from}-${r.to}-${r.items.length}`).join(",");

  let data = null; // { version, total, since, records }
  let error = "";
  let busy = false;
  let sel = 0; // 第幾筆改版紀錄
  let cat = "";
  let q = "";

  /* ---------- 圖示：看到才讀，一次讀一批 ---------- */
  const icons = new Map(); // "資料夾|編號" → data URL 或 null
  const failedAt = new Map(); // 讀不到的圖示 → 時間（過 5 分鐘再讀一次）
  const iconOf = (key) => {
    const t = failedAt.get(key);
    if (t !== undefined && Date.now() - t >= 5 * 60 * 1000) { icons.delete(key); failedAt.delete(key); }
    return icons.has(key);
  };
  const wantIcon = new Map(); // key → [元素]
  let iconTimer = null, iconBusy = false, iconGen = 0;
  // 重新檢查時呼叫：丟掉讀到的圖示與正在讀的結果，下次重新向遊戲檔要
  function resetIcons() {
    iconGen++;
    icons.clear();
    failedAt.clear();
    wantIcon.clear();
    lookNames.clear();
    lookKey = null;
  }
  function fillIcon(el, png) {
    el.innerHTML = "";
    if (png) {
      const img = new Image();
      img.src = png;
      img.alt = "";
      img.draggable = false;
      // 髮型、臉型的頭像放大兩倍（像素圖用整數倍才清楚；格子放不下時由樣式縮回格子裡）
      if (el.closest(".iu-item.style")) img.addEventListener("load", () => { img.style.width = `${img.naturalWidth * 2}px`; }, { once: true });
      el.append(img);
      el.classList.remove("none");
    } else el.classList.add("none");
  }
  async function flushIcons() {
    iconTimer = null;
    if (iconBusy || !TAURI) return;
    const keys = [...wantIcon.keys()].slice(0, 60);
    if (!keys.length) return;
    iconBusy = true;
    const gen = iconGen;
    const got = new Map(); // key → data URL 或 null
    const split = keys.map((k) => { const [f, id] = k.split("|"); return [f, Number(id)]; });
    // 道具：一次問一批
    const normal = split.filter(([f]) => !isStyle(f));
    if (normal.length) {
      let pngs = [];
      try { pngs = await invoke("item_icons_by_id", { gameDir: gameDir(), items: normal }); } catch (_) {}
      normal.forEach(([f, id], i) => got.set(`${f}|${id}`, pngs[i] || null));
    }
    // 髮型、臉型：一個一個畫頭像；另一半（髮型配的臉、臉型配的髮型）和膚色用左下角那隻角色的
    const styles = split.filter(([f]) => isStyle(f));
    if (styles.length) {
      const base = await baseLook();
      const lk = JSON.stringify(base);
      if (gen === iconGen) {
        // 配的造型和之前畫好的那些不一樣了：之前畫好的也要重畫（這一批直接照新的畫）
        if (lookKey !== null && lk !== lookKey) dropStyleIcons();
        lookKey = lk;
      }
      for (const [f, id] of styles) {
        if (gen !== iconGen) break;
        const key = `${f}|${id}`;
        const t = await styleThumb(f, id, base);
        got.set(key, t.png);
        if (t.who !== null) lookNames.set(key, t.who); else lookNames.delete(key);
      }
    }
    iconBusy = false;
    // 讀的過程中按了重新檢查：這批結果已經過期，丟掉
    if (gen !== iconGen) { if (wantIcon.size) flushIcons(); return; }
    for (const k of keys) {
      const png = got.get(k) || null;
      icons.set(k, png);
      if (png) failedAt.delete(k); else failedAt.set(k, Date.now());
      for (const el of wantIcon.get(k) || []) if (el.isConnected) fillIcon(el, png);
      wantIcon.delete(k);
    }
    if (wantIcon.size) flushIcons();
  }
  /* ---------- 髮型、臉型的頭像配誰的臉、誰的髮型 ----------
   * 左下角那隻角色的：綁定的角色；開著「同步美容美髮」時是美容美髮裡現在的造型（含試穿）。
   * 沒有綁定角色就配預設的臉、預設的髮型 */
  let lookKey = null;           // 畫好的頭像是配哪個造型畫的（null = 還沒畫過）
  const lookNames = new Map();  // "資料夾|編號" → 這張頭像的另一半配的是哪隻角色（名稱；配預設的就沒有這一筆）
  const baseLook = async () => { try { return (await window.SideDoll?.look?.()) || null; } catch (_) { return null; } };
  /** 配的造型換了：畫好的頭像都要重畫，道具的圖示不動。畫面上的髮型、臉型重新排隊（看得到的才畫；舊的圖先留著，新的畫好再換上） */
  function dropStyleIcons() {
    for (const k of [...icons.keys()]) if (isStyle(k.slice(0, k.indexOf("|")))) { icons.delete(k); failedAt.delete(k); }
    lookNames.clear();
    if (io) for (const el of $$("#iuGrid .iu-item.style")) { io.unobserve(el); io.observe(el); }
  }
  // 左下角的角色換了造型（切換「同步美容美髮」、在美容美髮試穿、綁定角色）：頭像跟著重畫
  let lookTimer = null;
  document.addEventListener("side-look", () => {
    clearTimeout(lookTimer);
    lookTimer = setTimeout(async () => {
      if (lookKey === null) return; // 還沒畫過頭像
      const lk = JSON.stringify(await baseLook());
      if (lk === lookKey) return;
      // 正在畫的那一批是照舊的造型畫的，作廢；下一批會照新的畫
      iconGen++;
      lookKey = lk;
      dropStyleIcons();
    }, 300);
  });
  /** 髮型、臉型的小圖：只畫頭。回傳 { png, who }；who = 另一半配的是哪隻角色的（名稱，可能是空字串）；配預設的是 null */
  async function styleThumb(folder, id, base) {
    const part = folder === HAIR ? "hair" : "face", other = folder === HAIR ? "face" : "hair";
    // 照順序試：配那隻角色的另一半 → 那隻角色的另一半在遊戲資料裡找不到（會少畫一半）時，膚色照舊、另一半用預設的 → 都不行就和沒有角色時一樣
    const bare = { game_dir: gameDir(), mode: "head", gender: styleGender(folder, id) || null, [part]: { id } };
    const tries = [];
    if (base) {
      const skinned = { ...bare, gender: base.gender || bare.gender, skin: base.skin || null, skin_id: base.skin_id || null };
      if (base[other]) tries.push([{ ...skinned, [other]: base[other] }, base.name || ""]);
      tries.push([skinned, null]);
    }
    tries.push([bare, null]);
    for (let i = 0; i < tries.length; i++) {
      const [req, who] = tries[i];
      try {
        const out = await invoke("beauty_render", { req });
        if (out?.png && (i === tries.length - 1 || out[`${other}_id`] != null)) return { png: out.png, who };
      } catch (_) {}
    }
    return { png: null, who: null };
  }
  const io = typeof IntersectionObserver !== "undefined" ? new IntersectionObserver((ents) => {
    for (const e of ents) {
      if (!e.isIntersecting) continue;
      io.unobserve(e.target);
      const key = e.target.dataset.key;
      const box = e.target.querySelector(".iu-ic");
      if (iconOf(key)) { fillIcon(box, icons.get(key)); continue; }
      if (!wantIcon.has(key)) wantIcon.set(key, []);
      wantIcon.get(key).push(box);
      if (!iconTimer) iconTimer = setTimeout(flushIcons, 30);
    }
  }, { root: null, rootMargin: "200px" }) : null;

  /* ---------- 畫面 ---------- */
  function renderVers() {
    const box = $("#iuVers");
    box.innerHTML = "";
    const recs = data?.records || [];
    recs.forEach((r, i) => {
      const b = document.createElement("button");
      b.className = "cbtn small c-orange" + (i === sel ? " on" : "");
      b.textContent = verText(r);
      b.title = `新增 ${nf.format(r.items.length)} 個道具（最後更新 ${fmtDay(r.at)}）`;
      b.addEventListener("click", () => { sel = i; render(); $("#iuPage").scrollTop = 0; });
      box.append(b);
    });
    box.hidden = !recs.length;
  }

  function renderCats(items, searching) {
    const box = $("#iuCats");
    box.innerHTML = "";
    const count = {};
    for (const it of items) count[it.cat] = (count[it.cat] || 0) + 1;
    for (const c of CATS) {
      const n = c.id ? count[c.id] || 0 : items.length;
      // 沒有新增的分類不列；髮型、臉型例外（沒在搜尋時一直都在，點進去會說明）
      if (c.id && !n && !(c.style && !searching)) continue;
      const b = document.createElement("button");
      b.className = `cbtn small ${c.color}` + (c.id === cat ? " on" : "");
      b.innerHTML = `${c.name}<small>${nf.format(n)}</small>`;
      b.addEventListener("click", () => { cat = c.id; render(); $("#iuPage").scrollTop = 0; });
      box.append(b);
    }
  }

  function tile(it) {
    const b = document.createElement("button");
    const style = isStyle(it.folder);
    b.className = "iu-item" + (style ? " style" : "");
    b.title = `${it.name}（${it.id}）`;
    b.dataset.key = `${it.folder}|${it.id}`;
    const ic = document.createElement("span");
    ic.className = "iu-ic";
    b.append(ic);
    if (style) {
      // 髮型、臉型：頭像下面寫名稱
      const nm = document.createElement("span");
      nm.className = "iu-st-name";
      nm.textContent = it.name;
      b.append(nm);
    }
    if (iconOf(b.dataset.key)) fillIcon(ic, icons.get(b.dataset.key));
    else if (io) io.observe(b);
    b.addEventListener("click", () => openDetail(it));
    return b;
  }

  function render() {
    const grid = $("#iuGrid");
    grid.innerHTML = "";
    const status = $("#iuStatus");
    const tools = $("#iuTools");
    if (!TAURI) { status.textContent = ""; tools.hidden = true; $("#iuVers").hidden = true; grid.innerHTML = '<div class="g-empty">預覽模式無法讀取遊戲資料</div>'; return; }
    if (!data) {
      tools.hidden = true;
      $("#iuVers").hidden = true;
      status.textContent = "";
      grid.innerHTML = `<div class="g-empty">${busy ? "讀取遊戲資料中…（第一次比較久）" : error || ""}</div>`;
      return;
    }
    const recs = data.records || [];
    if (sel >= recs.length) sel = 0;
    renderVers();
    const head = `目前遊戲版本 v${data.version}・共 ${nf.format(data.total)} 個道具`;
    if (!recs.length) {
      tools.hidden = true;
      status.textContent = head;
      grid.innerHTML = `<div class="g-empty iu-first"><b>已記錄 v${data.version} 的道具清單</b><span>遊戲大改版後打開這裡，就會列出新增了哪些道具。<br />程式開啟時也會自動檢查一次。</span></div>`;
      return;
    }
    const r = recs[sel];
    status.textContent = `${verText(r)}：新增 ${nf.format(r.items.length)} 個（包含之後的小更新，最後更新 ${fmtDay(r.at)}）・${head}`;
    tools.hidden = false;
    const all = r.items.map((it) => ({ ...it, cat: catOf(it) }));
    const needle = q.toLowerCase();
    const found = needle ? all.filter((it) => it.name.toLowerCase().includes(needle) || String(it.id).includes(needle)) : all;
    const styleCat = (id) => !!CATS.find((x) => x.id === id)?.style;
    // 選的分類沒有東西就回到「全部」；髮型、臉型例外（沒在搜尋時留著，說明為什麼是空的）
    if (cat && !found.some((it) => it.cat === cat) && !(styleCat(cat) && !needle)) cat = "";
    renderCats(found, !!needle);
    const list = cat ? found.filter((it) => it.cat === cat) : found;
    if (!list.length) {
      grid.innerHTML = `<div class="g-empty">${styleCat(cat) ? styleEmpty(r, cat) : "沒有符合的道具"}</div>`;
      return;
    }
    const frag = document.createDocumentFragment();
    let note = styleNote(r); // 髮型、臉型的說明只寫一次（寫在第一個有東西的那一段）
    // 「全部」依分類分段
    for (const c of CATS.filter((x) => x.id && (!cat || x.id === cat))) {
      const part = list.filter((it) => it.cat === c.id);
      if (!part.length) continue;
      if (!cat) {
        const h = document.createElement("div");
        h.className = "iu-sec";
        h.innerHTML = `<span class="${c.color}">${c.name}</span><small class="muted">${nf.format(part.length)}</small>`;
        frag.append(h);
      }
      if (c.style && note) {
        const p = document.createElement("p");
        p.className = "muted iu-note";
        p.textContent = note;
        frag.append(p);
        note = "";
      }
      const wrap = document.createElement("div");
      wrap.className = "iu-items" + (c.style ? " style" : "");
      part.forEach((it) => wrap.append(tile(it)));
      frag.append(wrap);
    }
    grid.append(frag);
  }

  /** 這一筆的髮型、臉型不是和上一個版本比的時候（程式之前沒有記髮型臉型，第一次是和內建的 v282 比）的說明 */
  function styleNote(r) {
    const v = r.style_from;
    if (!v || v >= r.from) return "";
    const range = r.from > v + 1 ? `v${v + 1}～v${r.from}` : `v${r.from}`;
    return `髮型、臉型是和 v${v} 比出來的，所以 ${range} 新增的也在這裡；下一次大改版起只會列當次新增的。`;
  }
  /** 髮型或臉型這個分類是空的時候的說明 */
  function styleEmpty(r, id) {
    const name = catName(id);
    if (data && data.styles === false) return `讀不到遊戲的${name}資料，沒辦法比對（美容美髮可以正常使用的話，按右上角「重新檢查」再試一次）`;
    return `${verText(r)} 沒有新增${name}`;
  }

  /* ---------- 道具說明 ---------- */
  /** 遊戲的說明文字：\n 換行、#c…# 橘字（#b 藍、#r 紅、#g 綠、#e 粗體、#k #n 回復） */
  function descNodes(text) {
    const out = document.createDocumentFragment();
    const s = String(text || "").replace(/\\r\\n|\\n|\\r/g, "\n");
    let cls = "";
    let buf = "";
    const flush = () => {
      if (!buf) return;
      if (cls) { const sp = document.createElement("span"); sp.className = cls; sp.textContent = buf; out.append(sp); }
      else out.append(document.createTextNode(buf));
      buf = "";
    };
    for (let i = 0; i < s.length; i++) {
      const ch = s[i];
      if (ch !== "#") { buf += ch; continue; }
      const code = s[i + 1];
      const map = { c: "d-orange", b: "d-blue", r: "d-red", g: "d-green", e: "d-bold" };
      flush();
      if (code && map[code]) { cls = map[code]; i++; }
      else if (code === "k" || code === "n") { cls = ""; i++; }
      else cls = "";
    }
    flush();
    return out;
  }

  /** 時裝：名稱右邊的「收藏」鈕，按下直接加進變更點裝的收藏 */
  let favItem = null;
  async function setupFav(it) {
    const btn = $("#iuDetFav");
    favItem = null;
    btn.hidden = true;
    if (!TAURI || catOf(it) !== "outfit" || !window.Beauty?.addFav) return;
    try {
      const item = await invoke("dress_item", { gameDir: gameDir(), id: it.id });
      favItem = { id: item.id, name: item.name || it.name, slot: item.slot };
      renderFav();
      btn.hidden = false;
    } catch (_) { /* 不是變更點裝能穿的，就不顯示收藏鈕 */ }
  }
  function renderFav() {
    const btn = $("#iuDetFav");
    const on = favItem && window.Beauty.isFav(favItem.id);
    btn.textContent = on ? "已收藏" : "收藏";
    btn.classList.toggle("solid", !!on);
    btn.title = on ? "已經在變更點裝的收藏裡，再按一下移除" : "加到變更點裝的收藏";
  }
  $("#iuDetFav").addEventListener("click", () => {
    if (!favItem) return;
    if (window.Beauty.isFav(favItem.id)) window.Beauty.removeFav(favItem); else window.Beauty.addFav(favItem);
    renderFav();
  });

  /* ---------- 詳細數值（和拆檔工具看到的一樣，從遊戲資料讀） ---------- */
  let moreGen = 0;
  let rawOpen = false; // 「全部數值」打開過就一直打開
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  /** 文字大約多寬（中文算 2、英數算 1） */
  const textUnits = (t) => [...String(t)].reduce((n, ch) => n + (ch.charCodeAt(0) > 0xff ? 2 : 1), 0);
  /** 名稱、值兩欄並排；one = 只排一欄（商城售價）；放不下半寬的一列自己佔一整列 */
  function kvGrid(rows, one) {
    const g = el("div", "iu-kv" + (one ? " one" : ""));
    for (const [k, v] of rows) {
      const r = el("div", "iu-kv-row" + (textUnits(k) + textUnits(v) > 26 ? " wide" : ""));
      r.append(el("span", "k", k), el("span", "v", v));
      g.append(r);
    }
    return g;
  }
  function section(title, body) {
    const s = el("section", "iu-dsec");
    s.append(el("h4", "", title), body);
    return s;
  }
  async function loadMore(it, gen) {
    const box = $("#iuDetMore");
    box.innerHTML = "";
    if (!TAURI || isStyle(it.folder)) return;
    box.append(el("p", "muted", "讀取數值中…"));
    let d;
    try {
      d = await invoke("item_detail", { gameDir: gameDir(), folder: it.folder, id: it.id });
    } catch (e) {
      if (gen !== moreGen) return;
      box.innerHTML = "";
      box.append(el("p", "muted", `讀不到詳細數值：${e}`));
      return;
    }
    if (gen !== moreGen) return;
    box.innerHTML = "";
    if (d.attrs.length) {
      const a = el("div", "iu-attrs");
      d.attrs.forEach((t) => a.append(el("span", "iu-attr", t)));
      box.append(a);
    }
    if (d.stats.length) box.append(section("數值", kvGrid(d.stats)));
    if (d.shop.length) {
      const rows = d.shop.map((p) => [`${nf.format(p.count)} 個${p.period ? `・${nf.format(p.period)} 天` : ""}`, `${nf.format(p.price)} 點數`]);
      box.append(section("商城售價", kvGrid(rows, true)));
    } else if (d.cash || it.folder === "Item/Cash" || it.cash) {
      box.append(el("p", "muted", d.shop_err ? `讀不到商城售價：${d.shop_err}` : "遊戲資料的商城清單裡沒有賣這個道具（可能是活動、轉蛋或組合包裡的）"));
    }
    const total = d.raw.reduce((n, g) => n + g.rows.length + g.more, 0);
    if (total) {
      const det = el("details", "iu-raw");
      det.open = rawOpen;
      det.addEventListener("toggle", () => { rawOpen = det.open; });
      det.append(el("summary", "", `遊戲資料裡的全部數值（${nf.format(total)} 項）`));
      for (const g of d.raw) {
        det.append(el("h5", "", g.title));
        const list = el("div", "iu-raw-list");
        for (const [k, v, h] of g.rows) {
          const r = el("div", "iu-raw-row");
          const key = el("span", "k");
          key.append(el("code", "", k));
          if (h) key.append(el("small", "", h));
          r.append(key, el("span", "v", v));
          list.append(r);
        }
        if (g.more) list.append(el("p", "muted", `還有 ${nf.format(g.more)} 項沒有列出來`));
        det.append(list);
      }
      box.append(det);
    }
  }

  async function openDetail(it) {
    const m = $("#iuModal");
    const style = isStyle(it.folder);
    $("#iuDetName").textContent = it.name || `道具 ${it.id}`;
    const g = style ? { M: "・男", F: "・女" }[styleGender(it.folder, it.id)] || "" : "";
    $("#iuDetMeta").textContent = `${catName(catOf(it))}・編號 ${it.id}${g}`;
    setupFav(it);
    const ic = $("#iuDetIc");
    const key = `${it.folder}|${it.id}`;
    // 髮型、臉型的頭像比道具圖示大，框也大一點
    ic.classList.toggle("style", style);
    fillIcon(ic, icons.get(key) || null);
    // 大圖示：放大兩倍（像素圖用整數倍才清楚）
    const big = ic.querySelector("img");
    if (big) { const two = () => { big.style.width = `${big.naturalWidth * 2}px`; }; if (big.complete) two(); else big.addEventListener("load", two, { once: true }); }
    const desc = $("#iuDetDesc");
    desc.textContent = "讀取中…";
    m.hidden = false;
    $(".iu-body").scrollTop = 0;
    loadMore(it, ++moreGen);
    if (style) {
      // 髮型、臉型沒有說明文字（遊戲裡的名稱前面還會帶顏色），直接告訴去哪裡試戴
      const where = it.folder === HAIR ? "變更髮型" : "變更臉型";
      const who = lookNames.get(key);
      const withWho = who === undefined ? "" : `頭像的${it.folder === HAIR ? "臉型" : "髮型"}和膚色是左下角角色${who ? `「${who}」` : ""}的。`;
      desc.textContent = `${withWho}同一個造型的不同顏色只列一筆。到「美容美髮」的「${where}」搜尋這個名稱就可以試戴。`;
      return;
    }
    try {
      const t = await invoke("item_text", { gameDir: gameDir(), folder: it.folder, id: it.id });
      if (t.name) $("#iuDetName").textContent = t.name;
      desc.innerHTML = "";
      if (t.desc) desc.append(descNodes(t.desc));
      else desc.innerHTML = '<span class="muted">這個道具沒有說明</span>';
    } catch (e) {
      desc.textContent = String(e);
    }
  }
  const closeDetail = () => { $("#iuModal").hidden = true; };
  $("#iuDetClose").addEventListener("click", closeDetail);
  $("#iuModal").addEventListener("pointerdown", (e) => { if (e.target === $("#iuModal")) closeDetail(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#iuModal").hidden) closeDetail(); });
  // 離開這個工具時收起說明
  document.addEventListener("viewchange", (e) => { if (e.detail !== "itemup" && e.detail !== "iconfind") closeDetail(); });

  /* ---------- 讀取 ---------- */
  async function load(force, quiet) {
    if (busy || !TAURI) { render(); return; }
    busy = true;
    $("#iuRefresh").disabled = true;
    if (!quiet) render();
    try {
      const before = recSig(data);
      data = await invoke("item_updates", { gameDir: gameDir(), force: !!force });
      error = "";
      const changed = recSig(data) !== before;
      if (changed) sel = 0;
      // 遊戲檔更新或手動重新讀取後，圖示也重新讀（之前讀不到的可能已經有了）
      if (changed || force) resetIcons();
      if (force) toast(changed && data.records.length ? `道具有更新：${verText(data.records[0])} 共 ${nf.format(data.records[0].items.length)} 個` : "道具沒有變化");
    } catch (e) {
      error = String(e);
      if (force) toast(error);
    } finally {
      busy = false;
      $("#iuRefresh").disabled = false;
      render();
    }
  }

  let qTimer;
  const syncX = () => { $("#iuSearchX").hidden = !$("#iuSearch").value; };
  $("#iuSearch").addEventListener("input", (e) => {
    syncX();
    clearTimeout(qTimer);
    qTimer = setTimeout(() => { q = e.target.value.trim(); render(); }, 150);
  });
  $("#iuSearchX").addEventListener("click", () => { $("#iuSearch").value = ""; q = ""; syncX(); render(); $("#iuSearch").focus(); });
  $("#iuRefresh").addEventListener("click", () => load(true));

  render();
  window.ItemUpdates = { onShow: () => load(false), openDetail };
  // 程式一打開就在背景檢查（遊戲改版後第一次開程式時記下新增的道具）；主頁的道具圖示先讀完
  if (TAURI) setTimeout(() => (window.ItemIcons?.idle?.() || Promise.resolve()).then(() => load(false, true)), 2500);
})();
