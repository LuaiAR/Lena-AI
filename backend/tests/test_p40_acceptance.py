from evals.acceptance import scenarios


def test_acceptance_scope():
    cases = scenarios()
    assert len({c["ask"] for c in cases}) == len(cases) == 100
    assert all(c["group"] != "web" for c in cases)
    assert all("cmd" not in c for c in cases if c["group"] == "variants")
