"""Synthetic conversations. The only gateway in these tests is an in-process HTTP double."""

import json
from typing import ClassVar
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from test_orchestrator import Flow, authorize, cmd
from test_orchestrator_runtime import INI, POSTGRES, seed
from test_orchestrator_runtime import isolated as isolated
from test_research import upload as upload
from test_video_analysis import analysis as analysis

from app.harness import agent_brain, model_router, planner
from app.models import CostEntry, OrchestratorRun, PlannerAttempt, Reservation


class Agent(Flow):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.agent = f"projects/{self.pid}/agent"
        self.mem = self.agent + "/memories"
        self.sessions = self.agent + "/sessions"

    def get(self, path, headers=None):
        r = self.c.get(path, headers=headers or self.h)
        assert r.status_code == 200, r.text
        return r.json()

    def chat(self):
        data = cmd()
        session = self.post(self.sessions, data, 201)
        assert self.post(self.sessions, data, 201) == session
        self.current = self.sessions + "/" + session["id"]
        self.send = self.current + "/messages"
        return session["id"]


@pytest.fixture
def a(workspace, monkeypatch):
    monkeypatch.setenv("SWANYO_ORCHESTRATOR_MODEL", "")
    return Agent(workspace)


def test_chat_and_gate(a):
    ident = a.item("viral_pool")
    a.chat()
    request = cmd(content="查看项目全景与排期空档")
    first = a.post(a.send, request)
    assert first == a.post(a.send, request)
    a.post(a.send, dict(request, content="other"), 409)
    assert [x["seq"] for x in first["messages"]] == [1, 2]
    reply = first["messages"][-1]
    assert [t["name"] for t in reply["tool_trace_json"]] == [
        "get_project_overview",
        "get_schedule_summary",
    ]
    assert reply["action_cards_json"][0]["type"] == "open_publish"
    a.post(a.send, cmd(content="hello", context_refs={"research_item_id": str(uuid4())}), 404)
    answer = a.post(a.send, cmd(content="用爆款池最新视频创建一条 B 线复刻任务"))["messages"][-1]
    assert answer["action_cards_json"][0]["research_item_id"] == ident
    assert a.get(a.base) == []
    url = a.current + "/actions/create-run"
    data = cmd(message_id=answer["id"])
    a.post(url, dict(data, track="a"), 422)
    a.post(url, cmd(message_id=reply["id"]), 409)
    run = a.post(url, data, 201)
    assert run["current_gate"] == "G1" and run["status"] == "waiting_gate"
    assert a.post(url, data, 201) == run == a.post(url, cmd(message_id=answer["id"]), 201)
    assert len(a.get(a.base)) == 1
    task = a.post(a.send, cmd(content="Which gates are blocked?"))
    assert task["active_run_id"] == run["id"]
    assert task["messages"][-1]["action_cards_json"][0]["run_id"] == run["id"]
    a.chat()
    a.post(a.current + "/actions/create-run", data, 404)


def test_memory_and_summary(a):
    a.chat()
    result = a.post(a.send, cmd(content="记住\uff1a以后所有短视频前 3 秒必须出现产品近景特写"))
    card = result["messages"][-1]["action_cards_json"][0]
    assert card["type"] == "propose_memory"
    assert not a.get(a.mem + "?status=active")
    assert a.get(a.mem)[0]["source"] == "agent_proposed"
    url = a.mem + "/" + card["memory_id"]
    r = a.c.patch(url, headers=a.h, json={"status": "active", "pinned": True})
    assert r.json()["pinned"]
    a.chat()
    assert "产品近景" in a.get(a.current)["context_memory_titles"][0]
    for i in range(14):
        res = a.post(a.send, cmd(content=f"查看记忆 {i}"))
    assert "产品近景" in res["messages"][-1]["content"]
    assert "查看记忆 0" in res["rolling_summary"]
    assert len(res["messages"]) == 28 and len(res["rolling_summary"]) <= 2400
    assert a.c.delete(url, headers=a.h).status_code == 409
    assert a.c.patch(url, headers=a.h, json={"status": "archived"}).is_success
    assert a.c.delete(url, headers=a.h).is_success


def test_import(a):
    item = dict(title="对白", category="avoid", content="减少旁白", pinned=True)
    a.post(a.mem, cmd(**item), 201)
    batch = cmd(
        format="json",
        items=[
            item,
            dict(item, title="变体"),
            dict(item, content="新内容"),
            dict(item, title="视角", content="采用第一视角"),
        ],
    )
    path = a.mem + "/import"
    preview = a.post(path, batch)
    assert preview["skipped"] == 3 and len(preview["items"]) == 1
    assert a.post(path, batch) == preview
    a.post(path, dict(batch, items=[item]), 409)
    md = cmd(format="markdown", text="# 开场\n- 场景开场\n- 场景开场\n## 结尾\n自然收束")
    result = a.post(path, md)
    assert result["skipped"] == 1 and len(result["items"]) == 2
    pending = a.get(a.mem + "?status=proposed")
    assert len(pending) == 3 and all(m["source"] == "imported" for m in pending)
    assert a.get(a.agent + "/status")["active_memories"] == 1
    for changes in (
        {"category": "bogus"},
        {"status": "active"},
        {"pinned": "true"},
        {"content": "a" * 2001},
        {"title": "a" * 121},
        {"content": "bad\u0000"},
        {"content": "API_KEY=do-not-store"},
    ):
        invalid = a.c.post(
            path, headers=a.h, json=cmd(format="json", items=[dict(item, **changes)])
        )
        assert invalid.status_code == 422 and "do-not-store" not in invalid.text
    a.post(path, cmd(format="json", items=[item] * 51), 422)
    for content in ["字" * 11000, "- bearer fake", "- bad\x07"]:
        a.post(path, cmd(format="markdown", text=content), 422)
    body = cmd(memory_ids=[x["id"] for x in pending], status="active")
    out = a.post(a.mem + "/batch-status", body)
    assert out == a.post(a.mem + "/batch-status", body)
    assert len(a.get(a.mem + "?status=active")) == 4
    assert len(a.get(a.mem + "?category=avoid&q=视角")) == 1
    a.post(a.mem + "/batch-status", dict(body, request_id=str(uuid4())), 409)


def test_approval_uses_the_reviewed_version(a):
    row = a.post(a.mem + "/import", cmd(format="markdown", text="保留环境声"))["items"][0]
    body = cmd(memory_ids=[row["id"]], status="active", reviewed_at={row["id"]: row["updated_at"]})
    edited = a.c.patch(
        a.mem + "/" + row["id"], headers=a.h, json={"content": "保留自然停顿"}
    ).json()
    a.post(a.mem + "/batch-status", body, 409)
    assert not a.get(a.mem + "?status=active")
    body["reviewed_at"][row["id"]] = edited["updated_at"]
    assert a.post(a.mem + "/batch-status", body)["items"][0]["status"] == "active"


def test_material_and_project_isolation(a, upload):
    a.chat()
    ref = upload("green")
    asset = upload("red", scope="internal_original", url=None)
    a.post(a.send, cmd(content="查素材", context_refs={"asset_version_id": ref["version_id"]}), 422)
    refs = {"asset_version_id": asset["version_id"]}
    result = a.post(a.send, cmd(content="查看素材并用爆款池建 B 线任务", context_refs=refs))
    msg = result["messages"][-1]
    assert "改选参考" in msg["content"] and not msg["action_cards_json"]
    assert msg["tool_trace_json"][0]["result"]["versions"] == 1
    assert not a.get(a.base)
    other = a.post("projects", dict(name="独立项目", product="示例"), 201)
    path = f"projects/{other['id']}/agent/"
    assert not a.get(path + "sessions")
    assert a.c.get(path + "sessions/" + result["id"], headers=a.h).status_code == 404
    a.post(path + "memories", cmd(title="调色", category="preference", content="低饱和"), 201)
    assert not a.get(a.mem)


def test_access(a):
    a.chat()
    answer = a.post(a.send, cmd(content="create a viral clone"))["messages"][-1]
    one = cmd(title="喜好", category="workflow", content="短句")
    url = a.mem + "/" + a.post(a.mem, one, 201)["id"]
    assert a.c.get(a.current, headers=a.guest).status_code == 404
    a.c.put(
        f"projects/{a.pid}/members", headers=a.h, json={"username": a.name, "role": "member"}
    ).raise_for_status()
    for path in (a.current, a.agent + "/status", a.mem, a.sessions):
        assert a.get(path, a.guest)
    for path, data in [
        (a.mem, one),
        (a.sessions, cmd()),
        (a.send, cmd(content="test")),
        (a.mem + "/import", cmd(format="markdown", text="一条")),
        (a.mem + "/batch-status", cmd(status="active", memory_ids=[str(uuid4())])),
        (a.current + "/actions/create-run", cmd(message_id=answer["id"])),
    ]:
        a.post(path, data, 403, a.guest)
    assert a.c.patch(url, headers=a.guest, json={"pinned": True}).status_code == 403
    assert a.c.delete(url, headers=a.guest).status_code == 403


@pytest.fixture
def wire(a, monkeypatch):
    key = "offline-test-credential"
    monkeypatch.setenv("SWANYO_API_KEY", key)
    monkeypatch.setenv("SWANYO_API_KEY_FILE", "")
    monkeypatch.setenv("SWANYO_ORCHESTRATOR_MODEL", "gpt-offline")
    monkeypatch.setenv("SWANYO_ORCHESTRATOR_RESERVE_CENTS", "40")
    monkeypatch.setenv("CREATIVE_PROVIDER", "swanyo")

    class LocalHTTP:
        status = 200
        calls: ClassVar[list] = []
        replies: ClassVar[list] = []

        def __init__(self, host, timeout):
            pass

        def request(self, method, path, body, headers):
            assert method == "POST" and path == "/v1/responses"
            assert headers["Authorization"] == "Bearer " + key
            req = json.loads(body)
            assert req["text"]["format"]["strict"] and key not in str(req)
            self.calls.append(req)

        def getresponse(self):
            return self

        def close(self):
            pass

        def getheader(self, name):
            return "0.01" if name == "X-Swanyo-Amount-USD" else None

        def read(self, limit):
            reply = self.replies.pop(0)
            return json.dumps(
                dict(
                    status="completed",
                    id="reply",
                    usage={"total_tokens": 42},
                    output=[
                        dict(
                            type="message",
                            content=[dict(type="output_text", text=json.dumps(reply))],
                        )
                    ],
                )
            ).encode()

    for module in (agent_brain, planner):
        monkeypatch.setattr(module, "HTTPSConnection", LocalHTTP)
    return LocalHTTP


def test_paid_chat(a, wire):
    status = a.get(a.agent + "/status")
    assert status["reserve_cents"] == 40 and status["model"] == "gpt-offline"
    for invalid in [
        {"governance": {"api_key": "offline-test-credential"}},
        {"extensions": {"swanyo_orchestrator_reserve_cents": 1}},
    ]:
        rejected = a.c.patch(f"projects/{a.pid}", headers=a.h, json={"pack_config": invalid})
        assert rejected.status_code == 422 and "credential" not in rejected.text
    assert "credential" not in str(status) and "https://" not in str(status)
    a.chat()
    a.post(a.mem + "/import", cmd(format="markdown", text="offline-test-credential"), 422)
    data = cmd(content="检查资料", brain_mode="swanyo", authorize_paid=True, max_tool_rounds=2)
    a.post(a.send, dict(data, authorize_paid=False), 409)
    a.post(a.send, dict(data, quote_id="old"), 409)
    a.post(a.send, data, 409)
    assert not wire.calls
    a.c.put(
        f"projects/{a.pid}/cost-budget", headers=a.h, json={"limit_cents": 800}
    ).raise_for_status()
    for i in range(14):
        a.post(
            a.mem,
            cmd(title=str(i), content="资料" + str(i), category="workflow", pinned=i == 0),
            201,
        )
    a.post(a.mem + "/import", cmd(format="markdown", text="待核的内容"))
    answer = dict(reply="已查到。", tool_calls=[], action_cards=[])
    for tool in ("get_project_overview", "list_editable_assets", "list_active_runs"):
        wire.replies.append(dict(answer, tool_calls=[dict(name=tool, query="", category=None)]))
    response = a.post(a.send, data)
    assert "credential" not in str(response)
    assert len(response["messages"][-1]["tool_trace_json"]) == 3
    assert len(wire.calls) == 3 and a.post(a.send, data) == response and len(wire.calls) == 3
    ctx = json.loads(wire.calls[0]["input"])["context"]
    assert len(ctx["L3"]) == 12 and ctx["L3"][0]["title"] == "0"
    assert "待核的内容" not in str(ctx)
    assert len(json.loads(wire.calls[-1]["input"])["read_results"]) == 2
    with a.session() as db:
        charges = list(db.scalars(select(CostEntry)))
        assert len(charges) == 3 and all(c.run_kind == "planner" for c in charges)
        assert sum(c.amount_cents for c in charges) == response["messages"][-1]["cost_cents"]
        assert all(r.released for r in db.scalars(select(Reservation)))
        assert not db.scalar(select(OrchestratorRun))
    for raw in (dict(answer, reply="offline-test-credential"), dict(answer, write=True)):
        wire.replies.append(raw)
        a.post(a.send, cmd(content="请求", brain_mode="swanyo", authorize_paid=True), 502)
        assert "offline-test-credential" not in str(a.get(a.current))
    a.post(a.send, cmd(content="库存", brain_mode="local"))


def test_planner_swanyo(a, analysis, wire, monkeypatch):
    jobs = []
    monkeypatch.setattr(planner, "enqueue", jobs.append)
    pack = {"governance": {"model_slots": {"orchestrator": "swanyo"}}}
    assert model_router.resolve_routes(pack)["orchestrator"].model == "gpt-offline"
    assert model_router.resolve_routes({})["orchestrator"].provider == "local"
    a.c.patch(f"projects/{a.pid}", headers=a.h, json={"pack_config": pack}).raise_for_status()
    a.start(track="b", research_item_id=analysis[0].split("/")[1], auto_advance=True)
    a.resolve("G1")
    w = a.advance()
    assert w["current_gate"] == "BUDGET" and not wire.calls
    a.resolve("BUDGET", authorization=authorize(w))
    wire.replies.append({"recommendation": "continue", "focus": "检查镜头"})
    with a.session() as db:
        planner.execute(db, jobs[0])
        planner.execute(db, jobs[0])
        assert db.get_one(PlannerAttempt, jobs[0]).charge_id
    assert len(wire.calls) == 1
    assert a.advance()["current_gate"] == "G1"
    monkeypatch.setenv("SWANYO_ORCHESTRATOR_MODEL", "invalid")
    assert not a.get(a.agent + "/status")["swanyo"]


@pytest.mark.skipif(not POSTGRES, reason="PostgreSQL migration")
@pytest.mark.parametrize("kind", ["memory", "session", "message"])
def test_migration(isolated, kind):
    config = Config(INI)
    old, new = "0023_draftpilot_schedule", "0024_agent_chat_memory"
    command.upgrade(config, old)
    command.upgrade(config, new)
    command.downgrade(config, old)
    command.upgrade(config, new)
    uid, pid, _ = seed(isolated)
    with isolated.begin() as conn:
        if kind == "memory":
            conn.execute(
                text("""INSERT INTO project_memories
                (id,project_id,created_by,category,title,content,source,created_at,updated_at)
                VALUES(:id,:pid,:uid,'retro','test','data','user_manual',now(),now())"""),
                dict(id=uuid4(), uid=uid, pid=pid),
            )
        else:
            sid = uuid4()
            conn.execute(
                text("""INSERT INTO orchestrator_sessions
                    (id, project_id, created_by, created_at, updated_at)
                    VALUES(:id,:pid,:uid,now(),now())"""),
                dict(id=sid, pid=pid, uid=uid),
            )
            if kind == "message":
                conn.execute(
                    text("""INSERT INTO orchestrator_messages
                    (id,session_id,project_id,seq,role,content,created_at)
                    VALUES(:id,:sid,:pid,1,'user','test',now())"""),
                    dict(id=uuid4(), sid=sid, pid=pid),
                )
    with pytest.raises(DBAPIError, match="refused"):
        command.downgrade(config, old)
