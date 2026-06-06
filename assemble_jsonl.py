import json
import time
import uuid
from foundry_helpers import storage


@function
async def assemble_jsonl(results=None, file: str = "", **kwargs) -> dict:
    """Flatten generated query->tool-call pairs into fine-tuning JSONL and upload to storage.

    `results` is the for_each output: a list (one entry per MCP method) where each entry
    is the generator agent's output — a JSON array of {user_query, tool_call:{name, arguments}}
    (may arrive as a string or already-parsed list/dict).

    Emits training-ready JSONL in messages/tool-call format, one example per line.
    """
    results = results or []
    storage_id = file.split("/", 1)[0] if file and "/" in file else "default"

    pairs = []
    for item in results:
        if item is None:
            continue
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except Exception:
                continue
        # Agent may wrap the list under a key, or return a bare list
        if isinstance(item, dict):
            item = item.get("pairs") or item.get("examples") or item.get("data") or []
        if isinstance(item, list):
            pairs.extend(p for p in item if isinstance(p, dict))

    lines = []
    for p in pairs:
        query = p.get("user_query") or p.get("query") or p.get("input")
        call = p.get("tool_call") or p.get("call") or {}
        if not isinstance(call, dict):
            continue
        name = call.get("name")
        args = call.get("arguments")
        if not query or not name:
            continue
        if not isinstance(args, str):
            args = json.dumps(args if args is not None else {}, ensure_ascii=False)
        record = {
            "messages": [
                {"role": "user", "content": query},
                {"role": "assistant", "tool_calls": [
                    {"type": "function", "function": {"name": name, "arguments": args}}
                ]},
            ]
        }
        lines.append(json.dumps(record, ensure_ascii=False))

    jsonl = "\n".join(lines)
    key = f"synthetic_data/mcp_finetune_{int(time.time())}_{uuid.uuid4().hex[:8]}.jsonl"

    try:
        await storage.upload(storage_id, key, jsonl.encode("utf-8"))
        url = await storage.get_download_url(storage_id, key, expires_in=86400)
    except Exception as e:
        return {"error": f"Upload failed: {e}", "total_pairs": len(lines),
                "jsonl_preview": jsonl[:2000]}

    return {
        "jsonl_url": url,
        "jsonl_key": f"{storage_id}/{key}",
        "total_pairs": len(lines),
        "methods_processed": len(results),
    }
