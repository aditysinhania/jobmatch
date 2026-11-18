from backend.app.retrieval.search import whole_word_match, tokens

def test_whole_word_matching_avoids_substrings():
    assert whole_word_match("java", "Java developer")
    assert not whole_word_match("java", "javascript developer")

def test_tokens_are_lowercase_and_token_aware():
    assert "fastapi" in tokens("Python + FastAPI")
    assert "the" not in tokens("the role")
