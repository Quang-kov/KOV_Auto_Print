"""Read-only MCP connectivity check. Never creates a session or starts a printer task."""
import argparse,asyncio,json,os
from pathlib import Path
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def inspect(url,token):
    async with httpx.AsyncClient(headers={'Authorization':'Bearer '+token},trust_env=False) as http:
        async with streamable_http_client(url,http_client=http) as (r,w,_):
            async with ClientSession(r,w) as c:
                await c.initialize();tools=await c.list_tools()
                names=sorted(t.name for t in tools.tools)
                expected=sorted(['start_printer_installation','get_printer_installation_status','update_printer_installation'])
                if names!=expected:raise ValueError('TOOL_LIST_MISMATCH')
                return {'result':'MCP_EXECUTOR_CONNECTED','tools':names,'actions_dispatched':False}

def main():
    p=argparse.ArgumentParser();p.add_argument('--url',default='http://127.0.0.1:8790/mcp')
    p.add_argument('--mode',choices=['windows_local','simulation'],default='windows_local');p.add_argument('--config')
    args=p.parse_args()
    path=Path(args.config) if args.config else Path(os.environ['LOCALAPPDATA'])/'KiotVietPrinterPoC/mcp-executor-020'/args.mode/'config.json'
    try:
        config=json.loads(path.read_text(encoding='utf-8-sig'))
        print(json.dumps(asyncio.run(inspect(args.url,config['mcp_token'])),indent=2))
    except Exception:
        print('MCP_EXECUTOR_CONNECTION_FAILED: check launcher, mode, port and private config. No tokens printed.');return 2
    return 0

if __name__=='__main__':raise SystemExit(main())
