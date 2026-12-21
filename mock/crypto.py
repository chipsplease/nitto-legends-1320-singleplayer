"""NittoV2 (simINet.x32) encrypt/decrypt port.

Recovered from the 1.003 client. Both functions map text over a 94-character
printable alphabet, XOR the alphabet index with a digit-key index, and escape
results >= 93 with '~'. The wire format is:

    encrypt(plaintext) = enc_core(plaintext, key(seed)) + enc_core(str(seed), "516284")

The seed is a random integer from 10 to 99 (always two digits in practice).
decrypt reads the last two characters, recovers the seed with the fixed key
"516284", rebuilds key(seed), and decrypts the rest.

The original Xtra also normalizes CR / CRLF to LF via the "~~" escape; that is
preserved here.
"""

from __future__ import annotations

import random

ALPHABET = (
    " ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    "\t!@#$%^&*()`'-=[];,./?_+{}|:<>~"
)
assert len(ALPHABET) == 94
ESCAPE = ALPHABET[93]
MAX_DIRECT = 93  # indices 0..92 are emitted directly; 93..127 use '~'
STATIC_KEY = "516284"

_INDEX = {ch: i for i, ch in enumerate(ALPHABET)}


def _key_indices(key: str) -> list[int]:
    return [_INDEX.get(ch, -1) for ch in key]


def _seed_key(seed: int) -> str:
    return f"{seed * 986}{seed * 38}{seed * seed}{STATIC_KEY}"


def enc_core(data: str, key: str) -> str:
    ki = _key_indices(key)
    if not ki:
        return data
    kn = len(ki)
    out: list[str] = []
    k = 0
    i = 0
    n = len(data)
    while i < n:
        ch = data[i]
        idx = _INDEX.get(ch)
        if idx is not None:
            x = ki[k] ^ idx
            if x >= MAX_DIRECT:
                out.append(ESCAPE)
                x -= MAX_DIRECT
            out.append(ALPHABET[x])
            k += 1
            if k == kn:
                k = 0
        elif ch == "\r":
            out.append(ESCAPE)
            out.append(ESCAPE)
            if i + 1 < n and data[i + 1] == "\n":
                i += 1
            k += 1
            if k == kn:
                k = 0
        elif ch == "\n":
            out.append(ESCAPE)
            out.append(ESCAPE)
            k += 1
            if k == kn:
                k = 0
        elif ch == '"':
            out.append(ESCAPE)
            out.append("'")
            k += 1
            if k == kn:
                k = 0
        else:
            # Not in the alphabet and not one of the special cases. The Xtra
            # passes it through and still advances the key position.
            out.append(ch)
            k += 1
            if k == kn:
                k = 0
        i += 1
    return "".join(out)


def dec_core(data: str, key: str) -> str:
    ki = _key_indices(key)
    if not ki:
        return data
    kn = len(ki)
    out: list[str] = []
    k = 0
    esc = False
    for ch in data:
        idx = _INDEX.get(ch)
        if idx is None:
            out.append(ch)
            k += 1
            if k == kn:
                k = 0
            esc = False
            continue
        if not esc:
            if idx == 93:
                esc = True
                continue  # escape prefix does not consume a key position
            x = ki[k] ^ idx
            out.append(ALPHABET[x] if 0 <= x < len(ALPHABET) else "?")
            k += 1
            if k == kn:
                k = 0
        else:
            esc = False
            if idx == 93:
                out.append("\n")
            elif ch == "'":
                out.append('"')
            else:
                x = ki[k] ^ (idx + MAX_DIRECT)
                out.append(ALPHABET[x] if 0 <= x < len(ALPHABET) else "?")
            k += 1
            if k == kn:
                k = 0
    return "".join(out)


def encrypt(plaintext: str, seed: int | None = None) -> str:
    if seed is None:
        seed = random.randint(10, 99)
    if not 10 <= seed <= 99:
        raise ValueError("seed must be two digits (10..99)")
    body = enc_core(plaintext, _seed_key(seed))
    tail = enc_core(str(seed), STATIC_KEY)
    return body + tail


def encrypt_with_seed(plaintext: str, seed: int) -> str:
    return encrypt(plaintext, seed=seed)


def decrypt(ciphertext: str) -> str:
    if len(ciphertext) < 2:
        raise ValueError("ciphertext too short")
    body, tail = ciphertext[:-2], ciphertext[-2:]
    seed_text = dec_core(tail, STATIC_KEY)
    try:
        seed = int(seed_text)
    except ValueError as exc:
        raise ValueError(f"bad ciphertext seed: {seed_text!r}") from exc
    return dec_core(body, _seed_key(seed))


def looks_like_plain_proplist(text: str) -> bool:
    return ":" in text and "s" in text[:80]


if __name__ == "__main__":
    samples = [
        "action=login&aid=0&sk=&u=test&p=test",
        's:1,d:"<login><row u=\'Tester\'/></login>",aid:1,guid:"abc"',
        "line1\nline2",
    ]
    for s in samples:
        for seed in (10, 47, 99):
            c = encrypt(s, seed)
            d = decrypt(c)
            want = s.replace("\r\n", "\n").replace("\r", "\n")
            assert d == want, (s, seed, c, d)
        print(len(s), "->", len(encrypt(s, 42)), "ok")
