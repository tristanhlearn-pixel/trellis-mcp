"""Private Amazon Ergo chat with saved chats and a file system Ergo can build
HTML apps in. Talks to Ergo through OpenRouter (key stays on the phone).
Locked to the first network that opens it. No GPU; scales to zero."""
import asyncio
import contextvars
import hashlib
import io
import json
import mimetypes
import os
import posixpath
import time
import uuid
import zipfile

import modal

app = modal.App("ergo-chat")
HERE = os.path.dirname(os.path.abspath(__file__))
image = (modal.Image.debian_slim(python_version="3.12")
         .pip_install("fastapi==0.115.14", "httpx==0.28.1")
         .add_local_file(os.path.join(HERE, "ergo_page.html"), "/root/ergo_page.html"))
vol = modal.Volume.from_name("ergo-data", create_if_missing=True)
stops = modal.Dict.from_name("ergo-stops", create_if_missing=True)
live = modal.Dict.from_name("ergo-live", create_if_missing=True)
DATA = os.environ.get("ERGO_DATA", "/data")
MODEL = "amazon/ergo-1.0"
MAX_STEPS = 30
MAX_FILE = 2_000_000

SYSTEM = """You are Ergo, running in the user's private chat app on their phone.
You have a file system (tools: list_files, read_file, write_file, edit_file, delete_file).
When the user asks for an app, game, page, tool or anything visual, BUILD it as files:
- Put each project in its own folder, e.g. snake-game/index.html.
- Prefer ONE self-contained index.html with inline CSS and JS so it exports as a single file.
  External scripts from cdnjs.cloudflare.com, cdn.jsdelivr.net or unpkg.com are OK.
- Make it work well on a phone screen (touch controls, viewport meta, no hover-only UI).
- To change an existing app, read_file first, then use edit_file for small changes.
After building, reply briefly with what you made and the file path. The app shows Preview
and Download buttons for every HTML file, so do not paste the whole code into the chat.
For normal questions, just answer; don't create files unless it helps."""

TOOLS = [
    {"type": "function", "function": {
        "name": "list_files", "description": "List files, optionally inside a folder.",
        "parameters": {"type": "object", "properties": {
            "folder": {"type": "string", "description": "Folder path, empty for all."}}}}},
    {"type": "function", "function": {
        "name": "read_file", "description": "Read a text file.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "write_file", "description": "Create or overwrite a file with the full content.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "edit_file",
        "description": "Replace exact text in a file. old_text must appear exactly once.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "old_text": {"type": "string"},
            "new_text": {"type": "string"}}, "required": ["path", "old_text", "new_text"]}}},
    {"type": "function", "function": {
        "name": "delete_file", "description": "Delete a file.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
]

SANDBOX_CSP = "sandbox allow-scripts allow-forms allow-modals allow-popups allow-downloads"


def network_of(ip: str) -> str:
    if ":" in ip:  # IPv6 rotates; keep the /64 network
        return ":".join(ip.split(":")[:4])
    return ip


# Each network (home WiFi, work, etc.) gets its own chats and files.
SPACE = contextvars.ContextVar("space", default="default")


def space_root():
    return os.path.join(DATA, "spaces", SPACE.get())


def files_root():
    return os.path.join(space_root(), "files")


def chats_root():
    return os.path.join(space_root(), "chats")


def safe_path(p: str) -> str:
    p = (p or "").replace("\\", "/").strip().lstrip("/")
    p = posixpath.normpath(p) if p else ""
    if p in ("", ".") or p.startswith("..") or "/../" in f"/{p}/":
        raise ValueError(f"Bad path: {p!r}")
    return p


def reload():
    try:
        vol.reload()
    except Exception:
        pass


def commit():
    try:
        vol.commit()
    except Exception as e:
        print("commit skipped:", type(e).__name__)


def list_all(folder: str = ""):
    root = files_root()
    base = os.path.join(root, safe_path(folder)) if folder else root
    out = []
    if os.path.isdir(base):
        for d, _, fs in os.walk(base):
            for f in fs:
                full = os.path.join(d, f)
                out.append({"path": os.path.relpath(full, root).replace(os.sep, "/"),
                            "size": os.path.getsize(full),
                            "modified": os.path.getmtime(full)})
    return sorted(out, key=lambda x: x["path"])


def run_tool(name: str, args: dict):
    """Returns (result_text, event_dict_or_None)."""
    root = files_root()
    try:
        if name == "list_files":
            items = list_all(args.get("folder", ""))
            return (json.dumps([f"{i['path']} ({i['size']} bytes)" for i in items]) or "[]",
                    None)
        path = safe_path(args.get("path", ""))
        full = os.path.join(root, path)
        if name == "read_file":
            with open(full, encoding="utf-8", errors="replace") as f:
                text = f.read()
            return (text[:200_000], {"kind": "read", "path": path})
        if name == "write_file":
            content = str(args.get("content", ""))
            if len(content.encode()) > MAX_FILE:
                return ("Error: file too large (2 MB max).", None)
            os.makedirs(os.path.dirname(full) or root, exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(content)
            commit()
            return (f"Wrote {path} ({len(content)} chars).", {"kind": "write", "path": path})
        if name == "edit_file":
            with open(full, encoding="utf-8") as f:
                text = f.read()
            old = str(args.get("old_text", ""))
            n = text.count(old) if old else 0
            if n != 1:
                return (f"Error: old_text found {n} times; it must appear exactly once. "
                        "read_file and copy the exact text.", None)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text.replace(old, str(args.get("new_text", "")), 1))
            commit()
            return (f"Edited {path}.", {"kind": "edit", "path": path})
        if name == "delete_file":
            os.remove(full)
            commit()
            return (f"Deleted {path}.", {"kind": "delete", "path": path})
        return (f"Error: unknown tool {name}", None)
    except FileNotFoundError:
        return ("Error: file not found.", None)
    except Exception as e:
        return (f"Error: {e}", None)


def file_overview() -> str:
    items = list_all()
    if not items:
        return "\n\nThe file system is empty right now."
    lines = [f"- {i['path']} ({i['size']} bytes)" for i in items[:300]]
    more = f"\n...and {len(items) - 300} more" if len(items) > 300 else ""
    return ("\n\nFiles saved from earlier chats (they persist between chats; "
            "read_file before changing one):\n" + "\n".join(lines) + more)


async def call_model_stream(key: str, messages: list, on_delta=None) -> dict:
    """Streams from OpenRouter; calls on_delta(reasoning, content) as text arrives.
    Returns a non-streaming-shaped response."""
    import httpx
    reasoning, content, calls, usage = [], [], {}, {}
    payload = {"model": MODEL, "messages": messages, "tools": TOOLS, "stream": True,
               "usage": {"include": True}, "reasoning": {"exclude": False}}
    async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=20)) as c:
        async with c.stream("POST", "https://openrouter.ai/api/v1/chat/completions",
                            headers={"Authorization": f"Bearer {key}", "X-Title": "Ergo chat"},
                            json=payload) as r:
            if r.status_code != 200:
                text = (await r.aread()).decode(errors="replace")
                raise RuntimeError(f"OpenRouter {r.status_code}: {text[:400]}")
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                d = line[5:].strip()
                if d == "[DONE]":
                    break
                try:
                    j = json.loads(d)
                except Exception:
                    continue
                if j.get("error"):
                    e = j["error"]
                    raise RuntimeError(str(e.get("message", e) if isinstance(e, dict) else e))
                if j.get("usage"):
                    usage = j["usage"]
                for ch in j.get("choices") or []:
                    delta = ch.get("delta") or {}
                    changed = False
                    if delta.get("reasoning"):
                        reasoning.append(delta["reasoning"]); changed = True
                    if delta.get("content"):
                        content.append(delta["content"]); changed = True
                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(tc.get("index", 0),
                                                {"id": "", "type": "function",
                                                 "function": {"name": "", "arguments": ""}})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]
                    if changed and on_delta:
                        await on_delta("".join(reasoning), "".join(content))
    m = {"role": "assistant", "content": "".join(content)}
    if reasoning:
        m["reasoning"] = "".join(reasoning)
    if calls:
        m["tool_calls"] = [calls[i] for i in sorted(calls)]
    return {"choices": [{"message": m}], "usage": usage}


async def call_model(key: str, messages: list) -> dict:
    import httpx
    async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=20)) as c:
        r = await c.post("https://openrouter.ai/api/v1/chat/completions",
                         headers={"Authorization": f"Bearer {key}", "X-Title": "Ergo chat"},
                         json={"model": MODEL, "messages": messages, "tools": TOOLS,
                               "usage": {"include": True}})
    if r.status_code != 200:
        raise RuntimeError(f"OpenRouter {r.status_code}: {r.text[:400]}")
    j = r.json()
    if j.get("error"):
        raise RuntimeError(str(j["error"].get("message", j["error"])))
    return j


def usage_path():
    return os.path.join(space_root(), "usage.json")


def read_usage():
    try:
        with open(usage_path()) as f:
            return json.load(f)
    except Exception:
        return {"cost": 0.0, "tokens": 0}


def add_usage(cost: float, tokens: int):
    u = read_usage()
    u["cost"] = u.get("cost", 0) + cost
    u["tokens"] = u.get("tokens", 0) + tokens
    os.makedirs(space_root(), exist_ok=True)
    with open(usage_path(), "w") as f:
        json.dump(u, f)
    commit()


def load_chat(cid: str):
    p = os.path.join(chats_root(), f"{cid}.json")
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return json.load(f)


def save_chat(chat: dict):
    os.makedirs(chats_root(), exist_ok=True)
    chat["updated"] = time.time()
    with open(os.path.join(chats_root(), f"{chat['id']}.json"), "w") as f:
        json.dump(chat, f)
    commit()


def model_messages(c):
    msgs = [{k: v for k, v in m.items() if k != "think_secs"}
            for m in c["messages"][-80:] if not m.get("error")]
    # never start the window on an orphan tool result
    while msgs and msgs[0].get("role") == "tool":
        msgs.pop(0)
    return [{"role": "system", "content": SYSTEM + file_overview()}] + msgs


async def run_agent(space: str, cid: str, key: str):
    SPACE.set(space)
    reload()
    c = load_chat(cid)
    if not c:
        return
    total = 0.0
    tokens = 0
    c["run_tokens"] = 0
    c["run_cost"] = 0
    try:
        for _ in range(MAX_STEPS):
            if await stops.get.aio(cid):
                c["messages"].append({"role": "assistant", "content": "Stopped."})
                break
            last = [0.0]
            t0 = time.time()

            async def on_delta(reasoning, content, _last=last, _t0=t0):
                now = time.time()
                if now - _last[0] < 0.4:
                    return
                _last[0] = now
                try:
                    await live.put.aio(cid, {"reasoning": reasoning[-4000:], "content": content[-4000:],
                                             "secs": int(now - _t0)})
                except Exception:
                    pass
            j = await call_model_stream(key, model_messages(c), on_delta)
            try:
                await live.pop.aio(cid)
            except Exception:
                pass
            mm = j["choices"][0]["message"]
            if mm.get("reasoning"):
                mm["think_secs"] = int(time.time() - t0)
            u = j.get("usage") or {}
            step_cost = float(u.get("cost") or 0)
            step_tokens = int(u.get("total_tokens") or
                              (u.get("prompt_tokens") or 0) + (u.get("completion_tokens") or 0))
            total += step_cost
            tokens += step_tokens
            c["run_cost"], c["run_tokens"] = total, tokens
            add_usage(step_cost, step_tokens)
            m = j["choices"][0]["message"]
            m = {k: v for k, v in m.items() if v not in (None, "", []) and k != "refusal"}
            m["role"] = "assistant"
            c["messages"].append(m)
            calls = m.get("tool_calls") or []
            for tc in calls:
                fn = tc.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                result, _ = run_tool(fn.get("name", ""), args)
                c["messages"].append({"role": "tool", "tool_call_id": tc.get("id"),
                                      "content": result})
            c["status"] = "running"
            save_chat(c)
            if not calls:
                break
        else:
            c["messages"].append({"role": "assistant",
                                  "content": "I stopped after a lot of steps. Say \"continue\" to keep going."})
    except Exception as e:
        c["messages"].append({"role": "assistant", "content": str(e), "error": True})
    finally:
        for d in (stops, live):
            try:
                await d.pop.aio(cid)
            except Exception:
                pass
        c["status"] = "idle"
        c["last_cost"] = total
        c["last_tokens"] = tokens
        c["tokens"] = c.get("tokens", 0) + tokens
        c["cost"] = c.get("cost", 0) + total
        save_chat(c)


@app.function(image=image, volumes={DATA: vol}, timeout=3600, max_containers=10)
async def agent(space: str, cid: str, key: str):
    await run_agent(space, cid, key)


@app.function(image=image, volumes={DATA: vol}, max_containers=1, timeout=1800)
@modal.concurrent(max_inputs=20)
@modal.asgi_app()
def web():
    from fastapi import FastAPI, Request
    from fastapi.responses import HTMLResponse, JSONResponse, Response

    api = FastAPI()
    page_path = "/root/ergo_page.html" if os.path.exists("/root/ergo_page.html") \
        else os.path.join(HERE, "ergo_page.html")

    def caller_ip(req: Request) -> str:
        fwd = req.headers.get("x-forwarded-for", "")
        return (fwd.split(",")[0].strip() if fwd else "") or (req.client.host if req.client else "")

    @api.middleware("http")
    async def per_network(req: Request, call_next):
        net = network_of(caller_ip(req))
        SPACE.set(hashlib.sha256(net.encode()).hexdigest()[:16])
        return await call_next(req)

    @api.get("/")
    def page():
        with open(page_path) as f:
            return HTMLResponse(f.read())

    # ---------- chats ----------
    @api.get("/api/chats")
    def chats():
        reload()
        out = []
        if os.path.isdir(chats_root()):
            for fn in os.listdir(chats_root()):
                if fn.endswith(".json"):
                    try:
                        c = load_chat(fn[:-5])
                        out.append({"id": c["id"], "title": c.get("title", "Chat"),
                                    "updated": c.get("updated", 0),
                                    "running": c.get("status") == "running"})
                    except Exception:
                        pass
        return sorted(out, key=lambda c: -c["updated"])

    @api.get("/api/chats/{cid}")
    def chat_get(cid: str):
        reload()
        c = load_chat(cid) if cid.isalnum() else None
        if not c:
            return JSONResponse({"error": "not found"}, status_code=404)
        if c.get("status") == "running" and time.time() - c.get("updated", 0) > 900:
            c["status"] = "idle"
        if c.get("status") == "running":
            try:
                c["live"] = live.get(cid)
            except Exception:
                pass
        return c

    @api.delete("/api/chats/{cid}")
    def chat_delete(cid: str):
        p = os.path.join(chats_root(), f"{cid}.json")
        if cid.isalnum() and os.path.exists(p):
            os.remove(p)
            commit()
        return {"ok": True}

    @api.post("/api/chat")
    async def chat(req: Request):
        key = req.headers.get("x-openrouter-key", "").strip()
        if not key.startswith("sk-or-"):
            return JSONResponse({"error": "no key"}, status_code=401)
        body = await req.json()
        text = str(body.get("message", "")).strip()
        if not text:
            return JSONResponse({"error": "empty"}, status_code=400)
        reload()
        cid = str(body.get("chat_id") or "")
        c = load_chat(cid) if cid.isalnum() else None
        if c and c.get("status") == "running" and time.time() - c.get("updated", 0) < 900:
            return JSONResponse({"error": "busy"}, status_code=409)
        if not c:
            c = {"id": uuid.uuid4().hex, "title": text[:48], "messages": [], "cost": 0}
        c["messages"].append({"role": "user", "content": text})
        c["status"] = "running"
        save_chat(c)
        await agent.spawn.aio(SPACE.get(), c["id"], key)
        return {"id": c["id"], "title": c["title"]}

    @api.get("/api/usage")
    def usage():
        reload()
        return read_usage()

    @api.post("/api/usage/reset")
    def usage_reset():
        with open(usage_path(), "w") as f:
            json.dump({"cost": 0.0, "tokens": 0}, f)
        commit()
        return {"ok": True}

    @api.post("/api/stop/{cid}")
    async def stop(cid: str):
        if cid.isalnum():
            await stops.put.aio(cid, True)
        return {"ok": True}

    # ---------- files ----------
    @api.get("/api/files")
    def files():
        reload()
        return list_all()

    @api.get("/api/file")
    def file_text(path: str):
        try:
            full = os.path.join(files_root(), safe_path(path))
            with open(full, encoding="utf-8", errors="replace") as f:
                return Response(f.read(), media_type="text/plain; charset=utf-8")
        except Exception:
            return JSONResponse({"error": "not found"}, status_code=404)

    @api.delete("/api/file")
    def file_delete(path: str):
        try:
            os.remove(os.path.join(files_root(), safe_path(path)))
            commit()
        except Exception:
            pass
        return {"ok": True}

    def serve(path: str, download: bool):
        reload()
        try:
            p = safe_path(path)
        except ValueError:
            return Response("Bad path", status_code=400)
        full = os.path.join(files_root(), p)
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            return Response("Not found", status_code=404)
        with open(full, "rb") as f:
            data = f.read()
        mt = mimetypes.guess_type(full)[0] or "application/octet-stream"
        h = {"Content-Security-Policy": SANDBOX_CSP, "Cache-Control": "no-store"}
        if download:
            h["Content-Disposition"] = f'attachment; filename="{os.path.basename(full)}"'
        return Response(data, media_type=mt, headers=h)

    @api.get("/p/{path:path}")
    def preview(path: str):
        return serve(path, False)

    @api.get("/dl/{path:path}")
    def download(path: str):
        return serve(path, True)

    @api.get("/zip")
    def zip_folder(folder: str):
        try:
            items = list_all(folder)
        except ValueError:
            return Response("Bad path", status_code=400)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for i in items:
                z.write(os.path.join(files_root(), i["path"]), i["path"])
        name = (safe_path(folder).replace("/", "-")) + ".zip"
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    return api
