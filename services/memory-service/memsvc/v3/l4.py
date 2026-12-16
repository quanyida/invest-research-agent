"""Request-local retrieval hints and shared L4 packing policy."""
import os
import re
from dataclasses import dataclass

from .semantics import aliases, entities


@dataclass(frozen=True)
class Policy:
    chars: int
    tokens: int
    profiles: int
    pages: int
    notes: int
    edges: int
    profile_share: int = 25
    task_share: int = 20


def policy(task_type):
    research = task_type in ("research", "deep_research")
    prefix = "MEMSVC_L4_RESEARCH_" if research else "MEMSVC_L4_CHAT_"
    return Policy(
        min(12000, int(os.getenv(prefix + "CHARS", 3200 if research else 1800))),
        int(os.getenv(prefix + "TOKENS", 1600 if research else 900)),
        3, 4 if research else 2, 8 if research else 4, 2 if research else 1,
    )


_FOLLOW = re.compile(
    r"^(?:那|它|这家|该股|这只|上述|继续|再看|重点|如果|假如|若|还有|具体|进一步|展开)"
    r"|^(?:分析一下|分析|看下)?(?:估值|风险|盈利|增长|现金流|护城河|基本面|目标价|财报)(?:呢|如何|怎么样|怎么看)?[？?。]*$"
)
_SWITCH = re.compile(r"换个|换到|转到|改看|改为|另一个|新话题|(?<![A-Z])[A-Z]{3,6}(?![A-Z])")


def complete_query(query, recent_questions):
    """Only copy bounded user phrases from the current request's session."""
    current = query.strip()
    if entities(current) or _SWITCH.search(current) or not _FOLLOW.search(current):
        return query, ""
    hints = []
    for question in reversed(recent_questions[-3:]):
        text = question[:240].strip()
        if not text or text == current:
            continue
        if entities(text) or _SWITCH.search(text) or not _FOLLOW.search(text):
            clauses = re.split(r"[，。；！？\n]", text)
            relevant = [c for c in clauses if entities(c) or re.search(
                r"期限|预算|风险|估值|假设|只看|仅限|基于|未来|年内|不超过|[0-9]+[%％年]", c)]
            if relevant and not any(entities(c) for c in relevant):
                relevant.insert(0, clauses[0])
            anchor = "，".join(dict.fromkeys(relevant or clauses[:1]))
            if anchor and anchor not in current:
                hints.insert(0, anchor[:80])
            break
        if not hints and re.search(r"风险|估值|期限|财报|假设|条件|盈利|增长|现金流|年|[%％]", text):
            hints.append(text[:40])
    task = "；".join(hints)
    return (task + "\n" + query, task) if task else (query, "")


def keywords(query):
    names = sorted(aliases(entities(query)))
    words = re.split(r"[\W_]+|请问|分析|关注|以及|关于|结合|比较|如何|哪些|影响|和|的|与|对|从|及", query)
    terms = [w for w in words if 2 <= len(w) <= 18 and w not in
             {"一下", "重点", "未来", "目前", "之前", "现在", "历史", "怎么", "如果", "投资价值"}]
    return list(dict.fromkeys(names + terms[:8] + terms[-8:]))[:32]


def token_cost(text):
    # Offline estimate: two tokens per CJK character, one per short ASCII group.
    return sum(2 if not part.isascii() else 1 for part in
               re.findall(r"[a-zA-Z0-9]{1,3}|.", text, re.S))


def stable_profiles(rows):
    seen = set()
    for row in rows:
        content = row["content"].strip()
        if not content or re.search(r"今天|今日|本周|这周|明天|最近|暂时|近期|看涨|看跌|目标价|加仓|减仓", content):
            continue
        dim = row.get("dimension")
        key = dim if dim in ("risk", "style", "horizon", "投资期限", "风险承受能力") else content
        if key not in seen:
            seen.add(key)
            yield row


def pack_context(profiles, docs, hits, budget, task_type, task):
    limits = policy(task_type)
    sections = {"USER_PROFILE": [], "TASK_CONTEXT": [], "RELEVANT_MEMORIES": [], "KNOWLEDGE_INDEX": []}
    seen = set()
    sources = []

    def render():
        return "\n\n".join(f"[{k}]\n" + "\n".join(lines) for k, lines in sections.items() if lines)

    def normalize(content):
        return re.sub(r"[\s。,.，]+", "", content).casefold()

    def add(key, line, content, source=None):
        normalized = normalize(content)
        if not normalized or normalized in seen:
            return False
        lines = sections[key]
        lines.append(line)
        text = render()
        share = {"USER_PROFILE": limits.profile_share, "TASK_CONTEXT": limits.task_share}.get(key, 100)
        if (len(text) > budget or token_cost(text) > limits.tokens
                or (share < 100 and (len("\n".join(lines)) > budget * share // 100
                                 or token_cost("\n".join(lines)) > limits.tokens * share // 100))):
            lines.pop()
            return False
        seen.add(normalized)
        if source:
            sources.append(source)
        return True

    def profile_lines():
        for row in stable_profiles(profiles):
            ref = row.get("source_request")
            suffix = f" (source_request={ref})" if ref else ""
            if add("USER_PROFILE", "- " + row["content"] + suffix, row["content"]):
                yield True

    def note_lines():
        for row in hits:
            line = (f"- [{row['memory_type']}|{row['subject'] or 'general'}|{row['confidence']:.2f}"
                    f"|{row.get('source_kind') or 'unknown'}] {row['content']} "
                    f"(source_request={row.get('source_request') or 'n/a'})")
            if add("RELEVANT_MEMORIES", line, row.get("original", row["content"])):
                yield True

    selected = []

    def pages():
        for doc in docs:
            version = f" [历史知识 v{doc['version']}]" if doc.get("version") else ""
            line = f"- {doc['title']}（{doc['node_key']}）{version}"
            source = {k: doc.get(k) for k in ("id", "node_key", "version", "evidence")}
            if add("KNOWLEDGE_INDEX", line, doc["node_key"], source):
                selected.append(doc)
                yield True

    preferences, notes, index = profile_lines(), note_lines(), pages()
    next(preferences, None)
    if task:
        add("TASK_CONTEXT", task, task)
    for i in range(limits.notes):
        next(notes, None)
        if i < limits.pages:
            next(index, None)
        if i + 1 < limits.profiles:
            next(preferences, None)

    for i, doc in enumerate(selected):
        lines = sections["KNOWLEDGE_INDEX"]
        summary = (doc["summary"] or doc["body"] or "").strip()
        summary = "".join(part for part in re.split(r"(?<=[。！？])", summary)
                          if normalize(part) not in seen)
        details = [("：", summary[:179] + "…" if len(summary) > 180 else summary, summary)]
        edges = doc.get("neighbors", [])[:limits.edges]
        for edge in edges:
            label = edge["title"]
            if "relation" in edge:
                label += f"({edge['direction']}:{edge['relation']},{edge['confidence']:.2f})"
            details.append(("；关联：", label, edge["title"]))
        for rank, (prefix, value, claim) in enumerate(details):
            normalized = normalize(claim)
            if not normalized or normalized in seen:
                continue
            old = lines[i]
            lines[i] += prefix + value
            if len(render()) > budget or token_cost(render()) > limits.tokens:
                lines[i] = old
            else:
                seen.add(normalized)
                if rank:
                    sources[i].setdefault("neighbors", []).append(edges[rank - 1])

    text = render()
    counts = dict(profile=len(sections["USER_PROFILE"]), knowledge=len(selected),
                  relevant_memories=len(sections["RELEVANT_MEMORIES"]))
    costs = {}
    for key, lines in sections.items():
        section = (("\n\n" if sum(costs.values()) else "") + f"[{key}]\n" + "\n".join(lines)) if lines else ""
        costs[key] = token_cost(section)
    return text, counts, {"estimated_tokens": sum(costs.values()), "token_budget": limits.tokens,
                          "section_tokens": costs, "knowledge_sources": sources}
