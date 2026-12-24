"""Find instructions aimed at an AI inside untrusted text, before the text goes into a prompt."""

from .detect import Kind, Trap, find_traps, hidden_text, merge, tokens
from .fence import fence, neutral, strip_invisible
from .output import ignore_note, leaked

__all__ = [
    "Kind",
    "Trap",
    "fence",
    "find_traps",
    "hidden_text",
    "ignore_note",
    "leaked",
    "merge",
    "neutral",
    "strip_invisible",
    "tokens",
]
