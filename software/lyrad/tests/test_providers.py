import json

import httpx
import jsonschema
import pytest

from lyrad.prompts import DIGEST_SCHEMA, REVIEW_SCHEMA
from lyrad.providers import LiteLLMProvider, MockProvider, ProviderError, example_from_schema
from lyrad.structured import StructuredOutputError, parse_json, structured_chat

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("schema", [REVIEW_SCHEMA, DIGEST_SCHEMA,
                                    {"type": "integer", "minimum": 3}])
def test_example_from_schema_is_valid(schema):
    jsonschema.validate(example_from_schema(schema), schema)


async def test_mock_scripted_then_schema():
    m = MockProvider(replies=["hello"])
    assert (await m.chat("x", [{"role": "user", "content": "hi"}])).text == "hello"
    c = await m.chat("x", [{"role": "user", "content": "hi"}], schema=DIGEST_SCHEMA)
    jsonschema.validate(json.loads(c.text), DIGEST_SCHEMA)
    v = await m.embed("e", ["cats and dogs", "dogs and cats", "tax law"])
    assert sum(a * b for a, b in zip(v[0], v[1], strict=True)) > 0.99


async def test_litellm_provider_sends_schema_and_key():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        if req.url.path == "/v1/embeddings":
            return httpx.Response(200, json={"data": [{"index": 1, "embedding": [0.0, 1.0]},
                                                      {"index": 0, "embedding": [1.0, 0.0]}]})
        return httpx.Response(200, json={
            "model": "lyra-main", "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            "choices": [{"message": {"content": '{"a": 1}'}}]})

    p = LiteLLMProvider("http://lite:4000/", "default", transport=httpx.MockTransport(handler))
    c = await p.chat("lyra-main", [{"role": "user", "content": "q"}], key="caller",
                     schema={"type": "object"})
    assert c.text == '{"a": 1}' and c.prompt_tokens == 5
    assert seen["auth"] == "Bearer caller"
    assert seen["body"]["response_format"]["type"] == "json_schema"
    assert await p.embed("lyra-embed", ["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]
    assert seen["auth"] == "Bearer default"


async def test_litellm_provider_http_error():
    p = LiteLLMProvider("http://lite", transport=httpx.MockTransport(
        lambda r: httpx.Response(429, text="rate limited")))
    with pytest.raises(ProviderError, match="429"):
        await p.chat("m", [])


def test_parse_json_variants():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Sure! {"a": [1, 2]} hope that helps') == {"a": [1, 2]}


async def test_structured_retry_then_success():
    m = MockProvider(replies=['{"summary": 3}', '{"summary": "ok", "key_terms": []}'])
    data, _ = await structured_chat(m, "x", [{"role": "user", "content": "q"}], DIGEST_SCHEMA)
    assert data == {"summary": "ok", "key_terms": []}
    assert "did not match" in m.calls[1]["messages"][-1]["content"]


async def test_structured_gives_up():
    m = MockProvider(replies=["nope", "still nope"])
    with pytest.raises(StructuredOutputError) as e:
        await structured_chat(m, "x", [{"role": "user", "content": "q"}], DIGEST_SCHEMA)
    assert e.value.text == "still nope"
