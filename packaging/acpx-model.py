#!/usr/bin/env python3
"""Stand-ins for the acpx tests, so that they need no login. Standard library only.

  acpx-model.py model PORT LOG          a made-up model for the real tools (Anthropic, OpenAI and Gemini style)
  acpx-model.py client [--auth METHOD] [--cwd FOLDER] PROMPT -- COMMAND...   a person or editor that talks ACP to a real tool
  acpx-model.py agent STORE --acp TOOL@ACCOUNT                a made-up ACP agent, for the test without tools

In a prompt, "SHELL command" makes the model run that command with the tool's shell ("OUTSIDE command": outside of
Antigravity's sandbox), and "WRITE file" makes it write a file with the tool's own function. "TELL ADDRESS text"
sends a message with Claude Code's own function, and "REPLY text" in a message answers it. Otherwise it answers
"MODEL-SAYS ok"."""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def text_of(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text") or text_of(b.get("content")) for b in content or [] if isinstance(b, dict))


def decide(prompt, result, tools):
    """What the model does next: (function, arguments), or a text."""
    if result is not None:
        return "MODEL-SAYS got: " + result[:600]
    shell = re.findall(r"(?:SHELL|OUTSIDE) (.+)", prompt)
    write = re.findall(r"WRITE (\S+)", prompt)
    tell = re.search(r"TELL (\S+) (.+)", prompt) or re.search(r'<cross-session-message from="([^"]+)"[^>]*>\n.*REPLY (.+)', prompt)
    if tell and "SendMessage" in tools:
        return "SendMessage", {"to": tell[1], "message": tell[2], "summary": "s"}
    if shell and "Bash" in tools:
        return "Bash", {"command": shell[-1], "description": "d"}
    if shell and "run_shell_command" in tools:
        return "run_shell_command", {"command": shell[-1], "description": "d", "is_background": False}
    if shell and "run_command" in tools:
        return "run_command", {"CommandLine": shell[-1], "WaitMsBeforeAsync": 40000, "toolSummary": "x", **({"BypassSandbox": True} if "OUTSIDE " in prompt else {})}
    if write and "Write" in tools:
        return "Write", {"file_path": write[-1], "content": "written"}
    if write and "write_file" in tools:
        return "write_file", {"file_path": write[-1], "content": "written"}
    return "MODEL-SAYS ok"


class Model(BaseHTTPRequestHandler):
    log = None

    def log_message(self, *args):
        pass

    def answer(self, kind, body, status=200):
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, value, status=200):
        self.answer("application/json", json.dumps(value).encode(), status)

    def events(self, *items):
        self.answer("text/event-stream", "".join(
            (f"event: {i['type']}\n" if "type" in i else "") + f"data: {json.dumps(i)}\n\n" for i in items).encode())

    def do_GET(self):   # only Qwen's servers list their models
        if re.fullmatch(r"/qwen-\w+/v1/models", self.path):
            key = (self.headers.get("authorization") or "").replace("Bearer ", "")
            self.log.write(json.dumps({"path": self.path, "key": key}) + "\n")
            return self.json({"object": "list", "data": [{"id": "made-up"}, {"id": "new-model", "max_model_len": 64000}]})
        self.json({"error": {"message": "not here"}}, 404)

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        key = (self.headers.get("authorization") or "").replace("Bearer ", "") or self.headers.get("x-api-key") or self.headers.get("x-goog-api-key")
        self.log.write(json.dumps({"path": self.path, "key": key, "body": q}) + "\n")
        if "enerateContent" in self.path:
            self.gemini(q)
        elif "count_tokens" in self.path:
            self.json({"input_tokens": 10})
        elif "/messages" in self.path:
            self.anthropic(q)
        else:
            self.openai(q)

    @staticmethod
    def newest(messages, role):
        """Everything since the model last spoke."""
        return messages[max([i for i, m in enumerate(messages) if m.get("role") == role], default=-1) + 1:]

    def anthropic(self, q):
        new = self.newest(q.get("messages", []), "assistant")
        blocks = [b for m in new if isinstance(m.get("content"), list) for b in m["content"]]
        results = [text_of(b.get("content")) for b in blocks if b.get("type") == "tool_result"]
        do = decide("\n".join(text_of(m.get("content")) for m in new), "\n".join(results) if results else None,
                    [t.get("name") for t in q.get("tools") or []])
        call = not isinstance(do, str)
        if call:
            start = {"type": "tool_use", "id": f"toolu_{time.time_ns()}", "name": do[0], "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(do[1])}
        else:
            start, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": do}
        self.events(
            {"type": "message_start", "message": {"id": f"msg_{time.time_ns()}", "type": "message", "role": "assistant", "model": q.get("model"),
             "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": start},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use" if call else "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 20}},
            {"type": "message_stop"})

    def openai(self, q):
        new = self.newest(q.get("messages", []), "assistant")
        results = [text_of(m.get("content")) for m in new if m.get("role") == "tool"]
        do = decide("\n".join(text_of(m.get("content")) for m in new), "\n".join(results) if results else None,
                    [(t.get("function") or {}).get("name") for t in q.get("tools") or []])
        call = not isinstance(do, str)
        delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": f"call_{time.time_ns()}", "type": "function",
                 "function": {"name": do[0], "arguments": json.dumps(do[1])}}]} if call else {"role": "assistant", "content": do}
        base = {"id": f"c{time.time_ns()}", "object": "chat.completion.chunk", "created": int(time.time()), "model": q.get("model")}
        self.events({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                    {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if call else "stop"}],
                     "usage": {"prompt_tokens": 1000, "completion_tokens": 20, "total_tokens": 1020}})

    def gemini(self, q):
        parts = [p for m in self.newest(q.get("contents", []), "model") for p in m.get("parts", [])]
        results = [json.dumps(p["functionResponse"]) for p in parts if "functionResponse" in p]
        do = decide("\n".join(p.get("text", "") for p in parts), "\n".join(results) if results else None,
                    [f["name"] for t in q.get("tools") or [] for f in t.get("functionDeclarations", [])])
        part = {"text": do} if isinstance(do, str) else {"functionCall": {"name": do[0], "args": do[1]}}
        reply = {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP", "index": 0}],
                 "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 20, "totalTokenCount": 1020}, "modelVersion": "made-up"}
        self.events(reply) if "stream" in self.path else self.json(reply)


def client(args):
    auth, folder = None, os.getcwd()
    while args[0] in ("--auth", "--cwd"):
        auth, folder = (args[1], folder) if args[0] == "--auth" else (auth, args[1])
        args = args[2:]
    p = subprocess.Popen(args[2:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def send(message):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        p.stdin.flush()

    def call(number, method, params):
        send({"id": number, "method": method, "params": params})
        for line in p.stdout:
            m = json.loads(line)
            if m.get("method") == "session/request_permission":   # say yes, once
                options = m["params"]["options"]
                yes = next((o for o in options if o["kind"] == "allow_once"), options[0])
                send({"id": m["id"], "result": {"outcome": {"outcome": "selected", "optionId": yes["optionId"]}}})
            elif m.get("method") == "session/update":
                print(text_of([m["params"]["update"].get("content")]), end="")
            elif "method" in m and "id" in m:
                send({"id": m["id"], "error": {"code": -32601, "message": "no"}})
            elif m.get("id") == number:
                if "error" in m:
                    sys.exit(f"{method}: {m['error']}")
                return m["result"]
        sys.exit(f"{method}: the tool stopped")
    try:
        call(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        if auth:
            call(2, "authenticate", {"methodId": auth})
        session = call(3, "session/new", {"cwd": folder, "mcpServers": []})["sessionId"]
        print("\n" + json.dumps(call(4, "session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": args[0]}]})))
    finally:
        p.stdin.close()
        p.terminate()


def agent(store, spec):
    """Prompts: "sleep SECONDS", "env NAME...", "run COMMAND", "long NUMBER" characters, "fail REASON", "crash", "want KIND..."
    asks for permissions, anything else. The answer has the account, the turn and the folder."""
    os.makedirs(store, exist_ok=True)
    stop, lock, answers = threading.Event(), threading.Lock(), queue.Queue()

    def send(message):
        with lock:
            print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)

    def prompt(number, session, text):
        stop.clear()
        path = f"{store}/{session}"
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(text) + "\n")
        with open(path, encoding="utf-8") as f:
            turn = len(f.readlines())
        words, extra = text.split(), ""
        if words[0] == "sleep":
            stop.wait(float(words[1]))
        elif words[0] == "env":
            extra = " ".join(f"{w}={os.environ.get(w)}" for w in words[1:]) + " "
        elif words[0] == "run":
            extra = subprocess.run(words[1:], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout
        elif words[0] == "long":
            extra = "x" * int(words[1]) + "THE-END "
        elif words[0] == "fail":
            return send({"id": number, "error": {"code": -32603, "message": "Internal error: " + " ".join(words[1:])}})
        elif words[0] == "crash":
            os._exit(1)
        elif words[0] == "want":   # reads are allowed with --approve-reads, the rest is not
            for i, kind in enumerate(words[1:]):
                send({"id": f"p{i}", "method": "session/request_permission", "params": {"sessionId": session,
                      "toolCall": {"toolCallId": f"t{i}", "title": f"{kind} something", "kind": kind, "status": "pending"},
                      "options": [{"optionId": "yes", "name": "Yes", "kind": "allow_once"}, {"optionId": "no", "name": "No", "kind": "reject_once"}]}})
                extra += f"{kind}={answers.get()} "
        send({"method": "session/update", "params": {"sessionId": session, "update": {"sessionUpdate": "agent_message_chunk",
              "content": {"type": "text", "text": f"{extra}[{spec}] turn {turn} in {os.getcwd()}: {text}"}}}})
        send({"id": number, "result": {"stopReason": "cancelled" if stop.is_set() else "end_turn"}})

    for line in sys.stdin:
        m = json.loads(line)
        number, method, params = m.get("id"), m.get("method"), m.get("params") or {}
        if method is None:
            answers.put(((m.get("result") or {}).get("outcome") or {}).get("optionId"))
        elif method == "initialize":
            send({"id": number, "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}, "authMethods": []}})
        elif method == "session/new":
            session = f"s-{os.getpid()}-{time.time_ns()}"
            with open(f"{store}/{session}", "w", encoding="utf-8"):
                pass
            send({"id": number, "result": {"sessionId": session}})
        elif method == "session/load" and os.path.exists(f"{store}/{params['sessionId']}"):
            send({"id": number, "result": {}})
        elif method == "session/prompt":
            threading.Thread(target=prompt, args=(number, params["sessionId"], text_of(params["prompt"])), daemon=True).start()
        elif method == "session/cancel":
            stop.set()
        elif number is not None:
            send({"id": number, "error": {"code": -32601, "message": f"no {method}"}})


what, rest = sys.argv[1], sys.argv[2:]
if what == "model":
    Model.log = open(rest[1], "a", buffering=1, encoding="utf-8")
    ThreadingHTTPServer(("127.0.0.1", int(rest[0])), Model).serve_forever()
elif what == "client":
    client(rest)
elif what == "agent":
    agent(rest[0], rest[-1])
