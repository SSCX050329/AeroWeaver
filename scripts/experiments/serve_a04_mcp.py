"""仅启动 MCP 查询服务的轻量本地服务（不启动 AFSIM/前端/LLM/适配器）。

用途：在还没有真实 AFSIM 或只想验证 A04 工具时，用 fixture 或 raw 数据
提供一个真正的 HTTP MCP 端点。真实实时验证仍应使用 AeroWeaver 正式后端。

示例：
    python scripts/experiments/serve_a04_mcp.py --raw-root results/batch_runs --tokens tok_ext_agent
    python scripts/experiments/serve_a04_mcp.py --fixture tests/fixtures/a04_offline_sample.json
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="轻量 A04 MCP 查询服务")
    parser.add_argument("--fixture", default=None, help="fixture JSON 路径")
    parser.add_argument("--raw-root", default=None, help="raw 根目录")
    parser.add_argument("--tokens", default=None, help="raw 模式服务端 Token 白名单，逗号分隔")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5011)
    args = parser.parse_args()

    if bool(args.fixture) == bool(args.raw_root):
        print("必须且只能配置 --fixture 或 --raw-root 其中一个")
        return 2
    if args.fixture:
        os.environ["AEROWEAVER_A04_FIXTURE"] = str((ROOT / args.fixture).resolve())
        os.environ.pop("AEROWEAVER_A04_RAW_ROOT", None)
    else:
        os.environ["AEROWEAVER_A04_RAW_ROOT"] = str((ROOT / args.raw_root).resolve())
        os.environ.pop("AEROWEAVER_A04_FIXTURE", None)
        tokens = args.tokens or os.getenv("AEROWEAVER_A04_TOKENS", "")
        if not tokens.strip():
            print("raw 模式需要 --tokens（或环境变量 AEROWEAVER_A04_TOKENS）")
            return 2
        os.environ["AEROWEAVER_A04_TOKENS"] = tokens

    import uvicorn
    from contextlib import asynccontextmanager
    from starlette.applications import Starlette
    from starlette.routing import Mount

    from app import mcp_server

    @asynccontextmanager
    async def lifespan(_app):
        # 与正式后端一样，外层 ASGI 需要显式启动 FastMCP session manager；
        # 只有这样才能让挂在 /mcp 下的 streamable HTTP 会话真正可用。
        async with mcp_server.mcp.session_manager.run():
            yield

    mcp_app = mcp_server.mcp.streamable_http_app()
    app = Starlette(routes=[Mount("/mcp", app=mcp_app)], lifespan=lifespan)
    print(f"MCP URL: http://{args.host}:{args.port}/mcp/")
    print("提示：只读查询服务；不启动 AFSIM，也不初始化前端/LLM/适配器。按 Ctrl+C 停止。")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
