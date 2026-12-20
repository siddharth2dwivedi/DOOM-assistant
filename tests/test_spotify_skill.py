"""Unit tests for generic Spotify playback parser and skill (no hardcoded songs/artists)."""

from __future__ import annotations

from doom.fast_path import match_fast_path
from doom.spotify_skill import parse_playback_request


def test_parse_english_playback_variants() -> None:
    assert parse_playback_request("play sample track alpha") == ("sample track alpha", "top")
    assert parse_playback_request("play my road trip list") == ("road trip list", "playlist")
    assert parse_playback_request("play my chill playlist") == ("chill", "playlist")
    assert parse_playback_request("play some acoustic mood") == ("acoustic mood", "top")
    assert parse_playback_request("play album demo record one") == ("demo record one", "album")
    assert parse_playback_request("play artist demo artist beta") == ("demo artist beta", "artist")
    assert parse_playback_request("play song example tune on spotify") == ("example tune", "song")


def test_parse_hindi_hinglish_playback_variants() -> None:
    assert parse_playback_request("spotify pe sample mood chala do") == ("sample mood", "top")
    assert parse_playback_request("spotify par demo track bajao") == ("demo track", "top")
    assert parse_playback_request("dummy tune bajao") == ("dummy tune", "top")
    assert parse_playback_request("gaana sample beat bajao") == ("sample beat", "top")
    assert parse_playback_request("play") is None
    assert parse_playback_request("play pause") is None


def test_fast_path_routes_generic_playback() -> None:
    assert match_fast_path("play some chill beats", {}) == (
        "spotify_play",
        {"query": "chill beats", "kind": "top"},
    )
    assert match_fast_path("spotify pe sample track chala do", {}) == (
        "spotify_play",
        {"query": "sample track", "kind": "top"},
    )
