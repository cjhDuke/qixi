"""9 路自由五子棋的策略价值网络与 PUCT。"""
import math
from dataclasses import dataclass, field

import numpy as np
import torch
from torch import nn

from rules import CELLS, N, RULES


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


@dataclass
class Node:
    prior: float = 1.0
    count: int = 0
    total: float = 0.0
    children: dict = field(default_factory=dict)

    @property
    def value(self):
        return self.total / self.count if self.count else 0.0

    def select(self):
        scale = 1.5 * math.sqrt(max(1, self.count))
        return max(self.children.items(), key=lambda item:
                   -item[1].value + scale * item[1].prior / (1 + item[1].count))


@torch.inference_mode()
def searches(net, positions, visits, rng=None):
    """同步推进多盘搜索，每次将不同棋局的叶子合成一个设备批次。"""
    if visits < 1 or any(s.ended for s in positions):
        raise ValueError("搜索需要正访问数和未终局的盘面")
    roots = [Node() for _ in positions]
    device = next(net.parameters()).device
    for step in range(visits + 1):
        pending = []
        paths = []
        for state, root in zip(positions, roots):
            node, path = root, [root]
            while node.children:
                move, node = node.select()
                state = state.play(move)
                path.append(node)
            if state.ended:
                paths.append((path, state.result * state.turn))
            else:
                pending.append((state, node, path))
        if pending:
            inputs = np.stack([encode(state) for state, _, _ in pending])
            logits, values = net(torch.from_numpy(inputs).to(device))
            for (state, node, path), scores, value in zip(pending, logits.cpu().numpy(), values.cpu().tolist()):
                valid = state.empty
                scores = scores[valid]
                probs = np.exp(scores - scores.max())
                probs /= probs.sum()
                if step == 0 and rng is not None:
                    probs = 0.75 * probs + 0.25 * rng.dirichlet(np.full(len(valid), 0.3))
                node.children = {p: Node(float(prob)) for p, prob in zip(valid, probs)}
                paths.append((path, value))
        for path, value in paths:
            for node in reversed(path):
                node.count += 1
                node.total += value
                value = -value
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
