"""Frozen parameters and board helpers for five-in-a-row mixed training."""
import numpy as np


PROFILE_ID = "gomoku-mixed-v1"
TRAINING_SIZES = (9, 10, 11, 12, 13, 14, 15)
PLAYABLE_SIZES = (9, 15)
SIZE_WEIGHTS = {9: 20, 10: 3, 11: 4, 12: 5, 13: 7, 14: 11, 15: 50}
CPU_VISITS = 32
GPU_VISITS = {9: 192, 15: 320}
TEMPERATURE_PLIES = {9: 4, 15: 8}


OPENINGS = ((40, 41, 31, 49), (40, 30, 42, 38))
RATING_OPENINGS = OPENINGS + ((40, 31, 39, 41), (40, 32, 49, 30),
                              (40, 41, 30, 50), (40, 50, 39, 32))
EXTRA_OPENINGS = (
    (40, 31, 39, 50), (40, 30, 41, 48), (40, 41, 32, 48), (40, 31, 50, 39),
    (40, 30, 49, 32), (40, 41, 48, 31), (40, 30, 32, 49), (40, 31, 48, 50),
    (40, 32, 39, 49), (40, 31, 42, 30), (40, 30, 38, 31), (40, 41, 22, 50),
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


def move_temperature(plies, size):
    """Return the opening sampling temperature for the current move."""
    size = _size(size)
    low_size, high_size = PLAYABLE_SIZES
    low, high = TEMPERATURE_PLIES[low_size], TEMPERATURE_PLIES[high_size]
    limit = int(round(low + (size - low_size) * (high - low) / (high_size - low_size)))
    return 1.0 if plies < limit else 0.0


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
