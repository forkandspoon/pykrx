"""Offline tests for English KRX Data Marketplace member login (auth.login_krx).

KRX answers the Korean login (MDCCOMS001D1.cmd) with CD005 for English-portal members,
who sign in through MDCCOMS001D1EN.cmd. Report requests are unchanged after login.
A local Requests adapter stands in for KRX; it refuses non-browser User-Agents with
HTTP 403, as KRX's edge does.
"""

import json
from urllib.parse import parse_qs

import pytest
import requests

from pykrx.website.comm import auth

CLIENT = "/contents/MDC/COMS/client/"
KO_LOGIN = CLIENT + "MDCCOMS001D1.cmd"
EN_LOGIN = CLIENT + "MDCCOMS001D1EN.cmd"
CERT = CLIENT + "loginCertification.cmd"
KO_WARMUP = [CLIENT + "MDCCOMS001.cmd", CLIENT + "view/login.jsp?site=mdc"]
EN_WARMUP = [CLIENT + "MDCCOMS001.cmd", CLIENT + "view/login_en.jsp?site=mdc"]
DATA = "/comm/bldAttendant/getJsonData.cmd"


class Portal(requests.adapters.BaseAdapter):
    def __init__(self, ko="CD005", en="CD001"):
        super().__init__()
        self.calls = []
        self.replies = {KO_LOGIN: [ko], EN_LOGIN: [en]}

    def send(self, request, **kwargs):
        self.calls.append(request)
        response = requests.Response()
        response.request, response.status_code = request, 200
        if not request.headers.get("User-Agent", "").startswith("Mozilla/5.0"):
            response.status_code, response._content = 403, b"Service unavailable"
            return response
        path = request.path_url
        if path in self.replies:
            queue = self.replies[path]
            data = {"_error_code": queue.pop(0) if len(queue) > 1 else queue[0]}
        elif path == DATA:
            row = dict.fromkeys(
                (
                    "TDD_OPNPRC",
                    "TDD_HGPRC",
                    "TDD_LWPRC",
                    "TDD_CLSPRC",
                    "ACC_TRDVOL",
                    "ACC_TRDVAL",
                    "FLUC_RT",
                    "MKTCAP",
                ),
                "1,234",
            )
            data = {"OutBlock_1": [dict(row, ISU_SRT_CD="005930")]}
        else:
            data = {}
        response._content = json.dumps(data).encode()
        return response

    def close(self):
        pass


def _login(monkeypatch, portal, locale=None):
    if locale is None:
        monkeypatch.delenv("KRX_LOCALE", raising=False)
    else:
        monkeypatch.setenv("KRX_LOCALE", locale)
    http = requests.Session()
    http.mount("https://", portal)
    ok = auth.login_krx("member", "secret", http)
    return ok, [r.path_url for r in portal.calls]


def test_auto_falls_back_to_english_member_login(monkeypatch):
    portal = Portal()
    ok, paths = _login(monkeypatch, portal)
    assert ok
    assert paths == KO_WARMUP + [KO_LOGIN] + EN_WARMUP + [EN_LOGIN, CERT]
    body = parse_qs(portal.calls[paths.index(EN_LOGIN)].body)
    assert body == {"mbrId": ["member"], "pw": ["secret"]}


def test_every_request_sends_browser_user_agent(monkeypatch):
    portal = Portal()
    _login(monkeypatch, portal)
    assert all(r.headers["User-Agent"] == auth.USER_AGENT for r in portal.calls)


def test_locale_en_skips_korean_endpoint(monkeypatch):
    ok, paths = _login(monkeypatch, Portal(), "en")
    assert ok
    assert paths == EN_WARMUP + [EN_LOGIN, CERT]


def test_locale_ko_never_tries_english(monkeypatch):
    ok, paths = _login(monkeypatch, Portal(), "ko")
    assert not ok
    assert paths == KO_WARMUP + [KO_LOGIN]


def test_korean_member_flow_is_unchanged(monkeypatch):
    portal = Portal(ko="CD001")
    ok, paths = _login(monkeypatch, portal)
    assert ok
    assert paths == KO_WARMUP + [KO_LOGIN]
    body = parse_qs(portal.calls[-1].body, keep_blank_values=True)
    assert set(body) == {"mbrNm", "telNo", "di", "certType", "mbrId", "pw"}


def test_korean_duplicate_login_unchanged(monkeypatch):
    portal = Portal()
    portal.replies[KO_LOGIN] = ["CD011", "CD001"]
    ok, paths = _login(monkeypatch, portal)
    assert ok
    assert paths == KO_WARMUP + [KO_LOGIN, KO_LOGIN]


def test_english_duplicate_login_retries_with_skipdup(monkeypatch):
    portal = Portal()
    portal.replies[EN_LOGIN] = ["CD011", "CD001"]
    ok, paths = _login(monkeypatch, portal, "en")
    assert ok
    assert paths == EN_WARMUP + [EN_LOGIN, EN_LOGIN, CERT]
    assert parse_qs(portal.calls[3].body)["skipDup"] == ["Y"]


def test_declined_english_login_stops_before_certification(monkeypatch):
    ok, paths = _login(monkeypatch, Portal(en="CD005"), "en")
    assert not ok
    assert paths[-1] == EN_LOGIN


def test_report_request_and_frame_are_unchanged(monkeypatch):
    portal = Portal()
    http = requests.Session()
    http.mount("https://", portal)
    previous = auth._auth_session
    auth.set_auth_session(auth.KRXSession(session=http, is_authenticated=True))
    try:
        from pykrx import stock

        frame = stock.get_market_ohlcv_by_ticker("20261208", market="ALL")
    finally:
        auth.set_auth_session(previous)
    body = parse_qs(portal.calls[-1].body)
    assert body == {
        "bld": ["dbms/MDC/STAT/standard/MDCSTAT01501"],
        "mktId": ["ALL"],
        "trdDd": ["20261208"],
    }
    assert list(frame.columns) == [
        "시가",
        "고가",
        "저가",
        "종가",
        "거래량",
        "거래대금",
        "등락률",
        "시가총액",
    ]
    assert frame.loc["005930", "종가"] == 1234


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
