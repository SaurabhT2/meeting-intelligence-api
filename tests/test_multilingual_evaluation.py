import pytest

from scripts.evaluate_multilingual_asr import tokens, word_error_rate


def test_multilingual_tokenizer_preserves_devanagari_and_latin_words():
    assert tokens("नमस्ते world") == ["नमस्ते", "world"]


@pytest.mark.parametrize(
    ("reference", "hypothesis", "expected"),
    [
        ("hello world", "hello world", 0.0),
        ("hello world", "hello word", 0.5),
        ("नमस्ते दुनिया", "नमस्ते दुनिया", 0.0),
        ("नमस्ते world", "नमस्ते there", 0.5),
        ("", "", 0.0),
        ("", "extra", 1.0),
    ],
)
def test_word_error_rate_handles_english_hindi_and_hinglish(reference, hypothesis, expected):
    assert word_error_rate(reference, hypothesis) == expected
