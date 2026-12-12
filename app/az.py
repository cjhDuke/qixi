"""9 路自由五子棋的策略价值网络与 PUCT。"""
import math
import time
from dataclasses import dataclass, field
from functools import cached_property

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

def encode(state):
    board = np.asarray(state.board).reshape(N, N)
    return np.stack([board == state.turn, board == -state.turn,
                     np.full_like(board, state.turn == 1)]).astype(np.float32)


def load_net(path, device="cpu"):
    data = torch.load(path, map_location="cpu", weights_only=True)
    if data["rules"] != RULES["gomoku"]:
        raise ValueError("权重棋规与当前棋局不匹配")
    net = Network(**data["config"])
    net.load_state_dict(data["weights"])
    return net.to(device).eval(), data["round"]


def predict_15(net, planes):
    """用九个重叠 9×9 窗口评估 15 路盘面并合并全盘策略。"""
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


@torch.inference_mode()
def _search_same_size(net, positions, visits, rng=None, *, max_time=0, exploration=1.5, cancelled=None,
                      progress=None):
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
                if size == 15:
                    if len(valid) == cells:
                        valid = [cells // 2]
                    elif len(valid) <= cells - 7:
                        w_self = wins(state, state.turn)
                        w_opp = [p for p in wins(state, -state.turn) if p in state.legal_moves]
                        valid = w_self or w_opp or valid
                scores = scores[valid]
                probs = np.exp(scores - scores.max())
                probs /= probs.sum()
                if step == 0 and rng is not None:
                    probs = 0.75 * probs + 0.25 * rng.dirichlet(np.full(len(valid), 0.3))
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
             progress=None):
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
                                   progress=progress)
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
