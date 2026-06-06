"""Merge the multi-round generation outputs per spec, dedupe, and convert to needle format.

For each spec it reads the exec-id list, pulls each run's result JSONL from GraphN storage,
concatenates, dedupes by (normalized query + tool name), then writes <spec>_needle.jsonl.
"""
import json
import re
import subprocess
import sys
from collections import Counter

from convert_to_needle import build_tools, convert, write_jsonl  # reuse helpers

SPECS = {
    "issues": "data/openapi.json",
    "tasks": "data/openapi (1).json",
}


def sh(cmd: list) -> str:
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def exec_result_key(exec_id: str):
    out = sh(["graphn", "exec", "get", exec_id, "-f", "json"])
    try:
        d = json.loads(out)
    except Exception:
        return None
    if d.get("status") != "completed":
        return None
    res = (d.get("output") or {}).get("result")
    if isinstance(res, str):
        try:
            res = json.loads(res)
        except Exception:
            return None
    key = (res or {}).get("jsonl_key", "")
    return key.split("/", 1)[1] if key.startswith("default/") else None


def download_messages(spec: str) -> list:
    """Return list of message-dicts merged across all completed runs for a spec."""
    lines = []
    with open(f"needle_data/{spec}_execids.txt") as f:
        ids = [x.strip() for x in f if x.strip()]
    for eid in ids:
        key = exec_result_key(eid)
        if not key:
            print(f"  ! {eid}: not completed / no result, skipping")
            continue
        local = f"needle_data/{spec}_{eid[:8]}.jsonl"
        sh(["graphn", "storage", "download", "default", key, local])
        try:
            with open(local) as fh:
                cnt = 0
                for line in fh:
                    line = line.strip()
                    if line:
                        lines.append(line)
                        cnt += 1
            print(f"  + {eid[:8]}: {cnt} lines")
        except FileNotFoundError:
            print(f"  ! {eid[:8]}: download failed")
    return lines


def dedupe(msg_lines: list) -> list:
    seen = set()
    out = []
    for line in msg_lines:
        try:
            m = json.loads(line)["messages"]
        except Exception:
            continue
        q = next((x["content"] for x in m if x["role"] == "user"), "")
        asst = next((x for x in m if x["role"] == "assistant"), {})
        calls = asst.get("tool_calls", []) or []
        name = calls[0].get("function", {}).get("name", "") if calls else ""
        key = (re.sub(r"\s+", " ", q.strip().lower()), name)
        if key in seen or not q or not name:
            continue
        seen.add(key)
        out.append(line)
    return out


def main():
    for spec, oapi in SPECS.items():
        print(f"=== {spec} ===")
        raw = download_messages(spec)
        deduped = dedupe(raw)
        merged_path = f"needle_data/{spec}_messages_merged.jsonl"
        with open(merged_path, "w") as f:
            f.write("\n".join(deduped) + "\n")
        print(f"  merged {len(raw)} -> {len(deduped)} unique")

        tools = build_tools(oapi)
        recs = convert(merged_path, tools)
        out_path = f"needle_data/{spec}_needle.jsonl"
        write_jsonl(out_path, recs)

        per_tool = Counter(json.loads(r["answers"])[0]["name"] for r in recs)
        print(f"  -> {out_path}: {len(recs)} examples across {len(tools)} tools")
        low = {t: c for t, c in per_tool.items() if c < 120}
        for t, c in sorted(per_tool.items()):
            flag = "  ⚠ <120" if c < 120 else ""
            print(f"     {t}: {c}{flag}")
        if low:
            print(f"  NOTE: {len(low)} tool(s) below needle's 120/tool recommendation")


if __name__ == "__main__":
    main()
