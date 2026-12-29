"""焼きなまし法の記入例。巡回セールスマン問題を 2-opt で解く。

全部の都市を 1 回ずつ回って戻る、一番短い順番を求める。
入力: 都市の数 N。続く N 行に座標 x y
出力: 回る順番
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
T_END = 1.0  # 終盤の温度。スコアの最小の変化より小さめにする
KICK_SPAN = 0  # この回数だけ最良が更新されなければ、最良に戻して kick する。0 なら使わない
CHECK_SPAN = 256  # 時計を見る間隔。1 回の評価が重いなら小さくする
SEED = 0


class State:
    # ---------- 1. 状態 ----------
    def __init__(self) -> None:
        self.n = int(input())
        points = [tuple(map(int, input().split())) for _ in range(self.n)]
        # 前計算: 都市どうしの距離
        self.dist = [[math.dist(p, q) for q in points] for p in points]
        # 解: 回る順番。最初は番号順
        self.order = list(range(self.n))

    # ---------- 2. 評価 ----------
    def calc_score(self) -> float:
        # 一周の長さ。order[-1] から order[0] へ戻る分も入る
        return sum(self.dist[self.order[i - 1]][self.order[i]] for i in range(self.n))

    def calc_diff(self, move: tuple, budget: float) -> float:
        # 変わるのは、反転する区間の両端の 2 辺だけ
        i, j = move
        a, b = self.order[i], self.order[i + 1]
        c, d = self.order[j], self.order[(j + 1) % self.n]
        return self.dist[a][c] + self.dist[b][d] - self.dist[a][b] - self.dist[c][d]

    # ---------- 3. 近傍 ----------
    def random_move(self, rng: random.Random) -> tuple | None:
        # i+1 番目から j 番目までを反転する
        i, j = int(rng.random() * self.n), int(rng.random() * self.n)
        if i > j:
            i, j = j, i
        if j - i < 2 or j - i == self.n - 1:
            return None  # 反転しても変わらない
        return (i, j)

    def apply(self, move: tuple) -> None:
        i, j = move
        self.order[i + 1 : j + 1] = self.order[i + 1 : j + 1][::-1]

    def kick(self, rng: random.Random) -> None:
        pass  # KICK_SPAN = 0 なので使わない

    # ---------- 4. 保存と出力 ----------
    def copy_solution(self):
        return self.order[:]

    def restore(self, solution) -> None:
        self.order = solution[:]

    def write_output(self) -> None:
        print(*self.order)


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
                if score < best_score:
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
            if diff <= budget:
                s.apply(move)
                score += diff
                accepted[phase] += 1
                if CHECK:
                    self.check(score, f"calc_diff か apply が違う。move = {move}, diff = {diff}")
                if score < best_score:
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
