# A04 PowerShell 验证 Runbook（含所有输入）

仓库根目录：`D:\mcp_project\AeroWeaver`
Python：`D:\conda\envs\afsim_aeroweaver\python.exe`

A04 三个工具：

```text
query_entity_state    查实体/分组
query_request_receipt 查指令回执
sim_get_status        查仿真状态
```

## 0. 先记住这些环境变量

```powershell
# 后端 raw 数据根目录
$env:AEROWEAVER_A04_RAW_ROOT = "results\batch_runs"

# 后端 Token 白名单（逗号分隔）
$env:AEROWEAVER_A04_TOKENS = "tok_ext_agent"

# MCP 客户端 Token
$env:AEROWEAVER_A04_TOKEN = "tok_ext_agent"
```

同一次后端启动时，`AEROWEAVER_A04_FIXTURE` 和 `AEROWEAVER_A04_RAW_ROOT`
只能配置一个。切换前先清理：

```powershell
Remove-Item Env:AEROWEAVER_A04_FIXTURE -ErrorAction SilentlyContinue
Remove-Item Env:AEROWEAVER_A04_RAW_ROOT -ErrorAction SilentlyContinue
```

## 1. 只验证 fixture（最快，不启动任何服务）

```powershell
cd D:\mcp_project\AeroWeaver
D:\conda\envs\afsim_aeroweaver\python.exe scripts\experiments\a04_roleplay_client.py --fixture-only
```

fixture 位于 `tests/fixtures/a04_offline_sample.json`，当前包含：

```text
v1 = 58.8s
v2 = 450.0s
13 个节点
分组：AR_GROUP / ISR_GROUP / STRIKER / RED_IADS / DESTROYED_RED
```

### 1.1 fixture 输入示例

进入 `[commander|fixture]>` 后直接输入：

```text
list all
UAV_7
UAV_7 v1
UAV_7 v2
UAV_7 450
RED_IADS
RED_IADS 450
DESTROYED_RED v1
UAV_99
a168a3d3-7d3a-420f-880c-4ce3e3a995b7
a168a3d3-7d3a-420f-880c-4ce3e3a995b7 hb
status
role uav_7
UAV_7 v1
role uav_12
UAV_12
quit
```

预期重点：

```text
UAV_7 v1       → OK，sim_time_s=58.8，source_ref.record_seq=133
UAV_7 v2       → OK，sim_time_s=450.0
UAV_7 450      → OK，version=t=450，sim_time_s=450.0
RED_IADS       → OK，返回该版本 5 个有数据成员
DESTROYED_RED  → EMPTY_RESULT，data=[]
UAV_99         → UNKNOWN_ENTITY
UUID           → 回执 OK，status=APPLIED
UUID hb        → history 多出 LEASE_RENEWED
status         → 离线仿真状态 7 字段
```

## 2. 同时验证 raw + fixture（不启动 AFSIM）

### 终端 1：启动 raw MCP 查询服务

```powershell
cd D:\mcp_project\AeroWeaver
D:\conda\envs\afsim_aeroweaver\python.exe scripts\experiments\serve_a04_mcp.py `
  --raw-root results\batch_runs `
  --tokens tok_ext_agent `
  --port 5011
```

这个服务只提供 MCP 查询，不启动 AFSIM、前端、LLM 或适配器。

### 终端 2：启动角色扮演客户端

```powershell
cd D:\mcp_project\AeroWeaver
$env:AEROWEAVER_A04_TOKEN = "tok_ext_agent"
D:\conda\envs\afsim_aeroweaver\python.exe scripts\experiments\a04_roleplay_client.py `
  --raw-url http://127.0.0.1:5011/mcp/
```

启动后默认 `source=raw`，fixture 在客户端进程内同时可用。

### 2.1 raw + fixture 输入示例

```text
list all
source raw
UAV_7 v1
UAV_7 v2
UAV_7 450
RED_IADS
RED_IADS 450
source fixture
UAV_7 v1
UAV_7 450
RED_IADS
source raw
a168a3d3-7d3a-420f-880c-4ce3e3a995b7
a168a3d3-7d3a-420f-880c-4ce3e3a995b7 hb
status
```

两者区别：

```text
raw v1     → sim_time_s=58.7711096000046
fixture v1 → sim_time_s=58.8

raw v2     → sim_time_s=449.971109600038
fixture v2 → sim_time_s=450.0


```

raw 的版本锚点在没有 `versions` 映射时是：

```text
v1=58.8s，v2=450.0s
```

其它 `vN` 或裸数字时间按最近完整帧查找；有 `versions.json` /
`manifest.versions` 时优先使用显式版本表。

## 3. 真实 AFSIM 实时录制

### 终端 1：启动仿真与后端

```powershell
cd D:\mcp_project\AeroWeaver
Remove-Item Env:AEROWEAVER_A04_FIXTURE -ErrorAction SilentlyContinue
$env:AEROWEAVER_A04_RAW_ROOT = "results"
$env:AEROWEAVER_A04_TOKENS = "tok_ext_agent"
$env:AEROWEAVER_A04_TOKEN = "tok_ext_agent"
powershell -NoProfile -ExecutionPolicy Bypass -File "start-ui-v2.ps1" -Record -FastDebug
```

### 终端 2：连接角色扮演客户端

```powershell
cd D:\mcp_project\AeroWeaver
$env:AEROWEAVER_A04_TOKEN = "tok_ext_agent"
D:\conda\envs\afsim_aeroweaver\python.exe scripts\experiments\a04_roleplay_client.py `
  --raw-url http://127.0.0.1:5001/mcp/
```

### 3.1 查当前录制 run_id

```powershell
Get-ChildItem results\afsim_runs -Directory |
  Sort-Object LastWriteTime -Descending |
  Select-Object -First 1 -ExpandProperty Name
```

客户端里设置：

```text
run <当前 run_id>
source raw
```

### 3.2 实时输入示例

```text
list all
status
UAV_7
UAV_7 58.8
UAV_7 450
UAV_7 v2
RED_IADS
RED_IADS 450
a168a3d3-7d3a-420f-880c-4ce3e3a995b7
a168a3d3-7d3a-420f-880c-4ce3e3a995b7 hb
role uav_7
UAV_7 v1
```

注意：

- `status` 不传 `run_id` 时查当前在线状态；
- `status <run_id>` 或 `status run` 查离线 raw 状态；
- `UAV_7` / `RED_IADS` / 回执在 raw 下需要当前 `run_id`；
- 活跃录制的新帧会刷新 manifest，查询会重新读取，不返回旧帧；
- 在线 `status` 不带 `source_ref`，真实 raw/fixture 的实体与回执带 `source_ref`。

## 4. 各种输入与含义

| 输入 | 实际动作 | 说明 |
|---|---|---|
| `list` | 列出当前数据源工具 | 当前 source |
| `list all` | 列出 fixture + raw 工具 | 两边都要有 MCP |
| `source raw` | 切到 raw | 需要 raw 服务 |
| `source fixture` | 切到 fixture | 客户端内置 |
| `UAV_7` | query_entity_state, entity_id, latest | 自动实体 |
| `UAV_7 v1` | 指定版本 v1 | 默认固定 v1/v2 |
| `UAV_7 450` | `t=450` 最近帧 | 也可以写 `450s` |
| `RED_IADS` | query_entity_state, group_id, latest | 自动分组 |
| `RED_IADS 450` | 分组最近时间帧 | 返回该版本实际存在的组员 |
| `DESTROYED_RED v1` | 合法空分组 | 返回 `EMPTY_RESULT` |
| `UAV_99` | 未知实体 | 返回 `UNKNOWN_ENTITY` |
| `<UUID>` | query_request_receipt | 自动当回执编号 |
| `<UUID> hb` | 回执 + 心跳 | 保留 `LEASE_RENEWED` |
| `status` | sim_get_status | raw 无 run_id = 当前在线 |
| `status run` | sim_get_status 传当前 run_id | 离线 raw |
| `status <run_id>` | sim_get_status 指定 run | |
| `run <run_id>` | 设置当前 run | 后续实体/回执使用它 |
| `role uav_7` | 只改客户端角色标签 | 不改变 Token 权限 |
| `role commander` | 切回指挥官标签 | |
| `state` | 查看当前会话状态 | Token 会脱敏 |

## 5. 直接看 MCP 入参（不经角色扮演输入）

| 操作 | MCP 工具 | 入参 |
|---|---|---|
| 查实体 v1 | `query_entity_state` | `{"run_id":"...","entity_id":"UAV_7","version":"v1","token":"tok_ext_agent"}` |
| 查实体时间 | `query_entity_state` | `{"run_id":"...","entity_id":"UAV_7","version":"t=450","token":"tok_ext_agent"}` |
| 查分组 | `query_entity_state` | `{"run_id":"...","group_id":"RED_IADS","version":"latest","token":"tok_ext_agent"}` |
| 查空分组 | `query_entity_state` | `{"run_id":"...","group_id":"DESTROYED_RED","version":"v1","token":"tok_ext_agent"}` |
| 查未知实体 | `query_entity_state` | `{"run_id":"...","entity_id":"UAV_99","version":"v1","token":"tok_ext_agent"}` |
| 查回执 | `query_request_receipt` | `{"run_id":"...","request_id":"<UUID>","include_heartbeat":false,"token":"tok_ext_agent"}` |
| 查回执 + 心跳 | `query_request_receipt` | 同上，`include_heartbeat:true` |
| 在线状态 | `sim_get_status` | `{"token":"tok_ext_agent"}` |
| 离线状态 | `sim_get_status` | `{"run_id":"...","token":"tok_ext_agent"}` |

客户端里的 `call` 也能直接发上述调用：

```text
call query_entity_state {"run_id":"20261217T062035.317336Z_eec0cea5","entity_id":"UAV_7","version":"v1","token":"tok_ext_agent"}
```

测试无权 Token（故意带错）：

```text
call query_entity_state {"run_id":"20261217T062035.317336Z_eec0cea5","entity_id":"UAV_7","token":"tok_denied"}
```

## 6. 自动验收与测试

```powershell
cd D:\mcp_project\AeroWeaver

# A04 专项
D:\conda\envs\afsim_aeroweaver\python.exe -m pytest tests/test_a04_mcp_query.py -v

# 全量
D:\conda\envs\afsim_aeroweaver\python.exe -m pytest -q

# 三工具 MCP 内存验收
D:\conda\envs\afsim_aeroweaver\python.exe scripts\experiments\verify_a04_tools.py
```

## 7. 停止

- 角色扮演客户端：输入 `quit`
- 轻量 raw MCP 服务：终端 1 按 `Ctrl+C`
- 真实 UI/后端：运行

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "stop-ui-v2.ps1"
```

## 8. `source_ref` 再次说明

```json
{ "file": "raw/telemetry.csv", "record_seq": 133 }
```

它是**原始出处**，不是结果值，也不是 CSV 行号。同一帧的实体共享同一个
`record_seq`。回执的 `source_ref` 指向最终状态事件。在线 `sim_get_status`
没有唯一 raw 记录，因此不返回 `source_ref`。
