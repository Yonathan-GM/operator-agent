"""The same tools over the two transports: HTTP (/mcp, signed) and the relay (a fake one)."""
import asyncio
import io
import json
import time
import urllib.error
import urllib.request

import httpx
import pytest
from jsonschema import Draft202012Validator
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from frontdoor import auth
from frontdoor.app import create_app
from frontdoor.relay import Relay, RelayClient
from frontdoor.schemas import OUTPUT, TOOL_NAMES
from frontdoor.store import Store
from tests.test_operator_tools import event, session, stop

SECRET = "whsec_dGVzdC1zZWNyZXQ="


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "fd.sqlite3"))


def rpc(method, params=None):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}


def tool(name, args=None):
    return rpc("tools/call", {"name": name, "arguments": args or {}})


async def post(app, msg, *, msg_id="w1", secret=SECRET, age=0):
    raw, ts = json.dumps(msg).encode(), int(time.time()) - age
    headers = {"webhook-id": msg_id, "webhook-timestamp": str(ts),
               "webhook-signature": auth.sign_webhook(secret, msg_id, ts, raw)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t") as c:
        return await c.post("/mcp", content=raw, headers=headers)


def test_http_lists_and_answers_the_five_tools(store):
    async def go():
        app = create_app(store=store, secret=SECRET)
        listed = (await post(app, rpc("tools/list"), msg_id="l")).json()["result"]["tools"]
        assert {t["name"] for t in listed} == TOOL_NAMES \
            == {"describe", "start_session", "deliver", "status", "stop"}
        calls = [("describe", {}), ("start_session", session()), ("deliver", event()),
                 ("status", {}), ("stop", stop())]
        for name, args in calls:
            result = (await post(app, tool(name, args), msg_id=name)).json()["result"]
            assert result["isError"] is False
            Draft202012Validator(OUTPUT[name]).validate(result["structuredContent"])
            assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        bad = (await post(app, tool("deliver", {"kind": "tick"}), msg_id="bad")).json()["result"]
        assert bad["isError"] is True and "event_id" in bad["structuredContent"]["error"]
    asyncio.run(go())


def test_http_refuses_bad_or_old_signatures_and_never_acts_twice_on_a_webhook_id(store):
    async def go():
        app = create_app(store=store, secret=SECRET)
        assert (await post(app, tool("describe"), secret="whsec_d3Jvbmc=")).status_code == 401
        assert (await post(app, tool("describe"), age=301)).status_code == 401
        first = await post(app, tool("start_session", session("run-1")), msg_id="same")
        again = await post(app, tool("start_session", session("run-2")), msg_id="same")
        assert first.content == again.content
        assert store.get_session("run-2") is None
    asyncio.run(go())


class FakeRelay:
    """The relay's MCP server, with the tool names of docs/relay-tools.json."""

    def __init__(self):
        self.inbox, self.replies, self.acks = asyncio.Queue(), asyncio.Queue(), []

    async def __call__(self, request):
        assert request.headers["authorization"] == "Bearer relay-key"
        msg = await request.json()
        if "id" not in msg:
            return Response(status_code=202)
        data = {}
        if msg["method"] == "tools/call":
            name, args = msg["params"]["name"], msg["params"]["arguments"]
            if name == "endpoint_inbox_next":
                try:
                    data = {"item": await asyncio.wait_for(self.inbox.get(), args["wait_s"])}
                except TimeoutError:
                    data = {"item": None}
            elif name == "endpoint_inbox_ack":
                self.acks.append(args["message_id"])
            elif name == "endpoint_reply":
                await self.replies.put(args)
                data = {"status": "accepted"}
        return JSONResponse({"jsonrpc": "2.0", "id": msg["id"], "result": {
            "structuredContent": data, "content": [], "isError": False}})

    async def ask(self, mid, name, args=None, kind="call"):
        await self.inbox.put({"message_id": mid, "run_id": None, "kind": kind, "tool": name,
                              "args": args or {}, "deadline": time.time() + 10})
        reply = await asyncio.wait_for(self.replies.get(), 10)
        assert reply["message_id"] == mid
        return reply


def test_relay_answers_health_and_every_tool_once(store):
    import uvicorn

    async def go():
        acted = []

        async def work(ctx):
            acted.append(ctx.event["event_id"])

        fake = FakeRelay()
        server = uvicorn.Server(uvicorn.Config(
            _asgi(fake),
            host="127.0.0.1", port=0, log_level="warning"))
        serving = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        app = create_app(work, store=store, secret="unused-on-the-relay")
        relay = Relay(RelayClient(f"http://127.0.0.1:{port}/relay", "relay-key"), app, wait_s=0.2)
        running = asyncio.create_task(relay.run())
        try:
            health = await fake.ask("m0", "describe", kind="health")
            assert health["output"]["contract"] == "operator"
            assert health["output"]["contract_version"] == "1"
            assert (await fake.ask("m1", "start_session", session()))["output"]["accepted"] is True
            first = await fake.ask("m2", "deliver", event())
            assert first["output"]["status"] == "handled"
            assert await fake.ask("m2", "deliver", event()) == first    # same message again
            retry = await fake.ask("m3", "deliver", event())            # same event, new message
            assert retry["output"] == first["output"]
            assert (await fake.ask("m4", "status"))["output"]["state"] == "idle"
            assert (await fake.ask("m5", "deliver", {}))["error"]["code"] == "invalid_params"
            assert (await fake.ask("m6", "stop", stop()))["output"]["stopped"] is True
            assert (await fake.ask("m7", "status"))["output"]["state"] == "stopped"
            assert acted == ["e1"] and "m2" in fake.acks
        finally:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
            server.should_exit = True
            await serving
    asyncio.run(go())


class DroppingClient(RelayClient):
    """The real client; the network under it fails a number of times per call, with URLError."""

    def __init__(self, monkeypatch, drops, item=None):
        super().__init__("http://relay.test/relay", "relay-key")
        self.drops, self.tries, self.got, self.item = drops, {}, [], item
        monkeypatch.setattr(urllib.request, "urlopen", self._urlopen)

    def _urlopen(self, req, timeout=None):
        msg = json.loads(req.data)
        name, args = msg["params"].get("name", msg["method"]), msg["params"].get("arguments")
        self.tries[name] = self.tries.get(name, 0) + 1
        if self.tries[name] <= self.drops.get(name, 0):
            raise urllib.error.URLError("Temporary failure in name resolution")
        self.got.append((name, args, time.time()))
        data = {"status": "accepted"}
        if name == "endpoint_inbox_next":
            data, self.item = {"item": self.item}, None
            time.sleep(0.05)
        body = json.dumps({"result": {"structuredContent": data}}).encode()
        response = io.BytesIO(body)
        response.headers = {"Content-Type": "application/json"}
        return response

    def times(self, name):
        return [at for n, _, at in self.got if n == name]


def _item(seconds, **more):
    return {"message_id": "m1", "kind": "call", "tool": "deliver", "args": event(),
            "deadline": time.time() + seconds, **more}


def _relay(client, store, acted, work_s=0.0):
    async def work(ctx):
        acted.append(ctx.event["event_id"])
        await asyncio.sleep(work_s)

    app = create_app(work, store=store, secret="unused-on-the-relay")
    return Relay(client, app, wait_s=0.1), app


def test_reply_and_ack_are_sent_again_after_urlerror(store, monkeypatch):
    async def go():
        acted, client = [], DroppingClient(monkeypatch, {"endpoint_reply": 2, "endpoint_inbox_ack": 2})
        relay, app = _relay(client, store, acted, work_s=1.0)
        await app.state.tools.call("start_session", session())
        started = time.time()
        await relay.handle(_item(20))
        replies = [args for name, args, _ in client.got if name == "endpoint_reply"]
        assert [r["output"]["status"] for r in replies] == ["handled"] and acted == ["e1"]
        assert client.tries["endpoint_reply"] == 3 and len(client.times("endpoint_inbox_ack")) == 1
        # 1 s of work and waits of 0.5 and 1 s; the tries of the ack ran beside them.
        assert 2.4 < client.times("endpoint_reply")[0] - started < 4
    asyncio.run(go())


def test_tries_stop_at_the_deadline_and_the_work_is_kept_for_the_repeat(store, monkeypatch):
    async def go():
        acted, client = [], DroppingClient(monkeypatch, {"endpoint_reply": 10**6, "endpoint_inbox_ack": 10**6})
        relay, app = _relay(client, store, acted)
        await app.state.tools.call("start_session", session())
        item = _item(4)
        await relay.handle(item)
        assert client.tries["endpoint_reply"] >= 4 and time.time() < item["deadline"] + 0.5
        client.drops = {}  # the network is back and Sim Hours sends the item again
        await relay.handle(_item(20))
        assert len(client.times("endpoint_reply")) == 1 and acted == ["e1"]
    asyncio.run(go())


def test_reconnects_with_short_waits_after_urlerror(store, monkeypatch):
    async def go():
        client = DroppingClient(monkeypatch, {"initialize": 3}, _item(20))
        relay, app = _relay(client, store, [])
        await app.state.tools.call("start_session", session())
        started, running = time.time(), asyncio.create_task(relay.run())
        while not client.times("endpoint_reply") and time.time() - started < 10:
            await asyncio.sleep(0.05)
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        assert client.tries["initialize"] == 4 and relay.connects == 1
        assert client.times("endpoint_reply")[0] - started < 5  # 0.5 + 1 + 2 s of waits
    asyncio.run(go())


def _asgi(fake):
    async def endpoint(request):
        return await fake(request)
    return Starlette(routes=[Route("/relay", endpoint, methods=["POST"])])
