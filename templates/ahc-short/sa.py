"""AHC用 焼きなまし法テンプレート(骨組み)
問題ごとに書くのは State の3点のみ。Solver は触らない。
  1. 状態: __init__ で何を持つか
  2. 評価: calc_score / calc_diff
  3. 近傍: random_move / apply (+ kick)
受理判定は閾値方式: 許容悪化幅 budget を先に決めるため、重い評価の途中打ち切りができる
最大化問題は Solver 内のコメント行に切り替える
"""

import math
import random
import sys
import time

START = time.perf_counter()

# ========== 調整パラメータ ==========
TIME_LIMIT = 1.8  # 秒。PyPy は起動に 0.1〜0.2 秒かかるので、制限時間より余裕を持たせる
T_START = 100.0  # 序盤に受理したい悪化幅の目安
T_END = 0.1  # 終盤は実質山登り
CHECK_SPAN = 256  # 時間確認の間引き
KICK_SPAN = 100_000
SEED = 0


class State:
    # ---------- 1. 状態 ----------
    def __init__(self) -> None:
        # 入力を読み、解の表現と前計算データを持つ
        pass

    # ---------- 2. 評価 ----------
    def calc_score(self) -> float:
        # スコアの全計算(初期化とキック後のみ呼ばれる)
        pass

    def calc_diff(self, move: tuple, budget: float) -> float:
        # move を適用した場合のスコア差。ここを O(1)~O(小) にするのが最重要
        # 評価が重い問題では、累積が budget を超えた時点で math.inf を返して打ち切る
        pass

    # ---------- 3. 近傍 ----------
    def random_move(self, rng: random.Random) -> tuple | None:
        # 近傍を1つ提案する。無効な組合せは None
        pass

    def apply(self, move: tuple) -> None:
        # move を解に適用する(受理決定後にのみ呼ばれる)
        pass

    def kick(self, rng: random.Random) -> None:
        # 局所解脱出の摂動。不要なら空のままでよい
        pass

    # ---------- 補助 ----------
    def copy_solution(self):
        # 最良解として保存すべきものを返す
        pass

    def restore(self, solution) -> None:
        # 保存した解に戻す
        pass

    def write_output(self) -> None:
        pass


class Solver:
    def __init__(self, state: State) -> None:
        self.state = state
        self.rng = random.Random(SEED)

    def run(self) -> None:
        s, rng = self.state, self.rng
        score = s.calc_score()
        best, best_score = s.copy_solution(), score
        temp = T_START
        it = last = 0

        while True:
            it += 1
            if it % CHECK_SPAN == 0:
                progress = (time.perf_counter() - START) / TIME_LIMIT
                if progress >= 1.0:
                    break
                temp = T_START * (T_END / T_START) ** progress

            if it - last >= KICK_SPAN:
                s.restore(best)
                s.kick(rng)
                score = s.calc_score()
                if score < best_score:  # キック直後の解も最良判定にかける
                    # if score > best_score:  # 最大化の場合
                    best_score, best = score, s.copy_solution()
                last = it
                continue

            move = s.random_move(rng)
            if move is None:
                continue
            budget = -temp * math.log(1.0 - rng.random())  # 許容悪化幅(1.0- は log(0) 回避)
            diff = s.calc_diff(move, budget)
            if diff <= budget:
                # if diff >= -budget:  # 最大化の場合
                s.apply(move)
                score += diff
                if score < best_score:
                    # if score > best_score:  # 最大化の場合
                    best_score, best = score, s.copy_solution()
                    last = it

        s.restore(best)
        s.write_output()
        print(f"score = {best_score:.2f}  iter = {it}", file=sys.stderr)


Solver(State()).run()
