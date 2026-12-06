"""Print one line per tool call in a stream-json transcript: tool name and its command or file path.

A call the plugin denied before it ran is printed with the name DENIED-<tool>, so checks can skip it."""
import json
import sys

calls, denied = [], set()
for line in open(sys.argv[1], errors="replace"):
    try:
        ev = json.loads(line)
    except ValueError:
        continue
    content = ev.get("message", {}).get("content", []) if isinstance(ev.get("message"), dict) else []
    if not isinstance(content, list):
        continue
    for c in content:
        if ev.get("type") == "assistant" and c.get("type") == "tool_use":
            i = c.get("input", {})
            calls.append((c.get("id"), c.get("name"),
                          (i.get("command") or i.get("file_path") or "").replace("\n", " ")[:300]))
        elif ev.get("type") == "user" and c.get("type") == "tool_result" and c.get("is_error"):
            body = c.get("content")
            text = body if isinstance(body, str) else json.dumps(body)
            if "never-say-it-twice" in text or "Blocked:" in text or "breaks project rule" in text:
                denied.add(c.get("tool_use_id"))
for cid, name, arg in calls:
    print(("DENIED-" + name) if cid in denied else name, arg)
