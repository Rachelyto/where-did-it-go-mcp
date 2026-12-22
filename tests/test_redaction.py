"""Secret redaction in snippets, including regression tests for the exact case that failed:
a search hit on the word 'password' used to wrap it in highlight markers ('[[password]]: x'),
which broke the pattern and leaked the value."""
from __future__ import annotations

import pytest

from where_did_it_go.models.file import redact, snippet_around

MASKED = [
    ("password: hunter2xyz", "hunter2xyz"),
    ('"password": "hunter2xyz"', "hunter2xyz"),
    ("password=hunter2xyz", "hunter2xyz"),
    ("password is hunter2xyz", "hunter2xyz"),
    ("Password | hunter2xyz", "hunter2xyz"),
    ("PASSWORD:    hunter2xyz", "hunter2xyz"),
    ("password: my secret phrase here", "secret phrase"),      # multi-word value: no tail leaks
    ("DB_PASSWORD=s3cr3tValue!", "s3cr3tValue"),
    ("'secret': 'abc def'", "abc def"),
    ("api_key = abcd1234efgh", "abcd1234efgh"),
    ("client secret: zz9plural", "zz9plural"),
    ("token: ghp_abcdefghijklmnopqrstuvwxyz0123456789", "ghp_abcdefghijkl"),
    ("see AKIAABCDEFGHIJKLMNOP for the account", "AKIAABCDEFGHIJKLMNOP"),
    ("key AIzaSyA1234567890abcdefghijklmnopqrstuv end", "AIzaSyA1234567890"),
    ("xoxb-123456789012-abcdefghij", "xoxb-1234567"),
    ("jwt eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2QT4", "eyJhbGciOiJIUzI1"),
    ("card 4111 1111 1111 1111 expires", "4111 1111 1111 1111"),
    ("card 4111-1111-1111-1111", "4111-1111-1111-1111"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----", "MIIEowIBAAKCAQEA"),
]


@pytest.mark.parametrize("text,secret", MASKED)
def test_secret_is_masked(text, secret):
    assert secret not in redact(text)


@pytest.mark.parametrize("text", [
    "tokenizer settings are fine",                  # 'token' only as a whole word
    "the password policy is strict",                # no separator after the key word
    "timestamp 1700000000000 recorded",             # 13 digits, but not a valid card number
    "order number 4111 1111 1111 1112 shipped",     # Luhn-invalid
    "Quarterly budget planning for the garden project.",
])
def test_ordinary_text_is_left_alone(text):
    assert redact(text) == text


def test_redaction_is_idempotent():
    once = redact("password: hunter2xyz and card 4111 1111 1111 1111")
    assert redact(once) == once


def test_label_outside_the_crop_cannot_unmask_the_value():
    """The region is redacted before it is cropped, so a crop that starts after the label
    still cannot show the value."""
    text = "password: hunter2xyz " + "filler " * 120 + "invoice"
    pos = text.index("invoice")
    assert "hunter2xyz" not in snippet_around(text, pos, width=120)
    pos_in_value = text.index("hunter2xyz")
    assert "hunter2xyz" not in snippet_around(text, pos_in_value, width=120)


# ---- end to end through the real search path (the exact failing scenario) ----
def test_regression_searching_for_the_word_password_does_not_leak_the_value(env):
    (env.approved / "server_notes.txt").write_text(
        "Server notes\npassword: hunter2xyz\nrestart nightly at 02:00\n")
    env.indexing.index_directory(str(env.approved))
    out = env.search.search("password")
    hit = next(r for r in out["results"] if r["name"] == "server_notes.txt")
    assert "hunter2xyz" not in hit["snippet"]
    assert "[redacted]" in hit["snippet"]
    assert "hunter2xyz" not in str(out)                 # nowhere else in the response either


def test_regression_searching_for_the_secret_itself_does_not_echo_it_in_the_snippet(env):
    (env.approved / "server_notes.txt").write_text("Server notes\npassword: hunter2xyz\n")
    env.indexing.index_directory(str(env.approved))
    hit = env.search.search("hunter2xyz")["results"][0]
    assert "hunter2xyz" not in hit["snippet"]


@pytest.mark.parametrize("line", [
    '{"password": "hunter2xyz"}', "password is hunter2xyz", "Password | hunter2xyz",
    "password=hunter2xyz", "PASSWORD: hunter2xyz",
])
def test_every_known_password_form_is_masked_end_to_end(env, line):
    (env.approved / "creds_notes.txt").write_text(f"Weekly server notes\n{line}\nThat is all.\n")
    env.indexing.index_directory(str(env.approved))
    hit = next(r for r in env.search.search("server notes password")["results"]
               if r["name"] == "creds_notes.txt")
    assert "hunter2xyz" not in hit["snippet"]


def test_spreadsheet_and_json_credentials_are_masked_end_to_end(env):
    from demo.generate_demo import write_xlsx

    write_xlsx(env.approved / "accounts.xlsx", {"Logins": [["Password", "hunter2xyz"]]})
    (env.approved / "config.json").write_text('{"db": {"password": "hunter2xyz"}}')
    env.indexing.index_directory(str(env.approved))
    for r in env.search.search("password")["results"]:
        assert "hunter2xyz" not in r["snippet"], r["name"]
