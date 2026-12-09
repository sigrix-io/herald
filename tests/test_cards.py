"""A link's card: asked for on the announcement, frozen into the draft, and posted by a channel that draws one.

Bluesky draws a link's card only when the post carries it, so the card is part of what a preview
shows and a post sends: on Bluesky, against recorded exchanges, its picture read and uploaded as a
blob before anything is posted; on a channel that draws none, nothing changes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, ClassVar

import pytest

import herald.mcp
from herald import (
    Announcement,
    Card,
    Channel,
    Draft,
    JsonLinesLedger,
    NotPosted,
    PostResult,
    get_channel,
    http,
    post,
    prepare,
    preview,
    register,
)
from herald.channels.bluesky import MAX_THUMB_BYTES, BlueskyChannel
from herald.cli import main

ENV = {"HERALD_BLUESKY_HANDLE": "herald-test.bsky.social", "HERALD_BLUESKY_APP_PASSWORD": "abcd-efgh-ijkl-mnop"}
LINK = "https://example.com/releases/2.0"
TEXT = f"Version 2.0 is out \N{EM DASH} read about it: {LINK}"
PICTURE = "https://example.com/releases/2.0/card.png"
CARD = Card(title="Version 2.0", description="A faster importer and a new export format.", image=PICTURE)


def _announcement(**overrides: Any) -> Announcement:
    return Announcement(**{"text": TEXT, "link": LINK, "title": "Version 2.0", "id": "v2.0", "card": CARD, **overrides})


# --- The announcement -----------------------------------------------------------------------------------------------


def test_a_card_takes_the_announcements_link_and_title_unless_it_has_its_own() -> None:
    plain = Announcement(text=TEXT, link=LINK, title="Version 2.0", card=Card(description="Faster."))
    assert plain.card == Card(title="Version 2.0", description="Faster.", link=LINK)

    own = Announcement(text=TEXT, link=LINK, title="Version 2.0", card=Card(title="2.0", link="https://example.com/2"))
    assert (own.card.title, own.card.link) == ("2.0", "https://example.com/2")


@pytest.mark.parametrize(
    ("fields", "refusal"),
    [
        pytest.param({"link": ""}, "needs one", id="no-link"),
        pytest.param({"link": "example.com/2.0"}, "needs one", id="a-link-that-is-no-address"),
        pytest.param({"title": "", "card": Card(description="Faster.")}, "needs a title", id="no-title"),
    ],
)
def test_a_card_needs_a_link_and_a_title(fields: dict[str, Any], refusal: str) -> None:
    with pytest.raises(ValueError, match=refusal):
        _announcement(**fields)


@pytest.mark.parametrize("image", ["http://example.com/card.png", "card.png", "javascript:alert(1)", "https:///x.png"])
def test_a_cards_picture_is_an_https_address(image: str) -> None:
    with pytest.raises(ValueError, match="must be an https address"):
        Card(title="Version 2.0", image=image)


def test_a_card_does_not_change_what_is_announced() -> None:
    assert _announcement(id="").id == _announcement(id="", card=None).id


def test_a_json_announcement_holds_its_card() -> None:
    data = {"text": TEXT, "link": LINK, "title": "Version 2.0", "card": {"description": "Faster.", "image": PICTURE}}

    announcement = Announcement.from_text(json.dumps(data), as_json=True)

    assert announcement.card == Card(title="Version 2.0", description="Faster.", image=PICTURE, link=LINK)
    with pytest.raises(ValueError, match="a card has no colour"):
        Announcement.from_text(json.dumps({**data, "card": {"colour": "red"}}), as_json=True)
    with pytest.raises(ValueError, match="card must be an object"):
        Announcement.from_text(json.dumps({**data, "card": PICTURE}), as_json=True)


# --- The draft ------------------------------------------------------------------------------------------------------


def test_only_a_channel_that_draws_cards_gets_the_card_in_its_draft() -> None:
    draft = prepare(_announcement(), [get_channel("bluesky"), get_channel("mastodon"), get_channel("stdout")])

    cards = {item.channel: item.card for item in draft.items}
    assert cards == {"bluesky": _announcement().card, "mastodon": None, "stdout": None}
    assert [channel for channel in ("bluesky", "mastodon", "stdout") if get_channel(channel).cards] == ["bluesky"]


def test_a_draft_without_a_card_is_the_draft_it_always_was() -> None:
    """Its id is derived from the same content, and its JSON has no card key."""
    announcement = _announcement(card=None)
    draft = prepare(announcement, [get_channel("bluesky")])

    content = json.dumps(
        {"announcement": announcement.id, "items": [["bluesky", draft.items[0].text]]},
        ensure_ascii=False,
        sort_keys=True,
    )
    assert draft.id == hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
    assert "card" not in draft.to_json()["items"][0]


def test_a_different_card_is_a_different_draft() -> None:
    channels = [get_channel("bluesky")]
    first = prepare(_announcement(), channels)
    second = prepare(_announcement(card=Card(description="Another line.")), channels)

    assert first.id != second.id
    assert first.id != prepare(_announcement(card=None), channels).id


def test_a_ledger_keeps_the_card_with_its_draft_and_reads_a_draft_from_before_cards(ledger: JsonLinesLedger) -> None:
    draft = preview(_announcement(), ["bluesky", "stdout"], ledger)

    assert ledger.load_draft(draft.id) == draft
    stored = draft.to_json()
    assert stored["items"][0]["card"] == {
        "title": "Version 2.0",
        "description": "A faster importer and a new export format.",
        "image": PICTURE,
        "link": LINK,
    }
    older = {
        **stored,
        "items": [{key: value for key, value in item.items() if key != "card"} for item in stored["items"]],
    }
    assert [item.card for item in Draft.from_json(older).items] == [None, None]


# --- Posting --------------------------------------------------------------------------------------------------------


class CardChannel(Channel):
    """A channel that draws cards, remembering what each post was handed."""

    name = "cardroom"
    label = "Card room"
    cards = True
    handed: ClassVar[list[dict[str, Any]]] = []

    def post(self, text: str, env: Mapping[str, str], **given: Any) -> PostResult:
        type(self).handed.append({"text": text, **given})
        return PostResult(url="https://cardroom.example/1")


@pytest.fixture
def cardroom(monkeypatch: pytest.MonkeyPatch) -> type[CardChannel]:
    monkeypatch.setattr(CardChannel, "handed", [])
    register(CardChannel)
    return CardChannel


def test_a_post_hands_the_card_to_a_channel_that_draws_one_and_the_text_alone_to_one_that_does_not(
    fake, cardroom, ledger
) -> None:
    """The fake channel's post takes no card, so being handed one would fail it."""
    announcement = _announcement(text="2.0 is out.", link="https://ex.co/2")  # fits the fake channel's 40
    draft = preview(announcement, ["cardroom", "fake"], ledger)

    outcomes = post(draft.id, ledger)

    assert [outcome.status for outcome in outcomes] == ["posted", "posted"]
    assert cardroom.handed == [{"text": draft.items[0].text, "card": announcement.card}]
    assert fake.sent == [draft.items[1].text]


def test_a_channel_that_draws_cards_gets_none_when_the_announcement_asked_for_none(cardroom, ledger) -> None:
    draft = preview(_announcement(card=None), ["cardroom"], ledger)

    post(draft.id, ledger)

    assert cardroom.handed == [{"text": draft.items[0].text}]


def test_a_draft_whose_channel_no_longer_draws_cards_posts_its_text_alone(cardroom, ledger) -> None:
    """An application can post with channels of its own: one of the same name that draws none gets no card."""

    class PlainRoom(Channel):
        name = "cardroom"
        posted: ClassVar[list[str]] = []

        def post(self, text: str, env: Mapping[str, str]) -> PostResult:
            type(self).posted.append(text)
            return PostResult()

    draft = preview(_announcement(), ["cardroom"], ledger)
    assert draft.items[0].card is not None

    [outcome] = post(draft.id, ledger, channels={"cardroom": PlainRoom()})

    assert outcome.status == "posted"
    assert PlainRoom.posted == [draft.items[0].text]


# --- Bluesky --------------------------------------------------------------------------------------------------------


def test_bluesky_posts_the_card_with_its_picture_uploaded_first(replay, ledger) -> None:
    """The exchanges hold the order: sign in, read the picture, upload it, then the record with its embed."""
    replayed = replay("bluesky/post_with_card", ENV)
    draft = preview(_announcement(), ["bluesky"], ledger)

    [outcome] = post(draft.id, ledger, env=ENV)

    assert outcome.status == "posted"
    assert outcome.url == "https://bsky.app/profile/herald-test.bsky.social/post/3l2s5xxv2ze2c"
    assert [request.method for request in replayed.sent] == ["POST", "GET", "POST", "POST"]


def test_bluesky_posts_a_card_with_no_picture_without_uploading_one(replay) -> None:
    replay("bluesky/post_with_card_without_picture", ENV)
    card = _announcement(card=Card(description="A faster importer and a new export format.")).card

    result = BlueskyChannel().post(TEXT, ENV, card=card)

    assert result.url.endswith("/post/3l2s5xxv2ze2c")


def test_a_picture_that_redirects_is_not_followed_and_nothing_is_posted(replay) -> None:
    replayed = replay("bluesky/card_picture_moved", ENV)

    with pytest.raises(NotPosted, match=r"picture at https://example.com answered 302 \(Herald follows no redirect"):
        BlueskyChannel().post(TEXT, ENV, card=_announcement().card)
    assert len(replayed.sent) == 2


def test_a_picture_bluesky_refuses_leaves_nothing_posted(replay) -> None:
    replayed = replay("bluesky/card_picture_refused", ENV)

    with pytest.raises(NotPosted, match=r"Bluesky refused the card's picture \(400: This file is too large"):
        BlueskyChannel().post(TEXT, ENV, card=_announcement().card)
    assert [request.url.rsplit(".", 1)[-1] for request in replayed.sent][-1] == "uploadBlob"


def _answering(picture: http.Response, *, lost: str = ""):
    """A transport that signs in, answers the picture with ``picture``, and records what else is asked.

    ``lost`` names the request, ``picture`` or ``upload``, that gets no answer.
    """
    asked: list[str] = []

    def transport(request: http.Request, timeout: float) -> http.Response:
        asked.append(request.url)
        if request.url.endswith("createSession"):
            session = {"did": "did:plc:z72i7hdynmk6r22z27h6tvur", "handle": "h.bsky.social", "accessJwt": "jwt"}
            return http.Response(200, {"content-type": "application/json"}, json.dumps(session).encode())
        if (request.url == PICTURE and lost == "picture") or (request.url.endswith("uploadBlob") and lost == "upload"):
            raise TimeoutError("timed out")
        if request.url == PICTURE:
            return picture
        if request.url.endswith("uploadBlob"):
            blob = {"blob": {"$type": "blob", "ref": {"$link": "bafkrei"}, "mimeType": "image/png", "size": 1}}
            return http.Response(200, {"content-type": "application/json"}, json.dumps(blob).encode())
        raise AssertionError(f"nothing else is asked before the post: {request.url}")

    return transport, asked


@pytest.mark.parametrize(
    ("picture", "refusal"),
    [
        pytest.param(
            http.Response(200, {"content-type": "text/html"}, b"<html>"), "is text/html, not a JPEG", id="a-page"
        ),
        pytest.param(http.Response(200, {}, b"\x89PNG"), "is of no stated type", id="no-type"),
        pytest.param(http.Response(200, {"content-type": "image/png"}, b""), "is empty", id="empty"),
        pytest.param(
            http.Response(200, {"content-type": "image/png"}, b"\0" * (MAX_THUMB_BYTES + 1)),
            "is over the 1,000,000 bytes Bluesky takes",
            id="too-large",
        ),
        pytest.param(http.Response(404, {"content-type": "text/html"}, b"gone"), "answered 404$", id="missing"),
    ],
)
def test_a_picture_bluesky_could_not_take_is_refused_before_it_is_uploaded(
    monkeypatch: pytest.MonkeyPatch, picture: http.Response, refusal: str
) -> None:
    transport, asked = _answering(picture)
    monkeypatch.setattr(http, "transport", transport)

    with pytest.raises(NotPosted, match=refusal):
        BlueskyChannel().post(TEXT, ENV, card=_announcement().card)
    assert asked[-1] == PICTURE, "nothing was uploaded or posted"


def test_a_picture_of_the_largest_size_is_uploaded(monkeypatch: pytest.MonkeyPatch) -> None:
    picture = http.Response(200, {"content-type": "image/jpeg; charset=binary"}, b"\0" * MAX_THUMB_BYTES)
    transport, asked = _answering(picture)
    monkeypatch.setattr(http, "transport", transport)

    with pytest.raises(AssertionError, match=r"nothing else is asked before the post: .*createRecord"):
        BlueskyChannel().post(TEXT, ENV, card=_announcement().card)
    assert asked[-2].endswith("uploadBlob")


@pytest.mark.parametrize("lost", ["picture", "upload"])
def test_no_answer_before_the_post_leaves_nothing_posted(monkeypatch: pytest.MonkeyPatch, lost: str) -> None:
    transport, asked = _answering(http.Response(200, {"content-type": "image/png"}, b"\x89PNG"), lost=lost)
    monkeypatch.setattr(http, "transport", transport)

    with pytest.raises(NotPosted, match="failed, before anything was posted: TimeoutError"):
        BlueskyChannel().post(TEXT, ENV, card=_announcement().card)
    assert not asked[-1].endswith("createRecord")


# --- What a person and an assistant are shown -----------------------------------------------------------------------


def test_the_command_shows_the_card_with_the_text_it_goes_with(capsys) -> None:
    code = main(
        [
            "preview",
            "--to", "bluesky,stdout",
            "--text", TEXT,
            "--link", LINK,
            "--title", "Version 2.0",
            "--card-description", "A faster importer and a new export format.",
            "--card-image", PICTURE,
        ]
    )  # fmt: skip

    assert code == 0
    shown = capsys.readouterr().out
    bluesky, stdout = shown.split("--- bluesky:")[1].split("--- stdout:")
    assert "Card: Version 2.0\n  A faster importer and a new export format.\n" in bluesky
    assert f"  Picture: {PICTURE}" in bluesky
    assert "Card:" not in stdout


def test_a_flag_changes_one_field_of_a_card_a_file_asked_for(tmp_path, capsys) -> None:
    source = tmp_path / "announcement.json"
    card = {"description": "From the file.", "image": PICTURE}
    source.write_text(json.dumps({"text": TEXT, "link": LINK, "title": "Version 2.0", "card": card}), encoding="utf-8")

    assert main(["preview", str(source), "--to", "bluesky", "--card-title", "Two point oh", "--json"]) == 0

    [item] = json.loads(capsys.readouterr().out)["draft"]["items"]
    assert item["card"] == {"title": "Two point oh", "description": "From the file.", "image": PICTURE, "link": LINK}


def test_the_assistant_previews_the_card_and_gets_it_back(ledger) -> None:
    server = herald.mcp.Server(ledger)
    arguments = {
        "channels": ["bluesky", "stdout"],
        "text": TEXT,
        "link": LINK,
        "title": "Version 2.0",
        "card": {"description": "A faster importer and a new export format.", "image": PICTURE},
    }

    result = server._call_tool({"name": "preview", "arguments": arguments}, "2025-11-25")

    assert result["isError"] is False
    text = result["content"][0]["text"]
    assert "Card: Version 2.0" in text.split("--- end of bluesky ---")[0]
    assert "Card:" not in text.split("--- end of bluesky ---")[1]
    items = result["structuredContent"]["items"]
    assert items[0]["card"]["image"] == PICTURE and "card" not in items[1]
    tools = {tool["name"]: tool for tool in server._list_tools({}, "2025-11-25")["tools"]}
    assert set(tools["preview"]["inputSchema"]["properties"]["card"]["properties"]) == set(Card.__dataclass_fields__)


@pytest.mark.parametrize("card", [PICTURE, {"title": 2}, {"colour": "red"}, {"image": "http://example.com/x.png"}])
def test_the_assistant_is_told_what_is_wrong_with_a_card(ledger, card: object) -> None:
    server = herald.mcp.Server(ledger)
    arguments = {"channels": ["bluesky"], "text": TEXT, "link": LINK, "title": "Version 2.0", "card": card}

    result = server._call_tool({"name": "preview", "arguments": arguments}, "2025-11-25")

    assert result["isError"] is True
    assert "card" in result["content"][0]["text"]
