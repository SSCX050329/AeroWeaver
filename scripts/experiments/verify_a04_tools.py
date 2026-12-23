"""A04 三个 MCP 工具的本地内存验收脚本（fixture 模式，不启动后端/不连 AFSIM）。

用法：
    python scripts/experiments/verify_a04_tools.py
    python scripts/experiments/verify_a04_tools.py --json

脚本会真实经过 FastMCP 工具注册和 MCP 内存客户端，检查：
  * 3 个工具已注册；
  * 单实体 v1/v2、分组、合法空分组；
  * 未知实体、回执心跳开关、未授权；
  * 离线仿真状态 7 字段。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

DEFAULT_FIXTURE = ROOT / "tests" / "fixtures" / "a04_offline_sample.json"


def _result_payload(result: Any) -> dict[str, Any]:
    if getattr(result, "isError", False):
        text = "\n".join(str(getattr(block, "text", "")) for block in result.content)
        raise AssertionError(f"MCP 工具返回 isError: {text}")
    text = "\n".join(str(getattr(block, "text", "")) for block in result.content)
    try:
        payload = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise AssertionError(f"MCP 工具返回内容不是 JSON: {text!r}") from exc
    if not isinstance(payload, dict):
        raise AssertionError(f"MCP 工具返回的不是对象: {payload!r}")
    return payload


def _check(name: str, condition: bool, detail: str) -> None:
    if not condition:
        raise AssertionError(f"{name}: {detail}")
    print(f"[PASS] {name}: {detail}")


async def _verify(fixture: Path, token_override: str | None, dump_json: bool) -> None:
    fixture_data = json.loads(fixture.read_text(encoding="utf-8"))
    runs = fixture_data.get("runs") or {}
    run_id = next(iter(runs))
    run = runs[run_id]
    request_id = next(iter(run.get("requests") or {}))
    token = token_override or next(iter((fixture_data.get("tokens") or {}).get("valid") or []))
    invalid_token = next(iter((fixture_data.get("tokens") or {}).get("invalid") or [""]))

    # 环境变量必须在调用内核前设置；get_query_service 是懒加载。
    os.environ["AEROWEAVER_A04_FIXTURE"] = str(fixture)
    os.environ.pop("AEROWEAVER_A04_RAW_ROOT", None)

    from mcp.shared.memory import create_connected_server_and_client_session

    from app import mcp_server

    logging.getLogger("mcp").setLevel(logging.WARNING)

    async with create_connected_server_and_client_session(mcp_server.mcp._mcp_server) as client:
        listing = await client.list_tools()
        names = {tool.name for tool in listing.tools}
        _check(
            "tools registered",
            {"query_entity_state", "query_request_receipt", "sim_get_status"} <= names,
            ", ".join(sorted(name for name in names if name in {
                "query_entity_state", "query_request_receipt", "sim_get_status",
            })),
        )

        async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            payload = _result_payload(await client.call_tool(name, arguments))
            if dump_json:
                print(f"  {name} → {json.dumps(payload, ensure_ascii=False)}")
            return payload

        v1 = await call("query_entity_state", {
            "run_id": run_id, "entity_id": "UAV_7", "version": "v1", "token": token,
        })
        _check(
            "entity v1",
            v1.get("ok") is True and v1.get("code") == "OK" and v1.get("sim_time_s") == 58.8
            and v1.get("units", {}).get("alt") == "m"
            and v1.get("source_ref", {}).get("record_seq") == 133,
            f"code={v1.get('code')} sim_time_s={v1.get('sim_time_s')} source_ref={v1.get('source_ref')}",
        )

        v2 = await call("query_entity_state", {
            "run_id": run_id, "entity_id": "UAV_7", "version": "v2", "token": token,
        })
        _check(
            "entity v2",
            v2.get("ok") is True and v2.get("code") == "OK" and v2.get("sim_time_s") == 450.0
            and v2.get("source_ref", {}).get("record_seq") == 4945
            and v2.get("data", {}).get("lat_deg") != v1.get("data", {}).get("lat_deg"),
            f"code={v2.get('code')} sim_time_s={v2.get('sim_time_s')} source_ref={v2.get('source_ref')}",
        )

        group = await call("query_entity_state", {
            "run_id": run_id, "group_id": "RED_IADS", "version": "latest", "token": token,
        })
        _check(
            "group query",
            group.get("code") == "OK" and len(group.get("data") or []) == 5
            and all(item.get("group_id") == "RED_IADS" for item in group.get("data") or []),
            f"code={group.get('code')} count={len(group.get('data') or [])}",
        )

        empty = await call("query_entity_state", {
            "run_id": run_id, "group_id": "DESTROYED_RED", "version": "v1", "token": token,
        })
        _check(
            "empty group",
            empty.get("ok") is True and empty.get("code") == "EMPTY_RESULT" and empty.get("data") == [],
            f"code={empty.get('code')} data={empty.get('data')}",
        )

        unknown = await call("query_entity_state", {
            "run_id": run_id, "entity_id": "UAV_99", "version": "v1", "token": token,
        })
        _check(
            "unknown entity",
            unknown.get("ok") is False and unknown.get("code") == "UNKNOWN_ENTITY"
            and unknown.get("data") is None,
            f"code={unknown.get('code')}",
        )

        receipt = await call("query_request_receipt", {
            "run_id": run_id, "request_id": request_id, "include_heartbeat": False, "token": token,
        })
        _check(
            "receipt final",
            receipt.get("code") == "OK" and receipt.get("status") == "APPLIED"
            and all(item.get("status") != "LEASE_RENEWED" for item in receipt.get("history") or []),
            f"status={receipt.get('status')} history_len={len(receipt.get('history') or [])}",
        )

        receipt_hb = await call("query_request_receipt", {
            "run_id": run_id, "request_id": request_id, "include_heartbeat": True, "token": token,
        })
        _check(
            "heartbeat toggle",
            any(item.get("status") == "LEASE_RENEWED" for item in receipt_hb.get("history") or [])
            and len(receipt_hb.get("history") or []) > len(receipt.get("history") or []),
            f"history_len={len(receipt_hb.get('history') or [])}",
        )

        sim = await call("sim_get_status", {"run_id": run_id, "token": token})
        expected_sim_fields = {
            "sim_time_s", "sim_rate", "ended", "alive",
            "mission_id", "mission_phase", "mission_active",
        }
        _check(
            "offline sim status",
            sim.get("code") == "OK" and expected_sim_fields <= set(sim)
            and sim.get("mission_id") == "fixture-mission-a04",
            f"sim_time_s={sim.get('sim_time_s')} phase={sim.get('mission_phase')} active={sim.get('mission_active')}",
        )

        denied = await call("query_entity_state", {
            "run_id": run_id, "entity_id": "UAV_7", "version": "v1", "token": invalid_token,
        })
        _check(
            "token denied",
            denied.get("ok") is False and denied.get("code") == "UNAUTHORIZED",
            f"code={denied.get('code')}",
        )


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="A04 三个 MCP 工具的内存验收")
    parser.add_argument("--fixture", default=str(DEFAULT_FIXTURE), help="fixture JSON 路径")
    parser.add_argument("--token", default=None, help="覆盖 fixture 里的合法 Token")
    parser.add_argument("--json", action="store_true", help="额外打印每次调用的完整 JSON")
    args = parser.parse_args()
    fixture = Path(args.fixture)
    if not fixture.is_absolute():
        fixture = (ROOT / fixture).resolve()
    try:
        asyncio.run(_verify(fixture, args.token, args.json))
    except AssertionError as exc:
        print(f"[FAIL] {exc}")
        return 1
    print("\nALL A04 MCP CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
