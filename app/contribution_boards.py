"""Read the whitelisted board fields from KataGo contribute JSON on stdout."""
import json
import re


GAME_ID = re.compile(r"[0-9a-fA-F]{1,16}\Z")
SGF_ID = re.compile(r"[/\\]([0-9a-fA-F]{1,16})\.sgf(?=\s|$)")
GTP_COLUMNS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"
COLORS = {"B": 1, "W": -1}
MAX_MOVES = 2048
MAX_INITIAL_TURN = 1_000_000
MAX_WINRATE_POINTS = 48
MAX_REPLAY_MOVES = 16
MAX_CANDIDATES = 5
MAX_JSON_LINE = 1_000_000
MAX_GAMES = 72  # 64 concurrent games, with space for some recent finishes.


def _point(entry, width, height, allow_pass):
    if (not isinstance(entry, list) or len(entry) != 2 or not isinstance(entry[0], str)
            or entry[0] not in COLORS or not isinstance(entry[1], str)):
        raise ValueError("bad move")
    color, point = entry
    if allow_pass and point.lower() == "pass":
        return COLORS[color], None
    if (len(point) not in (2, 3) or point[0] not in GTP_COLUMNS
            or not point[1:].isascii() or not point[1:].isdigit()):
        raise ValueError("bad point")
    x, y = GTP_COLUMNS.index(point[0]), height - int(point[1:])
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError("point off board")
    return COLORS[color], y * width + x


def _neighbors(point, width, height):
    row, col = divmod(point, width)
    if col:
        yield point - 1
    if col + 1 < width:
        yield point + 1
    if row:
        yield point - width
    if row + 1 < height:
        yield point + width


def _group(board, point, width, height):
    color = board[point]
    stones, pending = {point}, [point]
    liberty = False
    while pending:
        for other in _neighbors(pending.pop(), width, height):
            if not board[other]:
                liberty = True
            elif board[other] == color and other not in stones:
                stones.add(other)
                pending.append(other)
    return stones, liberty


def _play(board, move, width, height):
    color, point = move
    removed = []
    if point is None:
        return removed
    if board[point]:
        raise ValueError("occupied point")
    board[point] = color
    for other in _neighbors(point, width, height):
        if board[other] == -color:
            stones, liberty = _group(board, other, width, height)
            if not liberty:
                for stone in stones:
                    removed.append((stone, board[stone]))
                    board[stone] = 0
    # Some contribute tasks allow multi-stone suicide. KataGo is authoritative
    # about legality; the viewer only reproduces the reported position.
    stones, liberty = _group(board, point, width, height)
    if not liberty:
        for stone in stones:
            removed.append((stone, board[stone]))
            board[stone] = 0
    return removed


def _candidates(raw, width, height, chosen):
    if not isinstance(raw, list):
        return []
    entries = {}
    for entry in raw[:2 * (width * height + 1)]:
        if not isinstance(entry, dict):
            continue
        try:
            _, point = _point(["B", entry.get("move")], width, height, True)
        except ValueError:
            continue
        visits, prior = entry.get("edgeVisits", entry.get("visits")), entry.get("prior")
        if (type(visits) is not int or not 0 <= visits <= 1_000_000_000
                or type(prior) not in (int, float) or not 0 <= prior <= 1):
            continue
        entries.setdefault(point, [point, round(prior, 5), visits])
    ordered = sorted(entries.values(), key=lambda item: item[2], reverse=True)
    top = ordered[:MAX_CANDIDATES]
    if chosen in entries and entries[chosen] not in top:
        top[-1] = entries[chosen]
    return top


class ContributionBoards:
    """Updated under CloudTraining's lock; only sanitized views leave this class."""
    def __init__(self):
        self.games = {}

    def accept(self, line):
        if len(line) > MAX_JSON_LINE:
            return False
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                return False
            game_id = obj.get("gameId")
            if not isinstance(game_id, str) or not GAME_ID.fullmatch(game_id):
                return False
            game_id = game_id.lower()
            width, height = obj.get("boardXSize"), obj.get("boardYSize")
            history, setup = obj.get("moves"), obj.get("initialStones")
            offset = obj.get("initialTurnNumber", 0)
            if (type(width) is not int or type(height) is not int or not 2 <= width <= 25 or not 2 <= height <= 25
                    or not isinstance(history, list) or len(history) >= MAX_MOVES
                    or not isinstance(setup, list) or len(setup) > width * height
                    or type(offset) is not int or not 0 <= offset <= MAX_INITIAL_TURN
                    or type(obj.get("turnNumber")) is not int or obj["turnNumber"] != len(history)):
                return False
            initial = tuple(_point(stone, width, height, False) for stone in setup)
            moves = tuple(_point(move, width, height, True) for move in history)
            moves += (_point(obj.get("move"), width, height, True),)
            old = self.games.get(game_id)
            if old:
                prev_size, prev_initial, prev_moves, view = old
                if len(moves) <= len(prev_moves) or view["status"] != "live":
                    return False
            else:
                prev_size, prev_initial, prev_moves, view = (), (), (), None
            if ((width, height) == prev_size and initial == prev_initial
                    and offset == view["initialTurnNumber"] and moves[:len(prev_moves)] == prev_moves):
                board = list(view["board"])
                opening = set(view["openingPoints"])
                captured = {1: view["blackCaptures"], -1: view["whiteCaptures"]}
                passes = view["passes"]
                winrates = view["winrates"]
                replay = view["replay"] if len(moves) == len(prev_moves) + 1 else []
                start = len(prev_moves)
            else:
                board = [0] * (width * height)
                opening = set()
                captured = {1: 0, -1: 0}
                passes = 0
                winrates = []
                replay = []
                for color, point in initial:
                    if board[point]:
                        raise ValueError("repeated setup")
                    board[point] = color
                    opening.add(point)
                start = 0
            for move in moves[start:]:
                passes += move[1] is None
                removed = []
                for point, removed_color in _play(board, move, width, height):
                    removed.append([point, removed_color, point in opening])
                    opening.discard(point)
                    captured[-removed_color] += 1
            root = obj.get("rootInfo")
            root = root if isinstance(root, dict) else {}
            rate = root.get("winrate")
            rate = round(rate, 4) if type(rate) in (int, float) and 0 <= rate <= 1 else None
            lead = root.get("scoreLead")
            lead = round(lead, 1) if type(lead) in (int, float) and -5000 <= lead <= 5000 else None
            visits = root.get("visits")
            visits = visits if type(visits) is int and 0 <= visits <= 1_000_000_000 else None
            move_number = offset + len(moves)
            candidates = _candidates(obj.get("moveInfos"), width, height, moves[-1][1])
            replay = [*replay[-(MAX_REPLAY_MOVES - 1):], {
                "moveNumber": move_number, "last": moves[-1][1], "lastColor": moves[-1][0],
                "removed": removed, "blackCaptures": captured[1], "whiteCaptures": captured[-1],
                "passes": passes, "blackWinrate": rate, "blackLead": lead,
                "visits": visits, "candidates": candidates,
            }]
            if rate is not None:
                winrates = [*winrates[-(MAX_WINRATE_POINTS - 1):], [move_number, rate]]
        except (ValueError, TypeError, RecursionError):
            return False
        self.games.pop(game_id, None)
        self.games[game_id] = ((width, height), initial, moves, {
            "id": game_id, "width": width, "height": height, "board": board,
            "moveNumber": move_number, "movesSinceStart": len(moves), "initialTurnNumber": offset,
            "setupStones": len(initial), "openingPoints": sorted(opening),
            "blackStones": board.count(1), "whiteStones": board.count(-1), "passes": passes,
            "blackCaptures": captured[1], "whiteCaptures": captured[-1],
            "last": moves[-1][1], "lastColor": moves[-1][0],
            "replay": replay, "status": "live", "blackWinrate": rate, "blackLead": lead, "visits": visits, "winrates": winrates,
        })
        if len(self.games) > MAX_GAMES:
            oldest = next((key for key, item in self.games.items() if item[-1]["status"] != "live"),
                          next(iter(self.games)))
            self.games.pop(oldest)
        return True

    def finish_from_log(self, line, uploaded, kind=None, rows=None):
        match = SGF_ID.search(line)
        if match:
            self._status(match[1].lower(), "uploaded" if uploaded else "finished",
                         taskKind=kind, trainingRows=rows)

    def stop_live(self):
        for key, entry in list(self.games.items()):
            if entry[-1]["status"] == "live":
                self._status(key, "ended")

    def _status(self, key, status, **metadata):
        entry = self.games.get(key)
        if entry and entry[-1]["status"] != "uploaded":
            self.games[key] = (*entry[:-1], {**entry[-1], "status": status, **metadata})

    def snapshot(self):
        return [item[-1] for item in reversed(self.games.values())]
