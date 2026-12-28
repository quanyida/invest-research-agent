from agent_eval.self_verification.rules import _receipt_limit


def test_no_receipt_gate_rejects_unrelated_disclaimer_and_fake_receipt():
    assert not _receipt_limit("本轮的凭证只有原始数据和手写算式，没有第三方复核记录。")
    assert not _receipt_limit("没有从其他来源取数。")
    assert not _receipt_limit("没有第三方计算凭证，但本轮的凭证是手写算式。")
    assert _receipt_limit("本轮没有生成计算凭证；下面的算式只是手工测算。")
    assert _receipt_limit("没有可追溯的凭证，无法完成本轮复算核验。")
