//! 查問題用的訊息：平常什麼都不印；啟動時有設環境變數 MAOBOO_DEBUG 才印到 stderr
//! （發行版沒有主控台，要把 stderr 導到檔案才看得到）。只印擴充功能、使用者腳本相關的經過，不印網頁內容。

use std::sync::OnceLock;

pub fn on() -> bool {
    static ON: OnceLock<bool> = OnceLock::new();
    *ON.get_or_init(|| std::env::var_os("MAOBOO_DEBUG").is_some())
}

/// 查問題用（平常不會開）：啟動時有設環境變數 MAOBOO_FRESH_ENV，就不沿用已經在跑的瀏覽器元件，
/// 每建立一個網頁元件都重新找一次（1.0.0 編譯 #226 以前的做法；見 web.rs「沿用已經在跑的瀏覽器元件」）
pub fn fresh_env() -> bool {
    static ON: OnceLock<bool> = OnceLock::new();
    *ON.get_or_init(|| std::env::var_os("MAOBOO_FRESH_ENV").is_some())
}

#[macro_export]
macro_rules! dlog {
    ($($t:tt)*) => {
        if $crate::dbg::on() {
            eprintln!($($t)*);
        }
    };
}
