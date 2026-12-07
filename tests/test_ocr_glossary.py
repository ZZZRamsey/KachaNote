from vnote.vision.ocr import extract_glossary_terms


def test_extract_glossary_terms():
    title = "【青稞Talk 163期】GroundingPI & GroundAnything：从精准定位到高速感知"
    ocr_texts = [
        "GroundingPI architecture\nMoonViT-V2\nQwen3-4B\nVLA\nRoboVLMs\nThe quick brown fox",
        "GroundAnything\nVLA\nKosmos\nVLM4VLA\nMoonViT-V2",
    ]
    terms = extract_glossary_terms(title, ocr_texts, max_terms=20)
    assert "GroundingPI" in terms
    assert "GroundAnything" in terms
    assert "VLA" in terms
    assert "MoonViT-V2" in terms
    assert "Qwen3-4B" in terms
    assert "the" not in [t.lower() for t in terms]
