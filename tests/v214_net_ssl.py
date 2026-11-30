"""v2.1.4 — 공용 SSL 컨텍스트(`app/net.py`) 검사 5종.

Linux 에서 **로컬 HTTPS 서버**를 띄우고, 직접 만든 CA · 약한 키(RSA 1024 / 512)
인증서로 PC방 SSL 검사 상황을 흉내 낸다.

  1. CA 를 신뢰해도 RSA 1024 서버 인증서는 기본 컨텍스트에서 `key too weak` 로 실패
  2. 같은 상황에서 `net.urlopen` 은 SECLEVEL=1 대체 경로로 **성공**
  3. CA 를 신뢰하지 않으면 **실패** (대체 경로로도 성공하지 않는다)
  4. 호스트 이름이 다르면 **실패** (대체 경로로도 성공하지 않는다)
  5. RSA 512 처럼 더 약한 키는 대체 경로(SECLEVEL 1)에서도 **실패**

그리고 병영수첩(`app/barracks.py`)의 requests 도 같은 컨텍스트를 쓰는지,
약한 키 1회 재시도와 SSL 오류의 친절한 안내를 확인한다.

인증서는 `cryptography` 로 만들고, 없으면 `openssl` 명령으로 만든다.
두 경로 모두 AKI·SKI·basicConstraints·keyUsage 를 넣어 Python 3.13 의
`VERIFY_X509_STRICT`(`Missing Authority Key Identifier` 실패)를 통과시킨다 —
앱 코드에서 검증을 끄지 않고 테스트 인증서를 표준 X.509 v3 로 만드는 쪽이다.
테스트는 로컬 서버만 쓰며 외부 네트워크에 나가지 않는다.
"""
from __future__ import annotations

import ast
import datetime as dt
import http.server
import json
import logging
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from v2_fixtures import check  # noqa: E402

HOST = "127.0.0.1"
SAN_GOOD = "DNS:localhost, IP:127.0.0.1"
SAN_WRONG = "DNS:wrong.example"
SN_SAMPLE = "96E8A3306F1061D2SA"


# ---------------------------------------------------------------- 인증서 만들기
def _cert_pairs(root: Path) -> dict[str, tuple[Path, Path]]:
    """(인증서, 키) PEM 파일 네 벌 — CA · RSA2048(정상 호스트) · RSA1024 · RSA512."""
    try:
        return _certs_with_cryptography(root)
    except ImportError:
        return _certs_with_openssl(root)


def _certs_with_cryptography(root: Path) -> dict[str, tuple[Path, Path]]:
    """표준 X.509 v3 인증서 — Python 3.13 의 VERIFY_X509_STRICT 도 통과한다.

    3.13 부터 기본 컨텍스트에 X509_STRICT 가 켜져 `Missing Authority Key
    Identifier` 같은 오류로 실패하므로, CA·서버 인증서 모두에 AKI·SKI·
    basicConstraints·keyUsage 를 넣는다(앱 코드의 검증은 그대로 둔다).
    """
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = dt.datetime.now(dt.timezone.utc)

    def key(bits: int):
        return rsa.generate_private_key(public_exponent=65537, key_size=bits)

    def name(cn: str) -> Any:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    def write(tag: str, cert: Any, priv: Any) -> tuple[Path, Path]:
        cert_path, key_path = root / f"{tag}.pem", root / f"{tag}.key"
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(priv.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        return cert_path, key_path

    def ski(public_key: Any) -> Any:
        return x509.SubjectKeyIdentifier.from_public_key(public_key)

    def aki(issuer_key: Any) -> Any:
        return x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key())

    def ca_usage() -> Any:
        return x509.KeyUsage(
            digital_signature=False, content_commitment=False, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
            encipher_only=None, decipher_only=None)

    def leaf_usage() -> Any:
        return x509.KeyUsage(
            digital_signature=True, content_commitment=False, key_encipherment=True,
            data_encipherment=False, key_agreement=False, key_cert_sign=False, crl_sign=False,
            encipher_only=None, decipher_only=None)

    ca_key = key(2048)
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(name("SA Labs Test CA")).issuer_name(name("SA Labs Test CA"))
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=36500))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(ski(ca_key.public_key()), critical=False)
        .add_extension(aki(ca_key), critical=False)
        .add_extension(ca_usage(), critical=True)
        .sign(ca_key, hashes.SHA256())
    )

    def leaf(tag: str, bits: int, san: str) -> tuple[Path, Path]:
        priv = key(bits)
        names = ([x509.DNSName("localhost"),
                  x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
                 if san == SAN_GOOD else [x509.DNSName("wrong.example")])
        builder = (
            x509.CertificateBuilder()
            .subject_name(name("localhost")).issuer_name(ca_cert.subject)
            .public_key(priv.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=36500))
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                ca_key.public_key()), critical=False)
            .add_extension(ski(priv.public_key()), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(leaf_usage(), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                           critical=False)
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
        )
        return write(tag, builder.sign(ca_key, hashes.SHA256()), priv)
    out = {"ca": write("ca", ca_cert, ca_key)}
    out["good"] = leaf("good", 2048, SAN_GOOD)
    out["weak1024"] = leaf("weak1024", 1024, SAN_GOOD)
    out["wrongname"] = leaf("wrongname", 2048, SAN_WRONG)
    try:
        out["weak512"] = leaf("weak512", 512, SAN_GOOD)
    except ValueError:
        # cryptography 43+ 는 1024비트 미만 키 생성을 거부한다 → openssl 로 만든다.
        out["weak512"] = _openssl_leaf(root, "weak512", 512, SAN_GOOD)
    return out


# openssl CLI 경로에서도 같은 X.509 v3 확장을 넣는다 (3.13 strict 통과).
_LEAF_EXT = ("basicConstraints=critical,CA:FALSE\n"
             "subjectKeyIdentifier=hash\n"
             "authorityKeyIdentifier=keyid:always,issuer\n"
             "keyUsage=critical,digitalSignature,keyEncipherment\n"
             "extendedKeyUsage=serverAuth\n")
_CA_EXT = ("basicConstraints=critical,CA:TRUE\n"
           "subjectKeyIdentifier=hash\n"
           "authorityKeyIdentifier=keyid:always,issuer\n"
           "keyUsage=critical,keyCertSign,cRLSign\n")


def _openssl_leaf(root: Path, tag: str, bits: int, san: str) -> tuple[Path, Path]:
    """openssl 명령으로 CA 서명 리프 인증서를 만든다 (약한 키용)."""
    cnf = root / f"{tag}.cnf"
    cnf.write_text(f"subjectAltName={san}\n{_LEAF_EXT}", encoding="utf-8")

    def run(*args: str) -> None:
        subprocess.run(["openssl", *args], check=True, cwd=root,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    run("req", "-newkey", f"rsa:{bits}", "-nodes", "-keyout", f"{tag}.key",
        "-out", f"{tag}.csr", "-subj", "/CN=localhost")
    run("x509", "-req", "-in", f"{tag}.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
        "-CAcreateserial", "-out", f"{tag}.pem", "-days", "36500", "-extfile", cnf.name)
    return root / f"{tag}.pem", root / f"{tag}.key"


def _has_v3_extensions(pem: Path) -> list[str]:
    """AKI·SKI·basicConstraints·keyUsage 중 빠진 것을 돌려준다 (없으면 빈 목록)."""
    try:
        from cryptography import x509
    except ImportError:  # pragma: no cover - cryptography 가 없으면 이 검사는 건너뛴다
        return []
    cert = x509.load_pem_x509_certificate(pem.read_bytes())
    missing: list[str] = []
    for cls in (x509.AuthorityKeyIdentifier, x509.SubjectKeyIdentifier,
                x509.BasicConstraints, x509.KeyUsage):
        try:
            cert.extensions.get_extension_for_class(cls)
        except x509.ExtensionNotFound:
            missing.append(cls.__name__)
    return missing


def _openssl_available() -> bool:
    import shutil

    return shutil.which("openssl") is not None


def _certs_with_openssl(root: Path) -> dict[str, tuple[Path, Path]]:
    def run(*args: str) -> None:
        subprocess.run(["openssl", *args], check=True, cwd=root,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    (root / "good.cnf").write_text(f"subjectAltName={SAN_GOOD}\n{_LEAF_EXT}", encoding="utf-8")
    (root / "wrong.cnf").write_text(f"subjectAltName={SAN_WRONG}\n{_LEAF_EXT}", encoding="utf-8")
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key",
        "-out", "ca.pem", "-days", "36500", "-subj", "/CN=SA Labs Test CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always,issuer",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign")

    def leaf(tag: str, bits: int, cnf: str) -> tuple[Path, Path]:
        run("req", "-newkey", f"rsa:{bits}", "-nodes", "-keyout", f"{tag}.key",
            "-out", f"{tag}.csr", "-subj", "/CN=localhost")
        run("x509", "-req", "-in", f"{tag}.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-CAcreateserial", "-out", f"{tag}.pem", "-days", "36500", "-extfile", cnf)
        return root / f"{tag}.pem", root / f"{tag}.key"

    return {
        "ca": (root / "ca.pem", root / "ca.key"),
        "good": leaf("good", 2048, "good.cnf"),
        "weak1024": leaf("weak1024", 1024, "good.cnf"),
        "weak512": leaf("weak512", 512, "good.cnf"),
        "wrongname": leaf("wrongname", 2048, "wrong.cnf"),
    }


# ---------------------------------------------------------------- 로컬 HTTPS 서버
class _Server:
    """TLS 1.2 로컬 HTTPS 서버 — 받은 TCP 연결 수를 센다(재시도 횟수 확인용).

    ``body`` 로 응답 본문을 바꾸고(병영수첩 JSON), 받은 요청 경로를 ``paths`` 에 남긴다.
    """

    def __init__(self, cert: Path, key: Path, *, body: bytes = b"ok",
                 content_type: str = "text/plain; charset=utf-8"):
        outer = self
        self.body = body
        self.content_type = content_type
        self.paths: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self._send()

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                self._send()

            def _send(self) -> None:
                outer.paths.append(self.path)
                data = outer.body
                self.send_response(200)
                self.send_header("Content-Type", outer.content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def get_request(self):
                # TLS 핸드셰이크 전에 세므로, 인증서 검증 때문에 실패한 연결도 세진다.
                sock, addr = self.socket.accept()
                outer.accepts += 1
                try:
                    return self.ctx.wrap_socket(sock, server_side=True), addr
                except Exception:
                    sock.close()
                    raise

            def handle_error(self, request, client_address):
                pass

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        # 서버 쪽은 약한 키도 내보낼 수 있게 보안 수준을 낮춘다 (거부는 클라이언트가 한다).
        # TLS 1.3 은 RSA 512 서명을 협상 단계에서 거부하므로 1.2 로 고정한다.
        ctx.set_ciphers("DEFAULT@SECLEVEL=0")
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(cert), str(key))
        self.accepts = 0
        self.httpd = Server((HOST, 0), Handler)
        self.httpd.ctx = ctx
        self.port = self.httpd.server_address[1]
        self.url = f"https://{HOST}:{self.port}/"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "_Server":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def reset(self) -> None:
        self.accepts = 0
        self.paths.clear()


def _get(url: str, *, context: Any = None) -> Any:
    """요청 한 번 — 성공하면 응답 본문, 실패하면 예외를 그대로 올린다."""
    if context is None:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.read()
    with urllib.request.urlopen(url, timeout=5, context=context) as resp:
        return resp.read()


class _Env:
    """pytest.monkeypatch 대신 쓰는 최소 구현 — 환경 변수만 되돌린다."""

    def __init__(self) -> None:
        self.saved: dict[str, str | None] = {}

    def setenv(self, key: str, value: str) -> None:
        self.saved.setdefault(key, os.environ.get(key))
        os.environ[key] = value

    def delenv(self, key: str, raising: bool = False) -> None:
        self.saved.setdefault(key, os.environ.get(key))
        os.environ.pop(key, None)

    def undo(self) -> None:
        from app import net

        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        net.reset_contexts()


def _trust(monkey: Any, cafile: Path | None) -> None:
    """기본 컨텍스트가 신뢰할 CA 를 바꾼다 (SSL_CERT_FILE) + 캐시 비운다."""
    from app import net

    if cafile is None:
        monkey.delenv("SSL_CERT_FILE", raising=False)
    else:
        monkey.setenv("SSL_CERT_FILE", str(cafile))
    net.reset_contexts()


# ---------------------------------------------------------------- 본 검사
def test_v214_net_ssl() -> None:
    from app import net

    root = Path(tempfile.mkdtemp(prefix="sa_v214_ssl_"))
    certs = _cert_pairs(root)
    ca_file = certs["ca"][0]

    env = _Env()
    try:
        # 1) CA 를 신뢰해도 RSA 1024 는 **기본 컨텍스트**에서 key too weak
        _trust(env, ca_file)
        ctx = net.ssl_context()
        check("v2.1.4 SSL: 기본 컨텍스트는 인증서 검증 필수",
              ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True)
        with _Server(*certs["weak1024"]) as srv:
            error: Exception | None = None
            try:
                _get(srv.url, context=ctx)
            except Exception as exc:  # noqa: BLE001
                error = exc
            text = "" if error is None else str(error)
            check("v2.1.4 SSL 1: RSA 1024 → 기본 컨텍스트가 key too weak 로 실패",
                  error is not None and "too weak" in text.lower(), text[:160])

        # 2) 같은 서버를 net.urlopen 이 대체 경로(SECLEVEL 1)로 통과
        with _Server(*certs["weak1024"]) as srv:
            body = b""
            error = None
            try:
                with net.urlopen(srv.url, timeout=5) as resp:
                    body = resp.read()
            except Exception as exc:  # noqa: BLE001
                error = exc
            weak = net.ssl_context(weak_ok=True)
            check("v2.1.4 SSL 2: CA 신뢰 + 대체 경로로 성공",
                  body == b"ok" and error is None, "" if error is None else str(error)[:160])
            check("v2.1.4 SSL 2: 대체 컨텍스트도 검증·호스트 이름 확인 유지",
                  weak.verify_mode == ssl.CERT_REQUIRED and weak.check_hostname is True)
            check("v2.1.4 SSL 2: 약한 키일 때만 1회 재시도 (서버 연결 2회)", srv.accepts == 2,
                  f"accepted={srv.accepts}")

        # 3) CA 를 신뢰하지 않으면 실패 — 대체 경로로도 통과하지 않는다
        #    (RSA 2048 인증서로 시험한다.  약한 키가 섞이면 'key too weak' 재시도가
        #     먼저 일어나 '신뢰 실패 한 번' 이라는 조건이 흐려진다)
        _trust(env, None)
        with _Server(*certs["good"]) as srv:
            error = None
            try:
                with net.urlopen(srv.url, timeout=5):
                    pass
            except Exception as exc:  # noqa: BLE001
                error = exc
            check("v2.1.4 SSL 3: 신뢰하지 않는 CA → 실패",
                  error is not None and net.is_ssl_error(error), str(error)[:160])
            check("v2.1.4 SSL 3: 경로 가로채기 감지 — 서버 연결 1회 (재시도 없음)",
                  srv.accepts == 1, f"accepted={srv.accepts}")
            fallback_error = None
            try:
                _get(srv.url, context=net.ssl_context(weak_ok=True))
            except Exception as exc:  # noqa: BLE001
                fallback_error = exc
            check("v2.1.4 SSL 3: 대체 경로로도 신뢰하지 않는 CA 는 실패",
                  fallback_error is not None, str(fallback_error)[:160])

        # 4) 호스트 이름이 다르면 실패 (RSA 2048 이라 키 문제가 아니다)
        _trust(env, ca_file)
        with _Server(*certs["wrongname"]) as srv:
            error = None
            try:
                with net.urlopen(srv.url, timeout=5):
                    pass
            except Exception as exc:  # noqa: BLE001
                error = exc
            text = "" if error is None else str(error).lower()
            check("v2.1.4 SSL 4: 호스트 이름 불일치 → 실패",
                  error is not None and ("mismatch" in text or "not valid for" in text
                                         or "doesn't match" in text), str(error)[:160])
            check("v2.1.4 SSL 4: 호스트 이름 오류는 재시도하지 않음 (서버 연결 1회)",
                  srv.accepts == 1, f"accepted={srv.accepts}")

        # 5) RSA 512 는 대체 경로(SECLEVEL 1)에서도 실패
        _trust(env, ca_file)
        with _Server(*certs["weak512"]) as srv:
            error = None
            try:
                with net.urlopen(srv.url, timeout=5):
                    pass
            except Exception as exc:  # noqa: BLE001
                error = exc
            check("v2.1.4 SSL 5: RSA 512 → 대체 경로에서도 실패",
                  error is not None and "too weak" in str(error).lower(), str(error)[:160])
            check("v2.1.4 SSL 5: RSA 512 도 1회만 재시도 (서버 연결 2회)",
                  srv.accepts == 2, f"accepted={srv.accepts}")
            fallback_error = None
            try:
                _get(srv.url, context=net.ssl_context(weak_ok=True))
            except Exception as exc:  # noqa: BLE001
                fallback_error = exc
            check("v2.1.4 SSL 5: SECLEVEL 1 은 RSA 512 를 거부",
                  fallback_error is not None, str(fallback_error)[:160])

        # 6) 인증서 자체가 표준 X.509 v3 (3.13 VERIFY_X509_STRICT 요구)
        for tag in ("ca", "good", "wrongname"):
            missing = _has_v3_extensions(certs[tag][0])
            check(f"v2.1.4 SSL 6: {tag} 인증서에 AKI·SKI·basicConstraints·keyUsage",
                  not missing, str(missing))

        # 7) cryptography 가 없을 때 쓰는 openssl CLI 경로도 같은 확장을 넣는다
        if _openssl_available():
            cli = _certs_with_openssl(Path(tempfile.mkdtemp(prefix="sa_v214_ssl_cli_")))
            missing = _has_v3_extensions(cli["ca"][0]) + _has_v3_extensions(cli["good"][0])
            check("v2.1.4 SSL 7: openssl CLI 인증서도 AKI·SKI·basicConstraints·keyUsage",
                  not missing, str(missing))
            _trust(env, cli["ca"][0])
            with _Server(*cli["good"]) as srv:
                error = None
                body = b""
                try:
                    with net.urlopen(srv.url, timeout=5) as resp:
                        body = resp.read()
                except Exception as exc:  # noqa: BLE001
                    error = exc
                check("v2.1.4 SSL 7: openssl CLI 인증서로 strict 검증 통과",
                      error is None and body == b"ok",
                      "" if error is None else str(error)[:160])
            _trust(env, ca_file)
        else:
            print("SKIP v2.1.4 SSL 7: openssl CLI 가 없어 건너뜁니다")

        # 안내 문구 · 판별 헬퍼
        check("v2.1.4 SSL: 사용자 안내 문구",
              net.SSL_HINT == ("PC방·백신의 보안 검사 때문에 서버 인증서를 확인하지 못했습니다. "
                               "잠시 후 다시 시도하거나, 백신의 'HTTPS 검사'를 꺼 주세요."),
              net.SSL_HINT)
        wrapped = urllib.error.URLError(ssl.SSLCertVerificationError(
            1, "certificate verify failed: self-signed certificate in certificate chain"))
        check("v2.1.4 SSL: URLError 로 감싼 SSL 오류도 판별",
              net.is_ssl_error(wrapped) and net.error_message(wrapped) == net.SSL_HINT)
        check("v2.1.4 SSL: SSL 이 아닌 오류는 원문 유지",
              net.error_message(urllib.error.URLError("timed out"), "네트워크 오류")
              == "네트워크 오류")
        check("v2.1.4 SSL: truststore 컨텍스트 API (Windows 경로)",
              _truststore_shape())

        # 코드에 '검증 끄기' 가 없는지 (AST 로 실제 대입만 본다 — 주석·문서 제외)
        bad = _unverified_assignments()
        check("v2.1.4 SSL: CERT_NONE · check_hostname=False 대입 없음", not bad, str(bad)[:200])
    finally:
        env.undo()


def _truststore_shape() -> bool:
    """truststore.SSLContext 가 우리가 쓰는 API(verify_mode·check_hostname·set_ciphers)를
    제공하는지 — Windows 에서 쓰는 경로를 Linux 에서도 같은 코드로 확인한다."""
    try:
        import truststore
    except ImportError:
        return True   # 설치돼 있지 않으면 Windows 빌드에서도 기본 컨텍스트로 떨어진다
    try:
        ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.check_hostname = True
        ctx.set_ciphers("DEFAULT@SECLEVEL=1")
        return ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    except Exception:  # noqa: BLE001
        return False


def _unverified_assignments() -> list[str]:
    """앱 코드에서 검증을 끄는 대입/호출을 찾는다."""
    bad: list[str] = []
    for path in sorted((ROOT / "app").glob("*.py")) + [ROOT / "main.py"]:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Attribute) and target.attr == "check_hostname":
                        if isinstance(node.value, ast.Constant) and node.value.value is False:
                            bad.append(f"{path.name}:{node.lineno} check_hostname=False")
                    if isinstance(target, ast.Attribute) and target.attr == "verify_mode":
                        if _is_cert_none(node.value):
                            bad.append(f"{path.name}:{node.lineno} verify_mode=CERT_NONE")
            if isinstance(node, ast.Call):
                func = node.func
                name = getattr(func, "attr", None) or getattr(func, "id", None) or ""
                if name == "_create_unverified_context":
                    bad.append(f"{path.name}:{node.lineno} {name}()")
                for kw in node.keywords:
                    if kw.arg == "verify" and isinstance(kw.value, ast.Constant) \
                            and kw.value.value is False:
                        bad.append(f"{path.name}:{node.lineno} verify=False")
    return bad


def _is_cert_none(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "CERT_NONE") or (
        isinstance(node, ast.Name) and node.id == "CERT_NONE")


# ---------------------------------------------------------------- PC방 안내 문구
def test_v214_pcbang_hints() -> None:
    """PC방에서 막히는 환경(차단·언어팩·방화벽)의 안내 문구와 재시도 억제."""
    import socket

    from app import capture, f8watch, nexon

    check("v2.1.4 PC방: PowerShell 차단 안내 문구",
          capture.failure_hint("OCR 실행 실패 · [WinError 2] 지정된 파일을 찾을 수 없습니다: 'powershell.exe'")
          == capture.PS_BLOCKED_HINT, capture.PS_BLOCKED_HINT[:60])
    check("v2.1.4 PC방: 앱 제어(WinError 5)도 PowerShell 차단 안내",
          capture.failure_hint("OCR 실행 실패 · [WinError 5] 액세스가 거부되었습니다")
          == capture.PS_BLOCKED_HINT)
    check("v2.1.4 PC방: 한국어 OCR 언어팩 안내 문구",
          capture.failure_hint("Windows OCR 언어팩(한국어)을 찾지 못했습니다")
          == capture.LANG_PACK_HINT, capture.LANG_PACK_HINT[:60])
    check("v2.1.4 PC방: 모르는 실패는 안내 없음(기존 동작 유지)",
          capture.failure_hint("자를 영역이 없습니다") == "")

    # 분석기: PowerShell 이 막혔을 때 '알아보지 못했습니다' 대신 원인을 알린다
    saved = (capture.available, capture.image_size, capture.ocr_image)
    capture.available = lambda: True                       # type: ignore[assignment]
    capture.image_size = lambda _path: (1280, 720)         # type: ignore[assignment]
    capture.ocr_image = lambda *a, **k: {                  # type: ignore[assignment]
        "ok": False, "lines": [], "supported": True,
        "message": "OCR 실행 실패 · [WinError 2] 지정된 파일을 찾을 수 없습니다: 'powershell.exe'"}
    try:
        result = f8watch.analyze("/tmp/sa_v214_pcbang.png")
        check("v2.1.4 PC방: F8 분석이 PowerShell 차단을 그대로 알린다",
              result.get("ok") is False and result.get("message") == capture.PS_BLOCKED_HINT,
              str(result.get("message"))[:80])
        check("v2.1.4 PC방: 원인 문구도 함께 남긴다", "WinError" in str(result.get("reason") or ""),
              str(result.get("reason"))[:80])
        capture.ocr_image = lambda *a, **k: {              # type: ignore[assignment]
            "ok": False, "lines": [], "supported": True,
            "message": "자르기 실패: bitmap"}
        other = f8watch.analyze("/tmp/sa_v214_pcbang.png")
        check("v2.1.4 PC방: 모르는 OCR 실패는 기존 문구 유지",
              other.get("message") == "대기실·10인 화면을 알아보지 못했습니다",
              str(other.get("message"))[:80])
    finally:
        capture.available, capture.image_size, capture.ocr_image = saved

    # 방화벽이 도메인을 막았을 때(NXDOMAIN·연결 거부)는 4회 재시도하지 않는다
    check("v2.1.4 PC방: 이름 해석 실패는 영구 오류로 판단",
          nexon._permanent_network_error(
              urllib.error.URLError(socket.gaierror(-2, "Name or service not known"))) is True)
    check("v2.1.4 PC방: 연결 거부도 영구 오류로 판단",
          nexon._permanent_network_error(urllib.error.URLError(ConnectionRefusedError())) is True)
    check("v2.1.4 PC방: 시간 초과는 재시도 유지",
          nexon._permanent_network_error(urllib.error.URLError(TimeoutError())) is False)
    check("v2.1.4 PC방: SSL 오류는 재시도 대상이 아니다(별도 안내)",
          nexon._permanent_network_error(
              urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))) is False)


# ---------------------------------------------------------------- 병영수첩 SSL
def test_v214_barracks_ssl() -> None:
    """병영수첩(`app/barracks.py`)도 공용 SSL 기준 — 어댑터·약한 키 재시도·안내."""
    try:
        import requests  # noqa: F401 - requirements.txt 의존성
    except ImportError:
        print("SKIP v2.1.4 병영수첩: requests 가 없어 건너뜁니다")
        return

    from app import barracks, net

    root = Path(tempfile.mkdtemp(prefix="sa_v214_barracks_"))
    certs = _cert_pairs(root)
    payload = json.dumps({"result": [
        {"user_nick": "스나이퍼01", "user_nexon_sn": SN_SAMPLE}]}).encode("utf-8")
    json_type = "application/json; charset=utf-8"
    env = _Env()
    saved_base = barracks.BASE
    try:
        # 1) 공용 컨텍스트를 쓰는 어댑터 · PC방 자체 CA 인증서로 검색 성공
        _trust(env, certs["ca"][0])
        with _Server(*certs["good"], body=payload, content_type=json_type) as srv:
            barracks.BASE = srv.url.rstrip("/")
            resolver = barracks.Resolver()
            adapter = resolver._session().get_adapter(srv.url)
            ctx = adapter.poolmanager.connection_pool_kw.get("ssl_context")
            check("v2.1.4 병영수첩: HTTPS 어댑터가 공용 컨텍스트를 쓴다",
                  ctx is net.ssl_context(), repr(ctx))
            check("v2.1.4 병영수첩: 어댑터도 검증·호스트 이름 확인 유지",
                  ctx is not None and ctx.verify_mode == ssl.CERT_REQUIRED
                  and ctx.check_hostname is True)
            weak_ctx = (resolver._session(weak_ok=True).get_adapter(srv.url)
                        .poolmanager.connection_pool_kw.get("ssl_context"))
            check("v2.1.4 병영수첩: 약한 키용 어댑터는 SECLEVEL=1 컨텍스트",
                  weak_ctx is net.ssl_context(weak_ok=True))
            result = resolver.lookup("스나이퍼01")
            check("v2.1.4 병영수첩: PC방 자체 CA 인증서로 닉네임 검색 성공",
                  result.get("ok") is True and result.get("sn") == SN_SAMPLE,
                  str(result)[:160])
            check("v2.1.4 병영수첩: 검색 API POST 로 조회",
                  any("/api/Search/GetSearchAll/" in path for path in srv.paths),
                  str(srv.paths)[:160])

        # 2) 신뢰하지 않는 CA → 친절한 안내 · 원문은 로그 · 경로 가로채기 재시도 없음
        _trust(env, None)
        records: list[str] = []
        handler = logging.Handler()
        handler.emit = lambda record: records.append(record.getMessage())  # type: ignore[method-assign]
        net_log = logging.getLogger("net")
        old_level = net_log.level
        net_log.addHandler(handler)
        net_log.setLevel(logging.WARNING)
        try:
            with _Server(*certs["good"], body=payload, content_type=json_type) as srv:
                barracks.BASE = srv.url.rstrip("/")
                failed = barracks.Resolver().lookup("스나이퍼01")
                reached = list(srv.paths)
        finally:
            net_log.removeHandler(handler)
            net_log.setLevel(old_level)
        check("v2.1.4 병영수첩: SSL 실패는 친절한 안내 문구로 돌려준다",
              failed.get("ok") is False and failed.get("reason") == net.SSL_HINT,
              str(failed)[:160])
        check("v2.1.4 병영수첩: 원문 오류는 로그에 남긴다",
              any("certificate_verify_failed" in text.lower()
                  or "certificate verify failed" in text.lower() or "SSL: " in text
                  for text in records), str(records)[:200])
        check("v2.1.4 병영수첩: 신뢰 실패는 요청을 진행시키지 않는다",
              reached == [], str(reached)[:160])

        # 3) RSA 1024 → 약한 키일 때만 1회 재시도 (요청 2회 · 연결 4회)
        _trust(env, certs["ca"][0])
        with _Server(*certs["weak1024"], body=payload, content_type=json_type) as srv:
            barracks.BASE = srv.url.rstrip("/")
            resolver = barracks.Resolver()
            error: Exception | None = None
            body = b""
            try:
                body = resolver._request(
                    "get", f"{srv.url}api/Profile/GetProfileMain/{SN_SAMPLE}").content
            except Exception as exc:  # noqa: BLE001
                error = exc
            check("v2.1.4 병영수첩: RSA 1024 도 약한 키 재시도로 성공",
                  error is None and body == payload, "" if error is None else str(error)[:160])
            check("v2.1.4 병영수첩: 약한 키일 때만 1회 재시도 (연결 4회)",
                  srv.accepts == 4, f"accepted={srv.accepts}")
            found = barracks.Resolver().lookup("스나이퍼01")
            check("v2.1.4 병영수첩: 약한 키 서버에서도 닉네임 검색 성공",
                  found.get("ok") is True and found.get("sn") == SN_SAMPLE,
                  str(found)[:160])

    finally:
        barracks.BASE = saved_base
        env.undo()
