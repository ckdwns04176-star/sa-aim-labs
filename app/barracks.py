"""서든 병영수첩(barracks.sa.nexon.com) 주소 해석 — v1.5.0.

NEXON Open API 의 `ouid`(32자 hex)와 병영수첩 URL 의 `user_nexon_sn`
(`96E8A3306F1061D2SA` 처럼 16자 hex + `SA`)은 **다른 값**이다.  그래서 지금까지
`내 병영수첩` 버튼이 엉뚱한 주소(`/{ouid}/detail`)를 열었다.

여기서는 병영수첩이 스스로 쓰는 검색 API 로 닉네임 → `user_nexon_sn` 을 찾고,
프로필 응답에서 클랜 ID·프로필 사진 주소까지 함께 저장한다.  한 번 찾은 값은
`data.json` 의 `barracks_ids` 에 캐시해서 두 번 부르지 않는다.

병영수첩은 봇 차단(WAF)이 있어 요청이 거절될 수 있다.  그때는 예외를 올리지 않고
`{"ok": False, "reason": ...}` 을 돌려주며, 화면은 저장된 값이나 검색 페이지로
물러난다.  표준 라이브러리 + 이미 의존성에 있는 requests 만 쓴다.

v2.1.4 — 병영수첩 조회(requests)도 `app/net.py` 의 공용 SSL 컨텍스트로 검사한다.
requests 기본값은 certifi 목록만 믿어서 PC방·백신의 HTTPS 검사(자체 루트 인증서)를
알아보지 못했고, 병영수첩 주소를 찾지 못한 것처럼 보였다.  이제 urllib 쪽과 같은
컨텍스트(Windows 는 truststore = Windows 인증서 저장소)를 쓰고, 예전 서버의 약한
키(`key too weak`)일 때만 SECLEVEL=1 컨텍스트로 **한 번** 다시 시도한다.
SSL 오류는 다른 모듈과 같은 안내 문구로 바꾸고 원문은 로그에 남긴다.
**`verify=False` · `CERT_NONE` · `check_hostname=False` 는 쓰지 않는다.**
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.parse
from typing import Any

try:  # 패키지(app.barracks)로 불릴 때
    from . import net
    from .net import SSL_HINT
    from .net import is_weak_key_error
    from .net import is_ssl_error
    from .net import error_message as ssl_error_message
except ImportError:  # pragma: no cover - 단독 실행
    import net  # type: ignore[no-redef]
    from net import SSL_HINT  # type: ignore[no-redef]
    from net import is_weak_key_error  # type: ignore[no-redef]
    from net import is_ssl_error  # type: ignore[no-redef]
    from net import error_message as ssl_error_message  # type: ignore[no-redef]

log = logging.getLogger("barracks")

BASE = "https://barracks.sa.nexon.com"
SN_RE = re.compile(r"([0-9A-Fa-f]{16}SA)")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# v2.2.9 — 병영수첩이 403(차단)으로 막혔을 때 사용자에게 그대로 보여 줄 안내.
#   주소는 저장해 두고, 인게임 닉네임을 함께 받아 그 주소에 연결한다.
BLOCKED_HINT = "병영수첩 사이트가 차단 중이라 인게임 닉네임(특수문자 포함)을 함께 입력해 주세요"
BLOCKED_STATUS = (403, 429, 503)
MAX_NICK = 12


def parse_sn(text: str) -> str:
    """병영수첩 URL·ID 어디서든 `user_nexon_sn` 만 뽑는다."""
    match = SN_RE.search(str(text or ""))
    return match.group(1).upper() if match else ""


def profile_url(sn: str, tab: str = "detail") -> str:
    sn = parse_sn(sn) or str(sn or "").strip().upper()
    if not sn:
        return BASE
    tab = tab if tab in ("detail", "match", "mastery") else "detail"
    return f"{BASE}/{sn}/{tab}"


def clan_url(clan_id: str) -> str:
    clan_id = str(clan_id or "").strip()
    return f"https://clan.sa.nexon.com/{urllib.parse.quote(clan_id)}" if clan_id else ""


def search_page() -> str:
    return BASE


def _headers() -> dict[str, str]:
    return {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
        "Referer": BASE + "/",
        "Origin": BASE,
        "X-Requested-With": "XMLHttpRequest",
    }


def ssl_adapter(*, weak_ok: bool = False) -> Any:
    """requests 어댑터 — `net.ssl_context()` 로 인증서를 검사한다.

    requests 의 기본 어댑터는 ``certifi`` 목록만 믿는다.  PC방·백신의 HTTPS
    검사는 PC 에 설치한 자기 루트 인증서로 다시 서명한 인증서를 내보내므로,
    그 인증서를 알아보지 못해 검증이 실패한다.  urllib 쪽과 같은 공용
    컨텍스트(Windows 는 truststore = Windows 인증서 저장소)를 넘기면 같은
    기준으로 검사한다.  ``weak_ok=True`` 는 SECLEVEL=1 대체 컨텍스트다.
    """
    from requests.adapters import HTTPAdapter

    context = net.ssl_context(weak_ok=weak_ok)

    class _CommonSSLAdapter(HTTPAdapter):
        """풀 매니저마다 공용 컨텍스트를 넣는 HTTPAdapter."""

        def init_poolmanager(self, *args: Any, **kwargs: Any) -> Any:
            kwargs["ssl_context"] = context
            return super().init_poolmanager(*args, **kwargs)

        def proxy_manager_for(self, proxy: Any, **kwargs: Any) -> Any:
            kwargs["ssl_context"] = context
            return super().proxy_manager_for(proxy, **kwargs)

        def cert_verify(self, conn: Any, url: str, verify: Any, cert: Any) -> None:
            # 실수로 verify=False 가 들어와도 검증을 켜 둔 채로 넘긴다.
            super().cert_verify(conn, url, True if verify is False else verify, cert)

    return _CommonSSLAdapter()


def _walk(node: Any) -> list[dict[str, Any]]:
    """JSON 어디에 있든 dict 를 전부 모은다 (응답 모양이 바뀌어도 버티게)."""
    out: list[dict[str, Any]] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            out.append(cur)
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return out


def _find_sn(payload: Any, nickname: str = "") -> str:
    target = (nickname or "").strip().lower()
    best = ""
    for row in _walk(payload):
        for key, value in row.items():
            if not isinstance(value, str):
                continue
            sn = parse_sn(value)
            if not sn and re.fullmatch(r"[0-9A-Fa-f]{16}SA", value.strip()):
                sn = value.strip().upper()
            if not sn:
                continue
            name = ""
            for name_key in ("user_nick", "user_name", "nickname", "nick", "name"):
                if isinstance(row.get(name_key), str):
                    name = str(row[name_key]).strip()
                    break
            if not target or name.lower() == target:
                return sn
            best = best or sn
    return best


def _find_value(payload: Any, names: tuple[str, ...], *, kind: str = "text") -> str:
    lowered = {n.lower() for n in names}
    for row in _walk(payload):
        for key, value in row.items():
            if str(key).lower() not in lowered:
                continue
            if isinstance(value, (str, int, float)) and str(value).strip():
                text = str(value).strip()
                if kind == "url" and not text.lower().startswith("http"):
                    continue
                return text
    return ""


class Resolver:
    """닉네임 ↔ user_nexon_sn 해석 + 프로필(클랜 ID·사진) 조회."""

    def __init__(self, cache: dict[str, Any] | None = None, *, timeout: float = 6.0,
                 save: Any = None) -> None:
        self.cache: dict[str, Any] = cache if isinstance(cache, dict) else {}
        self.timeout = timeout
        self.save = save
        self.last_error: str | None = None
        self.last_status: int = 0          # v2.2.9 — 마지막 HTTP 상태 (403 차단 판별)

    @property
    def blocked(self) -> bool:
        """마지막 조회가 병영수첩 차단(403·429·503)으로 끝났는지 (v2.2.9)."""
        return int(self.last_status or 0) in BLOCKED_STATUS

    # ---------------------------------------------------------- 저장소
    def _key(self, nickname: str) -> str:
        return str(nickname or "").strip().lower()

    def get(self, nickname: str) -> dict[str, Any]:
        row = self.cache.get(self._key(nickname))
        return dict(row) if isinstance(row, dict) else {}

    def put(self, nickname: str, row: dict[str, Any]) -> dict[str, Any]:
        key = self._key(nickname)
        if not key or not row.get("sn"):
            return row
        merged = {**self.get(nickname), **row}
        self.cache[key] = merged
        if callable(self.save):
            try:
                self.save()
            except Exception:  # noqa: BLE001 - 캐시 저장 실패가 화면을 막지 않는다
                log.debug("barracks cache save failed", exc_info=True)
        return merged

    def remember_url(self, text: str, nickname: str = "") -> dict[str, Any]:
        """사용자가 붙여넣은 병영수첩 URL 만으로도 연결해 둔다."""
        sn = parse_sn(text)
        if not sn:
            return {}
        row = {"sn": sn, "profile": profile_url(sn), "source": "paste"}
        return self.put(nickname or sn, row)

    def link(self, nickname: str, sn: str, *, source: str = "manual") -> dict[str, Any]:
        """닉네임 ↔ 병영수첩 ID(…SA) 를 **직접** 연결한다 (v2.2.9).

        병영수첩이 403 으로 막혀 닉네임을 역조회할 수 없을 때, 사용자가 인게임
        닉네임을 입력하면 그 주소(…SA)에 붙여 둔다.  이후 `내 병영수첩` 버튼과
        프로필 사진·클랜이 이 주소를 쓴다.
        """
        clean_sn = parse_sn(sn) or str(sn or "").strip().upper()
        nick = str(nickname or "").strip()[:MAX_NICK]
        if not clean_sn or not nick:
            return {}
        row = {"sn": clean_sn, "nickname": nick, "profile": profile_url(clean_sn),
               "source": source}
        self.put(nick, row)          # 닉네임 → 주소
        return self.put(clean_sn, row)  # 주소 → 닉네임 (역조회도 바로 된다)

    # ---------------------------------------------------------- HTTP
    def _session(self, *, weak_ok: bool = False):
        """공용 SSL 어댑터를 단 requests 세션 (쿠키 워밍업 포함)."""
        import requests  # requirements.txt 에 이미 있는 의존성

        session = requests.Session()
        session.headers.update(_headers())
        session.mount("https://", ssl_adapter(weak_ok=weak_ok))
        session.verify = True
        try:
            session.get(BASE + "/", timeout=self.timeout)      # 쿠키 워밍업
        except Exception:  # noqa: BLE001 - 워밍업 실패는 그대로 진행
            pass
        return session

    def _note_ssl(self, exc: BaseException) -> bool:
        """SSL 오류면 사용자 안내 문구를 남긴다 — 원문은 net 쪽에서 로그에 남긴다."""
        if not is_ssl_error(exc):
            return False
        self.last_error = ssl_error_message(exc)
        return True

    def _request(self, method: str, url: str, **kwargs: Any):
        """공용 SSL 세션으로 요청 — 약한 키일 때만 SECLEVEL=1 로 **한 번** 재시도.

        SSL 오류는 여기서 올리지 않고 호출부(_search/_profile)가 걸러 `last_error`
        에 친절한 안내 문구를 둔다.  그 밖의 requests 오류는 그대로 올린다.
        """
        import requests

        last: BaseException | None = None
        for weak_ok in (False, True):
            session = self._session(weak_ok=weak_ok)
            try:
                return getattr(session, method)(url, timeout=self.timeout, **kwargs)
            except requests.RequestException as exc:
                last = exc
                if weak_ok or not is_weak_key_error(exc):
                    self._note_ssl(exc)
                    raise
                log.info("약한 인증서 키 → 병영수첩도 SECLEVEL=1 로 1회 재시도 · %s", exc)
        raise last  # pragma: no cover - 위 루프에서 항상 반환하거나 raise 한다

    def _search(self, nickname: str) -> str:
        """병영수첩 검색 API(post) → user_nexon_sn."""
        import requests

        nick = str(nickname or "").strip()
        if not nick:
            return ""
        encoded = urllib.parse.quote(nick, safe="")
        bodies = (
            {"searchKeyword": nick, "page": 1, "searchType": "0"},
            {"searchWord": nick, "page": 1},
            {"keyword": nick, "page": 1},
            {"searchKeyword": nick},
        )
        for body in bodies:
            try:
                resp = self._request("post", f"{BASE}/api/Search/GetSearchAll/{encoded}/1",
                                     json=body)
                if resp.status_code == 200:
                    sn = _find_sn(resp.json(), nick)
                    if sn:
                        return sn
                elif resp.status_code in BLOCKED_STATUS:
                    # v2.2.9 — 차단은 '못 찾음'이 아니다. 사용자에게 이유를 알린다.
                    self.last_status = int(resp.status_code)
                    self.last_error = BLOCKED_HINT
            except (requests.RequestException, ValueError, json.JSONDecodeError):
                continue
        return ""

    def _profile(self, sn: str) -> dict[str, Any]:
        import requests

        try:
            resp = self._request("get", f"{BASE}/api/Profile/GetProfileMain/{sn}")
            if resp.status_code != 200:
                if resp.status_code in BLOCKED_STATUS:
                    self.last_status = int(resp.status_code)
                    self.last_error = BLOCKED_HINT
                return {}
            payload = resp.json()
        except (requests.RequestException, ValueError):
            return {}
        nickname = _find_value(payload, ("user_nick", "user_name", "nickname", "nick"))
        clan_id = ""
        for row in _walk(payload):
            for key, value in row.items():
                if not isinstance(value, str):
                    continue
                if "clan.sa.nexon.com/" in value:
                    clan_id = value.rstrip("/").split("/")[-1]
                    break
            if clan_id:
                break
        if not clan_id:
            clan_id = _find_value(payload, ("clan_id", "clanid", "guild_id"))
        photo = _find_value(payload, ("profile_img", "profile_image", "user_img", "picture",
                                      "profile_image_url", "img_url"), kind="url")
        return {"sn": sn, "nickname": nickname, "clan_id": clan_id, "photo": photo,
                "profile": profile_url(sn)}

    # ---------------------------------------------------------- 공개
    def lookup(self, nickname: str, *, refresh: bool = False) -> dict[str, Any]:
        nick = str(nickname or "").strip()
        self.last_error = None
        self.last_status = 0
        if not nick:
            return {"ok": False, "reason": "닉네임이 없습니다"}
        sn = parse_sn(nick)
        if sn:
            row = self.get(sn) or {"sn": sn}
            row.setdefault("profile", profile_url(sn))
            row["ok"] = True
            return self.put(sn, row)
        cached = self.get(nick)
        if cached.get("sn") and not refresh:
            cached.setdefault("profile", profile_url(cached["sn"]))
            return {**cached, "ok": True, "source": cached.get("source") or "cache"}
        # 병영수첩이 막히면 매번 6초씩 기다리지 않게 30분 동안은 재시도하지 않는다
        miss = self.cache.get("__miss__") or {}
        if not refresh and (time.time() - float(miss.get("at") or 0)) < 1800:
            return {"ok": False, "reason": self.last_error or "병영수첩 주소를 아직 찾지 못했습니다",
                    "search": search_page()}
        found = self._search(nick)
        if not found:
            if self.last_error == SSL_HINT:
                # PC방·백신 HTTPS 검사로 인증서를 확인하지 못한 경우 — 원인을 그대로 알린다
                return {"ok": False, "reason": SSL_HINT, "search": search_page()}
            if self.blocked:
                # v2.2.9 — 403 차단: 재시도 대기(30분)로 묶지 않고 이유를 그대로 알린다.
                return {"ok": False, "blocked": True, "reason": BLOCKED_HINT,
                        "search": search_page()}
            self.cache["__miss__"] = {"at": time.time()}
            self.last_error = ("병영수첩에서 닉네임을 찾지 못했습니다 "
                               "(사이트가 요청을 막았을 수 있습니다 · 병영수첩 주소를 붙여넣으면 바로 연결됩니다)")
            return {"ok": False, "reason": self.last_error, "search": search_page()}
        extra = self._profile(found) if refresh or not self.get(nick) else {}
        row = {"sn": found, **extra, "profile": profile_url(found), "source": "search"}
        return {**self.put(nick, row), "ok": True}

    def lookup_sn(self, sn: str) -> dict[str, Any]:
        """`/{sn}/detail` URL → 닉네임 역조회 (#13).

        v2.2.9 — 병영수첩이 403 으로 막히면 주소(…SA)는 **지우지 않고 저장**하고,
        인게임 닉네임을 함께 받도록 `blocked`·`reason` 을 돌려준다.
        """
        self.last_error = None
        self.last_status = 0
        clean = parse_sn(sn)
        if not clean:
            return {"ok": False, "reason": "병영수첩 ID(…SA)를 찾지 못했습니다"}
        cached = self.get(clean)
        if cached.get("nickname") and cached.get("sn") == clean:
            return {**cached, "ok": True}
        # v2.2.9 — 역조회가 실패해도 주소 자체는 먼저 기억해 둔다(입력한 주소가 날아가지 않게).
        self.put(clean, {"sn": clean, "profile": profile_url(clean), "source": "url"})
        row = self._profile(clean)
        if not row.get("nickname"):
            if self.blocked:
                return {"ok": False, "blocked": True, "sn": clean, "reason": BLOCKED_HINT,
                        "profile": profile_url(clean)}
            reason = (SSL_HINT if self.last_error == SSL_HINT
                      else "병영수첩 프로필에서 닉네임을 읽지 못했습니다 · 인게임 닉네임을 함께 입력해 주세요")
            return {"ok": False, "reason": reason, "need_nick": True,
                    "sn": clean, "profile": profile_url(clean)}
        return {**self.put(row["nickname"], row), "ok": True}
