"""自由五子棋的策略价值网络（9 路兼容版 + 原生多尺寸 FCN）、全合法点 PUCT 搜索与独立战术分析。"""
import math
import time
from dataclasses import dataclass, field
from functools import cache, cached_property

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from rules import CELLS, N, RULES, wins


class Residual(nn.Module):
    def __init__(self, width):
        super().__init__()
        self.layers = nn.Sequential(
            nn.Conv2d(width, width, 3, padding=1, bias=False), nn.BatchNorm2d(width), nn.ReLU(),
            nn.Conv2d(width, width, 3, padding=1, bias=False), nn.BatchNorm2d(width))

    def forward(self, x):
        return torch.relu(x + self.layers(x))


class Network(nn.Module):
    def __init__(self, width=64, blocks=4):
        super().__init__()
        self.config = {"width": width, "blocks": blocks}
        self.body = nn.Sequential(nn.Conv2d(3, width, 3, padding=1), nn.ReLU(),
                                  *(Residual(width) for _ in range(blocks)))
        self.policy = nn.Sequential(nn.Conv2d(width, 2, 1), nn.ReLU(), nn.Flatten(), nn.Linear(2 * CELLS, CELLS))
        self.value = nn.Sequential(nn.Conv2d(width, 1, 1), nn.ReLU(), nn.Flatten(),
                                   nn.Linear(CELLS, width), nn.ReLU(), nn.Linear(width, 1), nn.Tanh())

    def forward(self, x):
        features = self.body(x)
        return self.policy(features), self.value(features).flatten()


class FCNNetwork(nn.Module):
    """原生支持任意棋盘尺寸（9×9 / 15×15）的全卷积残差策略价值网络。"""

    def __init__(self, width=128, blocks=8):
        super().__init__()
        self.config = {"arch": "fcn", "width": width, "blocks": blocks}
        self.body = nn.Sequential(
            nn.Conv2d(3, width, 3, padding=1, bias=False), nn.BatchNorm2d(width), nn.ReLU(),
            *(Residual(width) for _ in range(blocks)),
        )
        self.policy = nn.Sequential(
            nn.Conv2d(width, 32, 1, bias=False), nn.BatchNorm2d(32), nn.ReLU(),
            nn.Conv2d(32, 1, 1),
        )
        self.value = nn.Sequential(
            nn.Conv2d(width, 32, 1, bias=False), nn.BatchNorm2d(32), nn.ReLU(),
            nn.AdaptiveAvgPool2d(1), nn.Flatten(),
            nn.Linear(32, width), nn.ReLU(), nn.Linear(width, 1), nn.Tanh(),
        )

    def forward(self, x):
        features = self.body(x)
        return self.policy(features).flatten(1), self.value(features).flatten()


def encode(state):
    size = state.size
    board = np.asarray(state.board).reshape(size, size)
    return np.stack([board == state.turn, board == -state.turn,
                     np.full_like(board, state.turn == 1)]).astype(np.float32)


def load_net(path, device="cpu"):
    data = torch.load(path, map_location="cpu", weights_only=True)
    version = data.get("formatVersion", 1)
    if type(version) is not int or version not in (1, 2):
        raise ValueError("权重格式版本无效")
    cfg = dict(data["config"])
    if version == 2:
        if data.get("rules") != "freestyle":
            raise ValueError("权重棋规与当前棋局不匹配")
        if cfg.get("arch") != "fcn":
            raise ValueError("混训权重必须使用 FCN 网络")
        net = FCNNetwork(width=cfg["width"], blocks=cfg["blocks"])
        net.load_state_dict(data["weights"])
        net.board_size = None
    else:
        if data["rules"] not in (RULES["gomoku"], "freestyle-15"):
            raise ValueError("权重棋规与当前棋局不匹配")
        board_size = data.get("boardSize", 9)
        if board_size not in (9, 15):
            raise ValueError("权重棋盘尺寸无效")
        if cfg.get("arch") == "fcn":
            net = FCNNetwork(width=cfg["width"], blocks=cfg["blocks"])
        else:
            net = Network(**cfg)
        net.load_state_dict(data["weights"])
        net.board_size = board_size
    return net.to(device).eval(), data["round"]


def predict_15(net, planes):
    """15 路推理：FCN 原生全盘一次前向；旧 9×9 权重走九个重叠窗口合并。"""
    if isinstance(net, FCNNetwork):
        return net(planes)
    batch = len(planes)
    windows = planes.unfold(2, N, 3).unfold(3, N, 3)
    windows = windows.permute(0, 2, 3, 1, 4, 5).reshape(-1, 3, N, N)
    logits, values = net(windows)
    weights = 1 + windows[:, :2].sum((1, 2, 3)).reshape(batch, -1)
    priors = logits.softmax(dim=1).reshape(batch, -1, CELLS) * weights.unsqueeze(-1)
    patches = priors.transpose(1, 2)
    merged = F.fold(patches, (15, 15), N, stride=3)
    coverage = F.fold(torch.ones_like(patches[:1]), (15, 15), N, stride=3)
    policy = (merged / coverage).flatten(1).clamp_min(torch.finfo(logits.dtype).tiny).log()
    value = (values.reshape_as(weights) * weights).sum(1) / weights.sum(1)
    return policy, value


@dataclass
class Node:
    prior: float = 1.0
    count: int = 0
    total: float = 0.0
    expansion: tuple | None = field(default=None, repr=False)

    @cached_property
    def children(self):
        if self.expansion is None:
            return {}
        moves, priors = self.expansion
        self.expansion = None
        return {move: Node(float(prior)) for move, prior in zip(moves, priors)}

    @property
    def value(self):
        return self.total / self.count if self.count else 0.0

    def select(self, exploration=1.5):
        scale = exploration * math.sqrt(max(1, self.count))
        return max(self.children.items(), key=lambda item:
                   -item[1].value + scale * item[1].prior / (1 + item[1].count))


@cache
def _local_neighborhood(size, radius):
    table = []
    for p in range(size * size):
        x0, y0 = p % size, p // size
        pts = []
        for y in range(max(0, y0 - radius), min(size, y0 + radius + 1)):
            row = y * size
            for x in range(max(0, x0 - radius), min(size, x0 + radius + 1)):
                q = row + x
                if q != p:
                    pts.append(q)
        table.append(tuple(pts))
    return tuple(table)


def local_candidates(state, radius=2):
    """15 路局部候选裁剪：仅保留距离已有棋子切比雪夫距离 <= radius 的合法空点。"""
    valid = state.legal_moves
    size = state.size
    if size < 15 or len(valid) == size * size:
        return valid
    board = state.board
    occupied = [p for p, v in enumerate(board) if v != 0]
    if not occupied:
        return valid
    near = set()
    table = _local_neighborhood(size, radius)
    for p in occupied:
        for q in table[p]:
            if board[q] == 0:
                near.add(q)
    if not near:
        return valid
    filtered = [p for p in valid if p in near]
    return filtered or valid


def _vcf_search(state, attacker, depth, deadline):
    """轻量连续冲四（VCF）必胜搜索，完整遵守当前棋规与禁手。"""
    if depth <= 0 or time.perf_counter() >= deadline or state.ended:
        return None
    valid = state.legal_moves
    if not valid:
        return None
    valid_set = set(valid)
    immediate = [p for p in wins(state, attacker) if p in valid_set]
    if immediate:
        return immediate[0]
    opp_wins = [p for p in wins(state, -attacker) if p in valid_set]
    if len(opp_wins) >= 2:
        return None
    cands = opp_wins if opp_wins else local_candidates(state, radius=2)
    for move in cands:
        nxt = state.play(move)
        if nxt.ended:
            if nxt.result == attacker:
                return move
            continue
        threats = wins(nxt, attacker)
        if not threats:
            continue
        if len(threats) >= 2:
            return move
        defense = threats[0]
        if defense not in nxt.legal_moves:
            return move
        after_def = nxt.play(defense)
        if after_def.ended:
            if after_def.result == attacker:
                return move
            continue
        if _vcf_search(after_def, attacker, depth - 1, deadline) is not None:
            return move
    return None


def tactical_move(state, max_depth=8, time_limit=0.08):
    """即时战术与 VCF 算杀：一步成五 > 必挡成五 > 一步活四 > 连续冲四杀 > 防对手一步活四。"""
    if state.game != "gomoku" or state.ended:
        return None
    valid = state.legal_moves
    if not valid:
        return None
    valid_set = set(valid)
    me = state.turn
    # 1. 一步成五
    w_self = [p for p in wins(state, me) if p in valid_set]
    if w_self:
        return w_self[0]
    # 2. 必挡对手一步成五
    w_opp = [p for p in wins(state, -me) if p in valid_set]
    if w_opp:
        return w_opp[0]
    # 3. 己方一步成活四（双成五点）
    cands = local_candidates(state, radius=2)
    for p in cands:
        nxt = state.play(p)
        if not nxt.ended and len(wins(nxt, me)) >= 2:
            return p
    # 4. 己方连续冲四必胜（VCF）
    deadline = time.perf_counter() + time_limit
    vcf = _vcf_search(state, me, max_depth, deadline)
    if vcf is not None:
        return vcf
    # 5. 防守对手一步成活四（在对手视角下若存在一步双成五点则优先拦截）
    opp_state = type(state)(
        game=state.game, board=state.board, turn=-me,
        passes=state.passes, result=None, winning=(),
        history=state.history, forbidden=state.forbidden,
    )
    opp_valid = set(opp_state.legal_moves)
    for p in cands:
        if p in opp_valid:
            nxt = opp_state.play(p)
            if not nxt.ended and len(wins(nxt, -me)) >= 2:
                return p
    return None


def choose_move(net, state, visits=64):
    """对局仅根据网络和搜索访问次数选点。"""
    return best(searches(net, [state], visits)[0])


@torch.inference_mode()
def _search_same_size(net, positions, visits, rng=None, *, max_time=0, exploration=1.5, cancelled=None,
                      progress=None, prior_temperature=1.0, noise_total=None):
    """同步推进多盘搜索，每次将不同棋局的叶子合成一个设备批次。"""
    if visits < 1 or any(s.ended for s in positions):
        raise ValueError("搜索需要正访问数和未终局的盘面")
    roots = [Node() for _ in positions]
    if not positions:
        return roots
    size = positions[0].size
    cells = size * size
    device = next(net.parameters()).device
    deadline = time.monotonic() + max_time if max_time else None
    next_report = 0.0
    for step in range(visits + 1):
        if cancelled and cancelled():
            raise RuntimeError("模型任务已停止")
        pending = []
        paths = []
        for state, root in zip(positions, roots):
            node, path = root, [root]
            # 未访问节点尚未展开；先检查 count，避免 cached_property 缓存空 children。
            while node.count and node.children:
                move, node = node.select(exploration)
                state = state.play(move)
                path.append(node)
            if state.ended:
                paths.append((path, state.result * state.turn))
            else:
                pending.append((state, node, path))
        if pending:
            boards = np.asarray([s.board for s, _, _ in pending], dtype=np.int8)
            turns = np.asarray([s.turn for s, _, _ in pending], dtype=np.int8)[:, None]
            inputs = np.empty((len(pending), 3, cells), dtype=np.float32)
            inputs[:, 0] = boards == turns
            inputs[:, 1] = boards == -turns
            inputs[:, 2] = turns == 1
            planes = torch.from_numpy(inputs.reshape(-1, 3, size, size)).to(device)
            logits, values = predict_15(net, planes) if size == 15 else net(planes)
            for (state, node, path), scores, value in zip(pending, logits.cpu().numpy(), values.cpu().tolist()):
                valid = state.legal_moves
                scores = scores[valid]
                # 自对弈时软化过度集中的先验，让搜索有机会探索低概率合法点。
                if step == 0 and rng is not None:
                    scores = scores / prior_temperature
                probs = np.exp(scores - scores.max())
                probs /= probs.sum()
                if step == 0 and rng is not None:
                    alpha = noise_total / len(valid) if noise_total else 0.3
                    probs = 0.75 * probs + 0.25 * rng.dirichlet(np.full(len(valid), alpha))
                node.expansion = (valid, probs)
                paths.append((path, value))
        for path, value in paths:
            for node in reversed(path):
                node.count += 1
                node.total += value
                value = -value
        if progress is not None and step >= 1 and time.monotonic() >= next_report:
            progress(roots)
            next_report = time.monotonic() + 0.5
        # Always complete root expansion and one child visit so best() has a move.
        if step >= 1 and deadline is not None and time.monotonic() >= deadline:
            break
    return roots


def searches(net, positions, visits, rng=None, *, max_time=0, exploration=1.5, cancelled=None,
             progress=None, prior_temperature=1.0, noise_total=None):
    """搜索一批同尺寸或混合尺寸的未终局盘面，返回次序与输入一致。"""
    if visits < 1 or any(s.ended for s in positions):
        raise ValueError("搜索需要正访问数和未终局的盘面")
    if hasattr(type(net), "remote_search"):
        if rng is not None:
            raise ValueError("远程推理权重不能用于训练；请选择远程训练模式")
        result = net.remote_search(positions, visits, max_time=max_time, exploration=exploration, cancelled=cancelled)
        if progress is not None:
            progress(result)
        return result
    roots = [None] * len(positions)
    groups = {}
    for index, state in enumerate(positions):
        groups.setdefault(state.size, []).append((index, state))
    for items in groups.values():
        result = _search_same_size(net, [state for _, state in items], visits, rng,
                                   max_time=max_time, exploration=exploration, cancelled=cancelled,
                                   progress=progress, prior_temperature=prior_temperature,
                                   noise_total=noise_total)
        for (index, _), root in zip(items, result):
            roots[index] = root
    return roots


def best(root):
    return max(root.children, key=lambda p: (root.children[p].count, root.children[p].prior))


def variation(root, limit=5):
    points = []
    while root.children and len(points) < limit:
        move = best(root)
        root = root.children[move]
        if not root.count:
            break
        points.append(move)
    return points
