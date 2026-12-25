"""ビームサーチの記入例。マス目を T 回動き、通ったマスの点を集める。

点がもらえるのは、同じマスにつき 1 回だけ。左上から始める。
入力: H W T。続く H 行に、各マスの点
出力: 動き方を U D L R の文字列で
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
        self.h, self.w, self.turns = map(int, input().split())
        self.points = [list(map(int, input().split())) for _ in range(self.h)]
        self.x = self.y = 0
        self.score = 0
        self.visited = 1  # 通ったマスを bit で持つ。整数なので写すのが速い

    def copy(self) -> "State":
        new = State.__new__(State)
        # 変わらないものは、そのまま渡す
        new.h, new.w, new.turns, new.points = self.h, self.w, self.turns, self.points
        # 変わるもの。どれも整数なので、代入だけで写せる
        new.x, new.y, new.score, new.visited = self.x, self.y, self.score, self.visited
        return new

    # ---------- 2. 候補と評価 ----------
    def enumerate_moves(self) -> list:
        # 手は (文字, 縦の動き, 横の動き)
        moves = [("U", -1, 0), ("D", 1, 0), ("L", 0, -1), ("R", 0, 1)]
        return [m for m in moves if 0 <= self.y + m[1] < self.h and 0 <= self.x + m[2] < self.w]

    def calc_gain(self, y: int, x: int) -> int:
        return 0 if self.visited >> (y * self.w + x) & 1 else self.points[y][x]

    def calc_move_score(self, move) -> float:
        # 動いた後の合計点
        return self.score + self.calc_gain(self.y + move[1], self.x + move[2])

    # ---------- 3. 遷移 ----------
    def apply(self, move) -> None:
        self.y += move[1]
        self.x += move[2]
        self.score += self.calc_gain(self.y, self.x)
        self.visited |= 1 << (self.y * self.w + self.x)

    def key(self):
        # 位置と通ったマスが同じなら、この先も同じ
        return (self.y, self.x, self.visited)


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
print("".join(m[0] for m in moves))
