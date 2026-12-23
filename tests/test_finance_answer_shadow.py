from agent_service.agents.finance_shadow import finance_shadow


def test_compounds_quantity_and_price():
    assert finance_shadow("(1+20%)×(1−18%)−1=−1.6%") == []
    finding, = finance_shadow("(1+20%)×(1−18%)−1=+2%")
    assert finding["expected_percent"] == "-1.60000000"


def test_target_rate_is_not_break_even_rate():
    finding, = finance_shadow("文首：(1+10%)÷(1−10%)−1≈11.11%")
    assert finding["operation"] == "solve_target"
    assert finding["expected_percent"] == "22.22222222"
    assert finance_shadow("(1+10%)÷(1−10%)−1≈22.22%") == []


def test_does_not_rewrite_rounded_number_or_infer_prose():
    assert finance_shadow("有人声称增长11%。" + chr(96) + "(1+20%)×(1−18%)−1=2%" + chr(96)) == []
    assert finance_shadow("(1+2%)÷(1-100%)-1=0%") == []
