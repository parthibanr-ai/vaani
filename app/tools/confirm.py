"""Server-side confirm-before-write. The model cannot commit a write by itself.

A pending action commits only if the user, AFTER hearing the read-back, says something
that is wholly affirmative, or taps Confirm. Anything unrecognised counts as unclear.
"""
import asyncio
import time
import unicodedata
import uuid
from dataclasses import dataclass, field

TTL_SECONDS = 90

AFFIRM = set(
    "yes yeah yep ok okay sure confirm confirmed correct haan haanji han haa theek thik sahi "
    "aama aamaa aamam ama amam sari seri "
    "हाँ हां हा ठीक सही ஆமா ஆமாம் ஆம் சரி "
    "proceed ahead यस येस ओके श्योर प्रोसीड कन्फर्म कन्फर्म्ड कंफर्म कंफर्म्ड "
    "யெஸ் ஓகே ப்ரொசீட் கன்ஃபார்ம் கன்ஃபர்ம்".split()
)
# Words allowed alongside an affirmative without changing its meaning.
FILLER = set(
    "hai ji please do it go ahead raise log save create submit ticket kar karo kardo karden "
    "karein dijiye bana banao banado de dijie bilkul pannunga pannu podunga podu thaan "
    "है जी कर करो दो दीजिए बना बनाओ टिकट बिल्कुल பண்ணுங்க பண்ணு போடுங்க போடு டிக்கெட் "
    "purchase request कीजिए करिए करदो रेज रेज़ क्रिएट सबमिट प्लीज़ प्लीज पर्चेज परचेज "
    "रिक्वेस्ट गो इट ரைஸ் பண்ணலாம் ப்ளீஸ் "
    "tip record this that them update change fault log entry rakh lo li lijiye karlo "
    "close resolve it request send ask क्लोज़ क्लोज रिज़ॉल्व रिक्वेस्ट भेज भेजो दें க்ளோஸ் அனுப்புங்க "
    "सेव लॉग टिप रिकॉर्ड अपडेट एंट्री फॉल्ट इसे इसको ये यह वो रख लो लीजिए लिख करलो "
    "சேவ் லாக் டிப் பதிவு இத இதை வெச்சுக்கோங்க".split()
)
NEGATE = set(
    "no nope not dont don't cancel stop wait nahi nahin nai mat ruko rehne vendam venda "
    "vendaam illa illai नहीं नही मत रुको रहने வேண்டாம் வேணாம் இல்ல இல்லை "
    "नो डोंट कैंसल कैंसिल स्टॉप वेट நோ கேன்சல் ஸ்டாப்".split()
)


def words(text):
    text = unicodedata.normalize("NFC", text.lower()).replace("’", "'")
    cleaned = "".join(
        " " if unicodedata.category(c)[0] in "PSZ" and c != "'" else c for c in text
    )
    return cleaned.split()


def classify(text) -> str:
    """Return 'yes', 'no' or 'unclear'."""
    said = words(text)
    if any(w in NEGATE for w in said):
        return "no"
    if any(w in AFFIRM for w in said) and all(w in AFFIRM | FILLER for w in said):
        return "yes"
    return "unclear"


@dataclass
class Pending:
    tool: str
    args: dict
    summary: str
    known: frozenset = frozenset()  # similar records the user was told about
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    created: float = field(default_factory=time.monotonic)
    model_spoke: bool = False
    armed: bool = False  # True once the read-back is over and the user may answer
    heard: str = ""


class ConfirmationGate:
    def __init__(self):
        self.pending: Pending | None = None
        self._heard = asyncio.Event()
        self.last_heard = ""

    def propose(self, tool, args, summary, known=frozenset()) -> Pending:
        self.pending = Pending(tool, args, summary, known)  # replaces any earlier proposal
        self._heard.clear()
        return self.pending

    def on_model_output(self):
        if self.pending:
            self.pending.model_spoke = True

    def on_model_turn_end(self):
        """Call on turn_complete or interrupted."""
        if self.pending and self.pending.model_spoke:
            self.pending.armed = True

    def on_user_speech(self, fragment):
        if self.pending and self.pending.armed:
            self.pending.heard += fragment
            self._heard.set()

    def _live(self, action_id) -> Pending | None:
        p = self.pending
        if p is None or p.id != action_id:
            return None
        if time.monotonic() - p.created > TTL_SECONDS:
            self.pending = None
            return None
        return p

    def cancel(self, action_id) -> bool:
        if self._live(action_id) is None:
            return False
        self.pending = None
        return True

    def take_by_tap(self, action_id) -> Pending | None:
        p = self._live(action_id)
        if p:
            self.pending = None
        return p

    async def take_by_voice(self, action_id, wait=3.0, settle=0.8):
        """Return (pending or None, verdict). Waits for late transcription."""
        p = self._live(action_id)
        if p is None:
            return None, "no_pending_action"
        if not p.armed:
            return None, "not_read_back_yet"
        if not p.heard.strip():
            try:
                await asyncio.wait_for(self._heard.wait(), wait)
            except asyncio.TimeoutError:
                return None, "unclear"
        # transcripts arrive in fragments: wait until they stop growing
        seen = None
        while seen != p.heard:
            seen = p.heard
            await asyncio.sleep(settle)
        if self._live(action_id) is not p:  # tapped or replaced meanwhile
            return None, "no_pending_action"
        self.last_heard = p.heard
        verdict = classify(p.heard)
        if verdict == "yes":
            self.pending = None
            return p, verdict
        if verdict == "no":
            self.pending = None
        else:
            p.heard = ""
            self._heard.clear()
        return None, verdict
