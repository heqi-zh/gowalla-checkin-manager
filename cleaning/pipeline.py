"""Stream check-ins into two PostgreSQL COPY files and a JSONL quality log."""
import gzip
import json
import sqlite3
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory

from storage.routing import node_for


SAMPLE_LIMIT = 8
USER_CACHE_LIMIT = 40_000
BIGINT_MAX = 2**63 - 1


class ReprocessOnDisk(Exception):
    """The in-memory fast path requires ascending users and bounded groups."""


def _identifier(value):
    if not value.isascii() or not value.isdecimal():
        raise ValueError("用户或地点 ID 不是非负整数")
    digits = value.lstrip("0") or "0"
    if len(digits) > 19 or int(digits) > BIGINT_MAX:
        raise ValueError("用户或地点 ID 超出 BIGINT 范围")
    return int(digits)


def _coordinate(text, limit):
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError("经纬度不是数字") from None
    if not value.is_finite() or not -limit <= value <= limit:
        raise ValueError("经纬度超出合法范围或不是有限数值")
    if value.is_zero():
        return "0"
    # Remove insignificant trailing zeroes without Decimal.normalize(), which
    # rounds to the process decimal context. NUMERIC supports 16383 fractional digits.
    if value.as_tuple().exponent < -16383:
        _, digits, exponent = value.as_tuple()
        while digits[-1] == 0 and exponent < -16383:
            digits = digits[:-1]
            exponent += 1
        if exponent < -16383:
            raise ValueError("经纬度小数位数超过 PostgreSQL NUMERIC 支持范围")
    fixed = format(value, "f")
    return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed


def _parse(raw):
    parts = raw.split("\t")
    if len(parts) != 5:
        raise ValueError(f"字段数不是 5（实际 {len(parts)}）")
    for name, value in zip(("用户 ID", "签到时间", "纬度", "经度", "地点 ID"), parts):
        if not value.strip():
            raise ValueError(f"{name}缺失或为空白")
    user = _identifier(parts[0])
    place = _identifier(parts[4])
    try:
        timestamp = datetime.fromisoformat(parts[1].replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            raise ValueError
        stamp = timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        raise ValueError("时间无效或缺少时区") from None
    lat = _coordinate(parts[2], 90)
    lon = _coordinate(parts[3], 180)
    return (user, stamp, lat, lon), place


class UserCache:
    def __init__(self):
        self.user = None
        self.groups = {}
        self.size = 0

    def remember(self, key, place, line, raw):
        user = key[0]
        if self.user != user:
            if self.user is not None and user < self.user:
                raise ReprocessOnDisk
            self.user = user
            self.groups.clear()
            self.size = 0
        group = self.groups.setdefault(key, {})
        if place in group:
            return "duplicates", group[place], False
        if self.size >= USER_CACHE_LIMIT:
            raise ReprocessOnDisk
        original = next(iter(group.values()), None)
        first_conflict = len(group) == 1
        group[place] = line, raw
        self.size += 1
        return ("ambiguous" if original else None), original, first_conflict


class DiskIndex:
    def __init__(self, db):
        self.db = db
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA cache_size=-16384")
        db.execute("""CREATE TABLE seen (
            uid INTEGER, ts TEXT, lat TEXT, lon TEXT, place INTEGER, line INTEGER, raw TEXT,
            PRIMARY KEY (uid, ts, lat, lon, place)
        ) WITHOUT ROWID""")

    def remember(self, key, place, line, raw):
        prefix = "SELECT line,raw FROM seen WHERE uid=? AND ts=? AND lat=? AND lon=?"
        exact = self.db.execute(prefix + " AND place=?", (*key, place)).fetchone()
        if exact:
            return "duplicates", exact, False
        previous = self.db.execute(prefix + " ORDER BY line LIMIT 2", key).fetchall()
        self.db.execute("INSERT INTO seen VALUES (?,?,?,?,?,?,?)", (*key, place, line, raw))
        return ("ambiguous" if previous else None), (previous[0] if previous else None), len(previous) == 1


def _run(source, work, index):
    stats = dict(raw=0, invalid=0, duplicates=0, valid=0, zero_raw=0, ambiguous=0,
                 ambiguous_rows=0, invalid_reasons=Counter(), node_counts={"A": 0, "B": 0},
                 samples={k: [] for k in ("invalid", "duplicates", "ambiguous", "zero")})
    with ExitStack() as stack:
        files = {n: stack.enter_context((work / (n.lower() + ".tsv")).open("w", encoding="utf-8"))
                 for n in ("A", "B")}
        audit = stack.enter_context((work / "quality.jsonl").open("w", encoding="utf-8"))
        opener = gzip.open if source.suffix.lower() == ".gz" else open
        lines = stack.enter_context(opener(source, "rb"))

        def record(kind, number, raw, reason, action, original=None):
            event = dict(kind=kind, line=number, raw=raw, reason=reason, action=action)
            if original:
                event["first"] = dict(line=original[0], raw=original[1])
                event["second"] = dict(line=number, raw=raw)
            audit.write(json.dumps(event, ensure_ascii=False) + "\n")
            if len(stats["samples"][kind]) < SAMPLE_LIMIT:
                stats["samples"][kind].append(event)

        for number, binary in enumerate(lines, 1):
            stats["raw"] = number
            raw = binary.rstrip(b"\r\n").decode("utf-8", errors="replace")
            try:
                key, place = _parse(raw)
            except ValueError as error:
                reason = str(error)
                stats["invalid"] += 1
                stats["invalid_reasons"][reason] += 1
                record("invalid", number, raw, reason, "剔除")
                continue
            user, stamp, lat, lon = key
            if lat == lon == "0":
                stats["zero_raw"] += 1
                record("zero", number, raw, "经纬度均为 0，位置待核查", "标记，继续去重")
            kind, original, new_conflict = index.remember(key, place, number, raw)
            if kind == "duplicates":
                stats["duplicates"] += 1
                record(kind, number, raw, "规范化后五个字段完全相同", "保留首次出现行", original)
                continue
            if kind == "ambiguous":
                stats["ambiguous"] += int(new_conflict)
                stats["ambiguous_rows"] += 1 + int(new_conflict)
                record(kind, number, raw, "同一用户同一时刻同坐标关联不同地点", "保留并标记", original)
            node = node_for(user)
            files[node].write(f"{number}\t{user}\t{stamp}\t{lat}\t{lon}\t{place}\n")
            stats["node_counts"][node] += 1
            stats["valid"] += 1
    return stats


def prepare(source: Path, stage: Path) -> dict:
    """Read plain/gzipped TSV; publish a.tsv, b.tsv and quality.jsonl after success."""
    source, stage = Path(source), Path(stage)
    stage.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".clean-", dir=stage) as directory:
        work = Path(directory)
        try:
            stats = _run(source, work, UserCache())
        except ReprocessOnDisk:
            db = sqlite3.connect(work / "index.sqlite")
            try:
                stats = _run(source, work, DiskIndex(db))
            finally:
                db.close()
        for name in ("a.tsv", "b.tsv", "quality.jsonl"):
            (work / name).replace(stage / name)
    return stats
