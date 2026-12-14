"""Compare zero, one, and four epochs on game-isolated frozen self-play data."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import numpy as np
import torch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from az import load_net  # noqa: E402
import training  # noqa: E402
import training_update  # noqa: E402


def split_games(samples, validation_every=5):
    groups = {}
    for size, rows in samples.items():
        size = int(size)
        games = []
        current = []
        for sample in rows:
            planes, _, _ = sample
            if not np.asarray(planes[:2]).any() and current:
                games.append(current)
                current = []
            current.append(sample)
        if current:
            games.append(current)
        groups[size] = games
    training_data = {}
    validation_data = {}
    for size, games in groups.items():
        training_data[size] = []
        validation_data[size] = []
        for index, game in enumerate(games):
            target = (validation_data if index % validation_every
                      == validation_every - 1 else training_data)
            target[size].extend(game)
    return training_data, validation_data, groups


def _optimizer(net, learning_rate_scale=1.0):
    backbone = [
        parameter for name, parameter in net.named_parameters()
        if name.startswith("body.")
    ]
    heads = [
        parameter for name, parameter in net.named_parameters()
        if not name.startswith("body.")
    ]
    return torch.optim.AdamW([
        {
            "params": heads,
            "lr": training.FINE_TUNE_LR * learning_rate_scale,
            "role": "heads",
        },
        {
            "params": backbone,
            "lr": (
                training.FINE_TUNE_BACKBONE_LR * learning_rate_scale
            ),
            "role": "backbone",
        },
    ])


@torch.inference_mode()
def evaluate(net, data, device, batch_size=256):
    totals = {
        "samples": 0,
        "policyKL": 0.0,
        "top1": 0.0,
        "valueMAE": 0.0,
        "targetValueMean": 0.0,
        "predValueMean": 0.0,
        "targetPolicyEntropy": 0.0,
        "predPolicyEntropy": 0.0,
    }
    net.eval()
    for size in sorted(data):
        rows = data[size]
        cells = size * size
        for start in range(0, len(rows), batch_size):
            batch = rows[start:start + batch_size]
            planes = torch.from_numpy(np.stack([
                np.asarray(sample[0], dtype=np.float32) for sample in batch
            ])).to(device)
            targets = torch.from_numpy(np.stack([
                np.asarray(sample[1], dtype=np.float32) for sample in batch
            ])).to(device)
            values = torch.from_numpy(np.asarray([
                sample[2] for sample in batch
            ], dtype=np.float32)).to(device)
            logits, predicted = net(planes)
            logits = logits.reshape(len(batch), cells)
            valid = planes[:, :2].sum(1).reshape(len(batch), cells) == 0
            masked = logits.masked_fill(~valid, float("-inf"))
            log_policy = masked.log_softmax(1)
            policy = masked.softmax(1)
            normalized_target = targets / targets.sum(1, keepdim=True)
            positive_target = normalized_target > 0
            target_log = torch.zeros_like(normalized_target)
            target_log[positive_target] = normalized_target[positive_target].log()
            kl = (
                torch.where(
                    positive_target,
                    normalized_target * (target_log - log_policy),
                    torch.zeros_like(normalized_target),
                )
            ).sum(1)
            target_entropy = -(
                torch.where(
                    positive_target,
                    normalized_target * target_log,
                    torch.zeros_like(normalized_target),
                )
            ).sum(1)
            positive_prediction = policy > 0
            pred_entropy = -(
                torch.where(
                    positive_prediction,
                    policy * log_policy,
                    torch.zeros_like(policy),
                )
            ).sum(1)
            count = len(batch)
            totals["samples"] += count
            totals["policyKL"] += float(kl.sum())
            totals["top1"] += float((
                masked.argmax(1) == targets.argmax(1)
            ).sum())
            totals["valueMAE"] += float(
                (predicted.flatten() - values).abs().sum())
            totals["targetValueMean"] += float(values.sum())
            totals["predValueMean"] += float(predicted.sum())
            totals["targetPolicyEntropy"] += float(target_entropy.sum())
            totals["predPolicyEntropy"] += float(pred_entropy.sum())
    count = totals["samples"]
    return {
        "samples": count,
        "policyKL": totals["policyKL"] / count,
        "top1": totals["top1"] / count,
        "valueMAE": totals["valueMAE"] / count,
        "targetValueMean": totals["targetValueMean"] / count,
        "predValueMean": totals["predValueMean"] / count,
        "targetPolicyEntropy": totals["targetPolicyEntropy"] / count,
        "predPolicyEntropy": totals["predPolicyEntropy"] / count,
    }


def run_case(model, training_data, validation_data, device, epochs, seed,
             learning_rate_scale, output):
    net, checkpoint_round = load_net(model, device)
    net.board_size = None
    training.freeze_batch_norm(net)
    optimizer = _optimizer(net, learning_rate_scale)
    rng = np.random.default_rng(seed)
    updates = 0
    epoch_losses = []
    for epoch in range(1, epochs + 1):
        batches = training_update.make_batches(
            training_data, rng, batch_size=training.BATCH_SIZE)
        policy_total, value_total = training_update.train_batches(
            net,
            optimizer,
            batches,
            rng,
            value_weight=training.FINE_TUNE_VALUE_WEIGHT,
            max_grad_norm=training_update.MAX_GRAD_NORM,
        )
        updates += len(batches)
        count = sum(len(batch) for _, batch in batches)
        epoch_losses.append({
            "epoch": epoch,
            "policy": policy_total / count,
            "value": value_total / count,
            "samples": count,
        })
    metrics = evaluate(net, validation_data, device)
    if output is not None:
        torch.save({
            "formatVersion": 2,
            "rules": "freestyle",
            "config": dict(net.config),
            "round": 1,
            "profileId": training.PROFILE_ID,
            "trainedSizes": sorted(training_data),
            "weights": {
                name: value.detach().cpu()
                for name, value in net.state_dict().items()
            },
        }, output)
    return {
        "epochs": epochs,
        "learningRateScale": learning_rate_scale,
        "checkpointRound": checkpoint_round,
        "updates": updates,
        "epochLosses": epoch_losses,
        "validation": metrics,
        "checkpoint": str(output) if output is not None else None,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("samples", type=Path)
    parser.add_argument(
        "--model",
        type=Path,
        default=ROOT / "app/models/gomoku-checkpoints/round-00200.pt",
    )
    parser.add_argument("--seed", type=int, default=20261215)
    parser.add_argument("--epochs", type=int, nargs="+", default=[0, 1, 4])
    parser.add_argument("--learning-rate-scale", type=float, default=1.0)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    if not torch.cuda.is_available():
        raise SystemExit("该对照需要 CUDA")
    payload = torch.load(args.samples, map_location="cpu", weights_only=False)
    training_data, validation_data, groups = split_games(
        payload["samples"])
    output_dir = args.output_dir
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
    result = {
        "model": str(args.model),
        "seed": args.seed,
        "gameSplit": {
            "validationEvery": 5,
            "games": {str(size): len(items) for size, items in groups.items()},
            "trainingSamples": sum(
                len(items) for items in training_data.values()),
            "validationSamples": sum(
                len(items) for items in validation_data.values()),
        },
        "cases": [],
    }
    device = torch.device("cuda")
    for epochs in args.epochs:
        candidate = (
            output_dir / f"frozen-{epochs}epoch.pt"
            if output_dir is not None and epochs else None
        )
        result["cases"].append(run_case(
            args.model,
            training_data,
            validation_data,
            device,
            epochs,
            args.seed,
            args.learning_rate_scale,
            candidate,
        ))
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    print(encoded)
    if args.result:
        args.result.write_text(encoded + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
