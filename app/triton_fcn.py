"""Optional CUDA self-play path. Uses only the frozen FP16 inference copy."""
import numpy as np
import torch
import triton
import triton.language as tl


@triton.jit
def _augment(Planes, Policy, Value, Selection, X, P, V, SIZE: tl.constexpr):
    row = tl.program_id(0)
    token = tl.load(Selection + row)
    source, sym = token // 8, token % 8
    offset = tl.arange(0, 256)
    cells = SIZE * SIZE
    valid = offset < cells
    y, x = offset // SIZE, offset % SIZE
    x = tl.where(sym >= 4, SIZE - 1 - x, x)
    rot = sym % 4
    iy = tl.where(rot == 0, y, tl.where(rot == 1, x, tl.where(rot == 2, SIZE - 1 - y, SIZE - 1 - x)))
    ix = tl.where(rot == 0, x, tl.where(rot == 1, SIZE - 1 - y, tl.where(rot == 2, SIZE - 1 - x, y)))
    src = iy * SIZE + ix
    for c in tl.static_range(3):
        data = tl.load(Planes + (source * 3 + c) * cells + src, valid, other=0.)
        tl.store(X + (row * 3 + c) * cells + offset, data, valid)
    prob = tl.load(Policy + source * cells + src, valid, other=0.)
    tl.store(P + row * cells + offset, prob, valid)
    tl.store(V + row, tl.load(Value + source))


class RoundSamples:
    """Upload one copy per training round. Shuffle and D4 choices stay on the original RNG."""
    def __init__(self, data):
        self.buckets = {}
        for size, samples in data.items():
            if not samples:
                continue
            planes, policies, values = zip(*samples)
            if any(v is None for v in values):
                raise ValueError("自对弈样本缺少终局结果")
            sources = tuple(torch.as_tensor(np.stack(a), dtype=torch.float32, device="cuda").contiguous()
                            for a in (planes, policies, values))
            if (not 9 <= size <= 15 or sources[0].shape != (len(samples), 3, size, size)
                    or sources[1].shape != (len(samples), size * size) or sources[2].ndim != 1):
                raise ValueError("训练样本与棋盘尺寸不一致")
            self.buckets[size] = ({id(item): i * 8 for i, item in enumerate(samples)}, sources)

    def batch(self, size, items, rng):
        ids, sources = self.buckets[size]
        count = len(items)
        selected = np.array([ids[id(item)] for item in items], dtype=np.int32)
        selected += rng.integers(8, size=count)
        indices = torch.from_numpy(selected).to("cuda")
        targets = tuple(t.new_empty((count, *t.shape[1:])) for t in sources)
        _augment[(count,)](*sources, indices, *targets, size)
        return targets


@triton.jit
def _activate(X, Skip, Mask, n, CHANNELS: tl.constexpr, ADD: tl.constexpr,
              BLOCK: tl.constexpr):
    offsets = tl.program_id(0) * BLOCK + tl.arange(0, BLOCK)
    valid = offsets < n
    x = tl.load(X + offsets, valid, other=0.)
    if ADD:
        x += tl.load(Skip + offsets, valid, other=0.)
    mask = tl.load(Mask + offsets // CHANNELS, valid, other=0.)
    tl.store(X + offsets, tl.maximum(x, 0.) * mask, valid)


def activate(x, mask, skip=None):
    # Folded convolution output is contiguous in NHWC order. Only overwrite
    # temporary convolution results, never the residual input or model weights.
    assert x.is_contiguous(memory_format=torch.channels_last)
    assert mask.is_contiguous() and mask.numel() * x.shape[1] == x.numel()
    _activate[(triton.cdiv(x.numel(), 512),)](
        x, x if skip is None else skip, mask, x.numel(), x.shape[1], skip is not None, 512)
    return x


def forward(model, planes, mask):
    x = activate(model.body[0](planes), mask)
    for block in model.body[3:]:
        residual = activate(block.layers[0](x), mask)
        x = activate(block.layers[3](residual), mask, x)
    return model.policy(x).flatten(1).float(), model.mixed_value(x, mask)


@triton.jit
def _bias_residual_relu(X, Bias, Skip, Mask, rows, C: tl.constexpr,
                        ADD: tl.constexpr, ROWS: tl.constexpr):
    # NHWC: load each channel's folded bias once per tile and reuse each
    # board mask across all channels. Preserve the two FP16 rounding steps.
    r = tl.program_id(0) * ROWS + tl.arange(0, ROWS)
    c = tl.arange(0, C)
    offsets = r[:, None] * C + c[None, :]
    active = r < rows
    bias = tl.load(Bias + c)
    x = tl.load(X + offsets, active[:, None], other=0.)
    x = (x + bias[None, :]).to(tl.float16)
    if ADD:
        skip = tl.load(Skip + offsets, active[:, None], other=0.)
        x = (x + skip).to(tl.float16)
    visible = tl.load(Mask + r, active, other=0.)
    result = tl.where(visible[:, None] != 0, tl.maximum(x, 0.), 0.)
    tl.store(X + offsets, result, active[:, None])


def fused_conv(layer, planes, mask, skip=None, rows=4, warps=4):
    result = torch.nn.functional.conv2d(planes, layer.weight, padding=layer.padding)
    assert result.is_contiguous(memory_format=torch.channels_last)
    count = mask.numel()
    _bias_residual_relu[(triton.cdiv(count, rows),)](
        result, layer.bias, result if skip is None else skip, mask, count,
        result.shape[1], skip is not None, rows, num_warps=warps)
    return result


def fused_forward(model, planes, mask, rows=4, warps=4):
    x = fused_conv(model.body[0], planes, mask, rows=rows, warps=warps)
    for block in model.body[3:]:
        residual = fused_conv(block.layers[0], x, mask, rows=rows, warps=warps)
        x = fused_conv(block.layers[3], residual, mask, x, rows, warps)
    return model.policy(x).flatten(1).float(), model.mixed_value(x, mask)


@triton.jit
def _encode(Boards, Planes, Mask, SIDE: tl.constexpr):
    row = tl.program_id(0)
    offset = tl.arange(0, 256)
    cells = SIDE * SIDE
    base = row * (cells + 2)
    size = tl.load(Boards + base).to(tl.int32)
    turn = tl.load(Boards + base + 1).to(tl.int32)
    y, x = offset // SIDE, offset % SIDE
    valid = (y < size) & (x < size)
    stone = tl.load(Boards + base + 2 + y * size + x, valid, other=0).to(tl.int32)
    dst = row * cells + offset
    tl.store(Planes + 3 * dst, valid & (stone == turn), offset < cells)
    tl.store(Planes + 3 * dst + 1, valid & (stone == -turn), offset < cells)
    tl.store(Planes + 3 * dst + 2, valid & (turn == 1), offset < cells)
    tl.store(Mask + dst, valid, offset < cells)


@triton.jit
def _pack(Boards, Logits, Values, Result, SIDE: tl.constexpr):
    row = tl.program_id(0)
    offset = tl.arange(0, 256)
    cells = SIDE * SIDE
    size = tl.load(Boards + row * (cells + 2)).to(tl.int32)
    src = (offset // size) * SIDE + offset % size
    scores = tl.load(Logits + row * cells + src, offset < size * size, other=0.)
    tl.store(Result + row * (cells + 1) + offset, scores, offset < cells)
    tl.store(Result + row * (cells + 1) + cells, tl.load(Values + row))


def _bucket(count):
    return next((n for n in (1, 4, 8, 16, 32, 48, 64, 96, 128, 160, 192, 224, 240)
                 if n >= count), count)


class GraphInference:
    """Replay the same convolutions and pointwise kernels for nearby batch sizes."""
    mode = "cuda-triton-graph"

    def __init__(self, model, *, stream=None):
        self.model = model
        if model.body[0].out_channels == 128:
            self.mode = "cuda-triton-bias-graph"
        self.graphs = {}
        self.stream = stream if stream is not None else torch.cuda.Stream()

    def _capture(self, batch, size, compact=False):
        planes = torch.zeros((batch, 3, size, size), device="cuda", dtype=torch.float16)
        mask = torch.ones_like(planes[:, :1]).contiguous()
        if compact:
            planes = planes.contiguous(memory_format=torch.channels_last)
            boards = torch.zeros((batch, size * size + 2), device="cuda", dtype=torch.int8)
            boards[:, 0] = size
            result = torch.empty((batch, size * size + 1), device="cuda", dtype=torch.float32)

        # The extra fusion only paid off on large batches on the RTX 4060.
        large = self.mode == "cuda-triton-bias-graph" and mask.numel() >= 160 * 225
        evaluate = fused_forward if large else forward

        def run():
            if compact:
                _encode[(batch,)](boards, planes, mask, size)
                logits, values = evaluate(self.model, planes, mask)
                _pack[(batch,)](boards, logits, values, result, size)
                return result
            return evaluate(self.model, planes.contiguous(memory_format=torch.channels_last), mask)
        self.stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(self.stream):
            for _ in range(3):
                run()
        torch.cuda.current_stream().wait_stream(self.stream)
        graph = torch.cuda.CUDAGraph()
        if compact:
            # Each replay has a single host wait, after both transfers and inference.
            host_boards = torch.empty_like(boards, device="cpu", pin_memory=True)
            host_boards.zero_()
            host_boards[:, 0] = size
            host_result = torch.empty_like(result, device="cpu", pin_memory=True)
        from az import capture_inference
        with capture_inference(graph, self.stream):
            if compact:
                boards.copy_(host_boards, non_blocking=True)
            outputs = run()
            if compact:
                host_result.copy_(outputs, non_blocking=True)
        if compact:
            self.graphs[batch, size, True] = graph, host_boards, host_result, boards, result, planes, mask
        else:
            self.graphs[batch, size] = graph, planes, mask, outputs

    @torch.inference_mode()
    def predict_compact(self, leaves):
        count = len(leaves)
        size = max(item["size"] for item in leaves)
        width = size * size + 2
        key = _bucket(count), size, True
        if key not in self.graphs:
            self._capture(*key)
        graph, host_boards, host_result, *_ = self.graphs[key]
        raw = memoryview(host_boards.numpy()).cast("B")
        for i, item in enumerate(leaves):
            start = i * width
            n = item["size"]
            if not 9 <= n <= 15 or len(item["board"]) != n * n:
                raise ValueError("搜索棋盘与尺寸不匹配")
            raw[start] = n
            raw[start + 1] = item["turn"] & 255
            raw[start + 2:start + 2 + n * n] = item["board"]
        graph.replay()
        torch.cuda.current_stream().synchronize()
        return host_result[:count].numpy().copy()

    @torch.inference_mode()
    def predict(self, inputs, sizes, max_size, mask=None):
        count = len(inputs)
        if not count:
            return np.zeros((0, 0), dtype=np.float32), []
        batch = _bucket(count)
        key = batch, int(max_size)
        if key not in self.graphs:
            self._capture(*key)
        graph, planes, valid, (logits, values) = self.graphs[key]
        planes[:count].copy_(torch.from_numpy(inputs))
        if mask is None:
            valid[:count].fill_(1)
        else:
            valid[:count].copy_(torch.from_numpy(mask))
        graph.replay()
        return logits[:count].cpu().numpy(), values[:count].cpu().tolist()

    def close(self):
        self.model = None
        if self.graphs:
            self.graphs.clear()
            # Retire freed graph pools once per round, never per search step.
            torch.cuda.empty_cache()
