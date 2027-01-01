from unittest.mock import MagicMock

import pytest
from samsungtvws.exceptions import ConnectionFailure

import server

GOODBYE = {"event": "ms.channel.clientDisconnect", "data": {}}


def _tv(*outcomes):
    arts = [MagicMock(**{"open.side_effect": outcome}) for outcome in outcomes]
    return MagicMock(**{"art.side_effect": arts}), arts


def test_reopens_after_the_tv_says_goodbye_to_an_old_client(monkeypatch):
    monkeypatch.setattr(server.time, "sleep", lambda _s: None)
    tv, arts = _tv(ConnectionFailure(GOODBYE), None)
    assert server.art_connection(tv) is arts[1]


def test_gives_up_after_three_goodbyes(monkeypatch):
    monkeypatch.setattr(server.time, "sleep", lambda _s: None)
    tv, _ = _tv(*[ConnectionFailure(GOODBYE) for _ in range(3)])
    with pytest.raises(ConnectionFailure):
        server.art_connection(tv)
    assert tv.art.call_count == 3


def test_other_failures_are_not_retried_here():
    tv, _ = _tv(ConnectionFailure({"event": "ms.channel.timeOut"}))
    with pytest.raises(ConnectionFailure):
        server.art_connection(tv)
    assert tv.art.call_count == 1
