"""提示先给观察方向，再显示可验证的棋盘事实和参考着法。"""
from dataclasses import dataclass

from az import best, searches, variation
from engines import go_point
from evaluation import wins
from rules import PASS, RESUME, group, liberties, line, replay


@dataclass
class Lesson:
    ply: int
    priority: float
    hint: str
    region: tuple
    pv: list
    detail: str


def gomoku_lesson(net, state, ply, actual):
    attack = wins(state, state.turn)
    threats = wins(state, -state.turn)
    if attack and actual not in attack:
        p = attack[0]
        return Lesson(ply, 3, "哪条线上已经有四颗己方棋子？", tuple(q for q in line(state.board, p, state.turn) if q != p),
                      [p], "这个空点可直接连五。")
    if not attack and len(threats) == 1 and actual != threats[0]:
        p = threats[0]
        marks = tuple(q for q in line(state.board, p, -state.turn) if q != p)
        return Lesson(ply, 2, "如果现在轮到对手，对方能在哪里直接结束这盘棋？",
                      marks, [p], "对手只有一个立即制胜点，封住它即可挡住这一手。")
    if net is None:
        return None
    root = searches(net, [state], 128)[0]
    pv = variation(root)
    if actual is None:
        return Lesson(ply, 0, "先检查立即威胁，再找能延续进攻的区域。", tuple(pv[:1]), pv, "较强版本的搜索参考。")
    if best(root) == actual:
        return None
    after = state.play(actual)
    if after.ended:
        actual_value = state.turn * after.result
    else:
        actual_value = -searches(net, [after], 128)[0].value
    loss = -root.children[best(root)].value - actual_value
    if loss < 0.15:
        return None
    return Lesson(ply, min(loss, 1.99), "比较两种走法之后，对手下一手能制造什么威胁。", tuple(pv[:1]), pv,
                  f"模型价值估计相差 {loss:.2f}（范围 −1 到 1）。")


def go_lesson(engine, states, moves, ply, actual, cache):
    def analysis(n):
        if n not in cache:
            cache[n] = engine.analyze(moves[:n], 120, size=states[n].size)
        return cache[n]

    state = states[ply]
    before = analysis(ply)
    choice = min(before["moveInfos"], key=lambda m: m["order"])
    pv = [go_point(p, state.size) for p in choice["pv"][:5]]
    if actual == pv[0]:
        return None
    loss = 0.0
    if actual is not None:
        # 固定黑方视角的目差，乘以当前玩家颜色后再比较。
        loss = state.turn * (choice["scoreLead"] - analysis(ply+1)["rootInfo"]["scoreLead"])
        if loss < 1.0:
            return None
    for point, color in enumerate(state.board):
        if color and pv[0] in liberties(state.board, point) and len(liberties(state.board, point)) == 1:
            stones = tuple(group(state.board, point)[0])
            hint = "数一数这块棋还有几口气，看看能否提子。" if color != state.turn else "己方这块棋只剩一口气，比较接应与脱先。"
            return Lesson(ply, loss, hint, stones, pv, f"这块棋只剩一口气。参考变化由 KataGo 搜索。预计目差变化 {loss:.1f} 点。" if actual is not None else "这块棋只剩一口气。")
    marks = tuple(p for p in pv[:2] if p != PASS)
    detail = f"两种走法的预计目差相差 {loss:.1f} 点。" if actual is not None else "参考变化由 KataGo 搜索。"
    return Lesson(ply, loss, "先判断哪一片区域值得先走，再比较对手的应对。", marks, pv, detail)


def lessons(engines, game, moves, player, live=False, trial=None, cancelled=lambda: False, *, size=None):
    states = replay(game, moves, size)
    net = None
    if game == "gomoku":
        if trial is not None:
            net = trial
        else:
            try:
                net, _ = engines.gomoku("高级")
            except FileNotFoundError:
                if (engines.folder / "manifest.json").exists():
                    raise
    result, cache = [], {}
    indices = [len(moves)] if live else range(len(moves))
    for ply in indices:
        if cancelled():
            return []
        state = states[ply]
        actual = moves[ply] if ply < len(moves) else None
        if state.ended or actual == RESUME or (not live and player and state.turn != player):
            continue
        if game == "go":
            lesson = go_lesson(engines.go, states, moves, ply, actual, cache)
        else:
            lesson = gomoku_lesson(net, state, ply, actual)
        if lesson:
            result.append(lesson)
    return sorted(result, key=lambda lesson: -lesson.priority)[:3]
