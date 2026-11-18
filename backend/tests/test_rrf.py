from backend.app.retrieval.rrf import ordered_fusion, reciprocal_rank_fusion


def test_rrf_rewards_items_present_in_both_rankings():
    scores = reciprocal_rank_fusion(["semantic-a", "shared"], ["keyword-b", "shared"])
    assert scores["shared"] > scores["semantic-a"]
    assert scores["shared"] > scores["keyword-b"]


def test_ordered_fusion_is_deterministic():
    assert ordered_fusion([3, 1], [2, 1])[0][0] == 1
