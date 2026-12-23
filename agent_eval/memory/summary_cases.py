"""Canonical authoring cases and a separate, stable conversation fixture."""
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from .cases import load_cases, read_jsonl
from .paths import SUMMARY

GROUPS = ("segment_quality", "overview_quality", "overview_rebuild",
          "retrieval", "raw_recall", "token_efficiency")
VERSION = "summary-eval-v1"
DIALOGUE_ID = "summary-research-100"
BOUNDARIES = set(range(10, 101, 10))


@dataclass(frozen=True)
class Suite:
    dialogue: list
    questions: dict
    cohorts: dict

    def ordered_checks(self):
        # Preserve report order for identical old/new evidence on replay.
        for group in GROUPS[:3]:
            yield from self.cohorts[group]
        by_question = {g: {c["steps"][0]["input"]["question_case_id"]: c
                           for c in self.cohorts[g] if "question_case_id" in c["steps"][0]["input"]}
                       for g in GROUPS[3:]}
        for q in self.questions:
            for g in GROUPS[3:]:
                if q in by_question[g]:
                    yield by_question[g][q]
        yield from (c for c in self.cohorts["token_efficiency"]
                    if "boundary" in c["steps"][0]["input"])


def check_turn(row):
    fields = {"dialogue_id", "turn", "at", "request_id", "run_id", "messages"}
    if not isinstance(row, dict) or row.keys() != fields or row["dialogue_id"] != DIALOGUE_ID:
        raise ValueError("invalid dialogue turn fields")
    if type(row["turn"]) is not int or not 1 <= row["turn"] <= 100:
        raise ValueError("invalid turn number")
    if not isinstance(row["at"], str) or datetime.fromisoformat(row["at"]).tzinfo is None:
        raise ValueError("turn timestamp requires a time zone")
    messages = row["messages"]
    if (not isinstance(messages, list) or len(messages) != 2
            or not all(isinstance(m, dict) and m.keys() == {"id", "role", "content"}
                       and isinstance(m["content"], str) and m["content"] for m in messages)
            or [m["role"] for m in messages] != ["user", "assistant"]):
        raise ValueError("expected one user and one assistant message")
    for ident in (row["request_id"], row["run_id"], *(m["id"] for m in messages)):
        if not isinstance(ident, str) or str(UUID(ident)) != ident:
            raise ValueError("expected a canonical UUID")


def legacy_turn(row):
    """The existing collector contract. The fixture is not itself a TestCase."""
    user, assistant = row["messages"]
    return dict(i=row["turn"], q=user["content"], a=assistant["content"], at=row["at"],
                u=user["id"], a_msg=assistant["id"], req=row["request_id"], run=row["run_id"])


def load_suite(root=SUMMARY):
    turns = read_jsonl(root/"dialogue.jsonl", check_turn)
    ids = [uid for t in turns for uid in (t["request_id"], t["run_id"], *(m["id"] for m in t["messages"]))]
    if [t["turn"] for t in turns] != list(range(1,101)) or len(ids) != len(set(ids)):
        raise ValueError("dialogue needs 100 ordered turns with unique message, request and run IDs")
    message_ids = {m["id"] for t in turns for m in t["messages"]}
    known = set()
    def load(file, group, section, check):
        output = load_cases(root/file, version=VERSION)
        for c in output:
            steps = c["steps"]
            if (c["id"] in known or c["metadata"] !=
                    {"group":group,"dialogue_id":DIALOGUE_ID} or c["mode"] != section+"_only"
                    or c["rubric_ref"] != f"summary-{section}@1.0" or len(steps) != 1
                    or set(steps[0].get("expectations", {}).get(section, {})) != {check}):
                raise ValueError(f"{file}: duplicate or invalid summary case {c['id']}")
            known.add(c["id"])
        return output
    questions = {c["id"]:c for c in load("cases.jsonl","question","answer","summary_answer")}
    for key,c in questions.items():
        inp = c["steps"][0]["input"]
        if (inp.keys() != {"id","question","category"} or key != "question-"+str(inp["id"])
                or not all(isinstance(v,str) and v.strip() for v in inp.values())):
            raise ValueError(f"invalid question input: {key}")
    cohorts = {}
    for group in GROUPS:
        referenced = set()
        for c in cohorts.setdefault(group,load(group+"/cases.jsonl",group,"process","summary")):
            step = c["steps"][0]
            inp = step["input"]
            expected = step["expectations"]["process"]["summary"]
            ref = inp.get("question_case_id")
            if group in GROUPS[3:] and ref is not None:
                if inp.keys() != {"question_case_id"} or ref not in questions or ref in referenced:
                    raise ValueError(f"missing or duplicate question link: {c['id']}")
                referenced.add(ref)
                if group=="raw_recall" and not set(expected.get("message_ids", ()))<=message_ids:
                    raise ValueError(f"unknown source ID: {c['id']}")
            elif group=="segment_quality":
                if (inp.keys()!={"segment","check"} or type(inp["segment"]) is not int
                        or not 1<=inp["segment"]<=10 or inp["check"] not in {"fact","source"}):
                    raise ValueError(f"invalid segment target: {c['id']}")
            elif group in {"overview_quality","overview_rebuild","token_efficiency"}:
                valid_fields = {"boundary","check"} if group=="overview_rebuild" else {"boundary"}
                if (inp.keys()!=valid_fields or type(inp["boundary"]) is not int or inp["boundary"] not in BOUNDARIES
                        or group=="overview_quality" and inp["boundary"]!=100
                        or group=="overview_rebuild" and not (isinstance(inp["check"],str) and
                            (inp["check"] in {"version","supersession"} or inp["check"].startswith("state")))):
                    raise ValueError(f"invalid boundary target: {c['id']}")
            else:
                raise ValueError(f"missing question link: {c['id']}")
        if group in {"retrieval","token_efficiency"} and referenced != questions.keys():
            raise ValueError(f"incomplete question links in {group}")
    return Suite(turns,questions,cohorts)
