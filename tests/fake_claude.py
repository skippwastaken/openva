"""Stands in for `claude -p --input-format stream-json --output-format stream-json` in tests.

Reads one user message, then writes the reply in pieces the way Claude Code streams it.
FAKE_CLAUDE_REPLY is the reply text; FAKE_CLAUDE_MODE=error|crash makes it fail;
FAKE_CLAUDE_LOG is a file that gets the arguments and the question appended."""
import json
import os
import sys

mode = os.environ.get("FAKE_CLAUDE_MODE", "")
reply = os.environ.get("FAKE_CLAUDE_REPLY", '{"say": "Hi there.", "actions": []}')
print(json.dumps({"type": "system", "subtype": "init"}), flush=True)
line = sys.stdin.readline()
if not line:
    sys.exit(0)  # closed without a question (a warm copy that was never used)
question = json.loads(line)["message"]["content"]
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "question": question}) + "\n")
if mode == "hang":
    import time
    time.sleep(30)
if mode == "crash":
    print("Something broke inside Claude Code", flush=True)
    sys.exit(1)
for i in range(0, len(reply), 7):
    delta = {"type": "text_delta", "text": reply[i:i + 7]}
    print(json.dumps({"type": "stream_event",
                      "event": {"type": "content_block_delta", "delta": delta}}), flush=True)
result = {"type": "result", "subtype": "error_max_turns" if mode == "max_turns" else "success",
          "is_error": mode in ("error", "max_turns"),
          "result": "Not logged in" if mode == "error" else reply}
print(json.dumps(result), flush=True)
