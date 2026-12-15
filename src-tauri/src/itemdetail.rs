//! 更新道具：點道具看到的詳細數值（和拆檔工具看到的一樣是從遊戲資料讀的）。
//!
//! - 屬性：只能擁有一個、不能交換、只能在同帳號的角色之間移動…（info 裡的旗標）
//! - 數值：裝備的要求等級／職業／能力、能力值、可升級次數、套裝；道具的要求等級、最多可疊、賣給商店的價格…
//! - 商城售價：Etc/Commodity.img 裡這個道具的每一種賣法（幾個、多少點數、期限幾天）
//! - 遊戲資料裡的全部數值：info、spec 和商城資料原樣列出（上面沒整理到的也看得到）
//!
//! 商城資料很大（好幾萬筆）：第一次用時整個掃一次，只記下「道具編號 → 在檔案裡的位置」，
//! 要看哪個道具再到那個位置讀那幾筆；不會一直開著遊戲檔（遊戲更新不會被擋）。

use crate::avatar;
use crate::wz::{self, Node};
use serde::Serialize;
use std::collections::HashMap;
use std::path::Path;
use std::sync::Mutex;
use std::time::UNIX_EPOCH;

#[derive(Serialize, Default, Debug)]
pub struct ItemDetail {
    /// 商城道具（info/cash）
    pub cash: bool,
    /// 屬性（遊戲裡橘色那一行）
    pub attrs: Vec<String>,
    /// 整理好的數值（名稱, 值）
    pub stats: Vec<(String, String)>,
    /// 商城售價
    pub shop: Vec<Price>,
    /// 商城售價讀不到時的原因（空的 = 讀得到；這個道具沒在賣時 shop 是空的、這裡也是空的）
    pub shop_err: String,
    /// 遊戲資料裡的全部數值
    pub raw: Vec<RawGroup>,
}

#[derive(Serialize, Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub struct Price {
    /// 一次買幾個
    pub count: i64,
    /// 多少點數
    pub price: i64,
    /// 期限幾天（0 = 永久）
    pub period: i64,
}

#[derive(Serialize, Debug, Default)]
pub struct RawGroup {
    pub title: String,
    /// （路徑, 值, 中文說明）
    pub rows: Vec<(String, String, String)>,
    /// 太多沒列出來的筆數
    pub more: usize,
}

/// 一組最多列幾筆（有些裝備的 info 裡有很大的表）
const RAW_MAX: usize = 400;

/* ---------------- 名稱對照 ---------------- */

/// 屬性旗標（值不是 0 才算）
const FLAGS: &[(&str, &str)] = &[
    ("quest", "任務道具"),
    ("pquest", "組隊任務道具"),
    ("only", "只能擁有一個"),
    ("onlyEquip", "只能裝備一個"),
    ("tradeBlock", "不能交換"),
    ("equipTradeBlock", "裝備後不能交換"),
    ("accountSharable", "只能在同帳號的角色之間移動"),
    ("accountSharableAfterExchange", "可以交換 1 次（交換後只能在同帳號的角色之間移動）"),
    ("sharableOnce", "可以在同帳號的角色之間移動 1 次"),
    ("notSale", "不能賣給商店"),
    ("timeLimited", "有使用期限"),
    ("notExtend", "不能延長期限"),
    ("expireOnLogout", "登出後消失"),
    ("noPotential", "不能設定潛能"),
    ("fixedPotential", "潛能不能重設"),
    ("cash", "商城道具"),
];

/// 要求（裝備）：資料裡的名稱, 顯示名稱
const REQS: &[(&str, &str)] = &[("reqSTR", "要求 STR"), ("reqDEX", "要求 DEX"), ("reqINT", "要求 INT"), ("reqLUK", "要求 LUK"), ("reqPOP", "要求名聲")];

/// 能力值：資料裡的名稱, 顯示名稱, 單位
const STATS: &[(&str, &str, &str)] = &[
    ("incSTR", "STR", ""),
    ("incDEX", "DEX", ""),
    ("incINT", "INT", ""),
    ("incLUK", "LUK", ""),
    ("incSTRr", "STR", "%"),
    ("incDEXr", "DEX", "%"),
    ("incINTr", "INT", "%"),
    ("incLUKr", "LUK", "%"),
    ("incAllStat", "全屬性", ""),
    ("incMHP", "最大 HP", ""),
    ("incMHPr", "最大 HP", "%"),
    ("incMMP", "最大 MP", ""),
    ("incMMPr", "最大 MP", "%"),
    ("incPAD", "攻擊力", ""),
    ("incPADr", "攻擊力", "%"),
    ("incMAD", "魔法攻擊力", ""),
    ("incMADr", "魔法攻擊力", "%"),
    ("incPDD", "防禦力", ""),
    ("incMDD", "魔法防禦力", ""),
    ("incACC", "命中", ""),
    ("incEVA", "迴避", ""),
    ("incSpeed", "移動速度", ""),
    ("incJump", "跳躍力", ""),
    ("bdR", "BOSS 傷害", "%"),
    ("incBDR", "BOSS 傷害", "%"),
    ("imdR", "無視防禦", "%"),
    ("incIMDR", "無視防禦", "%"),
    ("damR", "總傷害", "%"),
    ("incDAMr", "總傷害", "%"),
    ("nbdR", "一般怪物傷害", "%"),
    ("incCr", "爆擊率", "%"),
    ("incCRT", "爆擊率", "%"),
    ("incCDr", "爆擊傷害", "%"),
    ("incCRD", "爆擊傷害", "%"),
    ("incARC", "ARC", ""),
    ("incAUT", "AUT", ""),
];

/// 全部數值裡其他常見名稱的中文說明
const HINTS: &[(&str, &str)] = &[
    ("reqLevel", "要求等級"),
    ("reqJob", "要求職業"),
    ("attackSpeed", "攻擊速度"),
    ("tuc", "可升級次數"),
    ("setItemID", "套裝編號"),
    ("price", "賣給商店的價格"),
    ("unitPrice", "單價"),
    ("slotMax", "最多可疊"),
    ("life", "期限（天）"),
    ("limitedLife", "期限（秒）"),
    ("durability", "耐久度"),
    ("tradeAvailable", "可用剪刀交換"),
    ("islot", "裝備欄位"),
    ("vslot", "畫面欄位"),
    ("lv", "道具等級"),
    ("time", "持續時間"),
    ("hp", "恢復 HP"),
    ("mp", "恢復 MP"),
    ("hpR", "恢復 HP（%）"),
    ("mpR", "恢復 MP（%）"),
    ("pad", "攻擊力"),
    ("mad", "魔法攻擊力"),
    ("pdd", "防禦力"),
    ("speed", "移動速度"),
    ("jump", "跳躍力"),
    ("SN", "商品編號"),
    ("ItemId", "道具編號"),
    ("Count", "數量"),
    ("Price", "價格（點數）"),
    ("Period", "期限（天）"),
    ("OnSale", "上架中"),
    ("Gender", "性別限制"),
    ("Priority", "排序"),
];

fn hint(key: &str) -> &'static str {
    let last = key.rsplit('/').next().unwrap_or(key);
    if let Some((_, h)) = HINTS.iter().find(|(k, _)| *k == last) {
        return h;
    }
    if let Some((_, h)) = FLAGS.iter().find(|(k, _)| *k == last) {
        return h;
    }
    if let Some((_, h)) = REQS.iter().find(|(k, _)| *k == last) {
        return h;
    }
    STATS.iter().find(|(k, _, _)| *k == last).map(|(_, h, _)| *h).unwrap_or("")
}

/// 1234567 → 1,234,567
pub(crate) fn num(v: i64) -> String {
    let s = v.unsigned_abs().to_string();
    let mut out = String::new();
    for (i, ch) in s.chars().enumerate() {
        if i > 0 && (s.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(ch);
    }
    if v < 0 {
        format!("-{out}")
    } else {
        out
    }
}

fn signed(v: i64, unit: &str) -> String {
    format!("{}{}{unit}", if v > 0 { "+" } else { "" }, num(v))
}

/// 要求職業（位元：1 劍士、2 法師、4 弓箭手、8 盜賊、16 海盜；-1 初心者）。0 = 全職業，不顯示
pub(crate) fn job_text(v: i64) -> Option<String> {
    match v {
        0 => None,
        -1 => Some("初心者".into()),
        v if v > 0 => {
            let names: Vec<&str> = [(1, "劍士"), (2, "法師"), (4, "弓箭手"), (8, "盜賊"), (16, "海盜")]
                .iter()
                .filter(|(b, _)| v & b != 0)
                .map(|(_, n)| *n)
                .collect();
            if names.is_empty() {
                Some(v.to_string())
            } else {
                Some(names.join("、"))
            }
        }
        v => Some(v.to_string()),
    }
}

fn speed_text(v: i64) -> String {
    let name = match v {
        0..=3 => "非常快",
        4 | 5 => "快",
        6 => "普通",
        7 | 8 => "慢",
        _ => "非常慢",
    };
    format!("{name}（{v}）")
}

/* ---------------- 整理 ---------------- */

fn int(n: Option<&Node>) -> Option<i64> {
    n.and_then(|v| v.as_int())
}

/// 值的文字（全部數值用）；圖片、連結等不是數值的回傳 None
fn value_text(n: &Node) -> Option<String> {
    match n {
        Node::Int(v) => Some(v.to_string()),
        Node::Float(f) => Some(format!("{f}")),
        Node::Str(s) => Some(s.clone()),
        Node::Vec(x, y) => Some(format!("({x}, {y})")),
        _ => None,
    }
}

/// 把一個節點底下的數值攤平成（路徑, 值）
fn flatten(prefix: &str, n: &Node, out: &mut RawGroup) {
    for (k, v) in n.children() {
        let path = if prefix.is_empty() { k.clone() } else { format!("{prefix}/{k}") };
        match v {
            Node::Props(_) => flatten(&path, v, out),
            // 圖示等圖片不列；圖片底下的數值（例如 origin）也不列
            Node::Canvas(..) | Node::Uol(_) | Node::Other | Node::Null => {}
            _ => {
                if let Some(t) = value_text(v) {
                    if out.rows.len() < RAW_MAX {
                        let h = hint(&path).to_string();
                        out.rows.push((path, t, h));
                    } else {
                        out.more += 1;
                    }
                }
            }
        }
    }
}

/// 整理道具資料：equip = 裝備（Character 底下）；set_name = 套裝名稱
pub(crate) fn build(equip: bool, info: Option<&Node>, spec: Option<&Node>, set_name: Option<String>) -> ItemDetail {
    let mut d = ItemDetail::default();
    let empty = Node::Props(Vec::new());
    let info_n = info.unwrap_or(&empty);
    let get = |k: &str| int(info_n.get(k));

    d.cash = get("cash").is_some_and(|v| v != 0);
    // 屬性
    for (k, text) in FLAGS {
        if get(k).is_some_and(|v| v != 0) {
            d.attrs.push(text.to_string());
        }
    }
    match get("tradeAvailable") {
        Some(1) => d.attrs.push("用宿命剪刀可以交換 1 次".into()),
        Some(2) => d.attrs.push("用白金宿命剪刀可以交換 1 次".into()),
        _ => {}
    }

    // 要求
    if let Some(v) = get("reqLevel").filter(|v| *v > 0) {
        d.stats.push(("要求等級".into(), num(v)));
    }
    if equip {
        if let Some(t) = get("reqJob").and_then(job_text) {
            d.stats.push(("要求職業".into(), t));
        }
        for (k, name) in REQS {
            if let Some(v) = get(k).filter(|v| *v > 0) {
                d.stats.push((name.to_string(), num(v)));
            }
        }
        if let Some(v) = get("attackSpeed") {
            d.stats.push(("攻擊速度".into(), speed_text(v)));
        }
        // 能力值
        for (k, name, unit) in STATS {
            if let Some(v) = get(k).filter(|v| *v != 0) {
                // 同一個能力有兩種名稱（例如 bdR、incBDR）時只列一次
                let text = signed(v, unit);
                if !d.stats.iter().any(|(n, t)| n == name && *t == text) {
                    d.stats.push((name.to_string(), text));
                }
            }
        }
        if let Some(v) = get("tuc").filter(|v| *v > 0) {
            d.stats.push(("可升級次數".into(), format!("{} 次", num(v))));
        }
        if let Some(v) = get("durability").filter(|v| *v > 0) {
            d.stats.push(("耐久度".into(), num(v)));
        }
        if let Some(id) = get("setItemID").filter(|v| *v > 0) {
            d.stats.push(("套裝".into(), set_name.unwrap_or_else(|| format!("編號 {id}"))));
        }
    } else {
        if let Some(v) = get("slotMax").filter(|v| *v > 1) {
            d.stats.push(("最多可疊".into(), format!("{} 個", num(v))));
        }
        if let Some(v) = get("life").filter(|v| *v > 0) {
            d.stats.push(("期限".into(), format!("{} 天", num(v))));
        }
    }
    if let Some(v) = get("price").filter(|v| *v > 0) {
        d.stats.push(("賣給商店".into(), format!("{} 楓幣", num(v))));
    }

    // 全部數值
    for (title, n) in [("info", info), ("spec", spec)] {
        if let Some(n) = n {
            let mut g = RawGroup { title: title.into(), ..Default::default() };
            flatten("", n, &mut g);
            if !g.rows.is_empty() || g.more > 0 {
                d.raw.push(g);
            }
        }
    }
    d
}

/// 商城的一筆商品 → 售價（價格是 0 或 1 的是活動、組合包裡的，不算）
pub(crate) fn price_of(n: &Node) -> Option<Price> {
    let price = int(n.get("Price"))?;
    if price <= 1 {
        return None;
    }
    let count = int(n.get("Count")).filter(|c| *c > 0).unwrap_or(1);
    let period = int(n.get("Period")).filter(|p| *p > 0).unwrap_or(0);
    Some(Price { count, price, period })
}

/// 這個道具的所有商品 → 不重複的售價（少的在前）＋全部數值
pub(crate) fn shop_of(entries: &[Node]) -> (Vec<Price>, RawGroup) {
    let mut prices: Vec<Price> = entries.iter().filter_map(price_of).collect();
    prices.sort();
    prices.dedup();
    let mut g = RawGroup { title: "商城（Etc/Commodity.img）".into(), ..Default::default() };
    for e in entries {
        let sn = int(e.get("SN")).map(|v| v.to_string()).unwrap_or_else(|| "?".into());
        flatten(&format!("SN {sn}"), e, &mut g);
    }
    (prices, g)
}

/* ---------------- 讀遊戲資料 ---------------- */

/// 道具的 info 與 spec
fn item_nodes(data: &mut wz::Data, folder: &str, id: u32) -> Result<(Option<Node>, Option<Node>), String> {
    if folder.starts_with("Character/") {
        return Ok((data.img_child(folder, &format!("{id:08}.img"), "info")?, None));
    }
    if folder == "Item/Pet" {
        return Ok((data.img_child(folder, &format!("{id}.img"), "info")?, None));
    }
    if !folder.starts_with("Item/") {
        return Err("不支援這種道具".into());
    }
    let root = data.img(folder, &format!("{:04}.img", id / 10_000))?;
    let key = format!("{id:08}");
    if avatar::resolve(&root, &key, 0).is_none() {
        return Err("遊戲資料裡找不到這個道具".into());
    }
    let get = |k: &str| avatar::resolve(&root, &format!("{key}/{k}"), 0).cloned();
    Ok((get("info"), get("spec")))
}

/// 套裝名稱（Etc/SetItemInfo.img）
fn set_name(data: &mut wz::Data, id: i64) -> Option<String> {
    let n = data.img_child("Etc", "SetItemInfo.img", &id.to_string()).ok()??;
    n.get("setItemName").and_then(|v| v.as_str()).map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
}

/// 商城資料的索引：道具編號 → 每一筆商品在檔案裡的位置
struct CommIndex {
    sig: String,
    /// 建索引時用的那一份遊戲檔（程式放開遊戲檔再重新開之後是另一份，重新建）
    pkg: usize,
    file: usize,
    off: usize,
    by_item: HashMap<u32, Vec<usize>>,
}

static COMM: Mutex<Option<CommIndex>> = Mutex::new(None);

/// Etc 資料夾的簽章（檔名、大小、修改時間）：遊戲更新後重新建索引
fn etc_sig(root: &Path) -> String {
    let dir = root.join("Etc");
    let Ok(rd) = std::fs::read_dir(&dir) else { return String::new() };
    let mut parts: Vec<String> = rd
        .flatten()
        .filter_map(|e| {
            let name = e.file_name().to_string_lossy().into_owned();
            if !(name.ends_with(".wz") || name.ends_with(".ini")) {
                return None;
            }
            let m = e.metadata().ok()?;
            let t = m.modified().ok().and_then(|t| t.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_secs()).unwrap_or(0);
            Some(format!("{name}:{}:{t}", m.len()))
        })
        .collect();
    if parts.is_empty() {
        return String::new();
    }
    parts.sort();
    format!("{}|{}", dir.display(), parts.join(","))
}

/// 這個道具在商城的每一筆商品
fn commodities(root: &Path, pkg: &std::sync::Arc<wz::Package>, id: u32) -> Result<Vec<Node>, String> {
    let (fi, off) = *pkg.imgs.get("Commodity.img").ok_or("遊戲資料裡找不到商城資料")?;
    let file = pkg.files.get(fi).ok_or("遊戲資料裡找不到商城資料")?;
    let sig = etc_sig(root);
    let pkg_id = std::sync::Arc::as_ptr(pkg) as usize;
    let mut guard = COMM.lock().unwrap_or_else(|e| e.into_inner());
    let fresh = guard.as_ref().is_some_and(|c| !sig.is_empty() && c.sig == sig && c.pkg == pkg_id && c.file == fi && c.off == off);
    if !fresh {
        *guard = None;
        let mut by_item: HashMap<u32, Vec<usize>> = HashMap::new();
        wz::each_img_child(file, off, |_, pos, n| {
            if let Some(item) = int(n.get("ItemId")).filter(|v| *v > 0 && *v <= u32::MAX as i64) {
                by_item.entry(item as u32).or_default().push(pos);
            }
        })?;
        crate::dlog!("[itemdetail] 商城資料：{} 種道具", by_item.len());
        *guard = Some(CommIndex { sig, pkg: pkg_id, file: fi, off, by_item });
    }
    let idx = guard.as_ref().ok_or("商城資料讀取失敗")?;
    let mut out = Vec::new();
    for pos in idx.by_item.get(&id).map(|v| v.as_slice()).unwrap_or(&[]) {
        out.push(wz::parse_at(file, off, *pos)?);
    }
    Ok(out)
}

/// 道具的詳細數值
#[tauri::command]
pub async fn item_detail(game_dir: Option<String>, folder: String, id: u32) -> Result<ItemDetail, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let equip = folder.starts_with("Character/");
        let (info, spec, set, root, etc) = avatar::with_data(game_dir.as_deref(), |data| {
            let (info, spec) = item_nodes(data, &folder, id)?;
            let set = int(info.as_ref().and_then(|i| i.get("setItemID"))).filter(|v| *v > 0).and_then(|s| set_name(data, s));
            let etc = data.package("Etc");
            Ok((info, spec, set, data.root.clone(), etc))
        })?;
        let mut d = build(equip, info.as_ref(), spec.as_ref(), set);
        // 商城售價：開著的遊戲檔（etc）只在這裡用，用完就放開
        match etc.and_then(|pkg| commodities(&root, &pkg, id)) {
            Ok(entries) => {
                if !entries.is_empty() {
                    let (prices, g) = shop_of(&entries);
                    d.shop = prices;
                    d.raw.push(g);
                }
            }
            Err(e) => d.shop_err = e,
        }
        Ok(d)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn props(v: Vec<(&str, Node)>) -> Node {
        Node::Props(v.into_iter().map(|(k, n)| (k.to_string(), n)).collect())
    }

    #[test]
    fn numbers_and_jobs() {
        assert_eq!(num(0), "0");
        assert_eq!(num(180), "180");
        assert_eq!(num(1800), "1,800");
        assert_eq!(num(1234567), "1,234,567");
        assert_eq!(num(-25000), "-25,000");
        assert_eq!(signed(5, ""), "+5");
        assert_eq!(signed(30, "%"), "+30%");
        assert_eq!(signed(-2, ""), "-2");
        assert_eq!(job_text(0), None);
        assert_eq!(job_text(-1).as_deref(), Some("初心者"));
        assert_eq!(job_text(1).as_deref(), Some("劍士"));
        assert_eq!(job_text(2 | 16).as_deref(), Some("法師、海盜"));
        assert_eq!(job_text(64).as_deref(), Some("64"));
    }

    #[test]
    fn equipment_stats() {
        let info = props(vec![
            ("icon", Node::Other),
            ("reqLevel", Node::Int(160)),
            ("reqJob", Node::Int(8)),
            ("reqLUK", Node::Int(500)),
            ("reqSTR", Node::Int(0)),
            ("incLUK", Node::Int(40)),
            ("incDEX", Node::Int(40)),
            ("incPAD", Node::Int(3)),
            ("bdR", Node::Int(30)),
            ("incBDR", Node::Int(30)),
            ("imdR", Node::Int(10)),
            ("tuc", Node::Int(8)),
            ("setItemID", Node::Int(593)),
            ("only", Node::Int(1)),
            ("tradeBlock", Node::Int(1)),
            ("cash", Node::Int(0)),
            ("price", Node::Int(1)),
            ("level", props(vec![("info", props(vec![("1", props(vec![("exp", Node::Int(50))]))]))])),
        ]);
        let d = build(true, Some(&info), None, Some("神秘冥界幽靈套組".into()));
        assert_eq!(d.attrs, vec!["只能擁有一個", "不能交換"]);
        assert!(!d.cash);
        let s: Vec<(&str, &str)> = d.stats.iter().map(|(a, b)| (a.as_str(), b.as_str())).collect();
        assert_eq!(
            s,
            vec![
                ("要求等級", "160"),
                ("要求職業", "盜賊"),
                ("要求 LUK", "500"),
                ("DEX", "+40"),
                ("LUK", "+40"),
                ("攻擊力", "+3"),
                ("BOSS 傷害", "+30%"),
                ("無視防禦", "+10%"),
                ("可升級次數", "8 次"),
                ("套裝", "神秘冥界幽靈套組"),
                ("賣給商店", "1 楓幣"),
            ]
        );
        // 全部數值：圖示不列，巢狀的攤平
        let raw = &d.raw[0];
        assert_eq!(raw.title, "info");
        assert!(raw.rows.iter().all(|(k, _, _)| k != "icon"));
        assert!(raw.rows.iter().any(|(k, v, _)| k == "level/info/1/exp" && v == "50"));
        assert!(raw.rows.iter().any(|(k, v, h)| k == "reqLevel" && v == "160" && h == "要求等級"));
    }

    #[test]
    fn cash_item_and_prices() {
        // 截圖裡的「夢境收藏」：1 個 180 點數、10 個 1800 點數
        let info = props(vec![("cash", Node::Int(1)), ("slotMax", Node::Int(100)), ("tradeBlock", Node::Int(0))]);
        let spec = props(vec![("time", Node::Int(1800000))]);
        let d = build(false, Some(&info), Some(&spec), None);
        assert_eq!(d.attrs, vec!["商城道具"]);
        assert!(d.cash);
        assert_eq!(d.stats, vec![("最多可疊".to_string(), "100 個".to_string())]);
        assert_eq!(d.raw.iter().map(|g| g.title.as_str()).collect::<Vec<_>>(), vec!["info", "spec"]);
        let e = |sn: i64, count: i64, price: i64, period: i64| {
            props(vec![
                ("SN", Node::Int(sn)),
                ("ItemId", Node::Int(5060107)),
                ("Count", Node::Int(count)),
                ("Price", Node::Int(price)),
                ("Period", Node::Int(period)),
                ("OnSale", Node::Int(1)),
            ])
        };
        let entries = vec![e(2, 10, 1800, 0), e(1, 1, 180, 0), e(3, 1, 180, 0), e(4, 1, 0, 0), e(5, 1, 1, 0), e(6, 1, 50, 7)];
        let (prices, g) = shop_of(&entries);
        assert_eq!(
            prices,
            vec![Price { count: 1, price: 50, period: 7 }, Price { count: 1, price: 180, period: 0 }, Price { count: 10, price: 1800, period: 0 }]
        );
        assert!(g.rows.iter().any(|(k, v, h)| k == "SN 2/Price" && v == "1800" && h == "價格（點數）"));
    }

    #[test]
    fn raw_rows_are_capped() {
        let big = Node::Props((0..RAW_MAX + 25).map(|i| (format!("k{i}"), Node::Int(i as i64))).collect());
        let d = build(false, Some(&big), None, None);
        assert_eq!(d.raw[0].rows.len(), RAW_MAX);
        assert_eq!(d.raw[0].more, 25);
    }
}
