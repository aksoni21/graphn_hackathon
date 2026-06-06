import json
import re
from foundry_helpers import storage

_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")


def _resolve(node, root, depth=0):
    """Resolve local JSON $ref pointers (#/...) within an OpenAPI document."""
    if depth > 25:
        return node
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/"):
            target = root
            for part in ref[2:].split("/"):
                target = target.get(part, {}) if isinstance(target, dict) else {}
            resolved = _resolve(target, root, depth + 1)
            extra = {k: v for k, v in node.items() if k != "$ref"}
            if isinstance(resolved, dict) and extra:
                return {**resolved, **{k: _resolve(v, root, depth + 1) for k, v in extra.items()}}
            return resolved
        return {k: _resolve(v, root, depth + 1) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve(x, root, depth + 1) for x in node]
    return node


def _sanitize_name(name: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_]+", "_", name).strip("_")
    return name or "operation"


def _openapi_to_methods(spec: dict) -> list:
    """Convert each OpenAPI operation into an MCP-style method (name/description/inputSchema)."""
    methods = []
    paths = spec.get("paths", {})
    if not isinstance(paths, dict):
        return methods

    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        shared_params = path_item.get("parameters", []) or []
        for verb, op in path_item.items():
            if verb.lower() not in _HTTP_METHODS or not isinstance(op, dict):
                continue

            op_id = op.get("operationId") or f"{verb}_{path}"
            name = _sanitize_name(op_id)
            description = " ".join(
                s for s in [op.get("summary", ""), op.get("description", "")] if s
            ).strip() or f"{verb.upper()} {path}"

            props, required = {}, []

            # Path/query/header parameters (operation-level + path-level)
            for param in list(shared_params) + (op.get("parameters", []) or []):
                param = _resolve(param, spec)
                if not isinstance(param, dict) or not param.get("name"):
                    continue
                schema = dict(_resolve(param.get("schema", {}) or {}, spec))
                if param.get("description") and "description" not in schema:
                    schema["description"] = param["description"]
                props[param["name"]] = schema
                if param.get("required"):
                    required.append(param["name"])

            # Request body (prefer application/json)
            rb = _resolve(op.get("requestBody", {}) or {}, spec)
            content = rb.get("content", {}) if isinstance(rb, dict) else {}
            if content:
                ct = "application/json" if "application/json" in content else next(iter(content))
                body_schema = _resolve(content.get(ct, {}).get("schema", {}) or {}, spec)
                if isinstance(body_schema, dict) and (
                    body_schema.get("type") == "object" or "properties" in body_schema
                ):
                    for k, v in (body_schema.get("properties", {}) or {}).items():
                        props[k] = _resolve(v, spec)
                    required.extend(body_schema.get("required", []) or [])
                elif body_schema:
                    props["body"] = body_schema
                    if rb.get("required"):
                        required.append("body")

            input_schema = {"type": "object", "properties": props}
            if required:
                input_schema["required"] = list(dict.fromkeys(required))

            methods.append(json.dumps(
                {"name": name, "description": description, "inputSchema": input_schema},
                ensure_ascii=False,
            ))

    return methods


def _mcp_tools_to_methods(tools: list) -> list:
    methods = []
    for t in tools:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        methods.append(json.dumps({
            "name": t.get("name"),
            "description": t.get("description", ""),
            "inputSchema": t.get("inputSchema") or t.get("input_schema") or t.get("parameters") or {},
        }, ensure_ascii=False))
    return methods


@function
async def parse_mcp_methods(file: str = "", **kwargs) -> dict:
    """Download an uploaded API/tool definition file from storage and extract method definitions.

    Auto-detects and supports:
      - OpenAPI / Swagger specs        -> each path+verb operation becomes a method
      - MCP tools schema               -> {"tools": [...]}, {"result": {"tools": [...]}}, or a bare list

    Returns each method serialized as a JSON string (name / description / inputSchema) so it
    interpolates cleanly into the downstream agent's input_template.
    """
    if not file or "/" not in file:
        return {"error": "Invalid file reference; expected 'storage_id/path/to/file.json'",
                "methods": [], "count": 0}

    storage_id, file_path = file.split("/", 1)

    try:
        raw = await storage.download(storage_id, file_path)
    except Exception as e:
        return {"error": f"Failed to download {file}: {e}", "methods": [], "count": 0}

    try:
        text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
        data = json.loads(text)
    except Exception as e:
        return {"error": f"Invalid JSON: {e}", "methods": [], "count": 0}

    methods = []
    source = None

    if isinstance(data, dict) and ("openapi" in data or "swagger" in data) and "paths" in data:
        methods = _openapi_to_methods(data)
        source = "openapi"
    elif isinstance(data, list):
        methods = _mcp_tools_to_methods(data)
        source = "mcp_tools"
    elif isinstance(data, dict) and isinstance(data.get("tools"), list):
        methods = _mcp_tools_to_methods(data["tools"])
        source = "mcp_tools"
    elif isinstance(data, dict) and isinstance(data.get("result"), dict) \
            and isinstance(data["result"].get("tools"), list):
        methods = _mcp_tools_to_methods(data["result"]["tools"])
        source = "mcp_tools"
    else:
        return {"error": "Unrecognized format: expected an OpenAPI spec or an MCP tools schema",
                "methods": [], "count": 0}

    if not methods:
        return {"error": f"No valid methods found in {source or 'file'}", "methods": [], "count": 0}

    return {"methods": methods, "count": len(methods), "source": source}
