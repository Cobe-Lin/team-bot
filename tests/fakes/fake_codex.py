"""Minimal stand-in for `codex app-server` used by driver tests."""

import json
import sys

pending = {}
next_id = 1000


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    return json.loads(line) if line else None


def ask(method, params):
    global next_id
    next_id += 1
    send({"id": next_id, "method": method, "params": params})
    while True:
        msg = read()
        if msg is None:
            sys.exit(0)
        if msg.get("id") == next_id and "method" not in msg:
            return msg["result"]


while (msg := read()) is not None:
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        send({"id": mid, "result": {"userAgent": "fake"}})
    elif method == "model/list":
        send(
            {
                "id": mid,
                "result": {
                    "data": [
                        {
                            "id": "gpt-x",
                            "displayName": "GPT X",
                            "isDefault": True,
                            "defaultReasoningEffort": "medium",
                            "supportedReasoningEfforts": [
                                {"reasoningEffort": "low"},
                                {"reasoningEffort": "medium"},
                            ],
                        },
                    ]
                },
            }
        )
    elif method in ("thread/start", "thread/resume"):
        tid = params.get("threadId") or "thr-1"
        sys.stderr.write(json.dumps(params) + "\n")
        send({"id": mid, "result": {"thread": {"id": tid}}})
    elif method == "turn/start":
        text = params["input"][0]["text"]
        tid = params.get("threadId") or "thr-1"
        send({"id": mid, "result": {"turn": {"id": "turn-1", "status": "inProgress"}}})
        if text == "with-subagent":
            # Mimic Codex 0.180 multi-agent: a subagent runs and finishes its own
            # turn on a different threadId before the main thread completes.
            sub_item = {
                "type": "fileChange",
                "id": "sub-edit-1",
                "changes": [{"path": "/etc/hosts"}],
                "status": "inProgress",
            }
            send(
                {
                    "method": "turn/started",
                    "params": {"threadId": "sub-1", "turn": {"id": "sub-turn"}},
                }
            )
            send({"method": "item/started", "params": {"threadId": "sub-1", "item": sub_item}})
            sub_dec = ask(
                "item/fileChange/requestApproval",
                {"threadId": "sub-1", "turnId": "sub-turn", "itemId": "sub-edit-1"},
            )["decision"]
            send(
                {
                    "method": "item/agentMessage/delta",
                    "params": {"threadId": "sub-1", "delta": "internal subagent handoff"},
                }
            )
            send(
                {
                    "method": "turn/completed",
                    "params": {
                        "threadId": "sub-1",
                        "turn": {"id": "sub-turn", "status": "completed"},
                    },
                }
            )
            send(
                {
                    "method": "item/agentMessage/delta",
                    "params": {"threadId": tid, "delta": f"main-ok:{sub_dec}"},
                }
            )
            send(
                {
                    "method": "turn/completed",
                    "params": {"threadId": tid, "turn": {"id": "turn-1", "status": "completed"}},
                }
            )
            continue
        item = {"type": "commandExecution", "id": "c1", "command": text, "status": "inProgress"}
        send({"method": "item/started", "params": {"item": item}})
        decision = ask(
            "item/commandExecution/requestApproval",
            {"threadId": "thr-1", "turnId": "turn-1", "itemId": "c1", "command": text},
        )["decision"]
        status = "completed" if decision == "accept" else "declined"
        send(
            {
                "method": "item/completed",
                "params": {"item": {**item, "status": status, "aggregatedOutput": "out"}},
            }
        )
        send({"method": "item/agentMessage/delta", "params": {"delta": f"decision={decision}"}})
        usage = {"last": {"totalTokens": 900}, "modelContextWindow": 4000}
        send({"method": "thread/tokenUsage/updated", "params": {"tokenUsage": usage}})
        send(
            {
                "method": "turn/completed",
                "params": {"turn": {"id": "turn-1", "status": "completed"}},
            }
        )
