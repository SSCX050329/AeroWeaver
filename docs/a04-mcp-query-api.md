# A04 只读查询内核与 MCP 接口契约

本文件是 A04 阶段对接文档：给外部智能体、A09 数据汇总和 A03 回放使用。
实现位于 `backend/app/a04_query_service.py`，MCP 入口在 `backend/app/mcp_server.py` 的 `query_*` / `sim_get_status` 三个工具。

## 1. 工具清单

三个工具都只读，不写 raw，不下发指令，不调用 `fly_to` / `release` / `call_script`。

| MCP 工具 | 内核函数 | 用途 |
|---|---|---|
| `query_entity_state` | `query_entity_state` | 查单实体或分组的位姿、速度与出处 |
| `query_request_receipt` | `query_request_receipt` | 查一条指令的回执终态、历史与心跳 |
| `sim_get_status` | `sim_get_status` | 查当前在线仿真或离线 run 的运行状态 |

### 签名

```python
query_entity_state(
    run_id: str,
    entity_id: str | None = None,
    group_id: str | None = None,
    version: str = "latest",
    token: str = "",
) -> dict

query_request_receipt(
    run_id: str,
    request_id: str,
    include_heartbeat: bool = False,
    token: str = "",
) -> dict

sim_get_status(
    run_id: str | None = None,
    token: str = "",
) -> dict
```

`entity_id` 和 `group_id` 必须二选一；两个都传或都不传返回 `UNKNOWN_ENTITY`。
`run_id="live"`，或 `run_id` 等于当前运行 run_id 且 `version="latest"`，直接读在线实时态；其它情况读配置的 fixture/raw。
`sim_get_status` 的 `run_id` 为空时优先读当前在线仿真，给出 `run_id` 时读离线 fixture/raw；`run_id="live"` 或当前运行 run_id 也读在线态。

## 2. 四态返回与字段

固定四个 `code`，不要再新增错误码：

```text
OK
EMPTY_RESULT
UNKNOWN_ENTITY
UNAUTHORIZED
```

`ok` 是布尔值：`OK` / `EMPTY_RESULT` 为 true，后两个为 false。

### 2.1 实体查询成功

```json
{
  "ok": true,
  "code": "OK",
  "run_id": "20261217T062035.317336Z_eec0cea5",
  "version": "v1",
  "sim_time_s": 58.8,
  "units": { "alt": "m", "speed": "m/s", "angle": "deg" },
  "data": {
    "entity_id": "UAV_7",
    "group_id": "STRIKER",
    "lat_deg": 24.469966318763937,
    "lon_deg": 120.70000895167283,
    "alt_m": 5000.52338063251,
    "speed_mps": 205.78590289819425
  },
  "source_ref": { "file": "raw/telemetry.csv", "record_seq": 133 }
}
```

- 单实体时 `data` 是对象；分组查询时 `data` 是同一时刻的实体数组。
- `data` 每项固定包含 `entity_id/group_id/lat_deg/lon_deg/alt_m/speed_mps`。
- `units` 固定为 `{"alt":"m","speed":"m/s","angle":"deg"}`。
- `source_ref` 固定为 `{"file": "raw/telemetry.csv", "record_seq": <int>}`，不返回绝对路径。

### 2.1.1 `source_ref` 是什么

`source_ref` 是这次返回值的**出处**，不是计算值，也不是要打开的文件路径。

```json
{ "file": "raw/telemetry.csv", "record_seq": 133 }
```

- `file`：来自哪个原始文件（相对路径）；
- `record_seq`：录制器给这条原始消息分配的编号，**不是 CSV 文件行号**；
- 同一帧的所有实体共享同一个 `record_seq`，所以分组查询的 `source_ref` 指向该帧；
- 回执查询的 `source_ref` 指向最终状态那条 event，不是 `history` 的最后一条；
- 它用于审账和复现：看到响应后可以回到对应原始帧/事件确认数据来源；
- 它只证明“这条结果来自这里”，不改变查询结果，也不会泄露本机绝对路径；
- 在线实时态（`run_id="live"` 或当前运行 run_id + `version="latest"`）不返回 `source_ref`：读的是内存快照和实时事件，没有唯一 raw 记录可指；
- 离线 fixture/raw 的实体和回执查询都返回 `source_ref`；`sim_get_status` 离线也只返回 state，不返回 source。


- 实体 ID 用规范外部 ID：蓝方 `UAV_1`～`UAV_8`，红方 `R_G01/R_F01/R_C01/R_S01/R_S02`；`B_TRK1` 这类平台名会映射到规范实体。

### 2.2 合法空结果

```json
{
  "ok": true,
  "code": "EMPTY_RESULT",
  "run_id": "20261217T062035.317336Z_eec0cea5",
  "version": "v1",
  "data": [],
  "message": "分组 DESTROYED_RED 在版本 v1 下暂无记录"
}
```

合法空分组、版本存在但实体暂未出现在该帧、合法空成员，都返回 `EMPTY_RESULT`。
它和 `UNKNOWN_ENTITY` 严格区分：前者是“查得到但为空”，后者是“目标不存在/配置不存在”。

### 2.3 未知实体 / 未知请求 / 未知版本

```json
{
  "ok": false,
  "code": "UNKNOWN_ENTITY",
  "data": null,
  "message": "未找到实体 UAV_99"
}
```

查询不存在的实体、分组、请求、run、版本，以及非法参数组合，统一使用这个码。
不填假 0，不把未知版本悄悄回退到 `latest`。

### 2.4 未授权

```json
{
  "ok": false,
  "code": "UNAUTHORIZED",
  "data": null,
  "message": "Token 无效"
}
```

缺 Token 或 Token 不在白名单都返回此码，并记录 `[MCP][DENY]` 审计日志；日志里不包含 Token 原值。

### 2.5 回执查询成功

```json
{
  "ok": true,
  "code": "OK",
  "run_id": "20261217T062035.317336Z_eec0cea5",
  "request_id": "a168a3d3-7d3a-420f-880c-4ce3e3a995b7",
  "status": "APPLIED",
  "effective_sim_time_s": 61.7290099999971,
  "reason": "temporary_route_applied",
  "history": [
    { "seq": 0, "status": "RECEIVED", "sim_time_s": 61.7290099999971 },
    { "seq": 1, "status": "APPLIED", "sim_time_s": 61.7290099999971 }
  ],
  "source_ref": { "file": "raw/events.jsonl", "record_seq": 150 }
}
```

- 最终状态只取 `APPLIED`、`LEASE_EXPIRED`、`FAILED`；没有终态时才回退到 `RECEIVED`。
- 后面的 `RECEIVED` / `LEASE_RENEWED` 不会把已经生效的 `APPLIED` 降级。
- `history` 每一项固定含 `seq/status/sim_time_s`；默认过滤 `LEASE_RENEWED`，`include_heartbeat=true` 时保留。
- `effective_sim_time_s` 是最终状态的仿真生效时刻，不是墙钟时间。
- `source_ref` 指向最终状态所在的原始事件，不是 history 最后一条。

### 2.6 仿真状态成功

```json
{
  "ok": true,
  "code": "OK",
  "sim_time_s": 815.971109600121,
  "sim_rate": 4.0,
  "ended": false,
  "alive": false,
  "mission_id": "mission-1797488455218-52066a",
  "mission_phase": "complete",
  "mission_active": false
}
```

7 个字段固定为：

```text
sim_time_s, sim_rate, ended, alive,
mission_id, mission_phase, mission_active
```

- `alive` 是当前 AFSIM 状态流是否仍在线（最近 4 秒内仍有帧）。
- `mission_active` 是 `mission_id 非空 且 mission_phase 不在终态集合`，它与 `alive` 不是一回事。
- `sim_get_status` 不返回 `run_id`，以兼容 PR #2 的批处理代码。
- 字段原本缺失时返回 `null`；不会把墙钟时间或 0 当成仿真时间。

## 3. 数据源与版本

### 3.1 三种数据源

```text
模式① fixture JSON       →  pytest / 离线四态验收
模式② raw 目录           →  历史版本与回执溯源
模式③ 在线实时态          →  run_id=live 或 当前运行 run_id + version=latest
```

离线配置只能二选一：

```text
AEROWEAVER_A04_FIXTURE   →  fixture JSON 路径
AEROWEAVER_A04_RAW_ROOT  →  真实 raw 目录（可以是 round_XX/raw，也可以是包含多个 run 的父目录）
```

如果两个都配置，离线查询返回 `UNKNOWN_ENTITY` 并说明配置冲突。
在线实时态不依赖 `AEROWEAVER_A04_FIXTURE` / `AEROWEAVER_A04_RAW_ROOT`，只要有 AFSIM 适配器即可。

### 3.2 fixture 模式

fixture 文件：`tests/fixtures/a04_offline_sample.json`。

当前夹具包含：

- 2 个版本：`v1`（58.8s）、`v2`（450.0s）；默认固定这两个时间点；
- 5 个分组：`AR_GROUP`、`ISR_GROUP`、`STRIKER`、`RED_IADS`，以及合法空分组 `DESTROYED_RED`；
- 13 个实体（8 个蓝方、5 个红方）；
- 1 条含 `LEASE_RENEWED` 心跳和 `APPLIED` 终态的回执；
- 合法 Token `tok_ext_agent` 与无权 Token `tok_denied`（无权 Token 只在证书/测试数据中声明，不被服务接受）。

fixture 的 `tokens.valid` 决定有效 Token。

### 3.3 raw 模式

`RawSource` 支持：

- 直接指向某个 `round_XX/raw` 目录；
- 指向包含多个 run 的父目录，按 `run_id` 扫描 `manifest.json`；
- 读取 `telemetry.csv`、`events.jsonl`、`manifest.json`、`mission_state.jsonl`。

telemetry/events 按文件路径、修改时间、大小做内存缓存；文件变化后重建。
活跃录制会持续重写 manifest，A04 也会重新读取 manifest 并刷新新帧；闭集 run 可复用缓存。
缓存不写回 raw。

### 3.4 在线实时态

触发条件：

```text
run_id = "live"
或
run_id = 当前 AFSIM 录制 run_id 且 version = "latest"
```

此时：

- `query_entity_state` 从后端实时世界快照读取蓝方实体和红方节点；
- `query_request_receipt` 从 AFSIM 桥的实时 control result 事件读取；
- `sim_get_status` 读取实时仿真状态；
- 返回 `version="latest"`，不返回 `source_ref`；
- live 只支持最新态；历史 `v1/v2` 仍走 raw，不能从 live 取历史版本。

当前运行 run_id 由 AFSIM 录制器提供；没有开启录制时只能显式使用 `run_id="live"`。

### 3.5 版本键

fixture：

- `latest`：已提交版本中 `sim_time_s` 最大者；
- `v1`、`v2`：直接查对应的固定时间点；
- `t=58.8`：查版本时间最近的版本；
- `450` / `450s`：同样按最近时间查（`version` 也接受数字时间）。

返回的 `version` 字段回显调用方传入的版本键；实际命中的时刻看 `sim_time_s`。

raw：

- `latest`：已提交帧中 `sim_time_s` 最大者；
- `t=58.8`、裸数字 `450`、`450s`：最近的完整帧，距离相同取较早帧；
- `v1` / `v2`：优先读 raw 自带的版本表（`manifest.versions` 或 `versions.json`）；
- raw 没有版本表时，使用固定锚点 `v1=58.8s`、`v2=450.0s`；
- 其它没有版本表的 `vN` 按完整帧升序取第 N 帧，建议需要稳定版本时显式提供版本表。

## 4. Token 配置

服务端：

```powershell
$env:AEROWEAVER_A04_TOKENS = "tok_ext_agent,tok_a09"
```

客户端（`batch_runner.py` / `live_monitor.py` / 外部脚本）：

```powershell
$env:AEROWEAVER_A04_TOKEN = "tok_ext_agent"
```

`scripts/experiments/batch_runner_mcp.py::call_tool` 会为 `query_*` / `sim_get_status` 自动补上 `AEROWEAVER_A04_TOKEN`（显式传 `token` 时以调用方为准）。旧脚本没有写 Token 调用参数，因此迁移时只需在运行环境里配置客户端 Token。

fixture 模式使用 fixture 里的 `tokens.valid`，不读取服务端的 `AEROWEAVER_A04_TOKENS`。

## 5. MCP 调用示例

```python
result = await session.call_tool(
    "query_entity_state",
    {
        "run_id": "20261217T062035.317336Z_eec0cea5",
        "entity_id": "UAV_7",
        "version": "v1",
        "token": "tok_ext_agent",
    },
)
```

```python
result = await session.call_tool(
    "query_entity_state",
    {
        "run_id": "20261217T062035.317336Z_eec0cea5",
        "group_id": "RED_IADS",
        "version": "latest",
        "token": "tok_ext_agent",
    },
)
```

```python
result = await session.call_tool(
    "query_request_receipt",
    {
        "run_id": "20261217T062035.317336Z_eec0cea5",
        "request_id": "a168a3d3-7d3a-420f-880c-4ce3e3a995b7",
        "include_heartbeat": False,
        "token": "tok_ext_agent",
    },
)
```

```python
result = await session.call_tool(
    "sim_get_status",
    {
        "run_id": "20261217T062035.317336Z_eec0cea5",
        "token": "tok_ext_agent",
    },
)
```

## 6. A09 直接调用

MCP 层只做参数转发；A09 可以直接 import 内核，避免重复实现：

```python
from app.a04_query_service import query_entity_state, query_request_receipt, sim_get_status

state = query_entity_state(run_id, entity_id="UAV_7", version="v1", token=token)
receipt = query_request_receipt(run_id, request_id, token=token)
sim = sim_get_status(run_id, token=token)
```

如果要指定 fixture/raw 路径，实例化 `A04QueryService`：

```python
from app.a04_query_service import A04QueryService

service = A04QueryService(fixture_path="tests/fixtures/a04_offline_sample.json")
result = service.query_entity_state("...", entity_id="UAV_7", token="tok_ext_agent")
```

## 7. 验收

在仓库根目录执行：

```powershell
python -m pytest -q
```

只看 A04：

```powershell
python -m pytest tests/test_a04_mcp_query.py -q
```

只看 A04 MCP 三工具的内存验收（不启动后端、不连 AFSIM）：

```powershell
python scripts/experiments/verify_a04_tools.py
```

加 `--json` 会打印每次调用的完整 JSON：

```powershell
python scripts/experiments/verify_a04_tools.py --json
```

建议的本地真 raw 检查：

```powershell
$env:AEROWEAVER_A04_RAW_ROOT = "results/batch_runs"
$env:AEROWEAVER_A04_TOKENS = "tok_ext_agent"
$env:AEROWEAVER_A04_TOKEN = "tok_ext_agent"
python -c "from app.a04_query_service import query_entity_state; print(query_entity_state('20261217T062035.317336Z_eec0cea5', entity_id='UAV_7', version='v1', token='tok_ext_agent'))"
```

真实 run 的 `run_id` 不要写进代码或测试；测试中通过临时目录或环境变量指定。

## 8. 边界与安全

- 只读：不写 raw，不修改任务，不调用飞控通道。
- 不暴露 `fly_to` / `release` / `call_script`。
- 不返回绝对路径；`source_ref.file` 固定为 `raw/telemetry.csv` 或 `raw/events.jsonl`。
- Token 不进响应、不进日志；拒绝时只记 `[MCP][DENY]` 与原因类别。
- 缺失字段返回 `null`，不编造 0；未知版本不静默回退；未知实体和空结果严格区分。

## 9. 角色扮演验证（commander / UAV_LLM）

用于自己扮演指挥官与 `UAV_1`～`UAV_8`，通过 MCP 发起 `list` / `call`。
脚本只读，不启动 AFSIM。

### 9.1 同时使用 raw + fixture（不启动仿真）

fixture 在角色扮演客户端进程内提供；raw 由轻量 MCP 查询服务提供。
先开一个终端运行 raw 查询服务：

```powershell
cd D:\mcp_project\AeroWeaver
D:\conda\envs\afsim_aeroweaver\python.exe scripts\experiments\serve_a04_mcp.py `
  --raw-root results\batch_runs --tokens tok_ext_agent --port 5011
```

再开一个终端运行角色扮演客户端：

```powershell
cd D:\mcp_project\AeroWeaver
$env:AEROWEAVER_A04_TOKEN = "tok_ext_agent"
D:\conda\envs\afsim_aeroweaver\python.exe scripts\experiments\a04_roleplay_client.py `
  --raw-url http://127.0.0.1:5011/mcp/
```

启动后默认 `source=raw`；输入 `source fixture` 切换到夹具，输入 `list all` 可同时看
两个数据源的工具清单。夹具数据来自之前的
`batch_20261217T062028Z_e29725/round_01/raw`。

### 9.2 真实 AFSIM / 录制中的 raw

先设置后端环境，再用现有脚本启动带录制的仿真：

```powershell
$env:AEROWEAVER_A04_RAW_ROOT = "results"
$env:AEROWEAVER_A04_TOKENS = "tok_ext_agent"
$env:AEROWEAVER_A04_TOKEN = "tok_ext_agent"
powershell -NoProfile -ExecutionPolicy Bypass -File "start-ui-v2.ps1" -Record -FastDebug
```

录制目录通常是 `results\afsim_runs\<run_id>`。另开一个终端连接正式后端：

```powershell
$env:AEROWEAVER_A04_TOKEN = "tok_ext_agent"
D:\conda\envs\afsim_aeroweaver\python.exe scripts\experiments\a04_roleplay_client.py `
  --raw-url http://127.0.0.1:5001/mcp/
```

实时录制期间，manifest 会被刷新，A04 会重新读取新帧；`query_entity_state` /
`query_request_receipt` 仍需传入对应的 `run_id`。可以先在客户端里：

```text
run <当前 run_id>
source raw
status
UAV_7
RED_IADS 450
<request UUID> hb
```

当前录制 run_id 可从目录名查看：

```powershell
Get-ChildItem results\afsim_runs -Directory |
  Sort-Object LastWriteTime -Descending |
  Select-Object -First 1 -ExpandProperty Name
```

### 9.3 客户端命令

```text
role commander        # 切换角色，也可是任意 uav_<编号>
roles
source fixture        # 切换数据源：fixture / raw
list                  # 当前数据源工具清单
list all              # 两个数据源都列
call <tool> [json]    # 通用 MCP 调用
UAV_7                 # 自动当实体，默认 latest
UAV_7 v2              # 指定版本；默认固定 v1/v2
UAV_7 58.8            # 最近时间帧
RED_IADS              # 自动当分组，返回该版本所有有数据成员
RED_IADS 450          # 分组 + 最近时间帧
<request UUID>        # 自动当回执
<request UUID> hb     # 回执并保留心跳
status                # raw 下无 run_id 时看当前在线仿真
run <run_id>          # 设置实体/回执查询使用的 run_id
state
quit
```

不再使用 `entity` / `group` / `receipt` 前缀；直接输入对象名即可。
分组查询的成员数量以该版本数据中实际存在的节点为准，不写死节点数，也不为
已经消失、没有 telemetry 行的节点编造位置。fixture 的 v1/v2 提供 13 个节点，
raw 则由真实帧决定。

`role` 只是角色扮演标签，不提供额外权限；三工具按 Token 鉴权，不按角色分权。
命令说明、四态样例和现场排查见本文件前面章节。
