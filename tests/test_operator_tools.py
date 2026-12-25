"""The five tools of operator contract v1, called as both transports call them (Tools.call)."""
import asyncio
import json
import sqlite3
import time

import pytest
from jsonschema import Draft202012Validator

from frontdoor.gate import Stopped, WriteUncertain
from frontdoor.schemas import OUTPUT
from frontdoor.store import Store
from frontdoor.tools import Tools

NOW = "2026-12-25T09:00:00Z"


def session(run_id="run-1", **extra):
    return {"run_id": run_id, "client_name": "Client", "brief": "sell pilots",
            "goal": {"text": "book calls", "measure": "calls booked"},
            "world": {"mcp_url": "https://world.test/mcp", "operator_token": f"token-{run_id}",
                      "expires_at": "2026-12-26T00:00:00Z"},
            "virtual_now": NOW, **extra}


def event(event_id="e1", kind="tick", **payload):
    return {"event_id": event_id, "kind": kind, "virtual_now": NOW, "payload": payload}


def stop(stop_id="s1"):
    return {"stop_id": stop_id, "reason": "owner", "virtual_now": NOW}


@pytest.fixture
def db(tmp_path):
    return str(tmp_path / "fd.sqlite3")


async def call(tools, name, args=None):
    """Every answer in these tests is checked against the contract's output schema."""
    out = await tools.call(name, args or {})
    Draft202012Validator(OUTPUT[name]).validate(out)
    return out


def rows(db, sql):
    with sqlite3.connect(db) as c:
        return c.execute(sql).fetchall()


# ---- describe / status ------------------------------------------------------
def test_describe_exact_strings(db):
    started = time.monotonic()
    out = asyncio.run(call(Tools(Store(db)), "describe"))
    assert time.monotonic() - started < 5
    assert out["contract"] == "operator"
    assert out["contract_version"] == "1" and isinstance(out["contract_version"], str)
    assert out["name"] and out["version"]


def test_status_answers_while_work_is_running(db):
    async def go():
        release = asyncio.Event()

        async def work(ctx):
            await release.wait()

        tools = Tools(Store(db), work, deliver_wait_s=0.05)
        assert (await call(tools, "status"))["state"] == "idle"
        await call(tools, "start_session", session())
        await call(tools, "deliver", event())
        started = time.monotonic()
        assert await call(tools, "status") == {"state": "working", "in_flight": ["e1"]}
        assert time.monotonic() - started < 5
        release.set()
        await tools._work[("run-1", "e1")][0]
        assert (await call(tools, "status"))["state"] == "idle"
        await call(tools, "stop", stop())
        assert (await call(tools, "status"))["state"] == "stopped"
    asyncio.run(go())


# ---- start_session ----------------------------------------------------------
def test_start_session_stores_every_field(db):
    async def go():
        store = Store(db)
        out = await call(Tools(store), "start_session",
                         session(products=["p"], owner_brief_id="b1", deadline_at="x"))
        assert out["accepted"] is True
        s = store.get_session("run-1")
        assert json.loads(s["brief"]) == "sell pilots"
        assert json.loads(s["goal"]) == {"text": "book calls", "measure": "calls booked"}
        assert s["mcp_url"] == "https://world.test/mcp"
        assert s["operator_token"] == "token-run-1"
        assert json.loads(s["expires_at"]) == "2026-12-26T00:00:00Z"
        request = json.loads(s["request"])
        assert request["products"] == ["p"] and request["owner_brief_id"] == "b1"
        assert request["deadline_at"] == "x" and request["virtual_now"] == NOW
        assert "token-run-1" not in s["request"]
    asyncio.run(go())


def test_duplicate_run_id_returns_first_answer_and_changes_nothing(db):
    async def go():
        tools = Tools(Store(db))
        first = await call(tools, "start_session", session())
        changed = {**session(), "brief": "something else"}
        assert await call(tools, "start_session", changed) == first
        # and after a restart
        assert await call(Tools(Store(db)), "start_session", changed) == first
    asyncio.run(go())
    assert rows(db, "SELECT run_id, brief FROM sessions") == [("run-1", '"sell pilots"')]


def test_duplicate_run_id_does_not_reopen_a_stopped_run(db):
    async def go():
        tools = Tools(Store(db))
        await call(tools, "start_session", session())
        await call(tools, "stop", stop())
        await call(tools, "start_session", session())
        assert (await call(tools, "status"))["state"] == "stopped"
    asyncio.run(go())


def test_bad_input_names_the_field_and_never_the_token(db):
    bad = {**event(), "payload": "secret-token"}
    with pytest.raises(ValueError) as e:
        asyncio.run(Tools(Store(db)).call("deliver", bad))
    assert "payload" in str(e.value) and "secret-token" not in str(e.value)


# What Check contract sent on 24 Dec: "check-<field>" values and a world without operator_token.
SYNTHETIC = {"run_id": "check-run_id", "client_name": "check-client_name", "brief": "check-brief",
             "goal": {"text": "check-text", "measure": "check-measure"},
             "world": {"mcp_url": "check-mcp_url", "expires_at": "2026-01-05T08:00:00+00:00"},
             "virtual_now": "2026-01-05T08:00:00+00:00"}


@pytest.mark.parametrize("args", [
    SYNTHETIC,
    {**SYNTHETIC, "owner_brief_id": None, "products": {"any": "shape"}, "deadline_at": 5,
     "never_heard_of": [1]},
    {**SYNTHETIC, "world": {"mcp_url": "http://127.0.0.1:1/nothing-here", "operator_token": "t",
                            "expires_at": None, "extra": 1}},
    {**SYNTHETIC, "world": "check-world", "goal": None, "brief": {"a": 1}},
    {**SYNTHETIC, "world": None, "client_name": 7, "run_id": 7},
    {"run_id": "only"},
    {},
])
def test_start_session_accepts_a_synthetic_world_without_contacting_it(db, monkeypatch, args):
    import socket

    def no_network(*a, **k):
        raise AssertionError("start_session must not touch the network")

    async def go():
        monkeypatch.setattr(socket.socket, "connect", no_network)
        monkeypatch.setattr(socket, "getaddrinfo", no_network)
        tools = Tools(Store(db))
        started = time.monotonic()
        first = await call(tools, "start_session", args)
        assert first["accepted"] is True and time.monotonic() - started < 2
        assert await call(tools, "start_session", args) == first
        # the rest of the contract check, in its order
        assert (await call(tools, "deliver", event("check-event_id", "check-kind")))["status"] \
            == "ignored"
        assert (await call(tools, "status"))["state"] == "idle"
        assert (await call(tools, "stop", stop("check-stop_id")))["stopped"] is True
    asyncio.run(go())
    [(request,)] = rows(db, "SELECT request FROM sessions")
    if isinstance(args.get("world"), dict):
        recorded = json.loads(request)["world"]
        assert recorded == {k: v for k, v in args["world"].items() if k != "operator_token"}


def test_start_session_logs_field_names_but_no_values(db, caplog):
    odd = {**SYNTHETIC, "world": {"token": "secret-token"}}
    asyncio.run(Tools(Store(db)).call("start_session", odd))
    assert "operator_token" in caplog.text and "'token'" in caplog.text
    assert "secret-token" not in caplog.text


# ---- deliver ----------------------------------------------------------------
def test_event_is_on_disk_before_the_work_and_the_answer(db):
    seen = []

    async def work(ctx):
        seen.append(rows(db, "SELECT event_id, payload FROM events"))  # another connection
        ctx.add_usage(10, 5, 0.25)
        return {"summary": "done"}

    async def go():
        tools = Tools(Store(db), work)
        await call(tools, "start_session", session())
        return await call(tools, "deliver", event(a=1))
    out = asyncio.run(go())
    assert seen == [[("e1", '{"a": 1}')]]
    assert out == {"event_id": "e1", "status": "handled", "ack": "handled", "summary": "done",
                   "usage": {"tokens_in": 10, "tokens_out": 5, "cost_usd": 0.25}}


def test_duplicate_event_id_acts_once_same_answer(db):
    acted = []

    async def work(ctx):
        acted.append(ctx.event["event_id"])
        await asyncio.sleep(0.05)
        return {"summary": f"run {len(acted)}"}

    async def go():
        tools = Tools(Store(db), work)
        await call(tools, "start_session", session())
        # two copies at once, one later, one after a restart
        first, second = await asyncio.gather(call(tools, "deliver", event()),
                                             call(tools, "deliver", event()))
        later = await call(tools, "deliver", event())
        restarted = await call(Tools(Store(db), work), "deliver", event())
        assert first == second == later == restarted
    asyncio.run(go())
    assert acted == ["e1"]


def test_deferred_while_work_continues_and_repeat_keeps_that_answer(db):
    async def go():
        release, acted = asyncio.Event(), []

        async def work(ctx):
            acted.append(1)
            ctx.add_usage(7, 0, 0.5)
            await release.wait()
            return {"summary": "finished later"}

        store = Store(db)
        tools = Tools(store, work, deliver_wait_s=0.05)
        await call(tools, "start_session", session())
        first = await call(tools, "deliver", event())
        assert first["status"] == "deferred"
        assert first["usage"] == {"tokens_in": 7, "tokens_out": 0, "cost_usd": 0.5}
        release.set()
        await tools._work[("run-1", "e1")][0]
        row = store.get_event("run-1", "e1")
        assert row["state"] == "done" and "finished later" in row["result"]
        assert await call(tools, "deliver", event()) == first
        assert acted == [1]
    asyncio.run(go())


def test_same_event_id_in_another_run_is_another_event(db):
    acted = []

    async def work(ctx):
        acted.append(ctx.session["run_id"])

    async def go():
        tools = Tools(Store(db), work)
        for run_id in ("run-1", "run-2"):
            await call(tools, "start_session", session(run_id))
            await call(tools, "deliver", event())
    asyncio.run(go())
    assert acted == ["run-1", "run-2"]


def test_deliver_answers_that_are_not_handled(db):
    async def broken(ctx):
        raise RuntimeError("boom")

    async def go():
        no_loop = Tools(Store(db))
        assert (await call(no_loop, "deliver", event("early")))["status"] == "ignored"
        await call(no_loop, "start_session", session())
        assert (await call(no_loop, "deliver", event("a")))["status"] == "accepted"
        out = await call(Tools(Store(db), broken), "deliver", event("b"))
        assert out["status"] == "accepted" and "RuntimeError" in out["summary"]
        out = await call(Tools(Store(db), broken), "deliver", event("c", kind="other"))
        assert out["status"] == "ignored"
    asyncio.run(go())


def test_summary_is_cut_to_2000_chars(db):
    async def work(ctx):
        return {"summary": "x" * 5000}

    async def go():
        tools = Tools(Store(db), work)
        await call(tools, "start_session", session())
        assert len((await call(tools, "deliver", event()))["summary"]) == 2000
    asyncio.run(go())


def test_restart_takes_up_unfinished_events_and_repeats_no_write(db):
    sent = []

    async def go():
        async def send(tool, args):
            sent.append(args)
            return {"ok": True}

        async def dies_after_sending(ctx):
            await ctx.write("mail.send", {"to": "a@x.test"}, "mail:a", send)
            await asyncio.Event().wait()

        async def finishes(ctx):
            return {"summary": str(await ctx.write("mail.send", {"to": "a@x.test"}, "mail:a", send))}

        tools = Tools(Store(db), dies_after_sending, deliver_wait_s=0.05)
        await call(tools, "start_session", session())
        await call(tools, "deliver", event())
        await tools.close()

        store = Store(db)
        tools = Tools(store, finishes)
        assert tools.recover() == 1
        await tools._work[("run-1", "e1")][0]
        assert store.get_event("run-1", "e1")["state"] == "done"
    asyncio.run(go())
    assert sent == [{"to": "a@x.test"}]


# ---- stop -------------------------------------------------------------------
def test_stop_blocks_every_later_world_write(db):
    sent = []

    async def send(tool, args):
        sent.append(tool)
        return {}

    async def go():
        tools = Tools(Store(db))
        await call(tools, "start_session", session())
        await tools.gate.write("run-1", "mail.send", {}, "k1", send)
        assert await call(tools, "stop", stop()) == {"stopped": True, "open_actions": 0}
        with pytest.raises(Stopped):
            await tools.gate.write("run-1", "mail.send", {}, "k2", send)
        with pytest.raises(Stopped):  # the flag is on disk: a restart does not lift it
            await Tools(Store(db)).gate.write("run-1", "mail.send", {}, "k3", send)
    asyncio.run(go())
    assert sent == ["mail.send"]


def test_stop_ends_running_and_waiting_work_without_writes(db):
    sent, started = [], []

    async def go():
        go_on = asyncio.Event()

        async def send(tool, args):
            sent.append(tool)

        async def work(ctx):
            started.append(ctx.event["event_id"])
            await go_on.wait()
            await ctx.write("mail.send", {}, "k", send)

        store = Store(db)
        tools = Tools(store, work, deliver_wait_s=0.05)
        await call(tools, "start_session", session())
        await call(tools, "deliver", event("running"))
        await call(tools, "deliver", event("waiting"))
        await call(tools, "stop", stop())
        go_on.set()
        await asyncio.gather(*[task for task, _ in tools._work.values()])
        assert [store.get_event("run-1", e)["state"] for e in ("running", "waiting")] \
            == ["ignored", "ignored"]
        assert (await call(tools, "deliver", event("after")))["status"] == "ignored"
        assert Tools(Store(db), work).recover() == 0
    asyncio.run(go())
    assert sent == [] and started == ["running"]


def test_stop_waits_for_a_write_on_the_wire_and_counts_what_is_left(db):
    async def go():
        async def slow(tool, args):
            await asyncio.sleep(args["s"])
            return {}

        tools = Tools(Store(db), stop_wait_s=0.3)
        await call(tools, "start_session", session())
        quick = asyncio.create_task(tools.gate.write("run-1", "t", {"s": 0.1}, "quick", slow))
        hung = asyncio.create_task(tools.gate.write("run-1", "t", {"s": 60}, "hung", slow))
        await asyncio.sleep(0.02)
        out = await call(tools, "stop", stop())
        assert quick.done() and out == {"stopped": True, "open_actions": 1}
        hung.cancel()
        await asyncio.gather(quick, hung, return_exceptions=True)
    asyncio.run(go())


def test_duplicate_stop_id_returns_first_answer(db):
    async def go():
        async def fails(tool, args):
            raise ConnectionError

        tools = Tools(Store(db))
        await call(tools, "start_session", session())
        with pytest.raises(ConnectionError):
            await tools.gate.write("run-1", "t", {}, "k", fails)
        first = await call(tools, "stop", stop())
        assert first == {"stopped": True, "open_actions": 1}
        tools.store.end_write("run-1", "k", "done")  # a recount would now say 0
        assert await call(tools, "stop", stop()) == first
        assert await call(Tools(Store(db)), "stop", stop()) == first
    asyncio.run(go())
    assert rows(db, "SELECT COUNT(*) FROM stops") == [(1,)]


def test_same_stop_id_stops_the_next_run_too(db):
    """Sim Hours reused ids across runs in Week 2: a stop must never be taken for an old one."""
    async def go():
        tools = Tools(Store(db))
        for run_id in ("run-1", "run-2"):
            await call(tools, "start_session", session(run_id))
            assert (await call(tools, "status"))["state"] == "idle"
            await call(tools, "stop", stop("same"))
            assert (await call(tools, "status"))["state"] == "stopped"
    asyncio.run(go())


# ---- the send ledger --------------------------------------------------------
def test_write_happens_once_per_key_and_unknown_outcome_is_not_repeated(db):
    sent = []

    async def go():
        async def send(tool, args):
            sent.append(tool)
            if tool == "lost":
                raise TimeoutError
            return {"id": 7}

        tools = Tools(Store(db))
        await call(tools, "start_session", session())
        for _ in range(2):
            assert await tools.gate.write("run-1", "ok", {}, "k1", send) == {"id": 7}
        with pytest.raises(TimeoutError):
            await tools.gate.write("run-1", "lost", {}, "k2", send)
        with pytest.raises(WriteUncertain):
            await tools.gate.write("run-1", "lost", {}, "k2", send)
    asyncio.run(go())
    assert sent == ["ok", "lost"]


def test_database_is_private(db):
    import os
    Store(db)
    assert os.stat(db).st_mode & 0o077 == 0
