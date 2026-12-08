"""The outgoing text of the native chat (plan lot 2 PR 2, N4, N5, N7; cases 9 to 14). Pure."""

import base64
import hashlib
import random
import uuid

import pytest
from pydantic import ValidationError

from nexus import secrets
from nexus.chats import compose
from nexus.chats.schemas import ChatMessageIn


def secret() -> str:
    return "ghp_" + "A" * 36


def code_of(call, *args) -> str:
    with pytest.raises(compose.TextRefused) as refused:
        call(*args)
    return refused.value.code


def full(text: str) -> compose.Composed:
    compose.check_raw(text)
    return compose.mask(text)


@pytest.mark.parametrize("text", ["", "   \n\t", "\r\n"])
def test_a_blank_text_is_empty(text):
    assert code_of(compose.check_raw, text) == "text_empty"


UNITS = pytest.mark.parametrize("unit", ["a", "é", "😀"], ids=["ascii", "accent", "emoji"])


@UNITS
def test_8000_code_points_are_admitted(unit):
    text = unit * 8000
    assert full(text).masked == text


@UNITS
def test_8001_code_points_are_too_long(unit):
    assert code_of(compose.check_raw, unit * 8001) == "text_too_long"


@pytest.mark.parametrize("char", ["\x00", "\x02", "\x03", "\x1b", "\x7f", "\x0b", "\x0c"])
def test_a_control_character_is_refused_with_a_fixed_message(char):
    marker = "zq" + uuid.uuid4().hex[:10]
    with pytest.raises(compose.TextRefused) as refused:
        compose.check_raw(f"{marker}{char}fin")
    assert refused.value.code == "text_invalid"
    assert refused.value.message == "texte : caractère de contrôle interdit"
    assert marker not in str(refused.value)


def test_tab_line_feed_and_carriage_return_are_kept():
    text = "ligne\tune\r\nligne deux\n"
    assert full(text).masked == text


def test_the_text_is_never_trimmed():
    assert full("  bonjour  \n").masked == "  bonjour  \n"


def test_a_masking_that_lengthens_the_text_past_the_limit_is_too_long():
    unit = "password=x "
    text = unit * (8000 // len(unit))
    assert len(text) <= 8000
    assert len(secrets.redact(text)[0]) > 8000  # what the case rests on
    compose.check_raw(text)
    assert code_of(compose.mask, text) == "text_too_long"


@pytest.mark.parametrize("text", [secret(), f"  {secret()}\n", f"{secret()} {secret()}"])
def test_a_secret_alone_is_empty(text):
    assert code_of(full, text) == "text_empty"


def test_a_secret_with_anything_else_asks_for_a_confirmation():
    composed = full(f"{secret()} ?")
    assert composed.changed and composed.masked == "[REDACTED] ?"
    assert compose.confirmation_needed(composed, None)


def test_the_fingerprint_is_the_sha256_of_the_masked_utf8_text():
    text = f"Café 😀 token {secret()} fin"
    composed = full(text)
    masked = secrets.redact(text)[0]
    assert composed.masked == masked
    assert composed.sha256 == hashlib.sha256(masked.encode("utf-8")).hexdigest()
    assert full(text).sha256 == composed.sha256  # `redact` is deterministic
    # Why the fingerprint never goes through `redact` (N4): it would be masked.
    assert secrets.redact(composed.sha256)[1]


def test_the_confirmation_rules():
    plain, masked = full("bonjour"), full(f"clé {secret()}")
    assert not compose.confirmation_needed(plain, None)
    assert compose.confirmation_needed(plain, "0" * 64)
    assert not compose.confirmation_needed(plain, plain.sha256)
    assert compose.confirmation_needed(masked, None)
    assert compose.confirmation_needed(masked, plain.sha256)
    assert not compose.confirmation_needed(masked, masked.sha256)


def test_a_uuid_with_dashes_is_a_good_key():
    compose.check_client_key(str(uuid.uuid4()))


# Drawn from a fixed seed: `redact` flags most, not all, random hex and URL-safe strings (about
# 18 % of `uuid4().hex` pass), so a fresh draw would make the test flaky.
_RNG = random.Random(230)
HEX_KEY = f"{_RNG.getrandbits(128):032x}"
URLSAFE_KEY = base64.urlsafe_b64encode(_RNG.randbytes(24)).decode()


@pytest.mark.parametrize("key", [HEX_KEY, URLSAFE_KEY, "ghp_" + "A" * 36],
                         ids=["hex", "urlsafe", "github"])
def test_a_key_the_masking_would_change_is_refused(key):
    with pytest.raises(compose.TextRefused) as refused:
        compose.check_client_key(key)
    assert refused.value.code == "secret_in_client_key"
    assert key not in str(refused.value)


@pytest.mark.parametrize("key", ["a" * 7, "a" * 65, "abc defgh", "abcd.efgh", "abcdéfgh"])
def test_a_key_of_the_wrong_shape_is_a_422_of_form(key):
    with pytest.raises(ValidationError):
        ChatMessageIn(text="bonjour", client_key=key)


def test_10000_uuids_with_dashes_all_pass():
    rng = random.Random(230)
    for _ in range(10_000):
        key = str(uuid.UUID(int=rng.getrandbits(128), version=4))
        compose.check_client_key(key)
