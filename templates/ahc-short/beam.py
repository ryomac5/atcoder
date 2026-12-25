"""AHC用 ビームサーチ テンプレート(骨組み)
問題ごとに書くのは State のみ。Solver は触らない。
  1. 状態: __init__ (self.turns にターン数) / copy
  2. 候補: enumerate_moves
  3. 評価: calc_move_score (大きいほど良い。最小化は符号を反転して持つ)
  4. 遷移: apply (+ 重複除去の key)
候補は採点のみ行い、上位の幅の分だけ copy+apply で実体化する
幅は、残り時間と残りターン数から毎ターン決め直す。時間が切れたら幅 1 で最後まで進む
"""

import sys
import time

START = time.perf_counter()

# ========== 調整パラメータ ==========
TIME_LIMIT = 1.8  # 秒。PyPy は起動に 0.1〜0.2 秒かかるので、制限時間より余裕を持たせる
FIRST_WIDTH = 100  # 最初のターンの幅。以後は自動で決まる
MAX_WIDTH = 10_000  # 幅の上限。メモリが足りなければ下げる


class State:
    def __init__(self) -> None:
        # 入力を読み、初期状態と前計算を持つ。self.turns にターン数を入れる
        pass

    def copy(self) -> "State":
        # State.__new__(State) で作り、読み取り専用の前計算は共有、可変部分だけ複製
        pass

    def enumerate_moves(self) -> list:
        # このターンの候補手を列挙する
        pass

    def calc_move_score(self, move) -> float:
        # move を適用した後の評価値を、適用せずに軽く計算する(ここが最重要)
        pass

    def apply(self, move) -> None:
        # move を状態に適用する(実体化された上位候補にのみ呼ばれる)
        pass

    def key(self):
        # 重複除去キー。同一とみなせる状態が多い問題で効く。不要なら None
        return None


class Node:
    # 手の履歴を親リンクで共有し、メモリを節約する
    __slots__ = ("move", "parent")

    def __init__(self, move, parent: "Node | None") -> None:
        self.move = move
        self.parent = parent


def restore_moves(node: Node | None) -> list:
    moves = []
    while node is not None:
        moves.append(node.move)
        node = node.parent
    return moves[::-1]


class Solver:
    def __init__(self, state: State) -> None:
        self.root = state

    def run(self) -> list:
        beam = [(self.root, None)]  # (状態, 履歴ノード)
        width = FIRST_WIDTH
        width_sum = 0
        for turn in range(self.root.turns):
            turn_start = time.perf_counter()
            # 全候補を採点する(実体化はまだしない)
            candidates = []  # (評価値, 親index, 手)
            for idx, (state, _) in enumerate(beam):
                for move in state.enumerate_moves():
                    candidates.append((state.calc_move_score(move), idx, move))
                if candidates and time.perf_counter() - START >= TIME_LIMIT:
                    break  # 良い親から順に見ているので、残りは捨てる
            if not candidates:
                break
            candidates.sort(key=lambda c: c[0], reverse=True)

            # 上位 width 件だけ実体化する(重複除去つき)
            next_beam = []
            seen = set()
            for _value, idx, move in candidates:
                parent, hist = beam[idx]
                nxt = parent.copy()
                nxt.apply(move)
                k = nxt.key()
                if k is not None:
                    if k in seen:
                        continue
                    seen.add(k)
                next_beam.append((nxt, Node(move, hist)))
                if len(next_beam) >= width or time.perf_counter() - START >= TIME_LIMIT:
                    break

            # 1 状態あたりの時間から、残りを均等に使い切る幅を求める。計測の揺れに備え、変化は半分から 2 倍まで
            now = time.perf_counter()
            cost = max(now - turn_start, 1e-9) * 2 / (len(beam) + len(next_beam))
            budget = max(TIME_LIMIT - (now - START), 0.0) / max(self.root.turns - turn - 1, 1)
            width = max(1, min(int(budget / cost), width * 2, MAX_WIDTH), width // 2)
            width_sum += len(next_beam)
            beam = next_beam

        print(
            f"平均の幅 = {width_sum / max(self.root.turns, 1):.1f}  time = {time.perf_counter() - START:.3f}",
            file=sys.stderr,
        )
        _, best_hist = beam[0]  # 採点順に詰めたので先頭が最良
        return restore_moves(best_hist)


moves = Solver(State()).run()
# 出力は問題の形式に合わせる
