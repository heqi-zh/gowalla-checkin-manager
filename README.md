# Gowalla 签到数据管理系统

系统将课程提供的 Gowalla 签到记录清洗后，按用户 ID 分配到一台电脑上的两个独立 PostgreSQL 实例。老师可以用同一个网页查看两边的入库数量、核对异常记录的原始行，再按用户和日期查询签到。两套实例各有数据目录、数据库进程和端口。网页和两个实例都只监听本机回环地址，适合在本机投屏演示。

## Windows 组员快速开始

把老师的 `测试数据loc-gowalla_totalCheckins.txt.gz` 准备好，再将下面这段发给能操作你电脑终端的 GPT 助手：

> 请在我的 Windows 电脑上原生部署 https://github.com/heqi-zh/gowalla-checkin-manager 。克隆仓库，按 README 检查并复用本机的 Python 3 和 PostgreSQL；缺哪个再装哪个。把课程数据压缩包放到 manage.py 旁边，运行 `py -3 -X utf8 manage.py demo`，等待全量导入完成，核对 A、B 节点的计数，再打开 http://127.0.0.1:8765/ 。后续演示请告诉我如何双击启动和停止。

### 手动部署

1. 安装 Python 3（可选 3.12）和 PostgreSQL 18 Windows 版，保留 Server 与 Command Line Tools。已有完整安装可直接复用。网页、地图库及样式都已随源码提供。[Python 下载](https://www.python.org/downloads/windows/) · [PostgreSQL 下载](https://www.postgresql.org/download/windows/)
2. 运行 `git clone https://github.com/heqi-zh/gowalla-checkin-manager.git`，再运行 `cd gowalla-checkin-manager`。把老师给的 `测试数据loc-gowalla_totalCheckins.txt.gz` 放在 `manage.py` 旁边。
3. 双击 `start-windows.cmd`，或在该目录的 PowerShell 运行 `py -3 -X utf8 manage.py demo`。首次自动建两个库、导入和核验；双击启动时会在就绪后打开 http://127.0.0.1:8765/ 。以后双击同一个文件即可复用数据。
4. 演示结束可执行 `py -3 -X utf8 manage.py stop`。如果系统只有 `python` 命令，把 `py -3` 换为 `python`。项目只用 Python 标准库。

程序会检查 PATH 和 Windows 标准 PostgreSQL 安装目录。自定义安装位置可先在 PowerShell 中设置 `$env:GOWALLA_PG_BIN = 'D:\PostgreSQL\18\bin'`，再从同一个窗口启动。作业节点监听 127.0.0.1 的 55433、55434 端口；使用自动生成的节点密码。工作目录中的 runtime 包含数据库和本地凭据，仅在当前电脑上保留。可用 `py -3 -X utf8 manage.py verify` 独立核验两边计数。

## macOS 启动与验收

在 macOS 终端进入本项目目录。系统使用 Python 3 标准库及 PostgreSQL 自带的命令行程序，已在本机 Python 3.9 和 PostgreSQL 18 环境下验证。应用会搜索可执行文件路径、Postgres.app、Homebrew 和本机已有项目中的 PostgreSQL 工具。自行指定版本时，可将环境变量 `GOWALLA_PG_BIN` 指向包含 `postgres`、`initdb`、`pg_ctl`、`psql` 的同一个目录。

**已导入过数据，日常演示只需运行以下命令。**

```bash
cd /path/to/gowalla-checkin-manager
python3 manage.py start
python3 manage.py verify
```

打开 [本机演示首页](http://127.0.0.1:8765/)。`verify` 从两个数据库重新执行计数，核对当前批次并写入验收结果。演示结束后执行 `python3 manage.py stop` 关闭作业网页和两个作业节点。下次运行 `start` 即可使用已发布数据。

**在新的工作目录首次搭建时，按顺序初始化、导入、启动、验收。** 将下发的 `测试数据loc-gowalla_totalCheckins.txt.gz` 放在 `manage.py` 同级目录，保留压缩格式即可。

```bash
python3 manage.py init
python3 manage.py import
python3 manage.py start
python3 manage.py verify
```

`init` 在 `runtime/postgres/A`、`runtime/postgres/B` 建立并启动两个实例。其他项目提供的 PostgreSQL 程序可复用，本作业的数据和日志保存在本项目内。需要试用其他同格式文件时，执行 `python3 manage.py import "/路径/试验数据.tsv"`，接受普通文本或以 `.gz` 结尾的 gzip 文件。每次导入创建一个新批次，核对通过后将其设为网页的当前批次；再次执行不带文件名的 `import` 可重新导入课程数据。已有批次占用的磁盘空间会保留。数据库日志位于 `runtime/postgres/A.log` 和 `B.log`，网页启动日志位于 `runtime/web.log`。

## 输入字段与清洗口径

原文件无表头。每行是一次签到，五列用制表符分隔。系统另存 `line_no` 作为原始行号，从 1 开始，供审核和定位。

| 顺序 | 字段 | 含义与有效范围 |
|---|---|---|
| 1 | `user_id` | 用户标识，非负 64 位有符号整数范围，0 是有效 ID |
| 2 | `checked_at` | 带时区的签到日期时间，存储和查询均使用 UTC |
| 3 | `latitude` | 十进制度纬度，−90 至 90，含端点 |
| 4 | `longitude` | 十进制度经度，−180 至 180，含端点 |
| 5 | `location_id` | 地点标识，范围与用户标识相同；不同地点可能共用坐标 |

1. **校验。** 逐行检查字段数量、空白、ID、时间和坐标范围。非法行不入库，质量日志记录行号、原文和原因。四个字段相同而第五字段缺失时，按缺失字段处理。
2. **判定重复。** 先把时间转换为 UTC，将整数和经纬度规范化到相同数值表示，坐标用十进制精确比较。五个业务字段全相同才计为完全重复，保留最早出现的原始行。日志同时给出保留行和重复行。
3. **判定相近记录。** 同一用户在同地点同坐标、时间不同的记录分别保留。同一用户同一时刻、同一坐标却有不同地点 ID 时，所有不同的签到保留，并将对应原始行标为地点歧义。仅某一坐标值不同的有效记录也分别保留。坐标为 `(0, 0)` 时先标记，再依通用去重规则处理。
4. **控制内存。** 顺序数据只缓存当前用户的记录，单用户最多缓存 40,000 条。遇到用户逆序或缓存上限，系统会重新流式扫描，并用临时 SQLite 索引核对整批记录。源文件原样保留。

每次成功导入后，`results/batches/<批次>/summary.json` 保存数据文件摘要、计数、耗时和页面样例；`quality.jsonl` 保存全量质量事件，一行一个 JSON。每个类别页面最多展示 8 个样例。零坐标标记可与重复事件同时出现。完全重复数按额外出现的行计数，地点歧义按组计数。

## 双节点数据流与查询

```mermaid
flowchart LR
    input["Gowalla 五列签到文件"] --> clean["校验、规范化、去重"]
    clean --> quality["质量事件和原始行号"]
    clean --> shard["按用户 ID 取模"]
    shard -->|偶数| a["PostgreSQL A · 55433"]
    shard -->|奇数| b["PostgreSQL B · 55434"]
    a --> verify["独立计数与批次核对"]
    b --> verify
    verify --> publish["发布当前批次"]
    page["浏览器 · 8765"] --> query["按用户和日期查询"]
    publish --> query
    query -->|偶数用户| a
    query -->|奇数用户| b
```

清洗逻辑在 `cleaning/pipeline.py`，写入和查询共用 `storage/routing.py` 中的取模规则。同一个用户的所有记录只需访问一个节点。`storage/db.py` 在 macOS 通过私有 Unix socket、在 Windows 通过本机 TCP 与 SCRAM 认证操作两套作业实例，在每个节点用事务完成建表、批量 COPY、索引创建和统计信息更新。数据库约束检查用户奇偶与当前节点是否一致。课程中的两个虚拟节点在此对应两个分片，分别存储不同的签到记录。

`manage.py` 在两边数据均可用且计数一致后发布当前批次。网页只查询已发布的数据。`service/server.py` 提供页面和接口；查询按 UTC 日期筛选，开始和结束日期均包含当日。结果按时间从新到旧排列，同一时刻按原始行号排列，每页最多 25 条。

| 接口或页面 | 用途 |
|---|---|
| `/` · `/quality` · `/query` | 入库概况、质量检查、签到查询 |
| `GET /api/summary` | 查看当前批次、分片计数、清洗统计、示例用户 |
| `GET /api/query?uid=0&start=2010-10-01&end=2010-10-31&page=1` | 按用户查询；日期和页码可省略，返回节点、结果及是否有下一页 |
| `GET /api/health` | 检查网页进程是否响应；两边数据库记录数用 `verify` 核对 |

## 课堂演示顺序（约四分钟）

1. **入库概况，约 45 秒。** 说明每行签到的五个字段，指向首页两个节点的实际入库数量。指出数据按用户奇偶分开存储。
2. **质量检查，约 90 秒。** 先看越界纬度，再看完全重复的首行和后续行。切换到地点歧义，说明同用户、同时间、同坐标但地点 ID 不同时为何两条都要保留。零坐标单独计为质量提示。
3. **签到查询，约 75 秒。** 依次点击“节点 A”和“节点 B”的示例用户，查看命中节点和真实返回行。任选一条结果，将起止日期都设为该记录所在的 UTC 日期，再查一次，展示如何定位当天的签到。
4. **验收，约 30 秒。** 在终端运行 `python3 manage.py verify`，对照输出中的 A、B、总数和当前批次。如需展示完整异常清单，打开同一批次的 `quality.jsonl`。

## 测试与可复核计数

运行 `python3 -m unittest discover -s tests -v` 执行测试。清洗测试覆盖乱序、磁盘回退、零坐标、时区等价、精确小数、缺字段、地点歧义、溯源和空输入。全量课件数据须单独执行 `import` 和 `verify`。最近一次数据库实测见 [验收记录](results/验收记录.md) 和 [验收 JSON](results/verification.json)。

下表为针对课程原始压缩包独立扫描所得的**验收预期**。题面写 6,442,890 条，实际解压后读出 6,442,892 行，差异的具体来源无法从这份文件确定。系统以实读原始行数对账。

| 统计项 | 独立预期 |
|---|---:|
| 原始行 | 6,442,892 |
| 无效行 | 29 |
| 完全重复的额外行 | 601 |
| 有效入库 | 6,442,262 |
| 节点 A（偶数用户） | 3,261,723 |
| 节点 B（奇数用户） | 3,180,539 |
| 原始合法记录中坐标为零的行 | 135 |
| 地点歧义 | 1 组，涉及 2 条有效签到 |

两条验算式分别为 `6,442,892 = 29 + 601 + 6,442,262` 和 `6,442,262 = 3,261,723 + 3,180,539`。零坐标和地点歧义是可与其他分类重叠的质量标记，不能从入库总数中再减一次。

### 复跑完整验收

在两个作业节点已启动且教师数据已发布时，可以分别重跑以下检查。中断演练会创建小型临时批次，并核对正式数据仍可查询。

```bash
GOWALLA_TEST_DB=1 python3 -m unittest discover -s tests -v
python3 tests/check_interruption.py
python3 manage.py verify
```

可选浏览器回归脚本为 `tests/check_browser.cjs`。在能访问 Playwright 模块的 Node.js 环境和已安装 Chrome 的机器上，启动作业网页后执行 `node tests/check_browser.cjs`，即可刷新浏览器核验记录及截图。日常演示只需浏览器和运行中的作业服务。

源码压缩包包含本项目代码、测试、说明和验收材料。换电脑复现时，将老师下发的原始压缩包放回项目根目录，再执行首次搭建的四个命令。


## 地图演示

首页按经纬度 1° × 1° 网格分别在 A、B 节点执行聚合，合并同一格的数量。按格内签到次数加权，以标准差 1.15° 的高斯核平滑，对平滑结果取对数映射至色带。点击地图显示所选格中 A、B 的原始计数。网格面积随纬度变化，该图用于比较记录数。新批次自动使用新的统计缓存。

在质量检查页选“地点 ID 歧义”，点击“在签到地图上核对”。教师数据中的用户 557 在 2010-09-19 同一时刻、同一坐标有两条不同地点 ID。地图按当前页的精确坐标分组，橙色点标记同一时刻涉及多个地点 ID 的情形。选择点位可查看原始行和时间，点击表中原始行号可反向定位。翻页和日期筛选同时更新点位。页面保留签到的观测顺序，数据本身没有记录点与点之间的行走路径。

页面引入 [Shadcn Admin](https://github.com/satnaing/shadcn-admin) 的主题变量，使用其黑白侧栏和卡片布局。离线地图采用 [Leaflet 1.9.4](https://leafletjs.com/) 与 [Natural Earth](https://www.naturalearthdata.com/) 的全球行政区和城市数据。街道详图以弹窗中的 OpenStreetMap 链接单独打开。所用前端库的许可证随 service/vendor 提供。
