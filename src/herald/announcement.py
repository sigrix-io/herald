"""What gets announced: the text, a link, the text one channel should get instead, and the link's card."""

from __future__ import annotations

import hashlib
import json
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any


def _is_web_address(value: str, *, secure: bool) -> bool:
    parts = urllib.parse.urlsplit(value)
    schemes = ("https",) if secure else ("http", "https")
    return parts.scheme in schemes and bool(parts.hostname) and not any(char.isspace() for char in value)


@dataclass(frozen=True)
class Card:
    """The preview of a link that a platform draws under a post: a title, a description and a picture.

    Some platforms build a link's card themselves from the page it points to. Others, Bluesky among
    them, draw one only when the post carries it, so a channel that can carries this card with the
    post, and a channel that cannot posts the text alone. Its ``link`` and ``title`` default to the
    announcement's. ``image`` is the https address of the picture, which the channel reads as it
    posts: a JPEG, PNG, WebP or GIF, read with no redirect followed.
    """

    title: str = ""
    description: str = ""
    image: str = ""
    link: str = ""

    def __post_init__(self) -> None:
        for name in ("title", "description", "image", "link"):
            object.__setattr__(self, name, str(getattr(self, name) or "").strip())
        if self.image and not _is_web_address(self.image, secure=True):
            raise ValueError(f"a card's image must be an https address, got {self.image!r}")

    def lines(self) -> list[str]:
        """The card as a preview shows it: its title, then its description, link and picture."""
        shown = [f"Card: {self.title}"]
        shown += [f"  {self.description}"] if self.description else []
        shown.append(f"  {self.link}")
        shown += [f"  Picture: {self.image}"] if self.image else ["  No picture"]
        return shown

    @classmethod
    def from_json(cls, data: object, *, source: str = "the input") -> Card:
        """A card from a JSON object holding any of ``title``, ``description``, ``image`` and ``link``."""
        if not isinstance(data, dict):
            raise ValueError(f"{source}: card must be an object with a title, description, image or link")
        unknown = sorted(set(data) - {"title", "description", "image", "link"})
        if unknown:
            raise ValueError(f"{source}: a card has no {', '.join(unknown)}")
        return cls(**{key: str(value or "") for key, value in data.items()})


@dataclass(frozen=True)
class Announcement:
    """One thing to announce.

    ``id`` is what makes the announcement post once per channel, so give it whatever already
    names the thing announced (a release tag, a post's slug). Left empty, it is derived from the
    link and the title, or from the text when there is neither, so the same announcement made
    twice gets the same id.

    ``card`` asks for the link's card, on the channels that draw one (:class:`Card`). It does not
    change the id: the card shows the thing announced, it is not another one.
    """

    text: str
    link: str = ""
    title: str = ""
    per_channel: Mapping[str, str] = field(default_factory=dict)
    id: str = ""
    card: Card | None = None

    def __post_init__(self) -> None:
        if not self.text.strip() and not any(text.strip() for text in self.per_channel.values()):
            raise ValueError("an announcement needs some text")
        overrides = {str(name).strip().lower(): str(text) for name, text in self.per_channel.items()}
        object.__setattr__(self, "per_channel", MappingProxyType(overrides))
        if not self.id:
            basis = f"{self.link}\n{self.title}" if (self.link or self.title) else self.text
            object.__setattr__(self, "id", "a-" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16])
        if self.card is not None:
            card = replace(self.card, link=self.card.link or self.link, title=self.card.title or self.title)
            if not _is_web_address(card.link, secure=False):
                raise ValueError("a card previews a link, so the announcement or its card needs one (http or https)")
            if not card.title:
                raise ValueError("a card needs a title: give the announcement or its card one")
            object.__setattr__(self, "card", card)

    def text_for(self, channel: str) -> str:
        """The text written for ``channel``, else the announcement's own."""
        return self.per_channel.get(channel, self.text)

    @classmethod
    def from_file(cls, path: str | Path, **overrides: Any) -> Announcement:
        """Read an announcement from a ``.json`` file, or take a text file's content as its text."""
        source = Path(path)
        raw = source.read_text(encoding="utf-8")
        return cls.from_text(raw, as_json=source.suffix.lower() == ".json", source=str(source), **overrides)

    @classmethod
    def from_text(cls, raw: str, *, as_json: bool, source: str = "the input", **overrides: Any) -> Announcement:
        """An announcement from ``raw``: a JSON object, or the announcement's text itself.

        A JSON object holds ``text`` and optionally ``link``, ``title``, ``id``, ``channels`` (a
        channel's name to its own text) and ``card`` (an object with any of the :class:`Card`'s
        fields). Keyword arguments that are not empty win over it.
        """

        if as_json:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError(f"{source} must hold a JSON object")
            channels = data.get("channels") or {}
            if not isinstance(channels, dict):
                raise ValueError(f"{source}: channels must map a channel's name to its text")
            fields: dict[str, Any] = {
                "text": str(data.get("text") or ""),
                "link": str(data.get("link") or ""),
                "title": str(data.get("title") or ""),
                "id": str(data.get("id") or ""),
                "per_channel": channels,
            }
            if data.get("card") is not None:
                fields["card"] = Card.from_json(data["card"], source=source)
        else:
            fields = {"text": raw.strip()}
        fields.update({key: value for key, value in overrides.items() if value})
        return cls(**fields)


__all__ = ["Announcement", "Card"]
