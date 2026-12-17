//! 自動更新：讀取 GitHub 的 v1.0.0 發行版本（版本號固定 1.0.0，以編譯編號／commit 分新舊），
//! 有新版就下載 MAOBOO.zip、替換執行檔並重新開啟。

use serde::{Deserialize, Serialize};
use std::io::Read;
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};
use std::time::Duration;
use tauri::{AppHandle, Emitter};

const REPO: &str = "MAOBOO2240/toolbox";

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(default)]
pub struct UpdCfg {
    /// 舊版手動填的權杖（內建權杖不存在時才用）
    pub token: String,
}

impl Default for UpdCfg {
    fn default() -> Self {
        Self { token: String::new() }
    }
}

struct Inner {
    cfg: UpdCfg,
    path: PathBuf,
}
static INNER: OnceLock<Mutex<Inner>> = OnceLock::new();

fn inner() -> std::sync::MutexGuard<'static, Inner> {
    INNER.get().expect("update 尚未初始化").lock().unwrap_or_else(|e| e.into_inner())
}

// 編譯時由 build.rs 產生：K_SEED、K_LEN、K_A、K_B
include!(concat!(env!("OUT_DIR"), "/update_token.rs"));

/// 還原內建的權杖（沒有內建時是空字串；倉庫公開後已不再使用，留著給測試）
#[allow(dead_code)]
#[inline(never)]
fn builtin() -> String {
    let mut enc = vec![0u8; K_LEN];
    for (j, b) in K_A.iter().rev().enumerate() {
        enc[j * 2] = *b;
    }
    for (j, b) in K_B.iter().rev().enumerate() {
        enc[j * 2 + 1] = *b;
    }
    let mut x = K_SEED;
    let mut out = Vec::with_capacity(K_LEN);
    for (i, b) in enc.iter().enumerate() {
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        let k = (x >> ((i % 7) * 8)) as u8;
        out.push(b ^ k ^ (i as u8).wrapping_mul(0x5B));
    }
    String::from_utf8(out).unwrap_or_default()
}

/// 這個執行檔是用哪個 commit 編譯的（GitHub Actions 編譯時才有）
pub fn current() -> &'static str {
    option_env!("GITHUB_SHA").unwrap_or("")
}

pub fn init(path: PathBuf) {
    let cfg = std::fs::read_to_string(&path).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default();
    let _ = INNER.set(Mutex::new(Inner { cfg, path }));
    cleanup();
}

/// 更新後留下的舊執行檔，下次開啟時刪掉
fn cleanup() {
    if let Ok(exe) = std::env::current_exe() {
        let _ = std::fs::remove_file(old_path(&exe));
        if let Some(dir) = exe.parent() {
            let _ = std::fs::remove_file(dir.join("MAOBOO.update.exe"));
        }
    }
}

fn old_path(exe: &std::path::Path) -> PathBuf {
    let stem = exe.file_stem().and_then(|s| s.to_str()).unwrap_or("MAOBOO");
    exe.with_file_name(format!("{stem}.old.exe"))
}

/// GitHub 倉庫網址（關於頁的連結）
pub const REPO_URL: &str = "https://github.com/MAOBOO2240/toolbox";

#[derive(Serialize)]
pub struct UpdInfo {
    pub current: String,
    pub run: String,
    pub token_set: bool,
    /// 版本號（tauri.conf.json / Cargo.toml 的 version）
    pub version: String,
    pub repo_url: String,
}

#[tauri::command]
pub fn update_info() -> UpdInfo {
    UpdInfo {
        current: current().chars().take(7).collect(),
        run: option_env!("GITHUB_RUN_NUMBER").unwrap_or("").to_string(),
        token_set: true,
        version: env!("CARGO_PKG_VERSION").to_string(),
        repo_url: REPO_URL.to_string(),
    }
}

/// 用瀏覽器開 GitHub 倉庫頁
#[tauri::command]
pub fn open_repo() -> Result<(), String> {
    crate::winsys::open(REPO_URL)
}

fn token() -> Result<String, String> {
    // 倉庫是公開的，不用權杖（私人倉庫時代留下的舊權杖已經失效，帶上反而會被拒）
    Ok(String::new())
}

fn github(url: &str, token: &str, accept: &str) -> Result<ureq::Response, String> {
    let mut req = ureq::get(url);
    if !token.trim().is_empty() {
        req = req.set("Authorization", &format!("Bearer {token}"));
    }
    req.set("Accept", accept)
        .set("User-Agent", "MAOBOO-updater")
        .set("X-GitHub-Api-Version", "2022-11-28")
        .timeout(Duration::from_secs(60))
        .call()
        .map_err(|e| match e {
            ureq::Error::Status(401, _) => "更新權限已失效（權杖過期）".to_string(),
            ureq::Error::Status(403, r) | ureq::Error::Status(429, r) => {
                // 沒帶權杖時 GitHub 每小時每個 IP 只給 60 次；把剩餘次數與重設時間一起告訴使用者
                let reset = r
                    .header("x-ratelimit-reset")
                    .and_then(|v| v.parse::<u64>().ok())
                    .and_then(|t| {
                        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).ok()?.as_secs();
                        Some(t.saturating_sub(now) / 60 + 1)
                    });
                let remaining = r.header("x-ratelimit-remaining").map(str::to_string);
                let msg: String = r.into_json::<serde_json::Value>().ok().and_then(|v| v["message"].as_str().map(str::to_string)).unwrap_or_default();
                if remaining.as_deref() == Some("0") || msg.to_lowercase().contains("rate limit") {
                    format!("GitHub 暫時限制查詢次數，請 {} 分鐘後再試", reset.unwrap_or(60))
                } else {
                    format!("GitHub 拒絕了這次查詢：{}", if msg.is_empty() { "403".into() } else { msg })
                }
            }
            ureq::Error::Status(404, _) => "找不到發行版本".to_string(),
            ureq::Error::Status(c, _) => format!("GitHub 回應錯誤 {c}"),
            e => format!("連線失敗：{e}"),
        })
}

fn release(token: &str) -> Result<serde_json::Value, String> {
    github(&format!("https://api.github.com/repos/{REPO}/releases/tags/v1.0.0"), token, "application/vnd.github+json")?
        .into_json::<serde_json::Value>()
        .map_err(|e| e.to_string())
}

#[derive(Serialize)]
pub struct Check {
    pub has_update: bool,
    pub current: String,
    pub latest: String,
    pub published: String,
}

fn check_blocking() -> Result<Check, String> {
    let t = token()?;
    let rel = release(&t)?;
    let latest = rel["target_commitish"].as_str().unwrap_or("").to_string();
    let cur = current();
    // 同一個 commit 也可能重新編譯（例如換了 API 金鑰後手動再跑一次）：比編譯編號
    let latest_run = run_of(rel["name"].as_str().unwrap_or(""));
    let cur_run: u64 = option_env!("GITHUB_RUN_NUMBER").and_then(|r| r.parse().ok()).unwrap_or(0);
    // 自己在電腦上編譯的版本（沒有 commit）不更新
    let has_update = !cur.is_empty() && !latest.is_empty() && (latest != cur || (cur_run > 0 && latest_run > cur_run));
    Ok(Check {
        has_update,
        current: cur.chars().take(7).collect(),
        latest: latest.chars().take(7).collect(),
        published: rel["published_at"].as_str().unwrap_or("").to_string(),
    })
}

/// 發行版本名稱裡的編譯編號：「工具箱 v1.0.0（編譯 #171）」→ 171；沒有就 0
fn run_of(name: &str) -> u64 {
    name.split('#').nth(1).map(|t| t.chars().take_while(|c| c.is_ascii_digit()).collect::<String>()).and_then(|d| d.parse().ok()).unwrap_or(0)
}

#[tauri::command]
pub async fn update_check() -> Result<Check, String> {
    tauri::async_runtime::spawn_blocking(check_blocking).await.map_err(|e| e.to_string())?
}

/// 發行版本裡的 MAOBOO.sha256（GitHub 編譯時算好的新版本雜湊值）；舊的發行版本沒有這個檔案時不驗證
fn expected_hash(rel: &serde_json::Value, token: &str) -> Result<Option<String>, String> {
    let Some(asset) = rel["assets"].as_array().and_then(|a| a.iter().find(|x| x["name"].as_str() == Some("MAOBOO.sha256"))) else {
        return Ok(None);
    };
    let url = asset["url"].as_str().ok_or("下載網址錯誤")?;
    let mut text = String::new();
    github(url, token, "application/octet-stream")?
        .into_reader()
        .take(4096)
        .read_to_string(&mut text)
        .map_err(|e| format!("下載失敗：{e}"))?;
    parse_hash(&text).map(Some).ok_or_else(|| "新版本的驗證資料格式不對，已取消更新".into())
}

/// 「雜湊值  檔名」格式的第一個欄位（64 個十六進位字元）
fn parse_hash(text: &str) -> Option<String> {
    let h = text.trim_start_matches('\u{feff}').split_whitespace().next()?.to_ascii_lowercase();
    (h.len() == 64 && h.chars().all(|c| c.is_ascii_hexdigit())).then_some(h)
}

/* ---------------- 下載新版本 ---------------- */

/// 下載最多重試幾次（每次都從上次斷掉的地方接著下載）
const DL_TRIES: usize = 4;
/// 新版本的壓縮檔最大多少（防止異常的回應把記憶體吃光）
const DL_MAX: usize = 200 * 1024 * 1024;
/// 連不上的時限
const DL_CONNECT: Duration = Duration::from_secs(20);
/// 下載中途多久完全沒有收到資料才算斷線。
/// 注意這不是整個下載的時限：以前整個下載限 60 秒，網路慢一點（或檔案變大）就一定下載不完
const DL_STALL: Duration = Duration::from_secs(30);

/// 一次下載的回應：from = 這次是從第幾個位元組開始給的（0 = 從頭）；total = 整個檔案多大（不知道就 None）
struct Part {
    from: usize,
    total: Option<usize>,
    body: Box<dyn Read>,
}

/// 「bytes 1000-4732597/4732598」→（1000, 4732598）
fn content_range(v: &str) -> Option<(usize, Option<usize>)> {
    let rest = v.trim().strip_prefix("bytes")?.trim_start_matches([' ', '=']);
    let (range, total) = rest.split_once('/')?;
    let start = range.split('-').next()?.trim().parse().ok()?;
    Some((start, total.trim().parse().ok()))
}

/// 下載整個檔案。open(n) = 向伺服器要第 n 個位元組之後的內容（n = 0 就是從頭）。
/// 中途斷線或卡住會重試，而且從已經下載到的地方接著下載（伺服器不肯續傳就重頭來）；
/// progress(已下載, 總共) 每收到一段資料呼叫一次
fn fetch_all(mut open: impl FnMut(usize) -> Result<Part, String>, mut progress: impl FnMut(usize, Option<usize>), wait: Duration) -> Result<Vec<u8>, String> {
    let mut buf: Vec<u8> = Vec::new();
    let mut last = String::new();
    for attempt in 0..DL_TRIES {
        if attempt > 0 {
            std::thread::sleep(wait);
        }
        let part = match open(buf.len()) {
            Ok(p) => p,
            Err(e) => {
                last = e;
                continue;
            }
        };
        // 伺服器給的起點和已經下載到的地方對不上（不支援續傳、或給了別的範圍）：前面下載的不能用，重頭來
        if part.from != buf.len() {
            if part.from != 0 {
                last = "伺服器回傳的範圍不對".into();
                buf.clear();
                continue;
            }
            buf.clear();
        }
        if part.total.is_some_and(|t| t > DL_MAX) {
            return Err("新版本的檔案大小異常，已取消更新".into());
        }
        let mut body = part.body;
        let mut chunk = vec![0u8; 64 * 1024];
        let ended = loop {
            match body.read(&mut chunk) {
                Ok(0) => break Ok(()),
                Ok(n) => {
                    if buf.len() + n > DL_MAX {
                        return Err("新版本的檔案大小異常，已取消更新".into());
                    }
                    buf.extend_from_slice(&chunk[..n]);
                    progress(buf.len(), part.total);
                }
                Err(e) => break Err(e.to_string()),
            }
        };
        match (ended, part.total) {
            // 伺服器說的大小和收到的一樣（或沒說大小）：下載完成
            (Ok(()), Some(t)) if buf.len() == t => return Ok(buf),
            (Ok(()), None) => return Ok(buf),
            (Ok(()), Some(t)) if buf.len() > t => {
                last = "收到的資料比檔案還多".into();
                buf.clear();
            }
            (Ok(()), Some(_)) => last = "連線提早結束".into(),
            (Err(e), _) => last = e,
        }
    }
    Err(dl_error(&last))
}

/// 下載失敗時給使用者看的訊息
fn dl_error(raw: &str) -> String {
    let low = raw.to_lowercase();
    if low.contains("timed out") || low.contains("提早結束") || low.contains("closed before") || low.contains("connection") || low.contains("reset") {
        format!("下載失敗：連線中斷或太不穩定，重試了 {DL_TRIES} 次還是下載不完，請稍後再按「檢查更新」（{raw}）")
    } else {
        format!("下載失敗：{raw}")
    }
}

/// 向 GitHub 要新版本的壓縮檔，從第 from 個位元組開始
fn open_asset(agent: &ureq::Agent, url: &str, token: &str, from: usize) -> Result<Part, String> {
    let mut req = agent.get(url).set("Accept", "application/octet-stream").set("User-Agent", "MAOBOO-updater").set("X-GitHub-Api-Version", "2022-11-28");
    if !token.trim().is_empty() {
        req = req.set("Authorization", &format!("Bearer {token}"));
    }
    if from > 0 {
        req = req.set("Range", &format!("bytes={from}-"));
    }
    let resp = match req.call() {
        Ok(r) => r,
        Err(ureq::Error::Status(403, _)) | Err(ureq::Error::Status(429, _)) => return Err("GitHub 暫時限制下載次數".into()),
        Err(ureq::Error::Status(404, _)) => return Err("找不到新版本的檔案（可能正在發布更新的版本）".into()),
        Err(ureq::Error::Status(c, _)) => return Err(format!("GitHub 回應錯誤 {c}")),
        Err(e) => return Err(e.to_string()),
    };
    let len: Option<usize> = resp.header("Content-Length").and_then(|v| v.trim().parse().ok());
    // 206 = 伺服器照我們要的範圍續傳；其他（200）= 從頭給整個檔案
    let (start, total) = match (resp.status(), resp.header("Content-Range").and_then(content_range)) {
        (206, Some((start, total))) => (start, total.or(len.map(|l| l + start))),
        (206, None) => return Err("伺服器回傳的範圍不對".into()),
        _ => (0, len),
    };
    Ok(Part { from: start, total, body: Box::new(resp.into_reader()) })
}

/// 下載 MAOBOO.zip → 取出 exe → 和 MAOBOO.sha256 比對 → 正在執行的檔案改名成 .old.exe → 新檔放到原位置 → 開新版本 → 結束自己
fn install_blocking(progress: impl FnMut(usize, Option<usize>)) -> Result<PathBuf, String> {
    let t = token()?;
    let rel = release(&t)?;
    let asset = rel["assets"]
        .as_array()
        .and_then(|a| a.iter().find(|x| x["name"].as_str().map(|n| n.ends_with(".zip")).unwrap_or(false)))
        .ok_or("發行版本裡找不到 MAOBOO.zip")?;
    let url = asset["url"].as_str().ok_or("下載網址錯誤")?;
    // 不限整個下載的時間（網路慢也下載得完）；連不上、或中途太久沒有資料才算失敗，失敗會接著重試
    let agent = ureq::AgentBuilder::new().timeout_connect(DL_CONNECT).timeout_read(DL_STALL).timeout_write(DL_STALL).build();
    let zip_bytes = fetch_all(|from| open_asset(&agent, url, &t, from), progress, Duration::from_secs(2))?;

    let mut zip = zip::ZipArchive::new(std::io::Cursor::new(zip_bytes)).map_err(|e| format!("壓縮檔錯誤：{e}"))?;
    let mut exe_bytes = Vec::new();
    for i in 0..zip.len() {
        let mut f = zip.by_index(i).map_err(|e| e.to_string())?;
        if f.name().to_lowercase().ends_with(".exe") {
            f.read_to_end(&mut exe_bytes).map_err(|e| e.to_string())?;
            break;
        }
    }
    if exe_bytes.len() < 1024 {
        return Err("壓縮檔裡沒有執行檔".into());
    }
    // 確認和 GitHub 編譯出來的檔案一模一樣（下載不完整或被改過就不更新）
    if let Some(want) = expected_hash(&rel, &t)? {
        if crate::sha256::hex(&exe_bytes) != want {
            return Err("下載的新版本驗證失敗（可能下載不完整），已取消更新，請稍後再試".into());
        }
    }

    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let dir = exe.parent().ok_or("找不到程式所在資料夾")?;
    let tmp = dir.join("MAOBOO.update.exe");
    std::fs::write(&tmp, &exe_bytes).map_err(|e| format!("無法寫入新版本：{e}"))?;
    let old = old_path(&exe);
    let _ = std::fs::remove_file(&old);
    // 執行中的 exe 不能覆蓋，但可以改名
    std::fs::rename(&exe, &old).map_err(|e| format!("無法替換執行檔：{e}"))?;
    if let Err(e) = std::fs::rename(&tmp, &exe) {
        let _ = std::fs::rename(&old, &exe);
        return Err(format!("無法替換執行檔：{e}"));
    }
    Ok(exe)
}

#[tauri::command]
pub async fn update_install(app: AppHandle) -> Result<(), String> {
    // 下載進度給設定頁顯示（最多每 0.2 秒一次）
    let app2 = app.clone();
    let mut last: Option<std::time::Instant> = None;
    let progress = move |done: usize, total: Option<usize>| {
        if last.is_none_or(|t| t.elapsed() >= Duration::from_millis(200)) || total == Some(done) {
            last = Some(std::time::Instant::now());
            let _ = app2.emit("update-progress", (done, total));
        }
    };
    let exe = tauri::async_runtime::spawn_blocking(move || install_blocking(progress)).await.map_err(|e| e.to_string())??;
    // 正在倒數的計時器與浮動視窗狀態留給新版本接著用
    crate::timers::save_carry();
    // 告訴新版本要等這個舊版本結束（只能開一個的檢查）
    std::process::Command::new(&exe)
        .arg(format!("--after-update={}", std::process::id()))
        .spawn()
        .map_err(|e| format!("新版本已下載，但無法自動開啟：{e}"))?;
    app.exit(0);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    /// 假的連線：給 data 之後看 end——None 正常結束，Some(訊息) 讀到一半出錯
    struct Fake {
        data: std::io::Cursor<Vec<u8>>,
        end: Option<&'static str>,
    }
    impl Read for Fake {
        fn read(&mut self, out: &mut [u8]) -> std::io::Result<usize> {
            let n = self.data.read(out)?;
            match (n, self.end) {
                (0, Some(msg)) => Err(std::io::Error::new(std::io::ErrorKind::TimedOut, msg)),
                _ => Ok(n),
            }
        }
    }
    fn part(from: usize, total: Option<usize>, data: &[u8], end: Option<&'static str>) -> Result<Part, String> {
        Ok(Part { from, total, body: Box::new(Fake { data: std::io::Cursor::new(data.to_vec()), end }) })
    }
    fn file(n: usize) -> Vec<u8> {
        (0..n).map(|i| (i * 31 % 251) as u8).collect()
    }
    const NOW: Duration = Duration::from_millis(0);

    #[test]
    fn download_in_one_go() {
        let f = file(300_000);
        let seen = RefCell::new(Vec::new());
        let got = fetch_all(|from| part(from, Some(f.len()), &f[from..], None), |d, t| seen.borrow_mut().push((d, t)), NOW).unwrap();
        assert_eq!(got, f);
        // 進度一路增加，最後剛好是整個檔案
        let seen = seen.into_inner();
        assert!(seen.windows(2).all(|w| w[0].0 < w[1].0));
        assert_eq!(seen.last(), Some(&(f.len(), Some(f.len()))));
    }

    #[test]
    fn download_resumes_after_a_stall() {
        // 使用者遇到的狀況：下載到一半「timed out reading response」。接著從斷掉的地方續傳，不用重頭來
        let f = file(500_000);
        let asked = RefCell::new(Vec::new());
        let got = fetch_all(
            |from| {
                asked.borrow_mut().push(from);
                match asked.borrow().len() {
                    1 => part(0, Some(f.len()), &f[..200_000], Some("timed out reading response")),
                    2 => part(from, Some(f.len()), &f[from..350_000], Some("timed out reading response")),
                    _ => part(from, Some(f.len()), &f[from..], None),
                }
            },
            |_, _| {},
            NOW,
        )
        .unwrap();
        assert_eq!(got, f);
        assert_eq!(asked.into_inner(), vec![0, 200_000, 350_000]);
    }

    #[test]
    fn download_restarts_when_server_ignores_range() {
        // 伺服器不肯續傳、重頭給整個檔案：前面下載的丟掉，不會接成壞掉的檔案
        let f = file(120_000);
        let n = RefCell::new(0);
        let got = fetch_all(
            |_from| {
                *n.borrow_mut() += 1;
                if *n.borrow() == 1 {
                    part(0, Some(f.len()), &f[..50_000], Some("connection reset"))
                } else {
                    part(0, Some(f.len()), &f, None)
                }
            },
            |_, _| {},
            NOW,
        )
        .unwrap();
        assert_eq!(got, f);
        assert_eq!(*n.borrow(), 2);
    }

    #[test]
    fn download_short_body_is_retried_not_accepted() {
        // 連線提早結束（沒有報錯，但比伺服器說的大小少）：不能當成下載完成
        let f = file(90_000);
        let n = RefCell::new(0);
        let got = fetch_all(
            |from| {
                *n.borrow_mut() += 1;
                if *n.borrow() == 1 {
                    part(0, Some(f.len()), &f[..10_000], None)
                } else {
                    part(from, Some(f.len()), &f[from..], None)
                }
            },
            |_, _| {},
            NOW,
        )
        .unwrap();
        assert_eq!(got, f);
    }

    #[test]
    fn download_gives_up_after_retries() {
        let f = file(10_000);
        let n = RefCell::new(0);
        // 每次都只多給一點點就斷：重試到上限後回報失敗，訊息講得出原因
        let err = fetch_all(
            |from| {
                *n.borrow_mut() += 1;
                part(from, Some(f.len()), &f[from..from + 10], Some("timed out reading response"))
            },
            |_, _| {},
            NOW,
        )
        .unwrap_err();
        assert_eq!(*n.borrow(), DL_TRIES);
        assert!(err.contains("連線中斷或太不穩定") && err.contains("timed out reading response"), "{err}");
        // 連都連不上
        let err = fetch_all(|_| Err("Dns Failed".into()), |_, _| {}, NOW).unwrap_err();
        assert_eq!(err, "下載失敗：Dns Failed");
        // 大小異常直接取消，不重試
        let err = fetch_all(|_| part(0, Some(DL_MAX + 1), b"x", None), |_, _| {}, NOW).unwrap_err();
        assert!(err.contains("大小異常"));
    }

    #[test]
    fn content_range_header() {
        assert_eq!(content_range("bytes 1000-4732597/4732598"), Some((1000, Some(4732598))));
        assert_eq!(content_range("bytes 0-9/*"), Some((0, None)));
        assert_eq!(content_range("items 0-9/10"), None);
        assert_eq!(content_range(""), None);
    }

    #[test]
    fn run_number_from_release_name() {
        assert_eq!(super::run_of("工具箱 v1.0.0（編譯 #171）"), 171);
        assert_eq!(super::run_of("工具箱 測試版（編譯 #3）"), 3);
        assert_eq!(super::run_of("v1.0.0"), 0);
        assert_eq!(super::run_of(""), 0);
    }

    #[test]
    fn hash_file_format() {
        let h = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
        assert_eq!(super::parse_hash(&format!("{h}  MAOBOO.exe")).as_deref(), Some(h));
        assert_eq!(super::parse_hash(&format!("\u{feff}{}\r\n", h.to_uppercase())).as_deref(), Some(h));
        assert_eq!(super::parse_hash("abc  MAOBOO.exe"), None);
        assert_eq!(super::parse_hash(""), None);
    }

    #[test]
    fn builtin_roundtrip() {
        // 測試時通常沒有 UPDATE_TOKEN，至少要能正常還原（長度一致、不會 panic）
        let t = super::builtin();
        assert_eq!(t.len(), super::K_LEN);
    }
}
