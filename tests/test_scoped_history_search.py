"""L0 history search result contract and optional disposable Postgres acceptance."""

import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from agent_service.clients.history_client import HistoryClient
from api_service.api.routes import internal_history
from api_service.infrastructure.database.session import api_tenant_scope

TOKEN = "only-for-unit-tests"


@pytest.mark.parametrize("code,status", [
    (400,"invalid_argument"), (422,"invalid_argument"), (403,"forbidden"),
    (404,"forbidden"), (429,"service_unavailable"), (503,"service_unavailable"),
])
def test_client_normalizes_failures(code, status):
    def handle(req):
        assert req.headers["x-internal-token"] == TOKEN
        assert req.url.path.endswith("/messages/search")
        return httpx.Response(code,json={"detail":"upstream error not for model"})
    with httpx.Client(base_url="http://api",transport=httpx.MockTransport(handle)) as http:
        client = HistoryClient("http://api",TOKEN,client=http)
        row = client.search_messages(uuid.uuid4(),uuid.uuid4(),uuid.uuid4(),query="CATL")
    assert row["status"] == status and not row["items"]
    assert "upstream error" not in str(row)


def make_app():
    app = FastAPI()
    app.include_router(internal_history.router)
    return app


def test_endpoint_rejects_invalid_selectors_and_override_fields(monkeypatch):
    monkeypatch.setattr(internal_history,"get_settings",lambda: SimpleNamespace(agent_internal_token=TOKEN))
    with TestClient(make_app()) as http:
        url = f"/internal/v1/conversations/{uuid.uuid4()}/messages/search"
        headers = {"x-internal-token":TOKEN,"x-tenant-id":str(uuid.uuid4()),"x-user-id":str(uuid.uuid4())}
        for payload in ({}, {"query":" "}, {"message_ids":["not-a-uuid"]},
                        {"query":"CATL","message_ids":[str(uuid.uuid4())]},
                        {"query":"CATL","user_id":str(uuid.uuid4())},
                        {"query":"CATL","conversation_id":str(uuid.uuid4())},
                        {"query":"CATL","limit":100}, {"query":"CATL","limit":True}):
            assert http.post(url,json=payload,headers=headers).status_code == 422
        assert http.post(url,json={"query":"catl"}).status_code == 401


@pytest.mark.skipif(os.environ.get("REQ007_TEST_POSTGRES") != "1",
                    reason="requires API database from disposable bootstrap")
def test_postgres_permission_search_exact_lookup_and_cursor():
    token = internal_history.get_settings().agent_internal_token
    tenant, other_tenant, owner, peer, outsider = [uuid.uuid4() for _ in range(5)]
    mine, same_user_other, same_tenant_peer, other = [uuid.uuid4() for _ in range(4)]
    now = datetime.now(timezone.utc)

    def setup(t,u,c,*,new_tenant=False,new_user=False):
        params = dict(t=t,u=u,c=c,email=f"{u}@fixture.invalid")
        with api_tenant_scope(t,u) as db:
            if new_tenant:
                db.execute(text("insert into tenants(id,name) values (:t,'fixture')"),params)
            if new_user:
                db.execute(text("insert into users(id,tenant_id,email,password_hash) values (:u,:t,:email,'fixture')"),params)
            db.execute(text("insert into conversations(id,tenant_id,user_id) values (:c,:t,:u)"),params)

    def add(t,u,c,content,age,role="user",status="done"):
        mid, req = uuid.uuid4(),uuid.uuid4()
        with api_tenant_scope(t,u) as db:
            db.execute(text("""insert into messages(id,tenant_id,user_id,conversation_id,request_id,
                         role,status,content,created_at) values (:mid,:t,:u,:c,:req,:role,:status,:content,:at)"""),
                       dict(mid=mid,t=t,u=u,c=c,req=req,role=role,status=status,content=content,
                            at=now + timedelta(seconds=age)))
        return str(mid), req

    setup(tenant,owner,mine,new_tenant=True,new_user=True)
    setup(tenant,owner,same_user_other)
    setup(tenant,peer,same_tenant_peer,new_user=True)
    setup(other_tenant,outsider,other,new_tenant=True,new_user=True)
    newest,_ = add(tenant,owner,mine,"prefix " * 400 + "catl%_123",2)
    older,req = add(tenant,owner,mine,"CATL%_123 result",1,role="assistant")
    add(tenant,owner,mine,"CATLXX123 is not the literal keyword",3)
    add(tenant,owner,mine,"CATL%_123 partial",4,status="running")
    own_foreign,_ = add(tenant,owner,same_user_other,"CATL%_123 private in other room",5)
    peer_foreign,_ = add(tenant,peer,same_tenant_peer,"CATL%_123 same tenant private",6)
    cross_tenant,_ = add(other_tenant,outsider,other,"CATL%_123 different tenant",7)

    with TestClient(make_app(),base_url="http://api") as http:
        client = HistoryClient("http://api",token,client=http)
        def search(**kw):
            return client.search_messages(tenant,owner,mine,**kw)
        page = search(query="CATL%_123",limit=1)
        assert page["status"] == "truncated" and page["has_more"]
        assert set(page["truncation_reasons"]) == {"limit","content_limit"}
        first, = page["items"]
        assert first["id"] == newest and "catl%_123" in first["content"] and first["content_offset"] > 0
        page2 = search(query="CATL%_123",limit=1,after_message_id=page["next_after_message_id"])
        assert page2["status"] == "ok" and not page2["has_more"]
        assert page2["items"][0]["id"] == older and page2["items"][0]["role"] == "assistant"
        assert datetime.fromisoformat(page2["items"][0]["created_at"]).tzinfo is not None
        assert search(query="CATL%_123",exclude_request_id=req)["count"] == 1
        assert search(query="CATL%_123",after_message_id=own_foreign)["status"] == "invalid_argument"
        ids = search(message_ids=[older,own_foreign,peer_foreign,cross_tenant])
        assert [r["id"] for r in ids["items"]] == [older]
        assert search(message_ids=[own_foreign,peer_foreign,cross_tenant])["status"] == "not_found"
        assert client.search_messages(tenant,peer,mine,query="CATL")["status"] == "forbidden"
        assert client.search_messages(other_tenant,outsider,mine,query="CATL")["status"] == "forbidden"
