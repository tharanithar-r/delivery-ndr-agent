"""FR-8.1 per-brand configuration.

Every brand gets a display name, a voice for the model, the actions its ops
team allows and the languages we write to its customers in.

`allowed_actions` is a control, not a hint: `orchestrator.respond` drops any
write the brand does not allow, whatever the model proposed, and refuses with
`ACTION_NOT_ALLOWED`. `tests/test_brands.py` proves it with a brand that does
not allow `prepaid`.

Why the shipped values are permissive: the pilot's ten brands all take all five
outcomes and all four languages, so the defaults here are the values the data
supports. Restricting a brand the pilot does not restrict would invent a policy
the client never asked for and start refusing customers the brand would serve.
"""

from dataclasses import dataclass

ALL_ACTIONS = frozenset({"reattempt", "address_update", "prepaid", "rto", "opt_out"})
ALL_LANGUAGES = ("en", "hi", "hinglish", "ta", "tanglish")


@dataclass(frozen=True)
class Brand:
    name: str
    display_name: str
    tone: str
    allowed_actions: frozenset[str] = ALL_ACTIONS
    languages: tuple[str, ...] = ALL_LANGUAGES

    @property
    def primary_language(self) -> str:
        return self.languages[0]

    def allows(self, action: str) -> bool:
        return action in self.allowed_actions

    def speaks(self, language: str) -> bool:
        return language in self.languages


DEFAULT = Brand(
    name="default",
    display_name="Dellivery",
    tone="warm, plain-spoken and brief",
)

BRANDS: dict[str, Brand] = {
    "boAt": Brand("boAt", "boAt", "young and casual, never salesy"),
    "Bewakoof": Brand("Bewakoof", "Bewakoof", "friendly and casual"),
    "Plum": Brand("Plum", "Plum", "warm and reassuring"),
    "Mamaearth": Brand("Mamaearth", "Mamaearth", "gentle and trustworthy"),
    "Snitch": Brand("Snitch", "Snitch", "crisp and modern"),
    "The Souled Store": Brand("The Souled Store", "The Souled Store", "quirky and casual"),
    "Wakefit": Brand("Wakefit", "Wakefit", "calm and practical"),
    "Sugar Cosmetics": Brand("Sugar Cosmetics", "Sugar Cosmetics", "playful and bright"),
    "Lenskart Lite": Brand("Lenskart Lite", "Lenskart", "plain and direct"),
    "Bombay Shaving Co": Brand("Bombay Shaving Co", "Bombay Shaving Co", "confident and tidy"),
}


def config_for(name: str | None) -> Brand:
    """The brand's config, or the default for a brand we do not have."""
    return BRANDS.get((name or "").strip(), DEFAULT)
