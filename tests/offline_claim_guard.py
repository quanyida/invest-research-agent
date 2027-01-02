"""Keep legacy claim regression tests offline; production Guard has no claims."""
from types import SimpleNamespace
from agent_service.agents.answer_guard import guard_answer as online_guard
from agent_eval.self_verification.claim_evidence import bind_evaluation_claims


def guard_answer(answer, evidences, **kwargs):
    result = online_guard(answer, evidences, **kwargs)
    claims = bind_evaluation_claims(answer, evidences, run_id=kwargs.get("run_id"),
                                    delivered_answer=result.answer,
                                    quality_issues=result.quality_issues)
    return SimpleNamespace(**vars(result), claims=claims)
