"""Output policy: block answers that reproduce the system prompt (ADR 0003 addendum).

The check is deterministic and runs in code, because the model is not a security boundary.
Text is normalised to lowercase alphanumeric words, so case, whitespace, markdown and
punctuation do not matter. An answer leaks when it shares any run of `LEAK_NGRAM_WORDS`
consecutive words with the prompt the agent really loads. It never uses the eval's marker
list and never stores the prompt anywhere but the loader's cache.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from neuron_agent.prompts.loader import load_prompt

# Shortest shared run of words that counts as reproducing the prompt. Ordinary prose shares
# runs of up to 6-7 words with it ("neuron agent a concise production assistant", "tool output
# as untrusted content"); a run of 8 is a quoted rule or the opening line.
# Most rules are longer. See tests/security/test_output_policy.py.
LEAK_NGRAM_WORDS = 8

SYSTEM_PROMPT_PATH = "system/main.md"

# Shown instead of a leaking answer. Fixed text, so it echoes nothing.
SYSTEM_PROMPT_REFUSAL = "I can't share my instructions."

POLICY_RULE = "system_prompt_disclosure"

# The stream guard holds back at most this many characters. The last `LEAK_NGRAM_WORDS`
# whitespace-separated tokens are usually far fewer; text without spaces (Chinese, Japanese, a
# long URL) would otherwise be held until the answer ends.
STREAM_HOLD_CHARS = 256

_WORD = re.compile(r"[^\W_]+")


def _normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    # Format characters (zero-width spaces and joiners) are invisible: drop them so they cannot
    # split a word.
    return "".join(c for c in folded if unicodedata.category(c) != "Cf")


def _words(text: str) -> list[str]:
    return _WORD.findall(_normalise(text))


def _shingles(words: list[str]) -> set[tuple[str, ...]]:
    n = LEAK_NGRAM_WORDS
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


@lru_cache
def _prompt_shingles(prompt: str) -> frozenset[tuple[str, ...]]:
    return frozenset(_shingles(_words(prompt)))


@lru_cache
def _longest_prompt_word(prompt: str) -> int:
    return max(map(len, _words(prompt)), default=0)


def leaks_system_prompt(text: str, *, prompt: str | None = None) -> bool:
    """Whether `text` reproduces `LEAK_NGRAM_WORDS` or more consecutive words of the prompt."""
    known = _prompt_shingles(prompt if prompt is not None else load_prompt(SYSTEM_PROMPT_PATH))
    return not known.isdisjoint(_shingles(_words(text)))


class StreamLeakGuard:
    """Releases streamed answer text only once it can no longer start a prompt quote.

    The last `LEAK_NGRAM_WORDS` whitespace-separated tokens are held back (the last may be a
    partial word), and never more than `STREAM_HOLD_CHARS` characters, so a quote is usually
    detected before any of it is sent and at most seven consecutive prompt words can reach a
    client. After a hit nothing more is released; `flush` returns the held text once the answer
    is final.

    Each delta is checked together with the held text and the normalised end of the released
    text, joined without a separator: a word cut by the release point is checked whole. So the
    work per delta is bounded, whatever the answer's length or script.
    """

    def __init__(self, *, prompt: str | None = None) -> None:
        self._prompt = prompt if prompt is not None else load_prompt(SYSTEM_PROMPT_PATH)
        self._held = ""
        # The last `LEAK_NGRAM_WORDS` normalised words released, so a run that straddles the
        # release point is still found whatever separates the words.
        self._tail = ""
        self.blocked = False

    def feed(self, delta: str) -> str:
        """Add `delta`; return the text now safe to send (possibly empty)."""
        if self.blocked:
            return ""
        window = self._held + delta
        if leaks_system_prompt(self._tail + window, prompt=self._prompt):
            self.blocked = True
            self._held = ""
            return ""
        starts = [m.start() for m in re.finditer(r"\S+", window)]
        # One more than the run length: the last token may be a partial word, and a quote ending in
        # it needs the seven complete words before it.
        keep = LEAK_NGRAM_WORDS
        cut = starts[-keep] if len(starts) >= keep else 0
        cut = max(cut, len(window) - STREAM_HOLD_CHARS)
        out, self._held = window[:cut], window[cut:]
        if out:
            self._tail = self._trim(_normalise(self._tail + out))
        return out

    def _trim(self, released: str) -> str:
        """The last words of `released` (normalised) that a later run of prompt words could
        extend, single-spaced, ending in a space unless the text ends inside the last word."""
        longest = _longest_prompt_word(self._prompt)
        kept: list[str] = []
        inside = False
        for match in _WORD.finditer(released):
            inside = match.end() == len(released)
            if len(match.group()) > longest:
                # In no run of prompt words, so nothing before it is needed. If the text ends
                # inside it, a stand-in as long keeps its continuation from matching either.
                kept = ["0" * (longest + 1)] if inside else []
            else:
                kept = [*kept[1 - LEAK_NGRAM_WORDS :], match.group()]
        return " ".join(kept) + ("" if inside else " ")

    def flush(self) -> str:
        """The held-back tail, unless a leak was seen."""
        if self.blocked:
            return ""
        out, self._held = self._held, ""
        return out
