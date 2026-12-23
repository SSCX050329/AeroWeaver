"""A04 角色扮演 MCP 客户端。

用途：
  * fixture 通道：在脚本进程内启动一个 MCP Server，读 tests/fixtures 夹具；
  * raw 通道：连接正在运行的 AeroWeaver 后端 /mcp，查真实 raw / 在线仿真；
  * 交互式扮演 commander 与 UAV_1~UAV_8，执行 list / call。

连接 raw 前请先启动后端，并设置：
    AEROWEAVER_A04_RAW_ROOT  后端可读到的 raw 根目录
    AEROWEAVER_A04_TOKENS    后端接受的 Token（逗号分隔）
    AEROWEAVER_A04_TOKEN     本客户端给 raw 通道使用的 Token

注意：
  * fixture 通道的 Token 来自 fixture 的 tokens.valid；
  * raw 通道的 token 不能绕过服务端白名单；
  * 本脚本只读，不启动 AFSIM，也不发送任何控制命令。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
for path in (ROOT / "backend", SCRIPTS):
    text = str(path)
    if text not in sys.path:
        sys.path.insert(0, text)

DEFAULT_FIXTURE = ROOT / "tests" / "fixtures" / "a04_offline_sample.json"
DEFAULT_RAW_URL = "http://127.0.0.1:5001/mcp/"
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
HEARTBEAT_FLAGS = {"hb", "--heartbeat", "true", "1"}


def _mask_token(token: str) -> str:
    if not token:
        return "(empty)"
    if len(token) <= 4:
        return "***"
    return token[:2] + "***" + token[-2:]


class Roleplay:
    def __init__(
        self,
        sessions: dict[str, Any],
        *,
        fixture_path: Path,
        raw_url: str | None,
        fixture_data: dict[str, Any],
        raw_token: str,
        role: str,
        source: str,
        run_id: str,
        request_id: str,
    ) -> None:
        self.sessions = sessions
        self.fixture_path = fixture_path
        self.raw_url = raw_url
        self.role = role
        self.source = source
        self.run_id = run_id
        self.request_id = request_id
        self.fixture_token = next(
            iter((fixture_data.get("tokens") or {}).get("valid") or []),
            "",
        )
        self.raw_token = raw_token or self.fixture_token
        self.tokens = {"fixture": self.fixture_token, "raw": self.raw_token}

    async def _names(self, source: str) -> list[str]:
        listing = await self.sessions[source].list_tools()
        return [str(tool.name) for tool in list(getattr(listing, "tools", None) or [])]

    async def show_tools(self, source: str) -> None:
        names = await self._names(source)
        print(f"[{source}] {len(names)} tools:")
        print("  " + ", ".join(sorted(names)))

    async def call(self, source: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        from batch_runner_mcp import A04_TOOLS, McpToolError, tool_payload

        args = dict(arguments)
        if name in A04_TOOLS and "token" not in args:
            args["token"] = self.tokens[source]
        session = self.sessions[source]
        try:
            result = await session.call_tool(name, args)
            return tool_payload(result)
        except McpToolError as exc:
            raise RuntimeError(f"{source} MCP 工具错误: {exc}") from exc

    @staticmethod
    def _is_role(role: str) -> bool:
        return role == "commander" or re.fullmatch(r"uav_\d+", role) is not None

    def _role_suggestions(self) -> tuple[str, ...]:
        if self.role == "commander":
            return (
                "RED_IADS",
                "RED_IADS 450",
                self.request_id,
                "status",
            )
        match = re.fullmatch(r"uav_(\d+)", self.role)
        if match:
            return (
                f"UAV_{match.group(1)}",
                f"UAV_{match.group(1)} 450",
                "status",
            )
        return ("status",)

    def show_role(self) -> None:
        print(f"当前角色: {self.role}")
        print("可用角色: commander、任意 uav_<编号>（如 uav_1、uav_7、uav_12）")
        print("说明: role 只是角色扮演标签；实际访问权由 Token 控制，三工具本身不按角色分权。")
        for line in self._role_suggestions():
            print(f"  示例: {line}")

    @staticmethod
    def _normalise_version(text: str | None) -> str:
        """支持 latest、v2、450、450s、t=450 和自定义版本名。"""
        value = str(text or "").strip()
        if not value:
            return "latest"
        low = value.lower()
        if low == "latest":
            return "latest"
        if re.fullmatch(r"v\d+", low):
            return low
        if low.startswith("t="):
            return value
        candidate = value[:-1] if low.endswith("s") else value
        try:
            float(candidate)
        except ValueError:
            return value
        return f"t={candidate}"

    async def _query_target(self, target: str, argument: str | None) -> None:
        if UUID_RE.fullmatch(target):
            if argument is not None and argument.lower() not in HEARTBEAT_FLAGS:
                print(f"回执查询不使用版本参数；可用 <UUID> hb 保留心跳。收到: {target} {argument}")
                return
            heartbeat = argument is not None and argument.lower() in HEARTBEAT_FLAGS
            args = {"run_id": self.run_id, "request_id": target, "include_heartbeat": heartbeat}
            try:
                result = await self.call(self.source, "query_request_receipt", args)
                print(json.dumps(result, ensure_ascii=False, indent=2))
            except Exception as exc:  # noqa: BLE001
                print(f"调用失败: {exc}")
            return

        version = self._normalise_version(argument)
        entity_args = {"run_id": self.run_id, "entity_id": target, "version": version}
        try:
            result = await self.call(self.source, "query_entity_state", entity_args)
            if result.get("code") == "UNKNOWN_ENTITY":
                # 不维护固定分组表：实体查不到时，把同一个名字当分组再试一次。
                group_args = {"run_id": self.run_id, "group_id": target, "version": version}
                group_result = await self.call(self.source, "query_entity_state", group_args)
                if group_result.get("code") == "UNKNOWN_ENTITY":
                    group_result = dict(group_result)
                    group_result["message"] = (
                        f"未找到实体/分组 {target}，或版本/时间 {version} 不存在："
                        f"{group_result.get('message', '')}"
                    )
                result = group_result
            print(json.dumps(result, ensure_ascii=False, indent=2))
        except Exception as exc:  # noqa: BLE001
            print(f"调用失败: {exc}")

    async def handle(self, line: str) -> bool:
        line = line.strip()
        if not line:
            return True
        parts = line.split()
        command = parts[0].lower()
        if command in {"quit", "exit", "q"}:
            return False
        if command == "help":
            print(
                "命令:\n"
                "  role [commander|uav_<编号>]     切换/查看角色\n"
                "  roles                           查看角色规则\n"
                "  source [fixture|raw]            切换/查看数据源\n"
                "  list [fixture|raw|all]          列出可用 MCP 工具\n"
                "  call <tool> [json]              调用当前数据源的工具\n"
                "  <entity或分组> [版本|时间]      直接查询，自动判断实体/分组\n"
                "  <UUID> [hb]                     直接查回执；hb 保留心跳\n"
                "  status [run_id|run]             仿真状态；raw 无 run_id 为当前在线\n"
                "  run [run_id]                    查看/设置当前 run_id\n"
                "  state                           查看当前会话状态\n"
                "  quit\n"
                "查询示例:\n"
                "  UAV_7                UAV_7 latest\n"
                "  UAV_7 v2             UAV_7 指定版本号\n"
                "  UAV_7 58.8           UAV_7 最近时间帧\n"
                "  RED_IADS             整组 latest\n"
                "  RED_IADS 450         整组最近时间帧\n"
                "  <request UUID>       receipt latest\n"
                "  <request UUID> hb    receipt 保留心跳"
            )
            return True
        if command == "roles":
            print("commander、任意 uav_<编号>（如 uav_1、uav_7、uav_12）")
            return True
        if command == "role":
            if len(parts) >= 2:
                role_name = parts[1].lower().replace("-", "_")
                if not self._is_role(role_name):
                    print(f"未知角色: {parts[1]}；可用 commander 或 uav_<编号>")
                    return True
                self.role = role_name
            self.show_role()
            return True
        if command == "source":
            if len(parts) == 1:
                print(f"当前数据源: {self.source}")
                return True
            target = parts[1].lower()
            if target not in self.sessions:
                print(f"未知数据源: {target}；可用: {', '.join(self.sessions)}")
                return True
            self.source = target
            print(f"已切换数据源: {target}")
            return True
        if command in {"list", "tools"}:
            target = parts[1].lower() if len(parts) >= 2 else self.source
            if target == "all":
                for source in self.sessions:
                    await self.show_tools(source)
            elif target in self.sessions:
                await self.show_tools(target)
            else:
                print(f"未知数据源: {target}")
            return True
        if command == "state":
            print(
                f"role={self.role} source={self.source} run_id={self.run_id} "
                f"request_id={self.request_id} token={_mask_token(self.tokens[self.source])}"
            )
            print(f"fixture={self.fixture_path}")
            if self.raw_url:
                print(f"raw_url={self.raw_url}")
            return True
        if command == "run":
            if len(parts) >= 2:
                self.run_id = parts[1]
            print(f"run_id={self.run_id}")
            return True
        if command == "call":
            rest = line.split(maxsplit=2)
            if len(rest) < 2:
                print("用法: call <tool> [json]")
                return True
            tool = rest[1]
            body = rest[2] if len(rest) >= 3 else "{}"
            try:
                args = json.loads(body)
            except json.JSONDecodeError as exc:
                print(f"JSON 解析失败: {exc}")
                return True
            if not isinstance(args, dict):
                print("call 的第二个参数必须是 JSON 对象")
                return True
            print(f"{self.source}> call {tool}")
            try:
                print(json.dumps(await self.call(self.source, tool, args), ensure_ascii=False, indent=2))
            except Exception as exc:  # noqa: BLE001
                print(f"调用失败: {exc}")
            return True
        if command == "entity" or command == "group" or command == "receipt":
            print("已移除 entity/group/receipt 前缀，直接输入即可：")
            print("  UAV_7 [版本|时间]")
            print("  RED_IADS [版本|时间]")
            print("  <request UUID> [hb]")
            return True
        if command == "status":
            args: dict[str, Any] = {}
            if len(parts) >= 2:
                args["run_id"] = self.run_id if parts[1] == "run" else parts[1]
            try:
                result = await self.call(self.source, "sim_get_status", args)
                print(json.dumps(result, ensure_ascii=False, indent=2))
            except Exception as exc:  # noqa: BLE001
                print(f"调用失败: {exc}")
            return True
        # 非元命令 → 泛化查询：<实体或分组> [版本|时间]，或 <UUID> [hb]。
        await self._query_target(parts[0], parts[1] if len(parts) >= 2 else None)
        return True


async def _connect(args: argparse.Namespace, fixture: Path) -> tuple[AsyncExitStack, dict[str, Any], dict[str, Any]]:
    from mcp.shared.memory import create_connected_server_and_client_session

    os.environ["AEROWEAVER_A04_FIXTURE"] = str(fixture)
    os.environ.pop("AEROWEAVER_A04_RAW_ROOT", None)

    from app import mcp_server

    logging.getLogger("mcp").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    stack = AsyncExitStack()
    try:
        fixture_session = await stack.enter_async_context(
            create_connected_server_and_client_session(mcp_server.mcp._mcp_server)
        )
        sessions: dict[str, Any] = {"fixture": fixture_session}
        if not args.fixture_only:
            from batch_runner_mcp import open_session

            raw_session = await stack.enter_async_context(
                open_session(args.raw_url, timeout=20.0)
            )
            sessions["raw"] = raw_session
        return stack, sessions, mcp_server
    except BaseException:
        await stack.aclose()
        raise


async def _lists_a04_tools(sessions: dict[str, Any]) -> None:
    wanted = {"query_entity_state", "query_request_receipt", "sim_get_status"}
    for source, session in sessions.items():
        listing = await session.list_tools()
        names = {str(tool.name) for tool in list(getattr(listing, "tools", None) or [])}
        missing = wanted - names
        if missing:
            print(f"[警告] {source} 缺少 A04 工具: {', '.join(sorted(missing))}")
        else:
            print(f"[{source}] A04 三工具已注册")


async def _repl(roleplay: Roleplay, commands: str | None) -> None:
    if commands is not None:
        for line in commands.splitlines():
            line = line.strip()
            if not line:
                continue
            print(f"> {line}")
            if not await roleplay.handle(line):
                break
        return
    while True:
        try:
            line = await asyncio.to_thread(
                input, f"[{roleplay.role}|{roleplay.source}]> ",
            )
        except EOFError:
            break
        except KeyboardInterrupt:
            print()
            break
        if not await roleplay.handle(line):
            break


async def _main(args: argparse.Namespace) -> int:
    fixture = Path(args.fixture)
    if not fixture.is_absolute():
        fixture = (ROOT / fixture).resolve()
    if not fixture.is_file():
        print(f"fixture 不存在: {fixture}")
        return 2
    fixture_data = json.loads(fixture.read_text(encoding="utf-8"))
    runs = fixture_data.get("runs") or {}
    if not runs:
        print("fixture 没有 runs")
        return 2
    default_run = next(iter(runs))
    default_request = next(iter((runs[default_run].get("requests") or {})), "")

    stack = None
    try:
        stack, sessions, _mcp_server = await _connect(args, fixture)
        fixture_token = next(iter((fixture_data.get("tokens") or {}).get("valid") or []), "")
        raw_token = args.token or os.getenv("AEROWEAVER_A04_TOKEN", "").strip() or fixture_token
        source = args.source or ("raw" if "raw" in sessions else "fixture")
        if source not in sessions:
            print(f"数据源 {source} 未连接；可用: {', '.join(sessions)}")
            return 2
        initial_role = str(args.role).lower().replace("-", "_")
        if not Roleplay._is_role(initial_role):
            print("初始角色必须是 commander 或 uav_<编号>")
            return 2
        roleplay = Roleplay(
            sessions,
            fixture_path=fixture,
            raw_url=None if args.fixture_only else args.raw_url,
            fixture_data=fixture_data,
            raw_token=raw_token,
            role=initial_role,
            source=source,
            run_id=args.run_id or default_run,
            request_id=args.request_id or default_request,
        )
        print("A04 角色扮演 MCP 客户端")
        print("fixture: " + str(fixture))
        if "raw" in sessions:
            print("raw: " + args.raw_url)
        else:
            print("raw: 未连接（--fixture-only）")
        await _lists_a04_tools(sessions)
        print("输入 help 查看命令；当前角色示例：")
        roleplay.show_role()
        await _repl(roleplay, args.commands)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"启动失败: {exc}")
        print("raw 通道需要后端先运行；如果要只验证 fixture，请加 --fixture-only。")
        return 2
    finally:
        if stack is not None:
            await stack.aclose()


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="A04 角色扮演 MCP 客户端")
    parser.add_argument("--fixture", default=str(DEFAULT_FIXTURE), help="fixture JSON 路径")
    parser.add_argument("--raw-url", default=DEFAULT_RAW_URL, help="真实/在线 MCP 地址")
    parser.add_argument("--fixture-only", action="store_true", help="不连接 raw，只使用 fixture")
    parser.add_argument("--token", default=None, help="raw 通道 Token（默认 AEROWEAVER_A04_TOKEN）")
    parser.add_argument("--role", default="commander", help="初始角色，默认 commander")
    parser.add_argument("--source", choices=["fixture", "raw"], default=None, help="初始数据源")
    parser.add_argument("--run-id", default=None, help="初始 run_id")
    parser.add_argument("--request-id", default=None, help="初始 request_id")
    parser.add_argument("--commands", default=None, help="非交互命令，按换行分隔")
    args = parser.parse_args()
    return asyncio.run(_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
