"""Local CUDA session for the built-in mixed-training reference, saved between rounds."""
from pathlib import Path

import numpy as np
import torch


SESSION = Path(__file__).resolve().parent / "runs" / "cuda-session" / "resume.pt"


def pack_replay(data):
    buckets = {}
    for size, items in data.items():
        if items:
            planes, policy, values = zip(*items)
            buckets[size] = (torch.from_numpy(np.stack(planes)), torch.from_numpy(np.stack(policy)),
                             torch.tensor(values, dtype=torch.float64))
    return buckets


def unpack_replay(buckets):
    return {size: list(zip(planes.numpy(), policy.numpy(), values.tolist()))
            for size, (planes, policy, values) in buckets.items()}


def save_session(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    torch.save(state, temporary)
    temporary.replace(path)


def read_session(path):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state["version"] != 1 or not 0 < len(state["metrics"]) < state["rounds"]:
        raise ValueError("断点无效或已完成全部轮次。")
    return state


def start_session(training, path=SESSION):
    from training import REFERENCE, MAX_ROUNDS, RATING_REFERENCE
    if training.device.type != "cuda":
        raise ValueError("本机续训需要 CUDA。")
    state = read_session(path)
    training.rng_seed = state["seed"]
    if state["rounds"] > MAX_ROUNDS:
        raise ValueError("续训总轮数超过本机上限。")
    return training.start(state["rounds"], REFERENCE, "内置第 200 轮 · 标准混训 · 断点续训",
                          RATING_REFERENCE, resume=(path, state))
