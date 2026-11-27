"""Serve the current imported batch and query the shard selected by user ID."""

from functools import lru_cache
from threading import Lock
import json
import os
import re
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from storage.db import query, spatial_grid
from storage.routing import node_for

HERE = Path(__file__).resolve().parent
ACTIVE = HERE.parent / "runtime" / "active.json"
PORT = 8765
MAX_UID = 2**63 - 1
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/quality": ("index.html", "text/html; charset=utf-8"),
    "/query": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


# Serve a fixed allowlist of local map resources.
for name, mime in {
    "leaflet.js": "text/javascript", "leaflet.css": "text/css",
    "countries.json": "application/json", "cities.json": "application/json",
    "shadcn-theme.css": "text/css",
}.items():
    ASSETS["/vendor/" + name] = ("vendor/" + name, mime)
ASSETS["/maps.js"] = ("maps.js", "text/javascript")
grid_lock = Lock()


@lru_cache(maxsize=2)
def grid_for(batch):
    bins = {}
    for index, node in enumerate(("A", "B")):
        for y, x, count in spatial_grid(node, batch):
            bins.setdefault((y, x), [0, 0])[index] = count
    return [[y, x, *counts] for (y, x), counts in sorted(bins.items())]


def read_summary():
    with ACTIVE.open(encoding="utf-8") as fp:
        return json.load(fp)


def parse_day(value):
    if value:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("日期格式应为 YYYY-MM-DD")
        date.fromisoformat(value)
    return value


class Handler(BaseHTTPRequestHandler):
    def send_data(self, status, data, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, value):
        self.send_data(status, json.dumps(value, ensure_ascii=False, default=str).encode(),
                       "application/json; charset=utf-8")

    def do_GET(self):
        route = urlsplit(self.path)
        if route.path in ASSETS:
            name, mime = ASSETS[route.path]
            self.send_data(200, (HERE / name).read_bytes(), mime)
            return
        if route.path == "/api/health":
            self.send_json(200, {"app": "gowalla", "pid": os.getpid()})
            return
        if route.path not in ("/api/summary", "/api/query", "/api/grid"):
            self.send_json(404, {"error": "未找到页面"})
            return
        try:
            summary = read_summary()
        except FileNotFoundError:
            self.send_json(503, {"error": "尚无已完成的导入批次。请先运行导入命令。"})
            return
        if route.path == "/api/summary":
            self.send_json(200, summary)
            return
        if route.path == "/api/grid":
            try:
                with grid_lock:
                    bins = grid_for(summary["batch"])
                self.send_json(200, {"batch": summary["batch"], "bins": bins})
            except RuntimeError:
                self.send_json(503, {"error": "无法读取两个节点的空间分布"})
            return
        params = parse_qs(route.query)
        try:
            uid_string = params.get("uid", [""])[0]
            if not re.fullmatch(r"[0-9]{1,19}", uid_string):
                raise ValueError("请输入非负整数用户 ID")
            uid = int(uid_string)
            if uid > MAX_UID:
                raise ValueError("用户 ID 超出有效范围")
            start = parse_day(params.get("start", [""])[0])
            end = parse_day(params.get("end", [""])[0])
            if start and end and start > end:
                raise ValueError("开始日期应早于或等于结束日期")
            page = int(params.get("page", ["1"])[0])
            if not 1 <= page <= 10_000_000:
                raise ValueError("页码超出范围")
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
            return
        page_size = 25
        node = node_for(uid)
        try:
            rows = query(node, summary["batch"], uid, start, end,
                         limit=page_size + 1, offset=(page - 1) * page_size)
        except Exception as error:
            self.log_error("节点查询失败 %r", error)
            self.send_json(503, {"error": f"节点 {node} 暂时无法查询，请检查数据库状态。"})
            return
        for row in rows:
            # 浏览器的 Number 无法准确表示全部 PostgreSQL bigint 值。
            for field in ("user_id", "location_id", "line_no"):
                row[field] = str(row[field])
        self.send_json(200, {"node": node, "uid": str(uid), "page": page,
                             "has_more": len(rows) > page_size,
                             "rows": rows[:page_size]})


def main():
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        print(f"Gowalla 服务已启动 http://127.0.0.1:{PORT}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
