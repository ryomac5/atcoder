"""AHC用 ビームサーチ テンプレート(骨組み)
問題ごとに書くのは State のみ。Solver は触らない。
  1. 状態: __init__ (self.turns にターン数) / copy
  2. 候補: enumerate_moves
  3. 評価: calc_move_score (大きいほど良い。最小化は符号を反転して持つ)
  4. 遷移: apply (+ 重複除去の key)
候補は採点のみ行い、上位 BEAM_WIDTH 件だけ copy+apply で実体化する
"""

import sys
import time

START = time.perf_counter()

# ========== 調整パラメータ ==========
BEAM_WIDTH = 100  # 時間が余れば広げ、足りなければ絞る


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
        for _ in range(self.root.turns):
            # 全候補を採点する(実体化はまだしない)
            candidates = []  # (評価値, 親index, 手)
            for idx, (state, _) in enumerate(beam):
                for move in state.enumerate_moves():
                    candidates.append((state.calc_move_score(move), idx, move))
            if not candidates:
                break
            candidates.sort(key=lambda c: c[0], reverse=True)

            # 上位 BEAM_WIDTH 件だけ実体化する(重複除去つき)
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
                if len(next_beam) == BEAM_WIDTH:
                    break
            beam = next_beam

        best_state, best_hist = beam[0]  # 採点順に詰めたので先頭が最良
        return restore_moves(best_hist)


moves = Solver(State()).run()
# 出力は問題の形式に合わせる
