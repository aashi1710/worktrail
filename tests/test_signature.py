from __future__ import annotations

from issuetrail.signature import (
    error_hash,
    extract_signature,
    normalize_error,
    similarity,
)


def test_same_error_different_volatile_values_has_same_hash() -> None:
    first = extract_signature(
        "Traceback (most recent call last):\n"
        '  File "/home/dev/app/tests/test_login.py", line 42\n'
        "TimeoutError: waiting for selector '#login' after 30000ms"
    )
    second = extract_signature(
        "Traceback (most recent call last):\n"
        '  File "C:\\work\\app\\tests\\test_login.py", line 99\n'
        'TimeoutError: waiting for selector "#login-form" after 45000ms'
    )
    assert first is not None
    assert second is not None
    assert first.hash == second.hash
    assert first.text == second.text


def test_normalization_strips_paths_ids_and_numbers() -> None:
    text = (
        "Failed at C:\\Users\\a\\app\\src\\main.py:42:7 "
        "request 550e8400-e29b-41d4-a716-446655440000 "
        "address 0x7fffa1b2 timeout 30000ms"
    )
    normalized = normalize_error(text)
    assert "users" not in normalized
    assert "550e8400" not in normalized
    assert "7fffa1b2" not in normalized
    assert "30000" not in normalized
    assert "<path>" in normalized


def test_different_errors_have_different_hashes() -> None:
    timeout = extract_signature("TimeoutError: waiting for selector '#login'")
    missing = extract_signature("ModuleNotFoundError: No module named 'left-pad'")
    assert timeout is not None and missing is not None
    assert timeout.hash != missing.hash


def test_fuzzy_similarity_matches_minor_wording_changes() -> None:
    first = normalize_error("TimeoutError: waiting for selector after 30s")
    second = normalize_error("TimeoutError: timed out waiting for selector after 30s")
    assert similarity(first, second) >= 0.85


def test_failed_test_line_gets_a_readable_title() -> None:
    signature = extract_signature(
        "FAILED tests/test_login.py::test_login - TimeoutError: waiting for selector"
    )
    assert signature is not None
    assert "tests/test_login.py::test_login" in signature.title
    assert len(signature.title) <= 80


def test_hash_is_ten_chars() -> None:
    assert len(error_hash("anything")) == 10


def test_empty_output_has_no_signature() -> None:
    assert extract_signature("") is None
    assert extract_signature("   \n") is None
