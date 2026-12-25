"""The confirmation gate: code, not the model, decides whether the user said yes.

The MCP server already refuses orders without a valid preview. It cannot know, though, whether a human
agreed. Genie's own code can: place_order goes through only if

  1. a preview was shown to the user in an EARLIER turn (the UI renders it from data, not model text),
  2. the user's latest message is nothing but a confirmation, and
  3. for totals above the high-value limit, the user confirmed a second time after being asked again.

The gate also fills in the confirmation id and the acknowledgement flags, so the model cannot invent them.
"""

import re
from typing import Any, Literal

Kind = Literal["none", "weak", "explicit"]

_PUNCT = re.compile(r"[^\w\s\u0900-\u097F]")
_AMOUNT = re.compile(r"(?:₹|\brs\.?|\binr)\s*(?=\d)|(?<=\d),(?=\d)", re.IGNORECASE)

_YES_WORDS = """
    yes yeah yep yup yea sure ok okay confirm confirmed proceed absolutely definitely haan han haa
    haanji bilkul zaroor हाँ हां जी ठीक बिल्कुल
"""
_YES = set(_YES_WORDS.split())
_YES_PHRASES = (
    "go ahead", "place it", "order it", "do it", "book it", "place the order", "place order",
    "place my order", "place this order", "order now", "looks good", "sounds good", "all good",
    "kar do", "kardo", "karo", "kar dijiye", "mangwa do", "mangwao", "theek hai", "thik hai", "thek hai",
    "कर दो", "कर दीजिए", "मंगवा दो",
)  # fmt: skip
_EXPLICIT = re.compile(r"\b(place|order|confirm|confirmed|mangwa|mangwao)\b|मंगवा")
_FILLER_WORDS = """
    please pls plz thanks thank you it the my this that order now is fine great perfect good for me i am
    and to with go ahead place do book looks sounds all total amount bhai yaar ji hai theek thik thek
    kar karo kardo dijiye mangwa mangwao abhi है कर दो दीजिए मंगवा
"""
_FILLER = set(_FILLER_WORDS.split())
# "do" is Hindi for both "two" and "please do it". It is part of a yes only right after a verb ("kar do")
# or in "do it". Anywhere else ("do kar do" = make it two) it may be a quantity, so the message is not a yes.
_DO = {"do", "दो"}
_BEFORE_DO = {"kar", "mangwa", "कर", "मंगवा"}
_AFTER_DO = {"it", "this", "that"}
_NO_WORDS = "no nope nah cancel stop nahi nahin mat dont नहीं मत"
_NO = set(_NO_WORDS.split())


def _words(text: str) -> list[str]:
    return _PUNCT.sub(" ", _AMOUNT.sub("", text.lower())).split()


def confirmation_kind(text: str, total: int | None = None) -> Kind:
    """Is this message purely a yes? Any word we do not expect ("yes, but make it two") means it is not.

    "explicit" confirmations name the act or the amount ("place the order", "yes, 2400 is fine").
    """
    if "?" in text:
        return "none"
    words = _words(text)
    amount_named = total is not None and str(total) in words
    words = [w for w in words if not (amount_named and w == str(total))]
    if not words or len(words) > 12 or any(w not in _YES and w not in _FILLER for w in words):
        return "none"
    if _may_be_quantity(words):
        return "none"
    joined = " ".join(words)
    if not (
        set(words) & _YES or any(re.search(rf"(?<!\S){re.escape(p)}(?!\S)", joined) for p in _YES_PHRASES)
    ):
        return "none"
    return "explicit" if amount_named or _EXPLICIT.search(joined) else "weak"


def _may_be_quantity(words: list[str]) -> bool:
    for i, w in enumerate(words):
        before = words[i - 1] if i else ""
        after = words[i + 1] if i + 1 < len(words) else ""
        if w in _DO and before not in _BEFORE_DO and after not in _AFTER_DO:
            return True
    return False


def is_rejection(text: str) -> bool:
    words = text.lower().replace("’", "'").replace("don't", "dont")
    tokens = _words(words)
    return bool(tokens) and bool(set(tokens) & _NO) and all(w in _NO or w in _FILLER for w in tokens)


def _blocked(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "blocked_by": "genie_confirmation_gate"}}


class ConfirmationGate:
    """State lives in the conversation as plain JSON: `pending` is the preview awaiting an answer."""

    def __init__(self, pending: dict[str, Any] | None, turn: int, high_value_limit: int):
        self.pending = pending
        self.turn = turn
        self.high_value_limit = high_value_limit
        self.authorised = False
        self.reask_amount = False

    def read_user_message(self, text: str) -> str | None:
        """Update the state from the user's message. Returns a directive for the model, if any."""
        p = self.pending
        if p is None:
            return None
        if is_rejection(text):
            self.pending = None
            return "The user declined the preview. Do not order. Ask what they would like to change."
        kind = confirmation_kind(text, p["total"])
        if kind == "none":
            return (
                "An order preview is waiting, but this message is not a confirmation. Deal with the message. "
                "Do not call place_order."
            )
        if kind == "weak" and p["asked_turn"] != self.turn - 1:
            # A bare "yes" may be answering some other question asked since the preview.
            return (
                "The user said yes, but the order preview was not the last thing you showed them. "
                "If they may mean the order, call preview_order and ask again."
            )
        if p["high_value"] and not p["amount_asked"]:
            p.update(amount_asked=True, asked_turn=self.turn)
            self.reask_amount = True
            return (
                f"The user said yes once. The total is Rs {p['total']}, above Rs {self.high_value_limit}, so "
                "a second yes is required. Do not call any tool. State the amount and ask them to confirm it."
            )
        self.authorised = True
        return "The user confirmed the order preview. Call place_order now."

    def check(self, args: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Returns (arguments to send, None) or (None, error for the model)."""
        p = self.pending
        if p is None:
            return None, _blocked(
                "NO_PREVIEW_SHOWN",
                "The user has not seen a preview of this cart. Call preview_order, then ask them to confirm.",
            )
        if not self.authorised:
            return None, _blocked(
                "USER_HAS_NOT_CONFIRMED",
                "The user has not confirmed this preview in their latest message. Show it, ask "
                "for a clear yes, and stop.",
            )
        return {
            "confirmation_id": p["confirmation_id"],
            "acknowledge_high_value": bool(p["high_value"]),
            "acknowledge_over_budget": bool(p["over_budget"]),  # the preview card said so
        }, None

    def on_preview(self, preview: dict[str, Any]) -> None:
        self.authorised = False
        self.pending = {
            "confirmation_id": preview["confirmation_id"],
            "total": preview["total"],
            "high_value": preview["flags"]["high_value"],
            "over_budget": preview["flags"]["over_budget"],
            "asked_turn": self.turn,
            "amount_asked": False,
        }

    def on_cart_change_or_order(self) -> None:
        self.authorised = False
        self.pending = None
