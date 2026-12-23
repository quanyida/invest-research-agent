import json

import httpx

from gateway_capture import Gateway

MODEL="deepseek/deepseek-v4.1-flash-1214"


def test_wire_usage_tool_trace_and_no_reasoning_stored(tmp_path):
    stream=[
        {"choices":[{"delta":{"reasoning_content":"HIDDEN_TEST_MARKER"}}]},
        {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"tool-1",
             "function":{"name":"search_conversation_history","arguments":"{}"}}]}}]},
        {"choices":[],"usage":{"completion_tokens":17,"prompt_tokens":15,
            "completion_tokens_details":{"reasoning_tokens":8}}},
    ]
    def upstream(request):
        payload=json.loads(request.content)
        assert payload["enable_thinking"] is True and payload["temperature"]==.2
        assert payload["stream_options"]["include_usage"] is True
        return httpx.Response(200,headers={"Content-Type":"text/event-stream"},
            text="".join("data: "+json.dumps(event)+"\n\n" for event in stream)+"data: [DONE]\n\n")
    out=tmp_path/"wire.jsonl"
    g=Gateway("https://example.invalid/v1","fake-test-key",MODEL,out)
    g.client.close()
    g.client=httpx.Client(transport=httpx.MockTransport(upstream))
    with g,g.activate("Q01",1,"on",question="q"):
        result=httpx.post(g.url+"/chat/completions",json=dict(model=MODEL,enable_thinking=True,
            temperature=.2,max_completion_tokens=8192,stream=True,messages=[
            {"role":"user","content":"q"},{"role":"tool","tool_call_id":"prior","content":"context"}]))
        assert result.status_code==200
        assert "HIDDEN_TEST_MARKER" in result.text
    saved=out.read_text("utf8")
    assert "HIDDEN_TEST_MARKER" not in saved and "fake-test-key" not in saved
    row=json.loads(saved)
    assert row["case_id"]=="Q01" and row["usage"]["completion_tokens_details"]["reasoning_tokens"]==8
    assert row["tool_calls"][0]["tool"]=="search_conversation_history"
    assert row["tool_results"]==[{"tool_call_id":"prior","output":"context"}]
