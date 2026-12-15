"""REQ-MEM-001: replay extraction against adversarial model responses."""
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'services/memory-service'))
from memsvc.v3 import extraction


@pytest.fixture
def extract(monkeypatch):
    async def run(text, rows, *, request_id='request', repo=None, assistant='收到。'):
        response = MagicMock()
        response.json.return_value = {'items': [
            {'role': 'user', 'content': text}, {'role': 'assistant', 'content': assistant},
        ]}
        http = MagicMock()
        http.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
        monkeypatch.setattr(extraction.httpx, 'AsyncClient', http)
        monkeypatch.setattr(extraction, '_complete', AsyncMock(return_value=json.dumps(rows, ensure_ascii=False)))
        repo = repo or AsyncMock()
        repo.append_memory.return_value = {'action': 'insert'}
        embedder = AsyncMock()
        embedder.embed.side_effect = lambda texts: [[1.0] for _ in texts]
        await extraction.process_extraction_job(
            repo=repo, embedder=embedder, llm={'model': 'fixture'}, api_url='http://fixture',
            api_token='fixture', user_id='user', tenant_id='tenant', request_id=request_id,
        )
        return [call.kwargs for call in repo.append_memory.await_args_list]
    return run


def candidate(subject, dimension, content, quote, *, kind='user_viewpoint', stance='bullish'):
    return dict(memory_type=kind, subject=subject, dimension=dimension, content=content,
                quote=quote, source_kind='user_explicit', stance=stance)


@pytest.mark.asyncio
async def test_comparison_does_not_become_an_opinion_about_either_company(extract):
    text = '新易盛的 800G 出货量第二，但毛利率比旭创低。腾讯我减了一半'
    rows = [candidate('中际旭创', 'fundamental', '用户认为中际旭创的毛利率更高', '毛利率比旭创低'),
            candidate('新易盛', 'fundamental', '用户认为新易盛盈利能力较弱', '毛利率比旭创低')]
    writes = await extract(text, rows)
    assert [(w['memory_type'], w['subject'], w['dimension']) for w in writes] == [
        ('fact', '300502', 'comparison'), ('fact', '00700.HK', 'trade')]
    assert '旭创低' in writes[0]['content']
    assert '减了一半' in writes[1]['content']


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['那继续不碰，逻辑没变', '继续不买，观点不变。'])
async def test_unanchored_unchanged_refusal_adds_no_new_memory(extract, text):
    writes = await extract(text, [candidate('', 'buy_intent', '用户仍然拒绝买入', text, stance='bearish')])
    assert writes == []


@pytest.mark.asyncio
@pytest.mark.parametrize('text,subject,quote', [
    ('光伏我继续不碰，产能过剩没解决', '光伏', '光伏我继续不碰'),
    ('那继续不买，因为现在现金不够', '', '那继续不买'),
    ('我改主意了，现在买腾讯', '腾讯', '现在买腾讯'),
])
async def test_restatement_guard_keeps_new_reasons_and_explicit_actions(extract, text, subject, quote):
    writes = await extract(text, [candidate(subject, 'buy_intent', '用户认为'+text, quote)])
    assert writes


@pytest.mark.asyncio
async def test_hold_does_not_turn_into_adding_or_bearishness(extract):
    text = 'NVDA 我继续持有，不打算动'
    writes = await extract(text, [candidate('NVDA', 'buy_intent', '用户继续持有NVDA', '我继续持有')])
    assert len(writes) == 1
    assert writes[0]['stance'] == 'neutral'
    assert '持有' in writes[0]['content']


@pytest.mark.asyncio
async def test_refusal_and_hold_keep_both_meanings(extract):
    writes = await extract('NVDA 我继续持有，但不加仓', [])
    assert len(writes) == 1
    assert writes[0]['stance'] == 'bearish'
    assert '持有' in writes[0]['content'] and '不加仓' in writes[0]['content']


@pytest.mark.asyncio
async def test_viewpoint_retry_key_survives_model_paraphrase_but_not_new_requests(extract):
    text = '我看好英伟达，护城河很强'
    first = await extract(text, [candidate('英伟达', 'fundamental', '用户认为英伟达护城河很强', '我看好英伟达')])
    retry = await extract(text, [candidate('NVDA', 'fundamental', '用户认为NVDA具备强护城河', '护城河很强')])
    later = await extract(text, [candidate('NVDA', 'fundamental', '用户认为NVDA具备强护城河', '护城河很强')], request_id='next')
    assert first[0]['event_key'] == retry[0]['event_key']
    assert later[0]['event_key'] != retry[0]['event_key']


@pytest.mark.asyncio
async def test_independent_facts_with_same_subject_are_not_collapsed(extract):
    text = '英伟达数据中心收入创新高。英伟达发布新芯片'
    writes = await extract(text, [
        candidate('英伟达', 'event', '英伟达数据中心收入创新高', '英伟达数据中心收入创新高', kind='fact'),
        candidate('英伟达', 'event', '英伟达发布新芯片', '英伟达发布新芯片', kind='fact'),
    ])
    assert len(writes) == 2
    assert writes[0]['event_key'] != writes[1]['event_key']


@pytest.mark.asyncio
async def test_holding_with_a_new_addition_plan_keeps_the_addition(extract):
    text = 'NVDA 我继续持有，准备加仓'
    writes = await extract(text, [candidate('NVDA', 'buy_intent', '用户继续持有并准备加仓NVDA', text)])
    assert len(writes) == 1
    assert writes[0]['stance'] == 'bullish'
    assert '加仓' in writes[0]['content']


@pytest.mark.asyncio
async def test_different_viewpoint_dimensions_get_distinct_events(extract):
    writes = await extract('我看好英伟达，但估值偏贵', [
        candidate('NVDA', 'fundamental', '用户认为英伟达基本面好', '我看好英伟达'),
    ])
    assert {w['dimension'] for w in writes} == {'fundamental', 'valuation'}
    assert len({w['event_key'] for w in writes}) == 2


@pytest.mark.asyncio
async def test_user_restatement_does_not_drop_independent_assistant_research(extract):
    answer = '助手提出光伏行业需要持续跟踪供需拐点'
    row = candidate('光伏', 'fundamental', answer, answer, kind='research_conclusion')
    row['source_kind'] = 'agent_generated'
    writes = await extract('那继续不碰，逻辑没变', [row], assistant=answer)
    assert len(writes) == 1
    assert writes[0]['source_kind'] == 'agent_generated'


@pytest.mark.asyncio
async def test_legacy_content_key_replay_returns_existing_version_without_writes():
    from memsvc.v3.repository import MemoryV3Repository
    store = MagicMock()
    conn = store._pool.acquire.return_value.__aenter__.return_value
    conn.transaction = MagicMock()
    conn.cursor = MagicMock()
    cur = conn.cursor.return_value.__aenter__.return_value
    cur.execute = AsyncMock()
    # No new-style event, but a previous version from this same source exists.
    cur.fetchone = AsyncMock(side_effect=[None, {'id': 'legacy-item', 'version': 2}])
    result = await MemoryV3Repository(store).append_memory(
        event_key='extract:request:new-slot', user_id='user', tenant_id='tenant',
        conversation_id='conversation', memory_type='user_viewpoint', subject='英伟达',
        dimension='fundamental', stance='bullish', content='模型改写后的看好理由',
        confidence=0.9, source_kind='user_explicit', source_request='request',
        evidence=[], embedding=None,
    )
    assert result == {'id': 'legacy-item', 'version': 2, 'action': 'duplicate'}
    sql, params = cur.execute.await_args.args
    assert 'source_request=%s::uuid' in sql
    assert params == ('user', 'tenant', 'user_viewpoint:nvda:fundamental', 'request')
    assert all('INSERT' not in call.args[0] and 'UPDATE' not in call.args[0]
               for call in cur.execute.await_args_list)


@pytest.mark.asyncio
async def test_overlapping_model_paraphrases_write_one_viewpoint(extract):
    writes = await extract('我看好英伟达，护城河很强', [
        candidate('英伟达', 'fundamental', '用户认为英伟达护城河很强', '我看好英伟达'),
        candidate('NVDA', 'fundamental', '用户认为NVDA竞争优势突出', '护城河很强'),
    ])
    assert len(writes) == 1
    assert writes[0]['subject'] == 'NVDA'


@pytest.mark.asyncio
async def test_new_request_can_still_supersede_an_existing_viewpoint():
    from memsvc.v3.repository import MemoryV3Repository
    store = MagicMock()
    conn = store._pool.acquire.return_value.__aenter__.return_value
    conn.transaction = MagicMock()
    conn.cursor = MagicMock()
    cur = conn.cursor.return_value.__aenter__.return_value
    cur.execute = AsyncMock()
    old = dict(id='old', version=1, content='用户看好NVDA', stance='bullish',
               source_kind='user_explicit', status='active', evidence=[])
    cur.fetchone = AsyncMock(side_effect=[None, None, old, {'id': 'new', 'version': 2}])
    result = await MemoryV3Repository(store).append_memory(
        event_key='extract:new-request:slot', user_id='user', tenant_id='tenant',
        conversation_id='conversation', memory_type='user_viewpoint', subject='NVDA',
        dimension='fundamental', stance='bearish', content='用户不再看好NVDA',
        confidence=0.9, source_kind='user_explicit', source_request='new-request',
        evidence=[], embedding=None,
    )
    assert result == {'id': 'new', 'version': 2, 'action': 'supersede'}
    writes = [c for c in cur.execute.await_args_list if 'INSERT INTO memory_items_v3' in c.args[0]]
    assert len(writes) == 1
    assert writes[0].args[1]['request'] == 'new-request'
    assert writes[0].args[1]['old'] == 'old'
