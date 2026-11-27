"""通过本地 TCP 或私有 Unix socket 连接两套 PostgreSQL 实例。"""
import datetime
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile

from .locking import file_lock

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "runtime" / "postgres"
PORTS = {"A": 55433, "B": 55434}
TCP = os.name == "nt"
ROLE = "survey_service"
BATCH_FORMAT = re.compile(r"b_[0-9a-f]{32}")
FIELDS = "line_no, user_id, checked_at, latitude, longitude, location_id"


@functools.lru_cache(None)
def _bindir():
    override = os.environ.get("GOWALLA_PG_BIN")
    if override:
        candidates = [Path(override)]
    else:
        executable = shutil.which("initdb")
        candidates = [Path(executable).resolve().parent] if executable else []
        if os.name == "nt":
            base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "PostgreSQL"
            versions = sorted((p for p in base.glob("*") if p.name.isdigit()),
                              key=lambda p: int(p.name), reverse=True)
            candidates.extend(p / "bin" for p in versions)
        candidates += sorted(Path("/Applications").glob("Postgres.app/Contents/Versions/*/bin"), reverse=True)
        for prefix in ("/opt/homebrew/opt", "/usr/local/opt"):
            candidates += sorted(Path(prefix).glob("postgresql*/bin"), reverse=True)
        candidates += sorted((Path.home() / "Documents" / "Codex").glob("*/*/work/runtime/pg/bin"), reverse=True)
    for candidate in candidates:
        if all(os.access(candidate / (name + (".exe" if os.name == "nt" else "")), os.X_OK) for name in ("postgres", "initdb", "pg_ctl", "psql")):
            return candidate.resolve()
    raise RuntimeError("找不到完整 PostgreSQL 程序，请设置 GOWALLA_PG_BIN 为其 bin 目录")


def _run(program, *args, stdin=None, password=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env.update({"PGAPPNAME": "gowalla-coursework", "PGCONNECT_TIMEOUT": "5", "PGTZ": "UTC"})
    env["PGCLIENTENCODING"] = "UTF8"
    if password is not None:
        env["PGPASSWORD"] = password
    proc = subprocess.run([str(_bindir() / program), *map(str, args)], stdin=stdin,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if proc.returncode:
        detail = (proc.stderr or proc.stdout).decode(errors="replace").strip()
        raise RuntimeError(f"{program} 失败 ({proc.returncode}): {detail}")
    return proc.stdout.decode("utf-8", errors="strict" if program == "psql" else "replace").strip()


def _socket_dir(node):
    fingerprint = hashlib.sha256(os.fsencode(STATE.resolve())).hexdigest()[:16]
    return Path("/tmp") / f"gowalla-{os.getuid()}-{fingerprint}-{node}"


def _cluster(node):
    if node not in PORTS:
        raise ValueError("节点必须是 A 或 B")
    path = STATE / node
    marker = path / ".gowalla-node"
    if path.is_symlink() or not marker.is_file() or marker.read_text() != node:
        raise RuntimeError(f"作业节点 {node} 尚未初始化或缺少所属标记：{path}")
    return path


def _control_lock():
    return file_lock(STATE / ".control.lock")


def init():
    """初始化缺失节点。临时目录保证失败可重试，拒绝使用已有外部实例。"""
    with _control_lock():
        for node, port in PORTS.items():
            target = STATE / node
            if target.exists():
                _cluster(node)
                continue
            with tempfile.TemporaryDirectory(prefix=f".init-{node}-", dir=STATE) as temp:
                path = Path(temp) / "cluster"
                auth = ["--auth=trust"]
                password_file = Path(temp) / "pwfile"
                socket_settings = ""
                hba = f"host all {ROLE} 127.0.0.1/32 scram-sha-256\n"
                if TCP:
                    password_file.write_text(secrets.token_urlsafe(32), encoding="ascii")
                    auth = ["--auth=scram-sha-256", "--pwfile", password_file]
                else:
                    socket_settings = f"unix_socket_directories = '{_socket_dir(node)}'\n"
                    hba = f"local all {ROLE} trust\n" + hba
                _run("initdb", "-D", path, "-U", ROLE, "--encoding=UTF8", "--no-locale", *auth)
                if TCP:
                    password_file.replace(path / ".gowalla-password")
                with (path / "postgresql.conf").open("a", encoding="utf-8") as config:
                    config.write(f"\nport = {port}\nlisten_addresses = '127.0.0.1'\n"
                                 f"{socket_settings}shared_buffers = '32MB'\n"
                                 "max_connections = 25\ntimezone = 'UTC'\n")
                (path / "pg_hba.conf").write_text(hba, encoding="ascii")
                (path / ".gowalla-node").write_text(node)
                path.rename(target)


def _running(path):
    proc = subprocess.run([str(_bindir() / "pg_ctl"), "-D", str(path), "status"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if proc.returncode not in (0, 3):
        raise RuntimeError(f"无法确认数据库运行状态：{path}")
    return proc.returncode == 0


def start():
    with _control_lock():
        for node in PORTS:
            path = _cluster(node)
            if not TCP:
                sock = _socket_dir(node)
                sock.mkdir(mode=0o700, exist_ok=True)
                if sock.is_symlink() or sock.stat().st_uid != os.getuid() or sock.stat().st_mode & 0o077:
                    raise RuntimeError(f"作业 socket 目录权限异常：{sock}")
            if not _running(path):
                _run("pg_ctl", "-w", "-t", "30", "-D", path, "-l", STATE / f"{node}.log", "start")
            actual = _sql(node, ["SHOW data_directory"])
            if Path(actual).resolve() != path.resolve():
                raise RuntimeError(f"节点 {node} 的数据目录不匹配")


def stop():
    with _control_lock():
        for node in PORTS:
            if not (STATE / node).exists():
                continue
            path = _cluster(node)
            if _running(path):
                _run("pg_ctl", "-w", "-t", "60", "-D", path, "-m", "fast", "stop")


def _sql(node, commands, stdin=None):
    path = _cluster(node)
    password = (path / ".gowalla-password").read_text(encoding="ascii").strip() if TCP else None
    args = ["-X", "-qAtw", "-v", "ON_ERROR_STOP=1", "-U", ROLE, "-d", "postgres",
            "-h", "127.0.0.1" if TCP else _socket_dir(node), "-p", PORTS[node]]
    for command in commands:
        args.extend(["-c", command])
    return _run("psql", *args, stdin=stdin, password=password)


def _table(batch):
    if not isinstance(batch, str) or not BATCH_FORMAT.fullmatch(batch):
        raise ValueError("批次名称必须为 b_ 加 32 位小写十六进制字符")
    return "public." + batch


def load(node, batch, tsv):
    """一次事务完成批次建表、导入、值域校验以及索引创建。"""
    table = _table(batch)
    _cluster(node)
    create = f"""CREATE TABLE {table} (
        line_no bigint PRIMARY KEY CHECK (line_no > 0),
        user_id bigint NOT NULL CHECK (user_id >= 0),
        checked_at timestamptz NOT NULL,
        latitude numeric NOT NULL CHECK (latitude BETWEEN -90 AND 90),
        longitude numeric NOT NULL CHECK (longitude BETWEEN -180 AND 180),
        location_id bigint NOT NULL CHECK (location_id >= 0))"""
    commands = ["BEGIN", create, f"\\copy {table} ({FIELDS}) FROM STDIN",
                f"CREATE INDEX ON {table} (user_id, checked_at DESC, line_no)",
                f"ANALYZE {table}", "COMMIT"]
    with Path(tsv).open("rb") as data:
        _sql(node, commands, stdin=data)


def count(node, batch):
    return int(_sql(node, [f"SELECT count(*) FROM {_table(batch)}"]))


def fingerprint(node, batch):
    """Hash all six stored fields in source-line order using bounded blocks."""
    sql = f"""SELECT encode(sha256(convert_to(string_agg(concat_ws('|',
        line_no, user_id, extract(epoch FROM checked_at), latitude, longitude, location_id),
        chr(10) ORDER BY line_no), 'UTF8')), 'hex')
        FROM {_table(batch)} GROUP BY line_no / 4096 ORDER BY line_no / 4096"""
    return hashlib.sha256(_sql(node, [sql]).encode("ascii")).hexdigest()


def example(node, batch):
    value = _sql(node, [f"SELECT user_id FROM {_table(batch)} ORDER BY user_id LIMIT 1"])
    return int(value) if value else None


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("日期格式必须为 YYYY-MM-DD")
    return datetime.date.fromisoformat(value)


def query(node, batch, uid, start=None, end=None, limit=100, offset=0):
    """起止日期均含当日，按 UTC 解释。SQL 中只插入已校验的类型值。"""
    table = _table(batch)
    if isinstance(uid, bool) or not re.fullmatch(r"[0-9]{1,19}", str(uid)):
        raise ValueError("用户 ID 必须是非负整数")
    user = int(uid)
    if user > 9223372036854775807:
        raise ValueError("用户 ID 超出 bigint 范围")
    if type(limit) is not int or type(offset) is not int or limit < 1 or offset < 0:
        raise ValueError("分页参数无效")
    conditions = [f"user_id = {user}"]
    lower = _day(start) if start else None
    upper = _day(end) if end else None
    if lower and upper and lower > upper:
        raise ValueError("结束日期早于开始日期")
    if lower:
        conditions.append(f"checked_at >= DATE '{lower}'")
    if upper:
        conditions.append(f"checked_at < DATE '{upper}' + INTERVAL '1 day'")
    sql = f"""SELECT row_to_json(r) FROM (
        SELECT line_no, user_id, rtrim(rtrim(to_char(c.checked_at AT TIME ZONE 'UTC',
               'YYYY-MM-DD"T"HH24:MI:SS.US'), '0'), '.') || 'Z' AS checked_at,
               latitude::text AS latitude, longitude::text AS longitude, location_id
        FROM {table} AS c WHERE {' AND '.join(conditions)}
        ORDER BY c.checked_at DESC, line_no LIMIT {limit} OFFSET {offset}) AS r"""
    return [json.loads(row) for row in _sql(node, [sql]).splitlines()]


def drop(node, batch):
    _sql(node, [f"DROP TABLE IF EXISTS {_table(batch)}"])


def spatial_grid(node, batch):
    """Aggregate in one-degree bins, including both geographic upper endpoints."""
    sql = f"""SELECT least(179, floor(latitude+90)::int),
                     least(359, floor(longitude+180)::int), count(*)
              FROM {_table(batch)} GROUP BY 1, 2 ORDER BY 1, 2"""
    return [tuple(map(int, line.split('|'))) for line in _sql(node, [sql]).splitlines()]
