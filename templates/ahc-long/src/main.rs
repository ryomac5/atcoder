//! 解答の土台。提出はこの 1 ファイルで完結させる。
//! 目次: 時計 / 入力 / 解 / 出力

use std::time::Instant;

// ==== 時計 ====

/// 探索を打ち切る時刻（秒）。問題の制限時間より短くする
const TIME_LIMIT: f64 = 1.85;

/// 時間はすべてこれで測る。手元の採点は AHC_CLOCK_SCALE でジャッジとの速さの差を合わせる。
/// ジャッジでは定義されないので、実時間のまま動く
struct Clock {
    start: Instant,
    scale: f64,
}

impl Clock {
    fn start() -> Self {
        let scale = option_env!("AHC_CLOCK_SCALE").and_then(|s| s.parse().ok()).unwrap_or(1.0);
        Self { start: Instant::now(), scale }
    }

    fn elapsed(&self) -> f64 {
        self.start.elapsed().as_secs_f64() * self.scale
    }
}

fn main() {
    let clock = Clock::start();

    // ==== 入力 ====

    // ==== 解 ====
    let mut iter = 0u64;
    while clock.elapsed() < TIME_LIMIT {
        iter += 1;
    }

    // ==== 出力 ====

    // stderr の「名前 = 数値」は、調べるときの手がかりになる。Score という名前は採点と混ざるので使わない
    eprintln!("iter = {iter}");
    eprintln!("elapsed = {:.3}", clock.elapsed());
}
