"""提示先给观察方向，再显示可验证的棋盘事实和参考着法。"""
from dataclasses import dataclass

from az import best, searches, variation
from engines import go_point
from evaluation import wins
from rules import PASS, RESUME, Position, group, label, liberties, line, replay


@dataclass
class Lesson:
    ply: int
    priority: float
    hint: str
    region: tuple
    pv: list
    detail: str


def practice_reply(engines, history, state, load_gomoku) -> int | None:
    """为练习首手生成一手合法应手；确定性五子棋战术优先于搜索。"""
    if state.ended:
        return None
    if state.game == "gomoku":
        own_wins = wins(state, state.turn)
        if own_wins:
            return own_wins[0]
        enemy_wins = wins(state, -state.turn)
        if len(enemy_wins) == 1:
            return enemy_wins[0]
        net = load_gomoku()
        if net is None:
            return None
        root = searches(net, [state], 128)[0]
        point = best(root)
        try:
            state.play(point)
        except (TypeError, ValueError):
            return None
        return point

    analysis = engines.go.analyze(history, 120, size=state.size)
    candidates = analysis.get("moveInfos") or []
    try:
        ordered = sorted(candidates, key=lambda item: item["order"])
    except (TypeError, KeyError):
        ordered = candidates
    for candidate in ordered:
        try:
            raw = candidate["move"].upper()
            point = go_point(raw, state.size)
            if point != PASS and (not 0 <= point < len(state.board) or label(point, state.size) != raw):
                continue
            state.play(point)
            return point
        except (TypeError, ValueError, KeyError, IndexError, AttributeError):
            continue
    return None


def capture_description(before, after):
    removed = [p for p, color in enumerate(before.board) if color == -before.turn and after.board[p] == 0]
    if not removed:
        return ""
    color = "黑方" if before.turn == -1 else "白方"
    points = "、".join(label(p, before.size) for p in removed)
    return f"提走{color} {len(removed)} 子（{points}）。"


def practice_commentary(start, first_move, reply, detail="", *, reference_move=None) -> str:
    """只描述可由规则或盘面变化验证的事实；detail 由调用方提供。"""
    after_first = start.play(first_move)
    fragments = []
    if start.game == "gomoku":
        winning = wins(start, start.turn)
        threats = wins(start, -start.turn)
        if after_first.winning:
            fragments.append("这一手直接连五。")
        elif winning:
            fragments.append(f"首手未走己方可直接连五的 {label(winning[0], start.size)}，漏掉直接连五。")
        elif len(threats) == 1 and first_move != threats[0]:
            fragments.append(f"首手未挡住对手立即连五点 {label(threats[0], start.size)}，属于漏挡。")
    else:
        taken = capture_description(start, after_first)
        if taken:
            fragments.append("首手" + taken)
        elif reference_move is not None and reference_move != first_move:
            taken = capture_description(start, start.play(reference_move))
            if taken:
                fragments.append(f"此处原可在 {label(reference_move, start.size)} {taken}")
    if reply is not None:
        after_reply = after_first.play(reply)
        if after_reply.winning:
            fragments.append(f"对手在 {label(reply, start.size)} 直接连五。")
        elif start.game == "go":
            taken = capture_description(after_first, after_reply)
            if taken:
                fragments.append("应手" + taken)
    if detail:
        fragments.append(detail)
    return "".join(fragments)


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
