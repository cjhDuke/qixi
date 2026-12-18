"""混训的共享回放、分尺寸组批与分批参数更新。"""
from __future__ import annotations

import numpy as np
import torch
from torch.nn import functional as F


REPLAY_SAMPLES = 8192
BATCH_SIZE = 64
MAX_GRAD_NORM = 2.0


def _cancelled(cancel):
    if cancel is None:
        return False
    if hasattr(cancel, "is_set"):
        return bool(cancel.is_set())
    if callable(cancel):
        return bool(cancel())
    return bool(cancel)


def replay_sample(data, replay, rng):
    """把最近若干轮历史样本等概率抽入本轮，并按尺寸分桶返回。"""
    current = {int(size): list(samples) for size, samples in data.items()}
    history = {}
    for older in replay:
        for size, samples in older.items():
            history.setdefault(int(size), []).extend(samples)
    current_count = sum(len(samples) for samples in current.values())
    history_count = sum(len(samples) for samples in history.values())
    count = min(REPLAY_SAMPLES, current_count, history_count)
    if count <= 0:
        return current, 0
    # 每个历史样本等概率；尺寸自然按各自样本量参与，不额外放大某个尺寸。
    flat = [(size, sample) for size in sorted(history) for sample in history[size]]
    indices = rng.choice(len(flat), size=count, replace=False)
    sampled = {}
    for index in indices:
        size, sample = flat[int(index)]
        sampled.setdefault(size, []).append(sample)
    merged = dict(current)
    for size, samples in sampled.items():
        merged.setdefault(size, []).extend(samples)
    return merged, count


def make_batches(data, rng, batch_size=BATCH_SIZE):
    """每个尺寸桶内打乱并均分成不超过 batch_size 的批次，再打乱批次顺序。"""
    if batch_size < 1:
        raise ValueError("批次大小必须为正整数")
    batches = []
    for size in sorted(data):
        samples = list(data[size])
        if not samples:
            continue
        order = rng.permutation(len(samples))
        shuffled = [samples[int(index)] for index in order]
        parts = max(1, (len(shuffled) + batch_size - 1) // batch_size)
        for group in np.array_split(np.arange(len(shuffled)), parts):
            batches.append((int(size), [shuffled[int(index)] for index in group]))
    order = rng.permutation(len(batches))
    return [batches[int(index)] for index in order]


def validation_loss(net, data, *, value_weight=1.0, batch_size=BATCH_SIZE):
    """Evaluate unaugmented policy/value loss without changing network mode."""
    if batch_size < 1:
        raise ValueError("批次大小必须为正整数")
    device = _device(net)
    policy_total = value_total = 0.0
    count = 0
    with torch.inference_mode():
        for size in sorted(data):
            items = list(data[size])
            for start in range(0, len(items), batch_size):
                batch = items[start:start + batch_size]
                planes = np.stack([item[0] for item in batch])
                targets = np.stack([item[1] for item in batch])
                values = np.asarray([item[2] for item in batch], dtype=np.float32)
                cells = size * size
                if targets.shape != (len(batch), cells):
                    raise ValueError("策略目标形状与批次尺寸不一致")
                inputs = torch.from_numpy(planes).to(device)
                policy_target = torch.from_numpy(targets).to(device)
                value_target = torch.from_numpy(values).to(device)
                logits, predicted = net(inputs)
                logits = logits.flatten(1)
                predicted = predicted.flatten()
                if logits.shape != policy_target.shape or predicted.shape != (len(batch),):
                    raise ValueError("网络输出形状与训练目标不一致")
                policy_loss = -(policy_target * logits.log_softmax(1)).sum(1).mean()
                value_loss = F.mse_loss(predicted, value_target)
                weight = len(batch)
                policy_total += float(policy_loss.item()) * weight
                value_total += float(value_loss.item()) * weight
                count += weight
    if not count:
        return None, 0
    return policy_total / count + value_weight * value_total / count, count


def _augment_sample(planes, policy, symmetry):
    """对单个样本同步旋转/镜像棋盘与策略下标，价值标签不变。"""
    planes = np.asarray(planes, dtype=np.float32)
    if planes.ndim != 3 or planes.shape[-2] != planes.shape[-1]:
        raise ValueError("棋盘特征须为方形的三层数组")
    size = planes.shape[-1]
    policy = np.asarray(policy, dtype=np.float32).reshape(-1)
    if policy.size != size * size:
        raise ValueError("策略长度与棋盘尺寸不一致")
    board = np.rot90(planes, k=int(symmetry) % 4, axes=(-2, -1))
    moves = np.rot90(policy.reshape(size, size), k=int(symmetry) % 4)
    if symmetry >= 4:
        board = board[..., ::-1]
        moves = moves[:, ::-1]
    return (np.ascontiguousarray(board, dtype=np.float32),
            np.ascontiguousarray(moves.reshape(-1), dtype=np.float32))


def _device(net):
    parameter = next(net.parameters(), None)
    return parameter.device if parameter is not None else torch.device("cpu")


def train_batches(net, optimizer, batches, rng, on_batch=None, cancel=None, *,
                  stats=None, value_weight=1.0, max_grad_norm=MAX_GRAD_NORM, gpu_samples=None):
    """逐批更新网络，返回按批次样本数加权累计的 (policy_total, value_total)。"""
    total = len(batches)
    policy_total = 0.0
    value_total = 0.0
    device = _device(net)
    for index, (size, batch) in enumerate(batches, 1):
        if _cancelled(cancel):
            break
        if not batch:
            continue
        if gpu_samples is not None:
            inputs, policy_target, value_target = gpu_samples.batch(size, batch, rng)
        else:
            augmented = []
            for planes, policy, value in batch:
                transformed_planes, transformed_policy = _augment_sample(
                    planes, policy, int(rng.integers(8)))
                if transformed_planes.shape[-1] != size:
                    raise ValueError("批次内棋盘尺寸不一致")
                augmented.append((transformed_planes, transformed_policy, value))
            planes = np.stack([item[0] for item in augmented])
            targets = np.stack([item[1] for item in augmented])
            if any(item[2] is None for item in augmented):
                raise ValueError("自对弈样本缺少终局结果")
            values = np.asarray([item[2] for item in augmented], dtype=np.float32)
            cells = size * size
            if targets.shape != (len(batch), cells):
                raise ValueError("策略目标形状与批次尺寸不一致")
            inputs = torch.from_numpy(planes).to(device)
            policy_target = torch.from_numpy(targets).to(device)
            value_target = torch.from_numpy(values).to(device)
        logits, predicted = net(inputs)
        logits = logits.flatten(1)
        predicted = predicted.flatten()
        if logits.shape != policy_target.shape or predicted.shape != (len(batch),):
            raise ValueError("网络输出形状与训练目标不一致")
        log_probs = logits.log_softmax(1)
        policy_loss = -(policy_target * log_probs).sum(1).mean()
        value_loss = F.mse_loss(predicted, value_target)
        loss = policy_loss + value_weight * value_loss
        if not torch.isfinite(loss).item():
            raise ValueError("训练损失不是有限值")
        optimizer.zero_grad()
        loss.backward()
        clipped = None
        if max_grad_norm is not None and max_grad_norm > 0:
            clipped = torch.nn.utils.clip_grad_norm_(net.parameters(), max_grad_norm)
        with torch.no_grad():
            if stats is not None:
                if clipped is None:
                    norms = [p.grad.norm() for p in net.parameters() if p.grad is not None]
                    norm = torch.stack(norms).norm()
                else:
                    norm = clipped
                entropy = -(log_probs.exp() * log_probs).sum(1).mean()
                # Read four scalars in one transfer before committing the step.
                policy_batch, value_batch, grad, entropy = torch.stack(
                    (policy_loss, value_loss, norm, entropy)).tolist()
                if not np.isfinite(grad):
                    raise ValueError("训练梯度不是有限值")
                if clipped is not None:
                    stats["clippedGradNorm"] = grad
                stats.update(gradNorm=grad, maxGradNorm=max(grad, stats.get("maxGradNorm", 0)),
                             policyEntropy=entropy, maxGradNormLimit=max_grad_norm)
            else:
                policy_batch, value_batch = policy_loss.item(), value_loss.item()
        optimizer.step()
        weight = len(batch)
        policy_total += policy_batch * weight
        value_total += value_batch * weight
        if on_batch is not None:
            on_batch(index, total, policy_batch, value_batch)
    return policy_total, value_total
