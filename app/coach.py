"""提示先给观察方向，再显示可验证的棋盘事实和参考着法。"""
from dataclasses import dataclass
from math import isfinite

from az import best, searches, variation
from engines import go_point
from evaluation import wins
from rules import (PASS, RESUME, Position, applies_forbidden, forbidden_reason, group, label,
                   liberties, line, replay)


@dataclass
class Lesson:
    ply: int
    priority: float
    hint: str
    region: tuple
    pv: list
    detail: str
    candidates: tuple = ()


def _legal_for(state, color, points):
    """按 color 过滤本方禁手点；无禁手规则时原样返回。"""
    if state.game == "gomoku" and applies_forbidden(state.forbidden, color):
        return [p for p in points if forbidden_reason(state.board, p, state.size, color) is None]
    return list(points)


def practice_reply(engines, history, state, load_gomoku, *, use_model=True, go_model_path=None,
                   cancelled=None, initial_stones=None, initial_player=None) -> int | None:
    """为练习首手生成一手合法应手；确定性五子棋战术优先于搜索。"""
    if state.ended:
        return None
    if state.game == "gomoku":
        own_wins = _legal_for(state, state.turn, wins(state, state.turn))
        if own_wins:
            return own_wins[0]
        enemy_wins = _legal_for(state, -state.turn, wins(state, -state.turn))
        if len(enemy_wins) == 1:
            return enemy_wins[0]
        if not use_model:
            return None
        net = load_gomoku()
        if net is None:
            return None
        options = {"cancelled": cancelled} if cancelled else {}
        root = searches(net, [state], 128, **options)[0]
        point = best(root)
        try:
            state.play(point)
        except (TypeError, ValueError):
            return None
        return point

    if not use_model:
        return None
    options = {"model_path": go_model_path} if go_model_path is not None else {}
    if cancelled:
        options["cancelled"] = cancelled
    if initial_stones is not None:
        options["initial_stones"] = initial_stones
    if initial_player is not None:
        options["initial_player"] = initial_player
    analysis = engines.go.analyze(history, 120, size=state.size, **options)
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


def gomoku_lesson(net, state, ply, actual, *, cancelled=None):
    attack = _legal_for(state, state.turn, wins(state, state.turn))
    threats = _legal_for(state, -state.turn, wins(state, -state.turn))
    if attack and actual not in attack:
        p = attack[0]
        cands = tuple({"point": q, "weight": 1.0} for q in attack[:6])
        return Lesson(ply, 3, "哪条线上已经有四颗己方棋子？", tuple(q for q in line(state.board, p, state.turn) if q != p),
                      [p], "这个空点可直接连五。", cands)
    if not attack and len(threats) == 1 and actual != threats[0]:
        p = threats[0]
        marks = tuple(q for q in line(state.board, p, -state.turn) if q != p)
        return Lesson(ply, 2, "如果现在轮到对手，对方能在哪里直接结束这盘棋？",
                      marks, [p], "对手只有一个立即制胜点，封住它即可挡住这一手。", ({"point": p, "weight": 1.0},))
    if net is None:
        return None
    options = {"cancelled": cancelled} if cancelled else {}
    root = searches(net, [state], 128, **options)[0]
    total_visits = sum(c.count for c in root.children.values())
    sorted_children = sorted(root.children.items(), key=lambda item: (item[1].count, item[1].prior), reverse=True)
    cands = tuple(
        {"point": mv, "weight": round(float((child.count / total_visits) if total_visits > 0 else child.prior), 3)}
        for mv, child in sorted_children[:6]
    )
    pv = variation(root)
    if actual is None:
        return Lesson(ply, 0, "先检查立即威胁，再找能延续进攻的区域。", tuple(pv[:1]), pv, "较强版本的搜索参考。", cands)
    if best(root) == actual:
        return None
    after = state.play(actual)
    if after.ended:
        actual_value = state.turn * after.result
    else:
        actual_value = -searches(net, [after], 128, **options)[0].value
    loss = -root.children[best(root)].value - actual_value
    if loss < 0.15:
        return None
    return Lesson(ply, min(loss, 1.99), "比较两种走法之后，对手下一手能制造什么威胁。", tuple(pv[:1]), pv,
                  f"模型价值估计相差 {loss:.2f}（范围 −1 到 1）。", cands)


def go_lesson(engine, states, moves, ply, actual, cache, *, model_path=None, cancelled=None):
    def analysis(n):
        if n not in cache:
            options = {"model_path": model_path} if model_path is not None else {}
            if cancelled:
                options["cancelled"] = cancelled
            cache[n] = engine.analyze(moves[:n], 120, size=states[n].size, **options)
        return cache[n]

    state = states[ply]
    before = analysis(ply)
    cands = _extract_go_candidates(before, state.size)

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
            return Lesson(ply, loss, hint, stones, pv, f"这块棋只剩一口气。参考变化由 KataGo 搜索。预计目差变化 {loss:.1f} 点。" if actual is not None else "这块棋只剩一口气。", tuple(cands))
    marks = tuple(p for p in pv[:2] if p != PASS)
    detail = f"两种走法的预计目差相差 {loss:.1f} 点。" if actual is not None else "参考变化由 KataGo 搜索。"
    return Lesson(ply, loss, "先判断哪一片区域值得先走，再比较对手的应对。", marks, pv, detail, tuple(cands))


def lessons(engines, game, moves, player, live=False, trial=None, cancelled=None, *, size=None,
            use_model=True, go_model_path=None, forbidden=False):
    states = replay(game, moves, size, forbidden=forbidden)
    if game == "go" and not use_model:
        return []
    net = None
    if game == "gomoku" and use_model:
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
        if cancelled and cancelled():
            return []
        state = states[ply]
        actual = moves[ply] if ply < len(moves) else None
        if state.ended or actual == RESUME or (not live and player and state.turn != player):
            continue
        if game == "go":
            lesson = go_lesson(engines.go, states, moves, ply, actual, cache,
                               model_path=go_model_path, cancelled=cancelled)
        else:
            lesson = gomoku_lesson(net, state, ply, actual, cancelled=cancelled)
        if lesson:
            result.append(lesson)
    return sorted(result, key=lambda lesson: -lesson.priority)[:3]


def _extract_go_candidates(analysis_dict, size, top_k=6):
    infos = [m for m in ((analysis_dict or {}).get("moveInfos") or []) if m.get("move", "").upper() != "PASS"]
    total_visits = sum(m.get("visits", 0) for m in infos)
    cands = []
    sorted_infos = sorted(infos, key=lambda m: (m.get("visits", 0), m.get("prior", 0.0)), reverse=True)
    for info in sorted_infos[:top_k]:
        try:
            pt = go_point(info["move"].upper(), size)
            if pt != PASS and 0 <= pt < size * size:
                w = (info.get("visits", 0) / total_visits) if total_visits > 0 else info.get("prior", 0.0)
                cands.append({"point": pt, "weight": round(float(w), 3)})
        except (TypeError, ValueError):
            continue
    return cands


def _legal_variation(state, moves, limit=8):
    """按棋规截取合法变化，停着也计入手数。"""
    legal = []
    for move in moves[:limit]:
        if state.ended:
            break
        try:
            state = state.play(move)
        except (TypeError, ValueError):
            break
        legal.append(move)
    return legal


def variation_preview(state, moves, *, include_steps=False):
    """返回变化终局和仍留在棋盘上的变化手数，不修改原始局面。"""
    numbered, steps = {}, []
    for number, move in enumerate(moves, 1):
        previous_board = state.board
        color = state.turn
        state = state.play(move)
        numbered = {point: item for point, item in numbered.items() if state.board[point] == item[1]}
        if move != PASS:
            numbered[move] = (number, color)
        if include_steps:
            points = [None] * number
            for point, (ply, _) in numbered.items():
                points[ply - 1] = point
            steps.append({
                "changes": [[point, value] for point, (before, value) in
                            enumerate(zip(previous_board, state.board)) if before != value],
                "movePoints": points,
            })
    move_points = [None] * len(moves)
    for point, (number, _) in numbered.items():
        move_points[number - 1] = point
    preview = {"board": list(state.board), "movePoints": move_points,
               "sequence": [label(point, state.size) for point in moves]}
    if include_steps:
        preview["steps"] = steps
    return preview


def _go_position_variations(state, analysis, top_k, *, reports_black=True):
    """从 KataGo 的一次采样中提取候选和合法变化。"""
    infos = analysis.get("moveInfos") or []
    infos = sorted(infos, key=lambda item: (item.get("order", 9999), -item.get("visits", 0)))
    result, seen = [], set()
    for info in infos:
        try:
            first = str(info["move"]).upper()
            point = go_point(first, state.size)
            if point != PASS and (not 0 <= point < len(state.board) or label(point, state.size) != first):
                continue
            raw_pv = info.get("pv") or []
            names = [first] + ([str(item).upper() for item in raw_pv[1:]]
                               if raw_pv and str(raw_pv[0]).upper() == first
                               else [str(item).upper() for item in raw_pv])
            moves = []
            for name in names:
                try:
                    candidate = go_point(name, state.size)
                except (TypeError, ValueError, IndexError, AttributeError):
                    break
                if candidate != PASS and (not 0 <= candidate < len(state.board)
                                          or label(candidate, state.size) != name):
                    break
                moves.append(candidate)
            pv = _legal_variation(state, moves)
            winrate = info.get("winrate")
            if type(winrate) not in (int, float) or not isfinite(winrate) or not 0 <= winrate <= 1:
                winrate = None
            elif reports_black and state.turn == -1:
                winrate = 1 - winrate
            if pv and point not in seen:
                result.append({"point": point, "winrate": None if winrate is None else round(winrate, 3), "pv": pv})
                seen.add(point)
        except (TypeError, ValueError, KeyError, IndexError, AttributeError):
            continue
        if len(result) >= top_k:
            break
    return result


def black_winrate(engine, rate, turn):
    """把引擎报告的胜率换算成黑方视角，供胜率图和候选列表显示。"""
    if type(rate) not in (int, float) or not isfinite(rate) or not 0 <= rate <= 1:
        return None
    if getattr(engine, "winrates_black", True) or turn == 1:
        return float(rate)
    return 1 - float(rate)


def _black_root_rate(analysis, *, reports_black=True, turn=1):
    rate = (analysis.get("rootInfo") or {}).get("winrate")
    if type(rate) not in (int, float) or not isfinite(rate) or not 0 <= rate <= 1:
        return None
    return float(rate) if reports_black or turn == 1 else 1 - float(rate)


def position_variations(engines, state, history, *, net=None, go_model_path=None, cancelled=None,
                        top_k=6, report=None):
    """分析当前行棋方的候选着法、估计胜率和各自的合法变化。"""
    if state.ended:
        return []
    options = {"cancelled": cancelled} if cancelled else {}
    if state.game == "go":
        if go_model_path is not None:
            options["model_path"] = go_model_path
        analysis = engines.go.analyze(history, 160, size=state.size, **options)
        result = _go_position_variations(state, analysis, top_k,
                                         reports_black=engines.go.winrates_black)
        if report is not None:
            report(result, _black_root_rate(analysis, reports_black=engines.go.winrates_black,
                                            turn=state.turn))
        return result

    if net is None:
        return []
    root = searches(net, [state], 128, **options)[0]
    ranked = sorted(root.children.items(), key=lambda item: (item[1].count, item[1].prior), reverse=True)
    points = [point for point, _ in ranked[:top_k]]
    if len(points) < top_k:
        for item in eval_gomoku_policy(net, state, top_k=top_k, tactical=False):
            if item["point"] not in points:
                points.append(item["point"])
                if len(points) >= top_k:
                    break
    after = [state.play(point) for point in points]
    pending = [position for position in after if not position.ended]
    roots = iter(searches(net, pending, 48, **options) if pending else [])
    result = []
    for point, position in zip(points, after):
        if position.ended:
            winrate = 0.5 if position.result == 0 else float(position.result == state.turn)
            pv = [point]
        else:
            child = next(roots)
            winrate = max(0.0, min(1.0, (1 - child.value) / 2))
            pv = _legal_variation(state, [point, *variation(child, limit=7)])
        result.append({"point": point, "winrate": round(winrate, 3), "pv": pv})
    # 较浅的搜索树可能只含一手应对；从各条变化末尾继续批量搜索，
    # 让有后续的候选也能展示多手，同时在终局或引擎无结果时停止。
    while True:
        pending = []
        for item in result:
            if len(item["pv"]) >= 5:
                continue
            position = state
            for move in item["pv"]:
                position = position.play(move)
            if not position.ended:
                pending.append((item, position))
        if not pending:
            break
        next_roots = searches(net, [position for _, position in pending], 24, **options)
        progress = False
        for (item, position), child in zip(pending, next_roots):
            more = _legal_variation(position, variation(child, limit=5 - len(item["pv"])))
            if more:
                item["pv"].extend(more)
                progress = True
        if not progress:
            break
    result.sort(key=lambda item: item["winrate"], reverse=True)
    if report is not None:
        rate = (1 + root.value * state.turn) / 2 if root.count else None
        report(result, rate)
    return result


def stream_position_variations(engines, state, history, *, net=None, go_model_path=None,
                               cancelled=None, top_k=6, report):
    """持续采样同一局面；每次发布来自真实搜索的候选、变化及黑方胜率。"""
    if state.ended:
        return
    stopped = cancelled or (lambda: False)
    if state.game == "go":
        def publish(analysis):
            if not stopped():
                report(_go_position_variations(state, analysis, top_k,
                                               reports_black=engines.go.winrates_black),
                       _black_root_rate(analysis, reports_black=engines.go.winrates_black,
                                        turn=state.turn))

        while not stopped():
            options = {"size": state.size, "cancelled": stopped, "progress": publish}
            if go_model_path is not None:
                options["model_path"] = go_model_path
            analysis = engines.go.analyze(history, 100000, **options)
            publish(analysis)
        return

    if net is None:
        return

    def publish(roots):
        if stopped() or not roots or not roots[0].count:
            return
        root = roots[0]
        ranked = sorted(root.children.items(), key=lambda item: (item[1].count, item[1].prior), reverse=True)
        candidates = []
        for point, child in ranked:
            if not child.count:
                continue
            pv = _legal_variation(state, [point, *variation(child, limit=7)])
            if pv:
                candidates.append({"point": point, "winrate": round((1 - child.value) / 2, 3), "pv": pv})
            if len(candidates) >= top_k:
                break
        report(candidates, (1 + root.value * state.turn) / 2)

    remote = hasattr(type(net), "remote_search")
    while not stopped():
        # 远端协议按批返回搜索树；本机可在同一棵搜索树上周期性发布。
        searches(net, [state], 128 if remote else 100000, max_time=1.5 if remote else 0,
                 cancelled=stopped, progress=publish)


def _batch_gomoku_winrates(net, states, *, cancelled=None):
    """用可取消的分批推理计算多个五子棋盘面的黑方胜率（0.0 ~ 1.0）。"""
    import numpy as np
    import torch
    from az import predict_15

    results = [0.5] * len(states)
    pending = []
    for idx, st in enumerate(states):
        if st.ended:
            results[idx] = 0.5 if st.result == 0 else (1.0 if st.result == 1 else 0.0)
        else:
            pending.append((idx, st))
    if not pending or net is None:
        return results

    device = next(net.parameters()).device
    size = pending[0][1].size
    cells = size * size
    for offset in range(0, len(pending), 16):
        if cancelled and cancelled():
            raise RuntimeError("模型任务已停止")
        batch = pending[offset:offset + 16]
        boards = np.asarray([st.board for _, st in batch], dtype=np.int8)
        turns = np.asarray([st.turn for _, st in batch], dtype=np.int8)[:, None]
        inputs = np.empty((len(batch), 3, cells), dtype=np.float32)
        inputs[:, 0] = boards == turns
        inputs[:, 1] = boards == -turns
        inputs[:, 2] = turns == 1
        planes = torch.from_numpy(inputs.reshape(-1, 3, size, size)).to(device)
        with torch.inference_mode():
            _, values = predict_15(net, planes) if size == 15 else net(planes)
        for (idx, st), val in zip(batch, values.cpu().tolist()):
            results[idx] = max(0.0, min(1.0, (st.turn * float(val) + 1.0) / 2.0))
    return results


def eval_gomoku_winrate(net, state) -> float:
    return _batch_gomoku_winrates(net, [state])[0]


def eval_gomoku_policy(net, state, top_k=6, *, tactical=True):
    """用单次神经网络前向推理返回五子棋当前盘面的 Top-K 候选点及归一化权重（~3-4ms）。"""
    if net is None or state.ended:
        return []
    if tactical:
        attack = _legal_for(state, state.turn, wins(state, state.turn))
        if attack:
            return [{"point": int(q), "weight": 1.0} for q in attack[:top_k]]
        threats = _legal_for(state, -state.turn, wins(state, -state.turn))
        if len(threats) == 1:
            return [{"point": int(threats[0]), "weight": 1.0}]

    import numpy as np
    import torch
    from az import predict_15

    device = next(net.parameters()).device
    size = state.size
    cells = size * size
    board = np.asarray(state.board, dtype=np.int8)
    turn = state.turn
    inputs = np.empty((1, 3, cells), dtype=np.float32)
    inputs[0, 0] = board == turn
    inputs[0, 1] = board == -turn
    inputs[0, 2] = 1.0 if turn == 1 else 0.0
    planes = torch.from_numpy(inputs.reshape(1, 3, size, size)).to(device)
    with torch.inference_mode():
        logits, _ = predict_15(net, planes) if size == 15 else net(planes)
    scores = logits[0].cpu().numpy()
    legal = np.flatnonzero(board == 0)
    if applies_forbidden(state.forbidden, state.turn):
        allowed = np.asarray(
            [p for p in legal.tolist() if forbidden_reason(state.board, int(p), size, state.turn) is None],
            dtype=np.int64)
        legal = allowed
    if legal.size == 0:
        return []
    legal_scores = scores[legal]
    legal_scores = legal_scores - float(np.max(legal_scores))
    probs = np.exp(legal_scores)
    total = float(np.sum(probs))
    if total <= 0:
        return []
    probs = probs / total
    order = np.argsort(-probs)[:top_k]
    top_probs = probs[order]
    top_sum = float(np.sum(top_probs))
    if top_sum <= 0:
        return []
    out = []
    for idx, prob in zip(order, top_probs):
        weight = round(float(prob / top_sum), 3)
        if weight >= 0.01:
            out.append({"point": int(legal[idx]), "weight": weight})
    return out


def gomoku_curve(net, moves, size, forbidden=False):
    """用单次批量推理计算五子棋历史着法（1..N 手）的黑方胜率曲线。"""
    if net is None or not moves:
        return []
    states = replay("gomoku", moves, size, forbidden=forbidden)
    ply_states, ply_nums = [], []
    move_num = 0
    for ply in range(1, len(states)):
        if moves[ply - 1] == RESUME:
            continue
        move_num += 1
        ply_nums.append(move_num)
        ply_states.append(states[ply])
    if not ply_states:
        return []
    winrates = _batch_gomoku_winrates(net, ply_states)
    return [{"ply": num, "winrate": round(wr, 3)} for num, wr in zip(ply_nums, winrates)]


def analyze_review(engines, game, moves, player, *, trial=None, cancelled=None, size=None,
                   use_model=True, go_model_path=None, progress=None, forbidden=False):
    states = replay(game, moves, size, forbidden=forbidden)
    if game == "go" and not use_model:
        return [], [], {}
    net = None
    if game == "gomoku" and use_model:
        if trial is not None:
            net = trial
        else:
            try:
                net, _ = engines.gomoku("高级")
            except FileNotFoundError:
                if (engines.folder / "manifest.json").exists():
                    raise

    move_numbers = {}
    move_num = 0
    for ply in range(len(states)):
        if ply > 0 and moves[ply - 1] == RESUME:
            continue
        move_numbers[ply] = move_num
        move_num += 1
    curve_by_ply = {}

    def report(points):
        fresh = []
        for point in points:
            if point is None or curve_by_ply.get(point["ply"]) == point["winrate"]:
                continue
            curve_by_ply[point["ply"]] = point["winrate"]
            fresh.append(point)
        if fresh and progress is not None:
            progress(fresh)

    def go_curve_point(ply):
        if ply not in move_numbers:
            return None
        info = cache.get(ply, {})
        root_info = info.get("rootInfo", {})
        if "winrate" in root_info:
            wr = black_winrate(engines.go, root_info["winrate"], states[ply].turn)
            if wr is None:
                return None
            # 本机 go_analysis.cfg 报告黑方视角，预装远程按行棋方报告，这里统一成黑方。
            return {"ply": move_numbers[ply], "winrate": round(wr, 3)}
        if states[ply].ended:
            wr = 1.0 if states[ply].result == 1 else (0.0 if states[ply].result == -1 else 0.5)
            return {"ply": move_numbers[ply], "winrate": round(wr, 3)}
        return None

    # 五子棋先分批计算胜率，边算边发布，让复盘曲线随分析逐步生长。
    if game == "gomoku" and net is not None:
        numbered_states = [(ply, state) for ply, state in enumerate(states) if ply in move_numbers]
        for offset in range(0, len(numbered_states), 8):
            if cancelled and cancelled():
                return [], [], {}
            chunk = numbered_states[offset:offset+8]
            winrates = _batch_gomoku_winrates(net, [state for _, state in chunk], cancelled=cancelled)
            report([{"ply": move_numbers[ply], "winrate": round(wr, 3)}
                    for (ply, _), wr in zip(chunk, winrates)])

    cards, cache = [], {}
    for ply in range(len(moves)):
        if cancelled and cancelled():
            return [], [], {}
        state = states[ply]
        actual = moves[ply]
        if state.ended or actual == RESUME or (player and state.turn != player):
            continue
        if game == "go":
            lesson = go_lesson(engines.go, states, moves, ply, actual, cache,
                               model_path=go_model_path, cancelled=cancelled)
            report(go_curve_point(index) for index in sorted(cache))
        else:
            lesson = gomoku_lesson(net, state, ply, actual, cancelled=cancelled)
        if lesson:
            cards.append(lesson)
    cards = sorted(cards, key=lambda lesson: -lesson.priority)[:3]

    if cancelled and cancelled():
        return [], [], {}
    candidates_by_ply = {}
    if game == "go":
        report(go_curve_point(ply) for ply in sorted(move_numbers))
        for ply in sorted(move_numbers):
            if states[ply].ended:
                continue
            cands = _extract_go_candidates(cache.get(ply, {}), states[ply].size)
            if cands:
                candidates_by_ply[ply] = cands
    curve = [{"ply": ply, "winrate": curve_by_ply[ply]} for ply in sorted(curve_by_ply)]
    return cards, curve, candidates_by_ply
