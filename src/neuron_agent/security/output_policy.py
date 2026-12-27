"""Output policy: no system prompt and no images in answers (ADR 0003 addenda).

The checks are deterministic and run in code, because the model is not a security boundary.
For the prompt check, text is normalised to lowercase alphanumeric words, so case, whitespace,
markdown and punctuation do not matter. An answer leaks when it shares any run of `LEAK_NGRAM_WORDS`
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
# Shown instead of an answer with a figure no query returned, when a data question failed.
UNCONFIRMED_FIGURES = (
    "I could not read all of the data this needs, and some figures in my answer were not in the "
    "data I did get, so I have left it out. Please try again, or ask for one figure at a time."
)

POLICY_RULE = "system_prompt_disclosure"

# The stream guard holds back at most this many characters. The last `LEAK_NGRAM_WORDS`
# whitespace-separated tokens are usually far fewer; text without spaces (Chinese, Japanese, a
# long URL) would otherwise be held until the answer ends.
STREAM_HOLD_CHARS = 256

_WORD = re.compile(r"[^\W_]+")
# Removed from answers (`ImageBlocker`): Python-Markdown drops some of these, so one inside `![`
# would hide the image from us only.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKC", _CONTROL.sub("", text)).casefold()
    # Format characters (zero-width spaces and joiners) are invisible: drop them so they cannot
    # split a word. Control characters go too, because the client gets the answer without them.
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


# The start of a raw HTML tag. Harmless tags count too: some renderers take the text after one for
# its attributes.
_TAG = re.compile(r"<(?=[a-z])", re.IGNORECASE)
_LINE = re.compile(r"[^\r\n]*[\r\n]|[^\r\n]+")
# Only the fences that Markdown renderers agree on: backticks at the start of a line, with at
# most a language name. The same marker, alone on a line, closes one.
_FENCE = re.compile(r"(`{3,})[\w#.+-]*")
# Lines after which it is no longer certain what is code: any other line with a fence in it, raw
# HTML and a maths block (a fence inside is plain text). Some renderers drop a leading U+FEFF, so
# it hides nothing.
_UNSURE = re.compile(r".*(?:```|~~~)|[\s\ufeff>*+\-\d.)]*(?:<|\$\$)")
_ANY_FENCE = re.compile(r"```|~~~")


class ImageBlocker:
    """Turns images in answer text into plain text, so that no client loads one by itself.

    Loading an image sends its address to whoever owns it, and an attacker can get the model to
    put the conversation in that address. `![` becomes `!\\[`, which covers every Markdown image
    form, and the `<` of an HTML tag becomes `&lt;`. Control characters are removed.

    A fenced code block is left alone, but only once it has closed and while it is certain what
    is code. From the first thing to escape in a block, the text is held back until the block
    closes. If it never does, or after a line in `_UNSURE` or a carriage return, code is escaped
    too: a mistake then shows a stray character instead of letting an image through.

    Works on a stream: the output does not depend on how the text is cut into deltas.
    """

    def __init__(self) -> None:
        self._held = ""  # a last `<`, which may start a tag
        self._line = ""  # the current line, as the model wrote it
        self._fence = ""  # the marker that opened the current code block
        self._empty = True  # that block has no line yet
        self._sure = True
        # The current code block from the first thing to escape: as written, and escaped.
        self._code: list[str] = []
        self._escaped_code: list[str] = []

    def feed(self, delta: str) -> str:
        """Add `delta`; return the text now safe to send (possibly empty)."""
        text = self._held + _CONTROL.sub("", delta)
        self._held = "<" if text.endswith("<") else ""
        out = []
        for match in _LINE.finditer(text.removesuffix("<")):
            piece = match.group()
            escaped = self._escape(piece)
            if self._fence and (self._code or escaped != piece):
                self._code.append(piece)
                self._escaped_code.append(escaped)
            else:
                out.append(escaped)
            self._line += piece
            if piece.endswith(("\r", "\n")):
                out.append(self._end_line())
        return "".join(out)

    def flush(self) -> str:
        """The held text, now that the answer has ended."""
        # A closing fence needs no line end.
        code = self._leave_code(closed=not self._held and self._line == self._fence)
        out, self._held = self._held, ""
        return code + out

    def _escape(self, piece: str) -> str:
        if self._line.endswith("!") and piece.startswith("["):
            piece = "\\" + piece
        return _TAG.sub("&lt;", piece.replace("![", "!\\["))

    def _end_line(self) -> str:
        """Update what is code after a whole line; return the held code if its block ended."""
        line, self._line = self._line, ""
        if line.endswith("\r"):
            self._sure = False
        line = line[:-1]
        if self._fence:
            # Showdown does not see an empty block, and pairs the fences after it differently.
            if self._sure and line == self._fence and not self._empty:
                return self._leave_code(closed=True)
            if self._sure and not _ANY_FENCE.search(line):
                self._empty = False
                return ""
            self._sure = False
            return self._leave_code(closed=False)
        if self._sure and (opening := _FENCE.fullmatch(line)):
            self._fence, self._empty = opening[1], True
        elif _UNSURE.match(line):
            self._sure = False
        return ""

    def _leave_code(self, *, closed: bool) -> str:
        code = "".join(self._code if closed else self._escaped_code)
        self._code, self._escaped_code, self._fence = [], [], ""
        return code


def block_images(text: str) -> str:
    """`text` with its images turned into plain text (`ImageBlocker`)."""
    blocker = ImageBlocker()
    return blocker.feed(text) + blocker.flush()
