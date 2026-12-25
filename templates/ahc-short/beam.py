"""ビームサーチの雛形。評価は大きいほど良い。最小化なら、符号を反転した値を返す

書くのは State と、最後の出力だけ。Node と Solver は触らない。記入例は examples/beam.py
毎ターン、全部の候補を採点し、上位だけを残して次へ進む
残す数は、残り時間から自動で決まる。時間が切れたら 1 つだけ残して最後まで進む
"""

import sys
import time

START = time.perf_counter()

# ========== 調整パラメータ ==========
TIME_LIMIT = 1.8  # 秒。PyPy の起動に 0.1〜0.2 秒かかるので、制限時間より短くする
FIRST_WIDTH = 100  # 最初のターンの幅。以後は自動で決まる
MAX_WIDTH = 10_000  # 幅の上限。メモリが足りなければ下げる


class State:
    # ---------- 1. 状態 ----------
    def __init__(self) -> None:
        # 入力を読む。前計算する。最初の状態を作る。self.turns にターン数を必ず入れる
        pass

    def copy(self) -> "State":
        # 自分の写しを返す。new = State.__new__(State) で作り、属性を 1 つずつ入れる
        # 変わらないものはそのまま渡し、変わるリストだけ [:] で写す
        pass

    # ---------- 2. 候補と評価 ----------
    def enumerate_moves(self) -> list:
        # このターンに打てる手を、全部リストで返す
        pass

    def calc_move_score(self, move) -> float:
        # move をした後の評価値。状態は変えない。一番多く呼ばれるので速くする
        pass

    # ---------- 3. 遷移 ----------
    def apply(self, move) -> None:
        # move のとおりに状態を変える
        pass

    def key(self):
        # 同じとみなす状態で同じ値を返すと、重複が 1 つに減る。例: return (self.x, self.y)
        return None  # None なら重複を調べない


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
    """ビームサーチの本体。触らなくてよい。"""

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
# moves は選んだ手のリスト。問題の形式で print する
