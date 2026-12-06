"""Print one line per tool call in a stream-json transcript: tool name and its command or file path."""
import json
import sys

for line in open(sys.argv[1], errors="replace"):
    try:
        ev = json.loads(line)
    except ValueError:
        continue
    if ev.get("type") != "assistant":
        continue
    for c in ev.get("message", {}).get("content", []):
        if c.get("type") == "tool_use":
            i = c.get("input", {})
            print(c.get("name"), (i.get("command") or i.get("file_path") or "").replace("\n", " ")[:300])
