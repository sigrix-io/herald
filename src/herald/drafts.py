"""Fit and preview: the exact text each channel will get, as a draft with an id.

Preparing a draft makes no network call. A post sends a draft and nothing else, so the text a
person (or an assistant's user) was shown is the text that goes out, and so is the link card shown
beside it on a channel that draws one.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from herald.announcement import Announcement, Card
from herald.channels import Channel


@dataclass(frozen=True)
class DraftItem:
    """One channel's exact text, how long it is to that platform, and the card it posts with it.

    ``card`` is set only for a channel that draws cards, when the announcement asked for one.
    """

    channel: str
    text: str
    count: int
    limit: int | None
    card: Card | None = None

    def to_json(self) -> dict[str, object]:
        """The item as JSON, with ``card`` only when it has one, so an item without is as it always was."""
        data = asdict(self)
        if self.card is None:
            del data["card"]
        return data


@dataclass(frozen=True)
class Draft:
    """What a preview showed, ready to post. Its ``id`` is derived from that content."""

    id: str
    announcement_id: str
    items: tuple[DraftItem, ...]
    created_at: str

    def to_json(self) -> dict[str, object]:
        return {**asdict(self), "items": [item.to_json() for item in self.items]}

    @classmethod
    def from_json(cls, data: dict[str, object]) -> Draft:
        known = DraftItem.__dataclass_fields__
        items = []
        for item in data["items"]:  # type: ignore[union-attr]
            fields = {key: value for key, value in item.items() if key in known}
            if fields.get("card") is not None:
                fields["card"] = Card.from_json(fields["card"], source="the draft")
            items.append(DraftItem(**fields))  # type: ignore[arg-type]
        return cls(
            id=str(data["id"]),
            announcement_id=str(data["announcement_id"]),
            items=tuple(items),
            created_at=str(data["created_at"]),
        )


class TooLong(Exception):
    """At least one channel's text is over its limit. Nothing is cut to fit."""

    def __init__(self, items: Sequence[DraftItem]) -> None:
        self.items = tuple(items)
        parts = [f"{item.channel} is {item.count} of {item.limit}" for item in self.items]
        super().__init__("too long, so nothing was prepared: " + "; ".join(parts))


def prepare(announcement: Announcement, channels: Sequence[Channel]) -> Draft:
    """Fit ``announcement`` to each of ``channels`` and return the draft, or raise :class:`TooLong`."""
    if not channels:
        raise ValueError("choose at least one channel")
    names = [channel.name for channel in channels]
    if len(set(names)) != len(names):
        raise ValueError(f"a channel is chosen twice: {names}")
    items = []
    for channel in channels:
        if not announcement.text_for(channel.name).strip():
            raise ValueError(f"there is no text for {channel.name}")
        text = channel.render(announcement)
        card = announcement.card if channel.cards else None
        items.append(DraftItem(channel.name, text, channel.count(text), channel.limit, card))
    over = [item for item in items if item.limit is not None and item.count > item.limit]
    if over:
        raise TooLong(over)
    # A card joins an item's content only where there is one, so a draft without cards keeps the id
    # it had before Herald drew any.
    content = json.dumps(
        {"announcement": announcement.id, "items": [_content(item) for item in items]},
        ensure_ascii=False,
        sort_keys=True,
    )
    draft_id = hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
    created = datetime.now(UTC).isoformat(timespec="seconds")
    return Draft(id=draft_id, announcement_id=announcement.id, items=tuple(items), created_at=created)


def _content(item: DraftItem) -> list[object]:
    if item.card is None:
        return [item.channel, item.text]
    return [item.channel, item.text, asdict(item.card)]


__all__ = ["Draft", "DraftItem", "TooLong", "prepare"]
