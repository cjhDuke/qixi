"""自由五子棋的策略价值网络（9 路兼容版 + 原生多尺寸 FCN）、全合法点 PUCT 搜索与独立战术分析。"""
import copy
import math
import os
from contextlib import contextmanager
from contextvars import ContextVar
from weakref import WeakKeyDictionary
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

    def forward(self, x, mask=None):
        residual = self.layers[0](x)
        residual = self.layers[1](residual)
        residual = self.layers[2](residual)
        if mask is not None:
            residual = residual * mask.to(residual.dtype)
        residual = self.layers[3](residual)
        residual = self.layers[4](residual)
        return torch.relu(x + residual)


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
        features = self._features(x)
        return self.policy(features).flatten(1), self.value(features).flatten()

    def _features(self, x, mask=None):
        features = self.body[0](x)
        features = self.body[1](features)
        features = self.body[2](features)
        if mask is not None:
            mask = mask.to(features.dtype)
            features = features * mask
        for block in self.body[3:]:
            features = block(features, mask)
            if mask is not None:
                features = features * mask
        return features

    def mixed_value(self, features, mask):
        """Evaluate the value head for differently sized padded boards in one pass."""
        hidden = self.value[0](features)
        hidden = self.value[1](hidden)
        hidden = self.value[2](hidden)
        hidden = hidden.float() * mask.float()
        areas = mask.float().sum(dim=(2, 3), dtype=torch.float32).reshape(-1, 1)
        pooled = hidden.sum(dim=(2, 3), dtype=torch.float32) / areas
        linear_dtype = self.value[5].weight.dtype
        return self.value[4:](
            pooled.to(dtype=linear_dtype).unsqueeze(-1).unsqueeze(-1)
        ).flatten().float()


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


_rating_cache = ContextVar("rating_cache", default=None)


@contextmanager
def rating_graphs(enabled):
    """Share exact-shape evaluation graphs within just this training thread."""
    # Serial self-play and rating captures can share a warm-up stream.
    # A new stream per shape keeps extra CUDA workspaces alive.
    scope = (WeakKeyDictionary(), torch.cuda.Stream()) if enabled else None
    token = _rating_cache.set(scope)
    try:
        yield
    finally:
        _rating_cache.reset(token)


@contextmanager
def capture_inference(graph, stream):
    # Warm-up ran on this private stream. Avoid process-wide GC and cache
    # eviction for every new batch shape in a single training round.
    stream.synchronize()
    with torch.cuda.stream(stream):
        graph.capture_begin()
        try:
            yield
        finally:
            graph.capture_end()


def _predict_batch(net, planes, size, device):
    """Batch self-play inference without changing the float32 training weights."""
    autocast_enabled = device.type == "cuda" and isinstance(net, FCNNetwork)
    scope = _rating_cache.get()
    if scope is not None and autocast_enabled and not net.training and len(planes) <= 12:
        host = planes.device.type == "cpu"
        key = (size, len(planes), host)
        cache, stream = scope
        graphs = cache.setdefault(net, {})
        if key not in graphs:
            inputs = torch.empty_like(planes, device=device)
            inputs.copy_(planes)
            staging = torch.empty_like(planes, pin_memory=True) if host else None
            graph = torch.cuda.CUDAGraph()
            stream.wait_stream(torch.cuda.current_stream())
            with torch.cuda.stream(stream), torch.autocast(device_type="cuda", dtype=torch.float16):
                for _ in range(3):
                    warm = net(inputs)
            torch.cuda.current_stream().wait_stream(stream)
            if host:
                result = tuple(torch.empty_like(x, device="cpu", pin_memory=True) for x in warm)
            with capture_inference(graph, stream), torch.autocast(device_type="cuda", dtype=torch.float16):
                if host:
                    inputs.copy_(staging, non_blocking=True)
                outputs = net(inputs)
                if host:
                    for dst, src in zip(result, outputs):
                        dst.copy_(src, non_blocking=True)
            graphs[key] = (inputs, graph, outputs, staging, result if host else None)
        inputs, graph, outputs, staging, result = graphs[key]
        (staging if host else inputs).copy_(planes)
        graph.replay()
        if host:
            # The serial MCTS loop consumes both arrays before the next replay.
            torch.cuda.current_stream().synchronize()
            return result
        return outputs
    planes = planes.to(device)
    with torch.autocast(device_type=device.type, dtype=torch.float16,
                        enabled=autocast_enabled):
        return predict_15(net, planes) if size == 15 else net(planes)


def _predict_mixed_batch(net, inputs, sizes, max_size, device, mask=None):
    """Run one shared FCN trunk over differently sized, zero-padded boards."""
    sizes = np.asarray(sizes, dtype=np.intp)
    uniform = bool(sizes.size) and bool(np.all(sizes == max_size))
    if uniform:
        planes = torch.from_numpy(inputs).to(device)
        autocast_enabled = device.type == "cuda"
        with torch.autocast(device_type=device.type, dtype=torch.float16,
                            enabled=autocast_enabled):
            policy, values = net(planes)
        return policy.float().cpu().numpy(), values.float().cpu().tolist()
    if mask is None:
        mask = np.zeros((len(sizes), 1, max_size, max_size), dtype=np.float32)
        for index, size in enumerate(sizes):
            mask[index, :, :size, :size] = 1
    planes = torch.from_numpy(inputs).to(device)
    mask_tensor = torch.from_numpy(mask).to(device)
    autocast_enabled = device.type == "cuda"
    with torch.autocast(device_type=device.type, dtype=torch.float16,
                        enabled=autocast_enabled):
        features = net._features(planes, mask_tensor)
        policy = net.policy(features).flatten(1)
        values = net.mixed_value(features, mask_tensor)
    return policy.float().cpu().numpy(), values.cpu().tolist()


def _fold_conv_bn(conv, bn):
    """Fold an eval-mode BatchNorm into the preceding convolution."""
    if not isinstance(conv, nn.Conv2d) or not isinstance(bn, nn.BatchNorm2d):
        raise ValueError("仅支持卷积与批归一化融合")
    with torch.no_grad():
        scale = bn.weight.detach() / torch.sqrt(bn.running_var.detach() + bn.eps)
        fused = nn.Conv2d(
            conv.in_channels, conv.out_channels, conv.kernel_size,
            stride=conv.stride, padding=conv.padding, dilation=conv.dilation,
            groups=conv.groups, bias=True,
        ).to(device=conv.weight.device, dtype=conv.weight.dtype)
        fused.weight.copy_(conv.weight.detach() * scale.reshape(-1, 1, 1, 1))
        bias = bn.bias.detach() if bn.bias is not None else torch.zeros_like(bn.running_mean)
        fused.bias.copy_(bias - bn.running_mean.detach() * scale)
    return fused


def _fuse_fcn_inference(net):
    """Return an eval copy of an FCN with BatchNorm folded into convolutions."""
    if not isinstance(net, FCNNetwork):
        raise ValueError("仅支持融合 FCN 网络的推理层")
    fused = copy.deepcopy(net).eval()
    if len(fused.body) < 3:
        raise ValueError("FCN 网络结构无效")
    fused.body[0] = _fold_conv_bn(fused.body[0], fused.body[1])
    fused.body[1] = nn.Identity()
    for block in fused.body[3:]:
        if not isinstance(block, Residual) or len(block.layers) < 5:
            raise ValueError("FCN 残差结构无效")
        block.layers[0] = _fold_conv_bn(block.layers[0], block.layers[1])
        block.layers[1] = nn.Identity()
        block.layers[3] = _fold_conv_bn(block.layers[3], block.layers[4])
        block.layers[4] = nn.Identity()
    fused.policy[0] = _fold_conv_bn(fused.policy[0], fused.policy[1])
    fused.policy[1] = nn.Identity()
    fused.value[0] = _fold_conv_bn(fused.value[0], fused.value[1])
    fused.value[1] = nn.Identity()
    return fused


def cpu_inference_model(net):
    """Return an eval-only CPU copy with BatchNorm folded into convolutions."""
    return _fuse_fcn_inference(net).eval() if isinstance(net, FCNNetwork) else net


class _FCNInferenceModule(nn.Module):
    def __init__(self, core):
        super().__init__()
        self.core = core

    def forward(self, planes, mask):
        features = self.core._features(planes, mask)
        policy = self.core.policy(features).flatten(1)
        values = self.core.mixed_value(features, mask)
        return policy.float(), values.float()


class CpuFCNInference:
    """FP32 CPU inference with BatchNorm folded into the inference copy."""

    def __init__(self, net):
        if not isinstance(net, FCNNetwork):
            raise ValueError("CPU 融合推理仅支持 FCN 网络")
        self.model = _fuse_fcn_inference(net).cpu().eval()
        self.eager = _FCNInferenceModule(self.model).eval()
        self.mode = "cpu-fp32-fused"

    @torch.inference_mode()
    def predict(self, inputs, sizes, max_size, mask=None):
        if not len(inputs):
            return np.zeros((0, 0), dtype=np.float32), []
        planes = torch.from_numpy(inputs)
        if mask is None:
            logits, values = self.model(planes)
        else:
            logits, values = self.eager(planes, torch.from_numpy(mask))
        return logits.float().cpu().numpy(), values.float().cpu().tolist()

    def close(self):
        self.model = None
        self.eager = None


class CudaFCNInference:
    """FP16 channels-last FCN inference with optional TorchInductor compilation."""

    max_compiled_size = 15

    def __init__(self, net, *, allow_compile=True):
        if not isinstance(net, FCNNetwork):
            raise ValueError("CUDA 优化推理仅支持 FCN 网络")
        self.device = torch.device("cuda")
        fused = _fuse_fcn_inference(net).to(device=self.device, dtype=torch.float16)
        self.model = fused.to(memory_format=torch.channels_last).eval()
        self.eager = _FCNInferenceModule(self.model).eval()
        self.compiled = None
        self.mode = "cuda-fp16-fused"
        if allow_compile and hasattr(torch, "compile"):
            try:
                compiled = torch.compile(self.eager, dynamic=True)
                with torch.inference_mode():
                    planes = torch.zeros(
                        (2, 3, 15, 15), device=self.device, dtype=torch.float16
                    ).to(memory_format=torch.channels_last)
                    mask = torch.ones(
                        (2, 1, 15, 15), device=self.device, dtype=torch.float16
                    ).to(memory_format=torch.channels_last)
                    logits, values = compiled(planes, mask)
                    del logits, values
                self.compiled = compiled
                self.mode = "cuda-fp16-compile"
            except Exception:
                self.compiled = None

    @torch.inference_mode()
    def predict(self, inputs, sizes, max_size, mask=None):
        count = len(inputs)
        if not count:
            return np.zeros((0, 0), dtype=np.float32), []
        max_size = int(max_size)
        use_compiled = (
            self.compiled is not None
            and max_size == self.max_compiled_size
        )
        if use_compiled and mask is None:
            mask = np.ones(
                (count, 1, max_size, max_size), dtype=np.float32)
        planes = torch.from_numpy(inputs).to(self.device)
        if planes.dtype != torch.float16:
            planes = planes.half()
        if not planes.is_contiguous(memory_format=torch.channels_last):
            planes = planes.to(memory_format=torch.channels_last)
        mask_tensor = None
        if mask is not None:
            mask_tensor = torch.from_numpy(mask).to(self.device)
            if mask_tensor.dtype != torch.float16:
                mask_tensor = mask_tensor.half()
            if not mask_tensor.is_contiguous(memory_format=torch.channels_last):
                mask_tensor = mask_tensor.to(memory_format=torch.channels_last)
        if use_compiled:
            try:
                logits, values = self.compiled(planes, mask_tensor)
            except Exception:
                self.compiled = None
                self.mode = "cuda-fp16-fused"
                use_compiled = False
        if not use_compiled and mask_tensor is None:
            logits, values = self.model(planes)
        elif not use_compiled:
            logits, values = self.eager(planes, mask_tensor)
        return logits.float().cpu().numpy(), values.float().cpu().tolist()

    def close(self):
        self.compiled = None
        self.model = None
        self.eager = None


def prepare_training_inference(net, *, allow_compile=True):
    """Build an inference copy for self-play without mutating training weights."""
    if not isinstance(net, FCNNetwork):
        return None
    try:
        parameter = next(net.parameters())
    except StopIteration:
        return None
    device = getattr(parameter, "device", None)
    kind = getattr(device, "type", device)
    if kind == "cpu":
        try:
            return CpuFCNInference(net)
        except Exception:
            return None
    if kind != "cuda" or not torch.cuda.is_available():
        return None
    if os.environ.get("QIXI_TRITON") == "1":
        from triton_fcn import GraphInference
        scope = _rating_cache.get()
        return GraphInference(CudaFCNInference(net, allow_compile=False).model,
                              stream=scope[1] if scope is not None else None)
    try:
        return CudaFCNInference(net, allow_compile=allow_compile)
    except Exception:
        return None


def training_inference_label(net, inference=None):
    """Describe how self-play predictions are executed for diagnostics."""
    if inference is not None:
        return inference.mode
    parameter = next(net.parameters(), None) if net is not None else None
    kind = getattr(getattr(parameter, "device", None), "type", None)
    if kind == "cuda":
        return "cuda-autocast"
    if kind == "mps":
        return "mps-fp32"
    return "cpu-fp32"


@dataclass(slots=True)
class Node:
    prior: float = 1.0
    count: int = 0
    total: float = 0.0
    expansion: tuple | None = field(default=None, repr=False)
    state: object | None = field(default=None, repr=False)
    _children: dict | None = field(default=None, repr=False)
    _pending: list | None = field(default=None, repr=False)

    @property
    def children(self):
        if self._children is None:
            self._children = {}
        if self.expansion is not None:
            moves, priors = self.expansion
            for move, prior in zip(moves, priors):
                if move not in self._children:
                    self._children[move] = Node(float(prior))
            self.expansion = None
            self._pending = None
        return self._children

    def has_children(self):
        return self.expansion is not None or bool(self._children)

    def child(self, move):
        if self._children is not None and move in self._children:
            return self._children[move]
        if self.expansion is not None:
            moves, priors = self.expansion
            for candidate, prior in zip(moves, priors):
                if candidate == move:
                    if self._children is None:
                        self._children = {}
                    return self._children.setdefault(move, Node(float(prior)))
        return None

    def candidate_stats(self):
        if self.expansion is not None:
            moves, priors = self.expansion
            children = self._children or {}
            return [
                (move, float(prior),
                 children[move].count if move in children else 0)
                for move, prior in zip(moves, priors)
            ]
        return [(move, child.prior, child.count)
                for move, child in (self._children or {}).items()]

    def visit_policy(self, cells):
        policy = np.zeros(cells, dtype=np.float32)
        if self.expansion is not None:
            moves, _ = self.expansion
            children = self._children or {}
            for move in moves:
                child = children.get(move)
                if child is not None:
                    policy[move] = child.count
        else:
            for move, child in (self._children or {}).items():
                policy[move] = child.count
        total = float(policy.sum())
        if total > 0:
            policy /= total
        return policy

    def best_move(self):
        best = None
        best_score = None
        if self.expansion is not None:
            moves, priors = self.expansion
            children = self._children or {}
            for move, prior in zip(moves, priors):
                child = children.get(move)
                score = ((child.count if child is not None else 0), float(prior))
                if best is None or score > best_score:
                    best, best_score = move, score
        else:
            for move, child in (self._children or {}).items():
                score = (child.count, child.prior)
                if best is None or score > best_score:
                    best, best_score = move, score
        return best

    @property
    def value(self):
        return self.total / self.count if self.count else 0.0

    def select(self, exploration=1.5, *, parent_estimate=False):
        scale = exploration * math.sqrt(max(1, self.count))
        # 自对弈中，未访问分支先沿用父节点的当前方估值，避免劣势局面把零分当成优势。
        unseen = self.value if parent_estimate else 0.0
        best_move = best_child = best_prior = None
        best_score = -math.inf
        children = self._children or {}
        # 已访问分支的状态会随回传变化，只需扫描实际创建的节点。
        for move, child in children.items():
            count = child.count
            score = ((-(child.total / count) if count else unseen)
                     + scale * child.prior / (1 + count))
            if best_move is None or score > best_score:
                best_move, best_child, best_prior, best_score = move, child, child.prior, score
        if self.expansion is not None:
            moves, priors = self.expansion
            if self._pending is None:
                # 未访问分支共享同一探索基数，指向最高先验的点即可。
                if isinstance(priors, np.ndarray):
                    self._pending = np.argsort(-priors, kind="stable")[::-1].tolist()
                else:
                    self._pending = sorted(
                        range(len(moves) - 1, -1, -1), key=priors.__getitem__)
            while self._pending and moves[self._pending[-1]] in children:
                self._pending.pop()
            if self._pending:
                index = self._pending[-1]
                prior, move = float(priors[index]), moves[index]
                score = unseen + scale * prior
                if best_move is None or score > best_score:
                    best_move, best_child, best_prior, best_score = move, None, prior, score
        if best_child is None and best_move is not None:
            if self._children is None:
                self._children = {}
            best_child = self._children.setdefault(best_move, Node(float(best_prior)))
        return best_move, best_child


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


@cache
def _symmetry_permutations(size, symmetry):
    """Return the flattened board transform and its inverse as NumPy indices."""
    indices = np.arange(size * size, dtype=np.intp).reshape(size, size)
    indices = np.rot90(indices, k=symmetry % 4, axes=(-2, -1))
    if symmetry >= 4:
        indices = indices[:, ::-1]
    permutation = indices.reshape(-1)
    return permutation, np.argsort(permutation)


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
                      progress=None, prior_temperature=1.0, noise_total=None, parent_estimate=False,
                      symmetries=None, noise_mask=None):
    """同步推进多盘搜索，每次将不同棋局的叶子合成一个设备批次。"""
    if visits < 1 or any(s.ended for s in positions):
        raise ValueError("搜索需要正访问数和未终局的盘面")
    roots = [Node(state=state) for state in positions]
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
        for position_index, (state, root) in enumerate(zip(positions, roots)):
            first_visit = root.count == 0
            node, path = root, [root]
            # 未访问节点尚未展开；先检查 count，避免 cached_property 缓存空 children。
            while node.count and node.has_children():
                move, child = node.select(exploration, parent_estimate=parent_estimate)
                # 同一搜索节点会被多次经过；局面只从父节点推导一次。
                if child.state is None:
                    child.state = state.play(move, record_winning=False)
                state, node = child.state, child
                path.append(child)
            if state.ended:
                paths.append((path, state.result * state.turn))
            else:
                symmetry = symmetries[position_index] if symmetries is not None else 0
                pending.append((position_index, state, node, path, int(symmetry) % 8,
                                first_visit))
        if pending:
            boards = np.asarray([s.board for _, s, _, _, _, _ in pending], dtype=np.int8)
            turns = np.asarray([s.turn for _, s, _, _, _, _ in pending],
                               dtype=np.int8)[:, None]
            base_inputs = np.empty((len(pending), 3, cells), dtype=np.float32)
            base_inputs[:, 0] = boards == turns
            base_inputs[:, 1] = boards == -turns
            base_inputs[:, 2] = turns == 1
            symmetry_values = np.fromiter(
                (item[4] for item in pending), dtype=np.intp, count=len(pending))
            inputs = base_inputs
            if np.any(symmetry_values):
                inputs = np.empty_like(base_inputs)
                for symmetry in np.unique(symmetry_values):
                    mask = symmetry_values == symmetry
                    permutation, _ = _symmetry_permutations(size, int(symmetry))
                    inputs[mask] = base_inputs[mask][:, :, permutation]
            planes = torch.from_numpy(inputs.reshape(-1, 3, size, size))
            logits, values = _predict_batch(net, planes, size, device)
            transformed_scores = logits.cpu().numpy().reshape(len(pending), cells)
            scores_by_position = transformed_scores
            if np.any(symmetry_values):
                scores_by_position = np.empty_like(transformed_scores)
                for symmetry in np.unique(symmetry_values):
                    mask = symmetry_values == symmetry
                    _, inverse = _symmetry_permutations(size, int(symmetry))
                    scores_by_position[mask] = transformed_scores[mask][:, inverse]
            for (position_index, state, node, path, symmetry, first_visit), scores, value in zip(
                    pending, scores_by_position, values.cpu().tolist()):
                valid = state.legal_moves
                scores = scores[valid]
                # 自对弈时软化过度集中的先验，让搜索有机会探索低概率合法点。
                apply_noise = (first_visit and rng is not None
                               and (noise_mask is None or noise_mask[position_index]))
                if apply_noise:
                    scores = scores / prior_temperature
                probs = np.exp(scores - scores.max())
                probs /= probs.sum()
                if apply_noise:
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


@torch.inference_mode()
def _search_mixed_sizes(net, positions, visits, rng=None, *, max_time=0, exploration=1.5,
                        cancelled=None, progress=None, prior_temperature=1.0,
                        noise_total=None, parent_estimate=False, symmetries=None,
                        noise_mask=None, inference=None):
    """Advance mixed-size searches in one padded inference batch per visit."""
    if not positions or any(value < 1 for value in visits) or any(s.ended for s in positions):
        raise ValueError("搜索需要正访问数和未终局盘面")
    roots = [Node(state=state) for state in positions]
    sizes = np.asarray([state.size for state in positions], dtype=np.intp)
    max_size = int(sizes.max())
    max_cells = max_size * max_size
    device = next(net.parameters()).device
    deadline = time.monotonic() + max_time if max_time else None
    next_report = 0.0
    input_buffer = np.zeros((len(positions), 3, max_size, max_size), dtype=np.float32)
    mask_buffer = np.zeros((len(positions), 1, max_size, max_size), dtype=np.float32)
    size_buffer = np.empty(len(positions), dtype=np.intp)
    for step in range(max(visits) + 1):
        if cancelled and cancelled():
            raise RuntimeError("模型任务已停止")
        pending = []
        paths = []
        for position_index, state in enumerate(positions):
            root = roots[position_index]
            if root.count > visits[position_index]:
                continue
            first_visit = root.count == 0
            node, path = root, [root]
            while node.count and node.has_children():
                move, child = node.select(exploration, parent_estimate=parent_estimate)
                if child.state is None:
                    child.state = state.play(move, record_winning=False)
                state, node = child.state, child
                path.append(child)
            if state.ended:
                paths.append((path, state.result * state.turn))
            else:
                symmetry = symmetries[position_index] if symmetries is not None else 0
                pending.append((position_index, state, node, path, int(symmetry) % 8,
                                first_visit))
        if pending:
            inputs = input_buffer[:len(pending)]
            mask = mask_buffer[:len(pending)]
            pending_sizes = size_buffer[:len(pending)]
            inputs.fill(0)
            mask.fill(0)
            for index, (_, state, _, _, symmetry, _) in enumerate(pending):
                size = state.size
                board = np.asarray(state.board, dtype=np.int8)
                if symmetry:
                    permutation, _ = _symmetry_permutations(size, symmetry)
                    board = board[permutation]
                board = board.reshape(size, size)
                inputs[index, 0, :size, :size] = board == state.turn
                inputs[index, 1, :size, :size] = board == -state.turn
                inputs[index, 2, :size, :size] = state.turn == 1
                pending_sizes[index] = state.size
                mask[index, 0, :size, :size] = 1
            if inference is not None:
                uniform = bool(np.all(pending_sizes == max_size))
                logits, values = inference.predict(
                    inputs, pending_sizes, max_size, None if uniform else mask)
            else:
                logits, values = _predict_mixed_batch(
                    net, inputs, pending_sizes, max_size, device, mask)
            for index, ((position_index, state, node, path, symmetry, first_visit),
                        scores, value) in enumerate(zip(pending, logits, values)):
                size = state.size
                scores = scores.reshape(max_size, max_size)[:size, :size].reshape(-1)
                if symmetry:
                    _, inverse = _symmetry_permutations(size, symmetry)
                    scores = scores[inverse]
                valid = state.legal_moves
                scores = scores[valid]
                apply_noise = (first_visit and rng is not None
                               and (noise_mask is None or noise_mask[position_index]))
                if apply_noise:
                    scores = scores / prior_temperature
                probs = np.exp(scores - scores.max())
                probs /= probs.sum()
                if apply_noise:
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
        if step >= 1 and deadline is not None and time.monotonic() >= deadline:
            break
    return roots


def searches(net, positions, visits, rng=None, *, max_time=0, exploration=1.5, cancelled=None,
             progress=None, prior_temperature=1.0, noise_total=None, parent_estimate=False,
             symmetries=None, noise_mask=None, inference=None):
    """搜索一批同尺寸或混合尺寸的未终局盘面，返回次序与输入一致。"""
    if not positions or any(s.ended for s in positions):
        raise ValueError("搜索需要正访问数和未终局的盘面")
    if isinstance(visits, (int, np.integer)):
        visit_values = [int(visits)] * len(positions)
    elif isinstance(visits, dict):
        visit_values = [int(visits[state.size]) for state in positions]
    else:
        visit_values = [int(value) for value in visits]
        if len(visit_values) != len(positions):
            raise ValueError("访问次数数量与棋盘数量不一致")
    if any(value < 1 for value in visit_values):
        raise ValueError("搜索需要正访问数和未终局的盘面")
    if hasattr(type(net), "remote_search"):
        if rng is not None:
            raise ValueError("远程推理权重不能用于训练；请选择远程训练模式")
        if len(set(visit_values)) != 1:
            raise ValueError("远程推理不支持逐盘不同访问次数")
        result = net.remote_search(positions, visit_values[0], max_time=max_time,
                                   exploration=exploration, cancelled=cancelled)
        if progress is not None:
            progress(result)
        return result
    roots = [None] * len(positions)
    if symmetries is not None and len(symmetries) != len(positions):
        raise ValueError("对称采样数量与棋盘数量不一致")
    if noise_mask is not None and len(noise_mask) != len(positions):
        raise ValueError("根噪声数量与棋盘数量不一致")
    groups = {}
    for index, state in enumerate(positions):
        symmetry = symmetries[index] if symmetries is not None else 0
        groups.setdefault(state.size, []).append((index, state, symmetry))
    if (isinstance(net, FCNNetwork) and positions
            and max(state.size for state in positions) <= 15
            and (inference is not None
                 or len(groups) > 1
                 or any(len({visit_values[index] for index, _, _ in items}) > 1
                        for items in groups.values()))):
        return _search_mixed_sizes(
            net, positions, visit_values, rng, max_time=max_time,
            exploration=exploration, cancelled=cancelled, progress=progress,
            prior_temperature=prior_temperature, noise_total=noise_total,
            parent_estimate=parent_estimate, symmetries=symmetries,
            noise_mask=noise_mask, inference=inference)
    for items in groups.values():
        group_visits = {visit_values[index] for index, _, _ in items}
        if len(group_visits) != 1:
            raise ValueError("同一尺寸搜索须使用相同访问次数")
        result = _search_same_size(net, [state for _, state, _ in items], group_visits.pop(), rng,
                                   max_time=max_time, exploration=exploration, cancelled=cancelled,
                                   progress=progress, prior_temperature=prior_temperature,
                                   noise_total=noise_total,
                                   parent_estimate=parent_estimate,
                                   symmetries=[symmetry for _, _, symmetry in items],
                                   noise_mask=([noise_mask[index] for index, _, _ in items]
                                               if noise_mask is not None else None))
        for (index, _, _), root in zip(items, result):
            roots[index] = root
    return roots


def best(root):
    move = root.best_move()
    if move is None:
        raise ValueError("搜索根节点没有候选着法")
    return move


def variation(root, limit=5):
    points = []
    while root.has_children() and len(points) < limit:
        move = root.best_move()
        if move is None:
            break
        root = root.child(move)
        if root is None:
            break
        if not root.count:
            break
        points.append(move)
    return points
