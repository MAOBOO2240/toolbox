//! 更新道具：記下遊戲裡所有道具的編號，遊戲改版後列出新增了哪些道具。
//!
//! - 每次程式開啟（和打開工具）時檢查道具的名稱與資料檔有沒有變，有變才重新讀
//! - 只算「有名稱、而且遊戲資料裡真的有」的道具（只有名稱的還沒開放，不列）
//! - 大改版（例如 v282 → v283）後多出來的道具記成一筆；之後的小更新新增的道具也併進這一筆，
//!   直到下一次大改版才整個換成新的一筆
//! - 程式內建 v282 的道具編號：第一次使用時遊戲已經是新版本，也能直接列出 v282 之後新增的道具
//! - 髮型、臉型也一起記（同一個造型的不同顏色只算一筆），新增的列在同一筆紀錄裡；
//!   舊版本留下的紀錄沒有記髮型臉型，第一次就和內建的 v282 比（這時列出來的是 v282 之後新增的）

use crate::avatar;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{SystemTime, UNIX_EPOCH};

/// 內建的 v282 道具編號（由小到大，相鄰差值用 LEB128 存）
const BUILTIN_VERSION: u32 = 282;
static BUILTIN: &[u8] = include_bytes!("../data/items_v282.bin");
/// 內建的 v282 髮型、臉型（每個造型一筆，存的是造型系列的編號；格式和道具編號一樣）
static BUILTIN_HAIRS: &[u8] = include_bytes!("../data/hairs_v282.bin");
static BUILTIN_FACES: &[u8] = include_bytes!("../data/faces_v282.bin");

/// 紀錄格式的版本（舊格式會重新整理一次）
const STORE_VER: u32 = 2;

#[derive(Serialize, Deserialize, Default, Clone)]
struct Snap {
    version: u32,
    /// 道具名稱與資料檔的簽章（沒變就不用重新讀）
    sig: String,
    /// 記錄這個版本的時間（毫秒）
    at: u64,
    ids: Vec<u32>,
    /// 髮型、臉型（每個造型一筆，存造型系列的編號）；None = 還沒記過（舊版本留下的紀錄，或那次讀不到）
    #[serde(default)]
    hairs: Option<Vec<u32>>,
    #[serde(default)]
    faces: Option<Vec<u32>>,
}

#[derive(Serialize, Deserialize, Clone)]
pub struct NewItem {
    pub id: u32,
    /// 道具所在的資料夾，例如 Character/Cap、Item/Consume
    pub folder: String,
    pub name: String,
    /// 點裝（現金裝備）
    #[serde(default)]
    pub cash: bool,
}

#[derive(Serialize, Deserialize, Clone)]
pub struct Record {
    pub from: u32,
    pub to: u32,
    /// 發現的時間（毫秒）
    pub at: u64,
    pub items: Vec<NewItem>,
    /// 這一筆裡的髮型、臉型是和哪個版本比出來的；和 from 一樣時不記。
    /// 例如紀錄是 v283 → v284、這裡是 282：髮型臉型是和內建的 v282 比的，v283 新增的也在裡面
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub style_from: Option<u32>,
}

#[derive(Serialize, Deserialize, Default)]
#[serde(default)]
struct Store {
    ver: u32,
    snap: Option<Snap>,
    /// 目前這次大改版的新增道具（只留一筆）
    records: Vec<Record>,
}

#[derive(Serialize)]
pub struct UpdatesOut {
    /// 目前遊戲版本、道具數與記錄時間
    pub version: u32,
    pub total: usize,
    pub since: u64,
    pub records: Vec<Record>,
    /// 髮型、臉型有沒有記到（讀不到遊戲的髮型臉型資料時是 false）
    pub styles: bool,
}

/// 髮型臉型讀不到時加在簽章後面的記號
const NO_STYLES: &str = "!nostyles";

static PATH: OnceLock<PathBuf> = OnceLock::new();
static LOCK: Mutex<()> = Mutex::new(());

pub fn init(path: PathBuf) {
    let _ = PATH.set(path);
}

fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0)
}

fn load() -> Store {
    PATH.get().and_then(|p| std::fs::read_to_string(p).ok()).and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
}

fn save(st: &Store) {
    if let (Some(p), Ok(s)) = (PATH.get(), serde_json::to_string(st)) {
        if let Some(dir) = p.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let _ = std::fs::write(p, s);
    }
}

/// 遊戲檔簽章：道具的名稱（String）與資料（Item、裝備資料夾）的檔名、大小、修改時間；
/// 只有名稱、或只有資料的小更新也看得出來
fn signature(game: &Path) -> String {
    let data = if game.join("Data").is_dir() { game.join("Data") } else { game.to_path_buf() };
    let mut dirs: Vec<&str> = vec!["", "String", "Item", "Character", "Item/Consume", "Item/Install", "Item/Etc", "Item/Cash", "Item/Pet"];
    dirs.extend(avatar::EQUIP_DIRS);
    dirs.extend([avatar::HAIR_DIR, avatar::FACE_DIR]);
    let mut parts: Vec<String> = Vec::new();
    for rel in dirs {
        let Ok(rd) = std::fs::read_dir(if rel.is_empty() { data.clone() } else { data.join(rel) }) else { continue };
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            if !(name.ends_with(".wz") || name.ends_with(".ini")) {
                continue;
            }
            if let Ok(m) = e.metadata() {
                let t = m.modified().ok().and_then(|t| t.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_secs()).unwrap_or(0);
                parts.push(format!("{rel}/{name}:{}:{t}", m.len()));
            }
        }
    }
    if parts.is_empty() {
        return String::new();
    }
    parts.sort();
    // 檔案很多，存雜湊值就好（FNV-1a）
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for b in parts.join("|").bytes() {
        h = (h ^ b as u64).wrapping_mul(0x0100_0000_01b3);
    }
    format!("{}:{h:016x}", parts.len())
}

/// LEB128 差值編碼還原成編號
fn decode_ids(b: &[u8]) -> Vec<u32> {
    let mut out = Vec::new();
    let (mut cur, mut v, mut shift) = (0u32, 0u32, 0u32);
    for &x in b {
        v |= ((x & 0x7F) as u32) << shift;
        if x & 0x80 != 0 {
            shift += 7;
            continue;
        }
        cur = cur.wrapping_add(v);
        out.push(cur);
        v = 0;
        shift = 0;
    }
    out
}

#[cfg(test)]
fn encode_ids(ids: &[u32]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut prev = 0u32;
    for &id in ids {
        let mut d = id - prev;
        prev = id;
        loop {
            let b = (d & 0x7F) as u8;
            d >>= 7;
            if d == 0 {
                out.push(b);
                break;
            }
            out.push(b | 0x80);
        }
    }
    out
}

/// 新版本比舊版本多出來的道具（依資料夾、編號排列）
fn added(old: &[u32], items: &[(u32, &'static str, String)]) -> Vec<NewItem> {
    let old: HashSet<u32> = old.iter().copied().collect();
    let mut seen = HashSet::new();
    let mut out: Vec<NewItem> = items
        .iter()
        .filter(|(id, _, _)| !old.contains(id) && seen.insert(*id))
        .map(|(id, folder, name)| NewItem { id: *id, folder: folder.to_string(), name: name.clone(), cash: false })
        .collect();
    out.sort_by_key(|x| x.id);
    out
}

/// 髮型、臉型算不算同一種道具用的分類：0 一般道具、1 髮型、2 臉型（髮型、臉型的編號可能和彼此重複，要分開看）
fn style_kind(folder: &str) -> u8 {
    match folder {
        avatar::HAIR_DIR => 1,
        avatar::FACE_DIR => 2,
        _ => 0,
    }
}

/// 這次讀到的髮型或臉型的造型系列編號（由小到大）
fn style_fams(styles: &[(u32, &'static str, String)], hair: bool) -> Vec<u32> {
    let kind = if hair { 1 } else { 2 };
    let mut v: Vec<u32> = styles.iter().filter(|x| style_kind(x.1) == kind).map(|x| avatar::style_family(hair, x.0)).collect();
    v.sort_unstable();
    v.dedup();
    v
}

/// 依這次讀到的道具更新紀錄；cash：查這些裝備（編號, 資料夾）是不是點裝。
/// styles：這次讀到的髮型、臉型（每個造型一筆）；None = 這次讀不到，髮型臉型的紀錄不動
fn apply_scan(
    st: &mut Store,
    version: u32,
    sig: String,
    items: &[(u32, &'static str, String)],
    styles: Option<&[(u32, &'static str, String)]>,
    cash: impl FnOnce(&[(u32, String)]) -> Vec<bool>,
    now: u64,
) {
    let mut ids: Vec<u32> = items.iter().map(|x| x.0).collect();
    ids.sort_unstable();
    ids.dedup();
    let old_format = st.ver < STORE_VER;
    // 比較的對象：上次記錄的道具；第一次使用（或舊格式的紀錄）而且遊戲已經比內建的版本新時，用內建的 v282
    let base: Option<(u32, Vec<u32>)> = match (&st.snap, old_format) {
        (Some(s), false) => Some((s.version, s.ids.clone())),
        _ if version > BUILTIN_VERSION => Some((BUILTIN_VERSION, decode_ids(BUILTIN))),
        _ => None,
    };
    // 髮型、臉型比較的對象：上次記錄的；還沒記過（舊版本留下的紀錄、第一次使用）而且遊戲比內建的版本新時，用內建的 v282
    let style_base: Option<(u32, Vec<u32>, Vec<u32>)> = match (&st.snap, old_format) {
        (Some(Snap { version: v, hairs: Some(h), faces: Some(f), .. }), false) => Some((*v, h.clone(), f.clone())),
        _ if version > BUILTIN_VERSION => Some((BUILTIN_VERSION, decode_ids(BUILTIN_HAIRS), decode_ids(BUILTIN_FACES))),
        _ => None,
    };
    // 新增的髮型、臉型（這次讀不到、或沒有比較的對象時是空的）與比較的版本
    let (new_styles, style_ver): (Vec<NewItem>, Option<u32>) = match (styles, &style_base) {
        (Some(list), Some((v, old_hairs, old_faces))) => {
            let old_hairs: HashSet<u32> = old_hairs.iter().copied().collect();
            let old_faces: HashSet<u32> = old_faces.iter().copied().collect();
            let mut seen = HashSet::new();
            let new = list
                .iter()
                .filter(|(id, folder, _)| {
                    let kind = style_kind(folder);
                    let fam = avatar::style_family(kind == 1, *id);
                    kind != 0 && !(if kind == 1 { &old_hairs } else { &old_faces }).contains(&fam) && seen.insert((kind, fam))
                })
                .map(|(id, folder, name)| NewItem { id: *id, folder: folder.to_string(), name: name.clone(), cash: false })
                .collect();
            (new, Some(*v))
        }
        _ => (Vec::new(), None),
    };
    if old_format {
        // 舊格式的紀錄是只用名稱比對的（會列出沒有資料的道具），重新整理
        st.records.clear();
    }
    let mut since = st.snap.as_ref().map(|s| s.at).unwrap_or(now);
    if let Some((from, old)) = base {
        let mut new = added(&old, items);
        // 點裝：裝備的 info/cash
        let equips: Vec<(u32, String)> = new.iter().filter(|x| x.folder.starts_with("Character/")).map(|x| (x.id, x.folder.clone())).collect();
        if !equips.is_empty() {
            let flags = cash(&equips);
            let set: HashSet<u32> = equips.iter().zip(flags).filter(|(_, c)| *c).map(|((id, _), _)| *id).collect();
            for x in new.iter_mut() {
                x.cash = set.contains(&x.id);
            }
        }
        // 髮型、臉型和道具放在同一筆（編號小，排在最前面）
        new.extend(new_styles);
        new.sort_by_key(|x| (x.id, style_kind(&x.folder)));
        let same_major = st.records.first().is_some_and(|r| r.to == version);
        if same_major {
            // 同一次大改版之後的小更新：併進這一筆
            let r = &mut st.records[0];
            if !new.is_empty() {
                let have: HashSet<(u32, u8)> = r.items.iter().map(|x| (x.id, style_kind(&x.folder))).collect();
                r.items.extend(new.into_iter().filter(|x| !have.contains(&(x.id, style_kind(&x.folder)))));
                r.items.sort_by_key(|x| (x.id, style_kind(&x.folder)));
                r.at = now;
            }
            // 髮型、臉型是和比這一筆更早的版本比的（舊版本留下的紀錄第一次記髮型臉型）：記下來，畫面上會說明
            if let Some(v) = style_ver.filter(|v| *v < r.from) {
                r.style_from = Some(r.style_from.map_or(v, |x| x.min(v)));
            }
        } else if from != version || !new.is_empty() {
            // 新的大改版（或第一次記錄之後同一版又多了道具）：整個換成新的一筆
            st.records = vec![Record { from, to: version, at: now, items: new, style_from: style_ver.filter(|v| *v != from) }];
        }
        if from != version {
            since = now;
        }
    }
    // 這次讀不到髮型臉型時，沿用上次記的（下次讀到再比）
    let (hairs, faces) = match styles {
        Some(list) => (Some(style_fams(list, true)), Some(style_fams(list, false))),
        None => match (&st.snap, old_format) {
            (Some(s), false) => (s.hairs.clone(), s.faces.clone()),
            _ => (None, None),
        },
    };
    st.ver = STORE_VER;
    st.snap = Some(Snap { version, sig, at: since, ids, hairs, faces });
}

/// 檢查遊戲道具有沒有變：有新增就記進這次大改版的紀錄
fn check(hint: Option<&str>, force: bool) -> Result<UpdatesOut, String> {
    let _g = LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let dir = avatar::game_dir(hint).ok_or("找不到新楓之谷安裝資料夾，請到「美容美髮」的「解析道具」頁選擇遊戲資料夾")?;
    let sig = signature(&dir);
    let mut st = load();
    // 遊戲檔沒變就不重新讀；舊版本留下的紀錄還沒記髮型臉型時要再讀一次（上次就讀不到髮型臉型的，檔案沒變也不用再讀）
    let fresh = st.ver >= STORE_VER
        && !sig.is_empty()
        && st.snap.as_ref().is_some_and(|s| (s.sig == sig && s.hairs.is_some()) || s.sig.strip_suffix(NO_STYLES) == Some(sig.as_str()));
    if !fresh || force {
        // 遊戲檔有變（或手動重新讀取）：先丟掉之前讀好的遊戲資料，工具箱開著時遊戲更新也會讀到新的內容
        avatar::reset_ctx();
        let (version, items) = avatar::all_items(hint)?;
        if items.is_empty() {
            return Err("遊戲資料裡讀不到道具".into());
        }
        // 髮型、臉型讀不到（或一筆都沒有）時不動它們的紀錄，道具照常比
        let styles = avatar::all_styles(hint).ok().filter(|v| !v.is_empty());
        // 讀不到的話在簽章後面做記號：遊戲檔沒變之前不用每次都重讀一遍
        let sig = if styles.is_some() { sig } else { format!("{sig}{NO_STYLES}") };
        apply_scan(&mut st, version, sig, &items, styles.as_deref(), |eq| avatar::cash_equips(hint, eq).unwrap_or_default(), now_ms());
        save(&st);
    }
    let snap = st.snap.as_ref().ok_or("沒有道具紀錄")?;
    Ok(UpdatesOut { version: snap.version, total: snap.ids.len(), since: snap.at, styles: snap.hairs.is_some(), records: st.records })
}

/// 讀取（必要時更新）道具紀錄；force：不管檔案有沒有變都重新讀
#[tauri::command]
pub async fn item_updates(game_dir: Option<String>, force: Option<bool>) -> Result<UpdatesOut, String> {
    tauri::async_runtime::spawn_blocking(move || check(game_dir.as_deref(), force.unwrap_or(false)))
        .await
        .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_round_trip() {
        let ids = vec![1002140, 1002141, 1302000, 2000000, 2000001, 5000000, 5010000];
        assert_eq!(decode_ids(&encode_ids(&ids)), ids);
    }

    #[test]
    fn builtin_list_is_sorted() {
        let ids = decode_ids(BUILTIN);
        assert!(ids.len() > 10_000);
        assert!(ids.windows(2).all(|w| w[0] < w[1]));
    }

    fn scan(st: &mut Store, version: u32, ids: &[u32], now: u64) {
        scan_styles(st, version, ids, None, now);
    }

    /// styles：（編號, 是不是髮型）；None = 這次讀不到髮型臉型
    fn scan_styles(st: &mut Store, version: u32, ids: &[u32], styles: Option<&[(u32, bool)]>, now: u64) {
        let items: Vec<(u32, &'static str, String)> = ids
            .iter()
            .map(|&id| (id, if id < 2_000_000 { "Character/Cap" } else { "Item/Consume" }, format!("道具{id}")))
            .collect();
        let styles: Option<Vec<(u32, &'static str, String)>> =
            styles.map(|l| l.iter().map(|&(id, hair)| (id, if hair { avatar::HAIR_DIR } else { avatar::FACE_DIR }, format!("造型{id}"))).collect());
        // 編號是奇數的帽子當作點裝
        apply_scan(st, version, format!("sig{version}-{}", ids.len()), &items, styles.as_deref(), |eq| eq.iter().map(|(id, _)| id % 2 == 1).collect(), now);
    }

    fn style_ids(r: &Record) -> Vec<(u32, &str)> {
        r.items.iter().filter(|x| style_kind(&x.folder) != 0).map(|x| (x.id, x.folder.as_str())).collect()
    }

    #[test]
    fn major_and_minor_updates() {
        let builtin = decode_ids(BUILTIN);
        let old: Vec<u32> = builtin.iter().copied().filter(|id| (2_000_000..2_010_000).contains(id)).collect();
        assert!(!old.is_empty());
        let new_ids = [1_009_991u32, 1_009_992, 2_999_991];
        assert!(new_ids.iter().all(|id| !builtin.contains(id)));

        // 第一次使用就已經是 v283：用內建的 v282 比對
        let mut st = Store::default();
        let mut cur = old.clone();
        cur.extend_from_slice(&new_ids[..2]);
        scan(&mut st, 283, &cur, 100);
        assert_eq!(st.records.len(), 1);
        assert_eq!((st.records[0].from, st.records[0].to), (282, 283));
        assert_eq!(st.records[0].items.iter().map(|x| x.id).collect::<Vec<_>>(), vec![1_009_991, 1_009_992]);
        assert!(st.records[0].items[0].cash && !st.records[0].items[1].cash);

        // v283 的小更新：併進同一筆
        cur.push(new_ids[2]);
        scan(&mut st, 283, &cur, 200);
        assert_eq!(st.records.len(), 1);
        assert_eq!(st.records[0].items.len(), 3);
        assert_eq!(st.records[0].at, 200);

        // 沒有變化：不動
        scan(&mut st, 283, &cur, 300);
        assert_eq!(st.records[0].at, 200);

        // 大改版 v284：整個換掉
        cur.push(4_999_991);
        scan(&mut st, 284, &cur, 400);
        assert_eq!(st.records.len(), 1);
        assert_eq!((st.records[0].from, st.records[0].to), (283, 284));
        assert_eq!(st.records[0].items.iter().map(|x| x.id).collect::<Vec<_>>(), vec![4_999_991]);
    }

    #[test]
    fn first_use_on_builtin_version_records_nothing() {
        let mut st = Store::default();
        scan(&mut st, 282, &[2_000_000, 2_000_001], 1);
        assert!(st.records.is_empty());
        // 同一版的小更新多了道具
        scan(&mut st, 282, &[2_000_000, 2_000_001, 2_999_992], 2);
        assert_eq!(st.records.len(), 1);
        assert_eq!((st.records[0].from, st.records[0].to), (282, 282));
    }

    #[test]
    fn old_format_is_rebuilt() {
        let mut st = Store {
            ver: 0,
            snap: Some(Snap { version: 283, sig: "x".into(), at: 5, ids: vec![2_000_000], ..Default::default() }),
            records: vec![Record { from: 282, to: 283, at: 5, items: vec![], style_from: None }],
        };
        scan(&mut st, 283, &[2_000_000, 2_999_993], 9);
        assert_eq!(st.ver, STORE_VER);
        assert_eq!(st.records.len(), 1);
        assert_eq!((st.records[0].from, st.records[0].to), (282, 283));
        assert_eq!(st.records[0].items.iter().map(|x| x.id).collect::<Vec<_>>(), vec![2_999_993]);
    }

    #[test]
    fn builtin_styles_are_intact() {
        // 內建的 v282 髮型、臉型清單（數量固定；檔案在別的系統上被改過換行字元的話這裡會不對）
        let hairs = decode_ids(BUILTIN_HAIRS);
        let faces = decode_ids(BUILTIN_FACES);
        assert_eq!((hairs.len(), faces.len()), (2321, 1538));
        assert!(hairs.windows(2).all(|w| w[0] < w[1]) && faces.windows(2).all(|w| w[0] < w[1]));
        assert_eq!((hairs[0], *hairs.last().unwrap()), (30000, 71560));
        assert_eq!((faces[0], *faces.last().unwrap()), (20000, 81019));
        // 都是造型系列的編號（髮型個位數是 0、臉型百位數是 0）
        assert!(hairs.iter().all(|&id| avatar::style_family(true, id) == id));
        assert!(faces.iter().all(|&id| avatar::style_family(false, id) == id));
    }

    /// 內建清單裡沒有的髮型、臉型編號（測試用的「新造型」）
    fn fresh_styles() -> (Vec<(u32, bool)>, [(u32, bool); 3]) {
        let hairs = decode_ids(BUILTIN_HAIRS);
        let faces = decode_ids(BUILTIN_FACES);
        // 內建的每個造型取一個顏色（髮型 +3 是黃色、臉型 +200 是紅色）：同一個造型的別的顏色不算新的
        let mut base: Vec<(u32, bool)> = hairs.iter().take(50).map(|&id| (id + 3, true)).collect();
        base.extend(faces.iter().take(50).map(|&id| (id + 200, false)));
        let new = [(72_000u32, true), (72_010, true), (82_000, false)];
        assert!(!hairs.contains(&72_000) && !hairs.contains(&72_010) && !faces.contains(&82_000));
        (base, new)
    }

    #[test]
    fn old_snapshot_without_styles_uses_builtin() {
        // 舊版本留下的紀錄：v283 → v284 已經記了道具，但沒有記髮型臉型
        let json = r#"{"ver":2,"snap":{"version":284,"sig":"s","at":50,"ids":[2000000,2000001,2999990]},"records":[{"from":283,"to":284,"at":50,"items":[{"id":2999990,"folder":"Item/Consume","name":"道具2999990","cash":false}]}]}"#;
        let mut st: Store = serde_json::from_str(json).unwrap();
        assert!(st.snap.as_ref().unwrap().hairs.is_none() && st.records[0].style_from.is_none());
        let (mut cur, new) = fresh_styles();
        // 內建 v282 的髮型臉型只帶了前 50 個：沒帶到的不影響（只看多出來的）
        cur.extend_from_slice(&new);
        scan_styles(&mut st, 284, &[2_000_000, 2_000_001, 2_999_990], Some(&cur), 100);
        let r = &st.records[0];
        assert_eq!((r.from, r.to), (283, 284));
        // 多出來的兩個髮型、一個臉型併進同一筆；髮型臉型是和內建的 v282 比的
        assert_eq!(style_ids(r), vec![(72_000, avatar::HAIR_DIR), (72_010, avatar::HAIR_DIR), (82_000, avatar::FACE_DIR)]);
        assert_eq!(r.style_from, Some(282));
        assert_eq!(r.items.len(), 4);
        assert_eq!(r.at, 100);
        let snap = st.snap.as_ref().unwrap();
        assert_eq!(snap.hairs.as_ref().unwrap().len(), 52);
        assert_eq!(snap.faces.as_ref().unwrap().len(), 51);
        assert!(snap.hairs.as_ref().unwrap().contains(&72_000) && snap.faces.as_ref().unwrap().contains(&82_000));

        // 再讀一次沒有變化：不動
        scan_styles(&mut st, 284, &[2_000_000, 2_000_001, 2_999_990], Some(&cur), 200);
        assert_eq!(st.records[0].items.len(), 4);
        assert_eq!(st.records[0].at, 100);

        // 小更新多了一個髮型（還有既有造型的新顏色，不算）：併進同一筆，說明維持 v282
        cur.push((72_020, true));
        cur.push((72_005, true));
        scan_styles(&mut st, 284, &[2_000_000, 2_000_001, 2_999_990], Some(&cur), 300);
        assert_eq!(style_ids(&st.records[0]).len(), 4);
        assert_eq!(st.records[0].style_from, Some(282));
        assert_eq!(st.records[0].at, 300);

        // 這次讀不到髮型臉型：紀錄與記下來的髮型臉型都不動
        scan_styles(&mut st, 284, &[2_000_000, 2_000_001, 2_999_990], None, 400);
        assert_eq!(style_ids(&st.records[0]).len(), 4);
        assert_eq!(st.snap.as_ref().unwrap().hairs.as_ref().unwrap().len(), 53);

        // 大改版 v285：新的一筆只有這次新增的，髮型臉型是和 v284 比的（不用另外說明）
        cur.push((82_001, false));
        scan_styles(&mut st, 285, &[2_000_000, 2_000_001, 2_999_990, 2_999_995], Some(&cur), 500);
        let r = &st.records[0];
        assert_eq!((r.from, r.to), (284, 285));
        assert_eq!(style_ids(r), vec![(82_001, avatar::FACE_DIR)]);
        assert_eq!(r.style_from, None);
        assert_eq!(r.items.len(), 2);
    }

    #[test]
    fn first_use_compares_styles_with_builtin() {
        // 第一次使用就已經是 v284：道具和髮型臉型都和內建的 v282 比，同一筆 v282 → v284
        let (mut cur, new) = fresh_styles();
        cur.extend_from_slice(&new);
        let mut st = Store::default();
        scan_styles(&mut st, 284, &[2_000_000, 2_999_996], Some(&cur), 10);
        let r = &st.records[0];
        assert_eq!((r.from, r.to), (282, 284));
        assert_eq!(style_ids(r).len(), 3);
        assert_eq!(r.style_from, None);
        // 髮型、臉型排在最前面（編號小）
        assert_eq!(style_kind(&r.items[0].folder), 1);
    }

    #[test]
    fn styles_start_with_this_version_when_not_newer_than_builtin() {
        // 遊戲還是 v282：沒有東西可以比，先記下來；之後多的才列
        let (mut cur, new) = fresh_styles();
        let mut st = Store::default();
        scan_styles(&mut st, 282, &[2_000_000], Some(&cur), 1);
        assert!(st.records.is_empty());
        assert_eq!(st.snap.as_ref().unwrap().hairs.as_ref().unwrap().len(), 50);
        cur.push(new[0]);
        scan_styles(&mut st, 282, &[2_000_000], Some(&cur), 2);
        assert_eq!(st.records.len(), 1);
        assert_eq!(style_ids(&st.records[0]), vec![(72_000, avatar::HAIR_DIR)]);
        assert_eq!(st.records[0].style_from, None);
    }

    #[test]
    fn same_number_hair_and_face_are_both_kept() {
        // 髮型和臉型用到同一個編號時，兩個都要列
        let (mut cur, _) = fresh_styles();
        let mut st = Store::default();
        scan_styles(&mut st, 284, &[2_000_000], Some(&cur), 1);
        cur.push((90_000, true));
        cur.push((90_000, false));
        scan_styles(&mut st, 284, &[2_000_000], Some(&cur), 2);
        assert_eq!(style_ids(&st.records[0]), vec![(90_000, avatar::HAIR_DIR), (90_000, avatar::FACE_DIR)]);
        // 再讀一次不會重複
        scan_styles(&mut st, 284, &[2_000_000], Some(&cur), 3);
        assert_eq!(style_ids(&st.records[0]).len(), 2);
    }

    #[test]
    fn signature_sees_name_and_data_files() {
        let root = std::env::temp_dir().join(format!("itemup-sig-{}-{}", std::process::id(), now_ms()));
        let data = root.join("Data");
        for d in ["String", "Item/Consume", "Character/Cap", "Character/Hair", "Map"] {
            std::fs::create_dir_all(data.join(d)).unwrap();
        }
        std::fs::write(data.join("String/String_000.wz"), b"a").unwrap();
        std::fs::write(data.join("Item/Consume/Consume_000.wz"), b"b").unwrap();
        std::fs::write(data.join("Character/Cap/Cap_000.wz"), b"c").unwrap();
        let s1 = signature(&root);
        assert!(s1.starts_with("3:"), "{s1}");
        // 只有資料檔變大（小更新只加資料）
        std::fs::write(data.join("Item/Consume/Consume_000.wz"), b"bb").unwrap();
        let s2 = signature(&root);
        assert_ne!(s1, s2);
        // 裝備多一個檔案
        std::fs::write(data.join("Character/Cap/Cap_001.wz"), b"d").unwrap();
        let s3 = signature(&root);
        assert_ne!(s2, s3);
        // 髮型多一個檔案也算
        std::fs::write(data.join("Character/Hair/Hair_000.wz"), b"h").unwrap();
        let s4 = signature(&root);
        assert_ne!(s3, s4);
        let s3 = s4;
        // 不相關的資料夾（地圖）不算
        std::fs::write(data.join("Map/Map_000.wz"), b"e").unwrap();
        assert_eq!(signature(&root), s3);
        let _ = std::fs::remove_dir_all(&root);
        assert_eq!(signature(&root), "");
    }

    #[test]
    fn finds_new_items() {
        let items = vec![(1, "Item/Etc", "a".to_string()), (3, "Item/Etc", "c".to_string()), (2, "Item/Etc", "b".to_string()), (3, "Item/Etc", "c".to_string())];
        let new = added(&[1], &items);
        assert_eq!(new.iter().map(|x| x.id).collect::<Vec<_>>(), vec![2, 3]);
    }
}
