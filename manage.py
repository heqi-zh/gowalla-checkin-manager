"""Local lifecycle and atomic publication of complete, independently counted batches."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen
import uuid

from storage import db
from storage.locking import file_lock

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "runtime"
ACTIVE = RUNTIME / "active.json"
EVIDENCE = ROOT / "results"
SOURCE = ROOT / "测试数据loc-gowalla_totalCheckins.txt.gz"
ORIGINAL_SHA = "c1c3e19effba649b6c89aeab3c1f9459fad88cfdc2b460fc70fd54e295d83ea0"
EXPECTED = {"raw": 6442892, "invalid": 29, "duplicates": 601, "valid": 6442262,
            "zero_raw": 135, "nodes": {"A": 6442262, "B": 6442262}}
URL = "http://127.0.0.1:8765"


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf8", delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def lifecycle_lock():
    return file_lock(RUNTIME / "manage.lock", wait=False)


def digest(source):
    h = hashlib.sha256()
    with source.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def checked_counts(summary):
    counts = {node: db.count(node, summary["batch"]) for node in ("A", "B")}
    if any(n != summary["valid"] for n in counts.values()):
        raise ValueError("数据库节点计数与清洗统计不符")
    if summary["raw"] != summary["valid"] + summary["invalid"] + summary["duplicates"]:
        raise ValueError("原始行、有效行和剔除行无法对账")
    return counts


def check_reference(summary):
    if summary["sha256"] == ORIGINAL_SHA:
        for name, value in EXPECTED.items():
            if summary[name] != value:
                raise ValueError(f"教师数据基准校验失败：{name} = {summary[name]!r}")


def publish(source):
    from cleaning.pipeline import prepare
    started = time.monotonic()
    batch = "b_" + uuid.uuid4().hex
    folder = EVIDENCE / "batches" / batch
    summary = {"batch": batch, "storage_mode": "full-replica", "source": source.name, "sha256": digest(source),
               "started_at": datetime.now(timezone.utc).isoformat(), "rule_version": "1.1"}
    print(f"批次 {batch}，开始全量清洗", flush=True)
    teaching_set = summary["sha256"] == ORIGINAL_SHA
    summary["assignment_rows"] = 6442890 if teaching_set else None
    try:
        with tempfile.TemporaryDirectory(dir=RUNTIME, prefix="import-") as temp:
            stage = Path(temp)
            summary.update(prepare(source, stage))
            for node in ("A", "B"):
                print(f"导入节点 {node}", flush=True)
                db.load(node, batch, stage / "records.tsv")
            summary["nodes"] = checked_counts(summary)
            if teaching_set:
                summary["assignment_difference"] = summary["raw"] - summary["assignment_rows"]
                summary["source_note"] = "题面给出 6,442,890 条，源文件实测多 2 行；各项统计以源文件为准。"
            summary["fingerprints"] = {n: db.fingerprint(n, batch) for n in ("A", "B")}
            if summary["fingerprints"]["A"] != summary["fingerprints"]["B"]:
                raise ValueError("两个节点的全量内容指纹不一致，取消发布")
            check_reference(summary)
            summary["examples"] = {n: db.example(n, batch) for n in ("A", "B")}
            summary["seconds"] = round(time.monotonic() - started, 2)
            folder.mkdir(parents=True)
            shutil.copyfile(stage / "quality.jsonl", folder / "quality.jsonl")
            atomic_json(folder / "summary.json", summary)
            atomic_json(ACTIVE, summary)
    except BaseException:
        # Interrupts may arrive immediately after the atomic pointer switch.
        current = json.loads(ACTIVE.read_text(encoding="utf-8")) if ACTIVE.exists() else {}
        if current.get("batch") != batch:
            for node in ("A", "B"):
                try:
                    db.drop(node, batch)
                except Exception as exc:
                    print(f"未发布批次 {batch} 在 {node} 的清理未完成：{exc}", file=sys.stderr)
        raise
    print(f"批次已发布：{summary['valid']:,} 条，{summary['seconds']} 秒", flush=True)
    return summary


def health():
    try:
        with urlopen(URL + "/api/health", timeout=2) as response:
            data = json.load(response)
        return data if data.get("app") == "gowalla" else {}
    except (OSError, URLError, ValueError):
        return {}


def start_web():
    pid_file = RUNTIME / "web.pid"
    status = health()
    if status and pid_file.exists() and status.get("pid") == int(pid_file.read_text()):
        print(URL)
        return
    with (RUNTIME / "web.log").open("ab") as log:
        child = subprocess.Popen([sys.executable, "-m", "service.server"], cwd=ROOT,
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=os.name != "nt",
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    try:
        for _ in range(60):
            if child.poll() is not None:
                break
            if health().get("pid") == child.pid:
                pid_file.write_text(str(child.pid))
                print(URL)
                return
            time.sleep(0.15)
        raise RuntimeError("网页启动失败，请检查 runtime/web.log 和端口 8765")
    except BaseException:
        if child.poll() is None:
            child.terminate()
        raise


def stop_web():
    pid_file = RUNTIME / "web.pid"
    if not pid_file.exists():
        return
    pid = int(pid_file.read_text())
    if health().get("pid") == pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(50):
            if health().get("pid") != pid:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("网页服务未停止")
    pid_file.unlink()


def verify():
    summary = json.loads(ACTIVE.read_text(encoding="utf-8"))
    counts = checked_counts(summary)
    check_reference(dict(summary, nodes=counts))
    if counts != summary["nodes"]:
        raise ValueError("已发布记录和当前数据库不一致")
    result = {"batch": summary["batch"], "verified_at": datetime.now(timezone.utc).isoformat(),
              "nodes": counts, "total": summary["valid"], "physical_rows": sum(counts.values()), "source": summary["source"],
              "official_dataset": summary["sha256"] == ORIGINAL_SHA}
    atomic_json(EVIDENCE / "verification.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description="Gowalla 签到数据双节点管理")
    cmds = parser.add_subparsers(dest="cmd", required=True)
    for name in ("init", "start", "stop", "verify", "demo"):
        cmds.add_parser(name)
    cmds.add_parser("import").add_argument("source", nargs="?", type=Path, default=SOURCE)
    args = parser.parse_args()
    with lifecycle_lock():
        if args.cmd == "demo":
            active = json.loads(ACTIVE.read_text(encoding="utf8")) if ACTIVE.exists() else {}
            migrate = active.get("storage_mode") != "full-replica"
            if migrate and active and active.get("sha256") != ORIGINAL_SHA:
                raise RuntimeError("旧版自定义批次请先使用 manage.py import 加原文件路径重新导入")
            if migrate and not SOURCE.is_file():
                raise FileNotFoundError(f"请将课程压缩包放在项目根目录：{SOURCE.name}")
            db.init()
            db.start()
            if migrate:
                publish(SOURCE)
                stop_web()
            verify()
            start_web()
        elif args.cmd == "init":
            db.init()
            db.start()
        elif args.cmd == "import":
            db.start()
            publish(args.source.resolve(strict=True))
        elif args.cmd == "start":
            db.start()
            start_web()
        elif args.cmd == "verify":
            verify()
        elif args.cmd == "stop":
            stop_web()
            db.stop()


if __name__ == "__main__":
    def interrupted(signum, frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, interrupted)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("命令已中断")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
