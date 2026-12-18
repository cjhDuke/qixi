"""Frozen parameters and board helpers for five-in-a-row mixed training."""
import numpy as np


PROFILE_ID = "gomoku-mixed-v1"
CONTINUOUS_ID = "gomoku-continuous-v1"
CONTINUOUS_ROUNDS_MIN = 5
CONTINUOUS_ROUNDS_STEP = 5
TRAINING_SIZES = (9, 10, 11, 12, 13, 14, 15)
PLAYABLE_SIZES = (9, 15)
SIZE_WEIGHTS = {9: 20, 10: 3, 11: 4, 12: 5, 13: 7, 14: 11, 15: 50}
ROUND_QUOTAS = {size: int(SIZE_WEIGHTS[size] * 2) for size in TRAINING_SIZES}
GAMEPLAY_VISITS = 64
CPU_VISITS = GAMEPLAY_VISITS
GPU_VISITS = {9: GAMEPLAY_VISITS, 15: GAMEPLAY_VISITS}
TEMPERATURE_PLIES = {9: 6, 15: 12}
EARLY_SELECTION_TEMPERATURE = 0.75
BASE_SELECTION_TEMPERATURE = 0.15
OPENING_SIGNATURE_PLIES = 6
SIDE_POSITION_PROB = 0.02
SIDE_POLICY_TEMPERATURE_1_PROB = 0.70
SIDE_POLICY_TEMPERATURE_2_PROB = 0.25


OPENINGS = ((40, 41, 31, 49), (40, 30, 42, 38))
RATING_OPENINGS = OPENINGS + ((40, 31, 39, 41), (40, 32, 49, 30),
                              (40, 41, 30, 50), (40, 50, 39, 32))
EXTRA_OPENINGS = (
    (40, 31, 39, 50), (40, 30, 41, 48), (40, 41, 32, 48), (40, 31, 50, 39),
    (40, 30, 49, 32), (40, 41, 48, 31), (40, 30, 32, 49), (40, 31, 48, 50),
    (40, 32, 39, 49), (40, 31, 42, 30), (40, 30, 38, 31), (40, 41, 22, 50),
    (40, 69, 50, 49), (40, 57, 46, 20), (40, 21, 47, 50),
    (40, 20, 11, 38), (40, 47, 21, 39), (40, 24, 60, 51),
)


def _size(size):
    if isinstance(size, bool) or not isinstance(size, (int, np.integer)):
        raise ValueError("训练棋盘尺寸须为 9 到 15 的整数。")
    size = int(size)
    if size not in TRAINING_SIZES:
        raise ValueError("训练棋盘尺寸须为 9 到 15 的整数。")
    return size


def sample_sizes(rng, count=100):
    """Sample board sizes for a round with replacement."""
    if count < 0:
        raise ValueError("抽样局数不能为负数。")
    sizes = np.asarray(TRAINING_SIZES)
    weights = np.asarray([SIZE_WEIGHTS[size] for size in TRAINING_SIZES], dtype=np.float64)
    probabilities = weights / weights.sum()
    return [int(size) for size in rng.choice(sizes, size=count, replace=True, p=probabilities)]


def quota_sizes(count):
    """Split a game count across all sizes with deterministic largest remainders."""
    if isinstance(count, bool) or not isinstance(count, (int, np.integer)) or count < 0:
        raise ValueError("配额局数须为非负整数。")
    count = int(count)
    weight_total = sum(SIZE_WEIGHTS.values())
    values = {size: count * SIZE_WEIGHTS[size] / weight_total for size in TRAINING_SIZES}
    result = {size: int(values[size]) for size in TRAINING_SIZES}
    remaining = count - sum(result.values())
    remainder_order = sorted(
        TRAINING_SIZES,
        key=lambda size: (-(values[size] - result[size]), size),
    )
    for size in remainder_order[:remaining]:
        result[size] += 1
    return result


def search_visits(net, size):
    """Return the per-move search budget for the current device and board."""
    size = _size(size)
    try:
        parameter = next(iter(net.parameters()), None) if net is not None else None
    except (AttributeError, TypeError, StopIteration):
        parameter = None
    device = getattr(parameter, "device", None)
    if getattr(device, "type", device) != "cuda":
        return CPU_VISITS
    low_size, high_size = PLAYABLE_SIZES
    low, high = GPU_VISITS[low_size], GPU_VISITS[high_size]
    return int(round(low + (size - low_size) * (high - low) / (high_size - low_size)))


def _interpolate(size, limits):
    size = _size(size)
    low_size, high_size = PLAYABLE_SIZES
    low, high = limits[low_size], limits[high_size]
    limit = int(round(low + (size - low_size) * (high - low) / (high_size - low_size)))
    return limit


def move_temperature(plies, size):
    """Return a continuous early-to-late selection temperature."""
    limit = _interpolate(size, TEMPERATURE_PLIES)
    if plies <= 0:
        return EARLY_SELECTION_TEMPERATURE
    if plies >= limit:
        return BASE_SELECTION_TEMPERATURE
    progress = plies / limit
    return (EARLY_SELECTION_TEMPERATURE
            - (EARLY_SELECTION_TEMPERATURE - BASE_SELECTION_TEMPERATURE) * progress)


def root_noise_enabled(plies, size):
    """Root noise is strongest during the diverse opening and then switched off."""
    return plies < _interpolate(size, TEMPERATURE_PLIES)


def make_board(size):
    """Return an empty square board for a training size."""
    size = _size(size)
    return (0,) * (size * size)


def _offsets(size):
    gap = size - 9
    low = gap // 2
    if gap % 2 == 0:
        return ((low, low),)
    return ((low, low), (low, low + 1), (low + 1, low), (low + 1, low + 1))


def _translate_opening(opening, size, offset_index):
    row_offset, column_offset = _offsets(size)[offset_index % len(_offsets(size))]
    return tuple((point // 9 + row_offset) * size + point % 9 + column_offset
                 for point in opening)


def openings_for(size):
    """Translate the 9x9 opening templates onto a training board."""
    size = _size(size)

    def translated(openings):
        return tuple(_translate_opening(opening, size, index)
                     for index, opening in enumerate(openings))

    return translated(RATING_OPENINGS), translated(EXTRA_OPENINGS)


def transform_opening(opening, size, symmetry):
    """Rotate and optionally mirror an opening using the existing eight symmetries."""
    size = _size(size)
    points = []
    for point in opening:
        row, column = divmod(point, size)
        for _ in range(symmetry % 4):
            row, column = size - 1 - column, row
        if symmetry >= 4:
            column = size - 1 - column
        points.append(row * size + column)
    return tuple(points)
