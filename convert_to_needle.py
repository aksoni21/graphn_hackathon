"""Convert generated OpenAI-messages JSONL into needle's query/tools/answers format,
and produce per-tool holdout splits (train/val/test).

needle tool schema:  {"name", "description", "parameters": {param: {type, description, required, ...}}}
needle line schema:  {"query": str, "tools": <json str of tool array>, "answers": <json str of [{name, arguments}]>}
"""
import json
import random
import re
from collections import defaultdict

# Reuse the workflow parser's OpenAPI->methods logic
import importlib.util
spec = importlib.util.spec_from_file_location("pmm", "parse_mcp_methods.py")
pmm = importlib.util.module_from_spec(spec)
# parse_mcp_methods.py imports foundry_helpers at top; stub it for local use
import sys, types
fh = types.ModuleType("foundry_helpers"); fh.storage = None
sys.modules["foundry_helpers"] = fh
# provide the @function decorator the file expects at import time
import builtins
builtins.function = lambda f: f
spec.loader.exec_module(pmm)


def jsonschema_to_needle_params(input_schema: dict) -> dict:
    props = (input_schema or {}).get("properties", {}) or {}
    required = set((input_schema or {}).get("required", []) or [])
    out = {}
    for name, sch in props.items():
        sch = sch or {}
        entry = {
            "type": sch.get("type", "string"),
            "description": sch.get("description", ""),
            "required": name in required,
        }
        if "enum" in sch:
            entry["enum"] = sch["enum"]
        if sch.get("type") == "array" and "items" in sch:
            entry["items"] = sch["items"]
        out[name] = entry
    return out


def build_tools(openapi_path: str) -> list:
    data = json.load(open(openapi_path))
    methods = [json.loads(m) for m in pmm._openapi_to_methods(data)]
    return [{
        "name": m["name"],
        "description": m["description"],
        "parameters": jsonschema_to_needle_params(m["inputSchema"]),
    } for m in methods]


def convert(messages_path: str, tools: list) -> list:
    tools_str = json.dumps(tools, ensure_ascii=False)
    records = []
    for line in open(messages_path):
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)["messages"]
        query = next((m["content"] for m in msg if m["role"] == "user"), None)
        asst = next((m for m in msg if m["role"] == "assistant"), {})
        calls = asst.get("tool_calls", []) or []
        answers = []
        for c in calls:
            fn = c.get("function", {})
            args = fn.get("arguments", "{}")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            answers.append({"name": fn.get("name"), "arguments": args})
        if not query or not answers or not answers[0].get("name"):
            continue
        records.append({
            "query": query,
            "tools": tools_str,
            "answers": json.dumps(answers, ensure_ascii=False),
        })
    return records


def per_tool_split(records, val_frac=0.1, test_frac=0.1, seed=42):
    """Stratify by the called tool name; guarantee >=1 train per tool."""
    by_tool = defaultdict(list)
    for r in records:
        name = json.loads(r["answers"])[0]["name"]
        by_tool[name].append(r)
    train, val, test = [], [], []
    rng = random.Random(seed)
    for name, items in by_tool.items():
        rng.shuffle(items)
        n = len(items)
        n_test = max(1, int(round(n * test_frac)))
        n_val = max(1, int(round(n * val_frac)))
        # keep at least 1 for train
        while n - n_test - n_val < 1 and (n_test + n_val) > 0:
            if n_test >= n_val and n_test > 0:
                n_test -= 1
            elif n_val > 0:
                n_val -= 1
        test += items[:n_test]
        val += items[n_test:n_test + n_val]
        train += items[n_test + n_val:]
    rng.shuffle(train); rng.shuffle(val); rng.shuffle(test)
    return train, val, test


def write_jsonl(path, rows):
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    datasets = [
        ("issues", "data/openapi.json", "needle_data/issues_messages.jsonl"),
        ("tasks", "data/openapi (1).json", "needle_data/tasks_messages.jsonl"),
    ]
    combined = []
    for name, oapi, msgs in datasets:
        tools = build_tools(oapi)
        recs = convert(msgs, tools)
        write_jsonl(f"needle_data/{name}_needle.jsonl", recs)
        combined.extend(recs)
        print(f"{name}: {len(recs)} examples, {len(tools)} tools in menu")

    write_jsonl("needle_data/all_needle.jsonl", combined)
    print(f"combined: {len(combined)} examples")

    train, val, test = per_tool_split(combined)
    write_jsonl("needle_data/train.jsonl", train)
    write_jsonl("needle_data/val.jsonl", val)
    write_jsonl("needle_data/test.jsonl", test)
    print(f"holdout split -> train={len(train)} / val={len(val)} / test={len(test)}")
