"""Launch `keystone mcp` as a subprocess over stdio (exactly how Amber / Claude Desktop would),
list its tools and call two of them. Exits non-zero on failure.

    python scripts/mcp_smoke_test.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "data" / "sample" / "project_alpha"


async def main() -> None:
    try:
        from mcp import Client, StdioServerParameters  # mcp >= 2

        params = StdioServerParameters(command=sys.executable, args=["-m", "keystone.cli", "mcp"], cwd=str(ROOT))
        async with Client(params) as c:
            tools = await c.list_tools()
            names = [t.name for t in (tools.tools if hasattr(tools, "tools") else tools)]
            print("tools:", names)
            r = await c.call_tool("check_compliance", {"spec": str(S / "spec_26_23_00.pdf"), "submittal": str(S / "submittals/brightline_product_data.txt")})
            await _show(r, "check_compliance")
            r = await c.call_tool("predict_lead_time", {"category": "lv_switchgear", "vendor": "Brightline Electrical Supply", "vendor_quoted_weeks": 42,
                                                        "attributes": {"ampacity_a": 5000, "custom_level": "engineered"}, "as_of": "2026-12-01"})
            await _show(r, "predict_lead_time")
    except ImportError:  # mcp 1.x
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(command=sys.executable, args=["-m", "keystone.cli", "mcp"], cwd=str(ROOT))
        async with stdio_client(params) as (rd, wr), ClientSession(rd, wr) as c:
            await c.initialize()
            print("tools:", [t.name for t in (await c.list_tools()).tools])
            r = await c.call_tool("check_compliance", {"spec": str(S / "spec_26_23_00.pdf"), "submittal": str(S / "submittals/brightline_product_data.txt")})
            await _show(r, "check_compliance")


async def _show(r, name: str) -> None:
    data = getattr(r, "structured_content", None) or getattr(r, "structuredContent", None)
    if not data:
        txt = "".join(getattr(c, "text", "") for c in r.content)
        data = json.loads(txt)
    if "result" in data and isinstance(data["result"], dict):
        data = data["result"]
    if getattr(r, "is_error", False) or getattr(r, "isError", False):
        raise SystemExit(f"{name} failed: {data}")
    keys = ("recommended_action", "counts") if name == "check_compliance" else ("p10_weeks", "p50_weeks", "p90_weeks", "quote_realism")
    print(name, "->", {k: data.get(k) for k in keys})


if __name__ == "__main__":
    asyncio.run(main())
