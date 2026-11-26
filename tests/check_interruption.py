"""对已发布全量批次执行只影响临时批次的真实数据库中断演练。"""
import gzip
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manage
from storage import db


class InjectedInterrupt(KeyboardInterrupt):
    """只捕获本脚本注入的中断，真实用户取消会向上抛出。"""


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def visible_rows():
    active = json.loads(manage.ACTIVE.read_bytes())
    result = {}
    for node in ("A", "B"):
        result[node] = db.query(node, active["batch"], active["examples"][node], "", "", limit=3)
        check(result[node], f"已发布批次在节点 {node} 的示例查询为空")
    return result


def exercise():
    original = manage.ACTIVE.read_bytes()
    active = json.loads(original)
    check(active["sha256"] == manage.ORIGINAL_SHA, "请先发布教师全量数据，再执行本演练")
    sample_before = visible_rows()
    real_load = db.load
    real_atomic_json = manage.atomic_json
    observed = {}

    def interrupt_on_b(node, batch, tsv):
        check(batch != active["batch"], "临时批次名和正式批次冲突")
        if node == "A":
            real_load(node, batch, tsv)
            observed["batch"] = batch
            return
        check(node == "B" and observed.get("batch") == batch, "未观察到预期发布顺序")
        observed["A_rows_before_interrupt"] = db.count("A", batch)
        check(observed["A_rows_before_interrupt"] == 2, "中断前 A 节点记录数有误")
        raise InjectedInterrupt

    def protect_active(path, value):
        check(path != manage.ACTIVE, "演练禁止替换正式批次指针")
        real_atomic_json(path, value)

    with tempfile.TemporaryDirectory(prefix="gowalla-fault-") as temp:
        source = Path(temp) / "sample.gz"
        with gzip.open(source, "wt", encoding="utf-8") as fp:
            fp.write("10\t2010-10-19T12:00:00Z\t30\t110\t1\n"
                     "10\t2010-10-20T12:00:00Z\t31\t110\t2\n"
                     "11\t2010-10-20T12:00:00Z\t31\t110\t2\n")
        with patch.object(db, "load", interrupt_on_b), patch.object(manage, "atomic_json", protect_active):
            try:
                manage.publish(source)
            except InjectedInterrupt:
                pass
            else:
                raise AssertionError("发布未触发预期中断")

    check(manage.ACTIVE.read_bytes() == original, "中断后正式指针发生变化")
    check(visible_rows() == sample_before, "正式批次的节点查询结果发生变化")
    for node in ("A", "B"):
        table = db._table(observed["batch"])
        state = db._sql(node, [f"SELECT to_regclass('{table}') IS NULL"])
        check(state == "t", f"节点 {node} 存在失败批次残表")
    print(json.dumps(dict(observed, active_batch=active["batch"], unchanged=True,
                          node_queries_preserved=list(sample_before), failed_tables_removed=["A", "B"]),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    with manage.lifecycle_lock():
        exercise()
