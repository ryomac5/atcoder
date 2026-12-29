"""焼きなまし法の雛形。最大化用。最小化は sa.py

書くのは State だけ。Solver は触らない。記入例は最小化の examples/sa.py
検算: uv run main.py check < tools/in/0000.txt
  差分の計算が間違っていれば、その手を表示して止まる。State を直すたびに走らせる
温度: T_START と T_END を 3 倍や 1/3 に変え、./atc run の点で決める
  終わりに出る受理率は、左から序盤・中盤・終盤。良い値は問題によって違う
  序盤がほぼ 0% なら低すぎ、終盤まで高いままなら高すぎを疑う
"""

import math
import random
import sys
import time

START = time.perf_counter()
CHECK = "check" in sys.argv  # 検算モード。ジャッジは引数を付けないので、消さずに提出してよい

# ========== 調整パラメータ ==========
TIME_LIMIT = 1.8  # 秒。PyPy の起動に 0.1〜0.2 秒かかるので、制限時間より短くする
T_START = 100.0  # 序盤の温度。このくらいの悪化なら受け入れる、という大きさ
T_END = 0.1  # 終盤の温度。スコアの最小の変化より小さめにする
KICK_SPAN = 0  # この回数だけ最良が更新されなければ、最良に戻して kick する。0 なら使わない
CHECK_SPAN = 256  # 時計を見る間隔。1 回の評価が重いなら小さくする
SEED = 0


class State:
    # ---------- 1. 状態 ----------
    def __init__(self) -> None:
        # 入力を読む。距離などを前計算する。最初の解を作る
        pass

    # ---------- 2. 評価 ----------
    def calc_score(self) -> float:
        # いまの解のスコアを、最初から全部計算する。遅くてよい
        pass

    def calc_diff(self, move: tuple, budget: float) -> float:
        # move をすると、スコアがいくつ増えるか。解は変えない
        # 一番多く呼ばれる。変わる所だけを計算して速くする
        # 重いときは、減少が budget を超えた時点で return -math.inf としてよい
        pass

    # ---------- 3. 近傍 ----------
    def random_move(self, rng: random.Random) -> tuple | None:
        # 手を 1 つ選んで返す。例: return (i, j)。無効な手なら None
        pass

    def apply(self, move: tuple) -> None:
        # move のとおりに解を変える。calc_diff で使う値も更新する
        pass

    def kick(self, rng: random.Random) -> None:
        # 解を大きめに崩す。KICK_SPAN が 0 なら書かなくてよい
        pass

    # ---------- 4. 保存と出力 ----------
    def copy_solution(self):
        # 解の写しを返す。例: return self.order[:]
        pass

    def restore(self, solution) -> None:
        # 写しから解を戻す。例: self.order = solution[:]。calc_diff で使う値も戻す
        pass

    def write_output(self) -> None:
        # 解を print する
        pass


class Solver:
    def __init__(self, state: State) -> None:
        self.state = state
        self.rng = random.Random(SEED)

    def simulated_annealing(self) -> None:
        s, rng = self.state, self.rng
        score = s.calc_score()
        best, best_score = s.copy_solution(), score
        T = T_START
        it = last = phase = 0
        tried, accepted = [0, 0, 0], [0, 0, 0]  # 序盤・中盤・終盤の回数

        while True:
            it += 1
            # 時計を見て、温度を下げる
            if it % CHECK_SPAN == 0:
                now = time.perf_counter()
                elapsed = now - START
                if elapsed >= TIME_LIMIT:
                    break
                ratio = elapsed / TIME_LIMIT
                T = T_START ** (1 - ratio) * T_END**ratio
                phase = int(ratio * 3)

            # 行き詰まったら、最良に戻して揺らす
            if KICK_SPAN and it - last >= KICK_SPAN:
                s.restore(best)
                s.kick(rng)
                score = s.calc_score()
                if score > best_score:
                    best_score, best = score, s.copy_solution()
                last = it
                continue

            # 手を 1 つ選ぶ
            move = s.random_move(rng)
            if move is None:
                continue
            tried[phase] += 1

            # 許す悪化の幅を先に決める。確率 exp(-悪化/T) で受け入れるのと同じ
            budget = -T * math.log(1.0 - rng.random())
            diff = s.calc_diff(move, budget)
            if diff >= -budget:
                s.apply(move)
                score += diff
                accepted[phase] += 1
                if CHECK:
                    self.check(score, f"calc_diff か apply が違う。move = {move}, diff = {diff}")
                if score > best_score:
                    best_score, best = score, s.copy_solution()
                    last = it

        if CHECK:
            self.shake(best, best_score)
        s.restore(best)
        s.write_output()
        rates = " / ".join(f"{100 * a / max(t, 1):.1f}%" for a, t in zip(accepted, tried, strict=True))
        print(f"score = {best_score:.2f}  iter = {it}  受理率 = {rates}", file=sys.stderr)

    def shake(self, best, best_score: float) -> None:
        # 1 手動かしては戻し、点が変わらないか調べる。2 回目は、戻した解が写しかどうかを見る
        self.state.restore(best)
        for _ in range(20):
            saved = self.state.copy_solution()
            for _ in range(2):
                move = self.state.random_move(self.rng)
                if move is not None:
                    self.state.calc_diff(move, math.inf)
                    self.state.apply(move)
                self.state.restore(saved)
                self.check(best_score, "copy_solution か restore が違う。リストは [:] で写す")

    def check(self, score: float, message: str) -> None:
        actual = self.state.calc_score()
        if not math.isclose(score, actual, rel_tol=1e-6, abs_tol=1e-6):
            raise SystemExit(f"検算で不一致: {message}\n  差分で求めた値 {score}  計算し直した値 {actual}")


Solver(State()).simulated_annealing()
