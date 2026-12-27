# -*- coding: utf-8 -*-
"""OAuth 2.0 PKCE для Google Drive на чистом stdlib (шаг 2.2 модульного
рефакторинга, уровень L2 — сетевой слой поверх config.py и storage.py).

Модуль собирает всё, что связано с авторизацией Google Drive:
  • get_gdrive_client_creds() — Client ID/Secret из настроек или config.py;
  • PKCE-пара code_verifier/code_challenge (S256, RFC 7636);
  • одноразовый локальный HTTP-сервер на 127.0.0.1 для приёма callback
    с кодом авторизации (проверка state против CSRF);
  • start_oauth_pkce_flow() — полный поток: браузер → callback → обмен
    кода на токены;
  • хранение bundle токенов в DPAPI-хранилище storage.py
    (provider_id=PROVIDER_GDRIVE, файл gdrive_token.json);
  • refresh_access_token()/get_valid_access_token() — автообновление
    access_token по refresh_token.

Используется ТОЛЬКО стандартная библиотека Python 3.8+. GUI-вызовы
ЗАПРЕЩЕНЫ: статусы и ошибки возвращаются значениями либо brosaются
исключениями (ValueError/RuntimeError/TimeoutError), интерфейс решает
сам, как их показать.
"""

import base64
import hashlib
import http.server
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Dict, Optional, Tuple

# Уровень L0 — константы Google Drive; уровень L1 — хранилище токенов.
import config
import storage


# ---------- учётные данные OAuth-клиента ----------

def get_gdrive_client_creds() -> Tuple[str, str]:
    """Возвращает (client_id, client_secret) для Google Drive.

    Приоритет: значения «gdrive_client_id»/«gdrive_client_secret» из
    app_settings.json; если поле пустое или отсутствует — берётся
    константа из config.py (GDRIVE_CLIENT_ID/GDRIVE_CLIENT_SECRET).
    """
    settings = storage.load_settings()
    cid = str(settings.get("gdrive_client_id") or "").strip()
    csec = str(settings.get("gdrive_client_secret") or "").strip()
    if not cid:
        cid = config.GDRIVE_CLIENT_ID
    if not csec:
        csec = config.GDRIVE_CLIENT_SECRET
    return cid, csec


# ---------- PKCE (RFC 7636, метод S256) ----------

def _make_pkce_pair() -> Tuple[str, str]:
    """Генерирует пару (code_verifier, code_challenge) для PKCE.

    verifier — случайный urlsafe-токен; challenge — base64url(SHA-256)
    от verifier без выравнивающих '=' (требование Google).
    """
    code_verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return code_verifier, code_challenge


# ---------- одноразовый локальный HTTP-сервер для callback ----------

_PAGE_SUCCESS_HTML = """<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8">
<title>NotesPPK — авторизация</title></head>
<body style="font-family:'Segoe UI',sans-serif;text-align:center;padding-top:60px">
<h2 style="color:#1a7f37">✅ Авторизация выполнена успешно</h2>
<p>NotesPPK получил доступ к Google Drive. Эту вкладку можно закрыть.</p>
</body></html>
"""

_PAGE_ERROR_HTML = """<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8">
<title>NotesPPK — ошибка авторизации</title></head>
<body style="font-family:'Segoe UI',sans-serif;text-align:center;padding-top:60px">
<h2 style="color:#b91c1c">❌ Авторизация не выполнена</h2>
<p>{reason}. Эту вкладку можно закрыть.</p>
</body></html>
"""


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    """Обработчик единственного GET от Google: ?code=...&state=... либо
    ?error=.... Результат кладёт в общий словарь server.oauth_result и
    будит событие server.oauth_done. Проверка state защищает от CSRF."""

    server_version = "NotesPPK-OAuth"

    def do_GET(self) -> None:  # noqa: N802 — имя задаёт http.server
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        code = (qs.get("code") or [""])[0]
        state = (qs.get("state") or [""])[0]
        error = (qs.get("error") or [""])[0]

        result: Dict[str, Any] = self.server.oauth_result
        if error:
            result["error"] = error
        elif state != self.server.expected_state:
            result["error"] = "state mismatch"
        elif not code:
            result["error"] = "empty code"
        else:
            result["code"] = code

        if result.get("code"):
            page = _PAGE_SUCCESS_HTML
        else:
            reason = result.get("error") or "unknown error"
            page = _PAGE_ERROR_HTML.replace("{reason}", reason)
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.server.oauth_done.set()

    def log_message(self, fmt: str, *args: Any) -> None:
        """Тишина в консоль: фоновый сервер не должен мусорить stdout."""
        pass


def _start_callback_server(expected_state: str) -> http.server.HTTPServer:
    """Поднимает HTTP-сервер на 127.0.0.1 со случайным портом и запускает
    serve_forever() в daemon-потоке. Вызывающий обязан закрыть сервер
    (server.shutdown() + server.server_close()) в блоке finally."""
    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    server.expected_state = expected_state          # type: ignore[attr-defined]
    server.oauth_result = {}                        # type: ignore[attr-defined]
    server.oauth_done = threading.Event()           # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"poll_interval": 0.3}, daemon=True)
    thread.start()
    return server


# ---------- обмен кода на токены и refresh ----------

def _post_token_request(fields: Dict[str, str],
                        timeout: float) -> Dict[str, Any]:
    """POST на GDRIVE_TOKEN_URL (application/x-www-form-urlencoded) и
    разбор JSON-ответа. При HTTP-ошибке бросает RuntimeError с текстом
    от Google (error_description/error); при сетевом сбое — URLError/OSError."""
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(config.GDRIVE_TOKEN_URL, data=data,
                                 method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        detail = body
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                detail = (parsed.get("error_description")
                          or parsed.get("error") or body)
        except ValueError:
            pass
        raise RuntimeError(
            f"Google Drive: запрос токена отклонён (HTTP {e.code}): {detail}")


# ---------- полный OAuth PKCE-поток ----------

def start_oauth_pkce_flow(client_id: Optional[str] = None,
                          client_secret: Optional[str] = None,
                          timeout: float = 180.0,
                          stop_event: Optional[threading.Event] = None
                          ) -> Dict[str, Any]:
    """Полный поток авторизации Google Drive по OAuth 2.0 + PKCE.

    Поднимает одноразовый локальный сервер на 127.0.0.1:<случайный порт>,
    открывает браузер со страницей согласия Google, ждёт callback до
    timeout (или срабатывания stop_event), обменивает код на токены.

    Возвращает bundle: {"access_token", "refresh_token", "expires_at",
    "client_id", "client_secret"}. Бросает ValueError (пустой client_id),
    TimeoutError (не дождались callback/отмена), RuntimeError (ошибка
    на стороне Google или сетевой сбой).
    """
    cid = (client_id or "").strip()
    csec = (client_secret or "").strip()
    if not cid or not csec:
        default_cid, default_csec = get_gdrive_client_creds()
        cid = cid or default_cid
        csec = csec or default_csec
    if not cid:
        raise ValueError("GDRIVE_CLIENT_ID is empty")

    code_verifier, code_challenge = _make_pkce_pair()
    state = secrets.token_urlsafe(32)

    server = _start_callback_server(state)
    try:
        port = server.socket.getsockname()[1]  # type: ignore[union-attr]
        redirect_uri = f"http://127.0.0.1:{port}"
        params = {
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": config.GDRIVE_SCOPE,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",
        }
        auth_url = config.GDRIVE_AUTH_URL + "?" + urllib.parse.urlencode(params)
        webbrowser.open(auth_url)

        # Ждём callback: stop_event проверяется между порциями ожидания.
        deadline = time.time() + timeout
        while not server.oauth_done.is_set():  # type: ignore[attr-defined]
            if stop_event is not None and stop_event.is_set():
                raise TimeoutError("Авторизация Google Drive отменена")
            if time.time() >= deadline:
                raise TimeoutError(
                    f"Google Drive: не дождались подтверждения за {timeout:g} с")
            server.oauth_done.wait(0.5)  # type: ignore[attr-defined]

        result: Dict[str, Any] = server.oauth_result  # type: ignore[attr-defined]
        if result.get("error"):
            raise RuntimeError(
                f"Google Drive: авторизация не выполнена ({result['error']})")
        code = result.get("code")
        if not code:
            raise RuntimeError("Google Drive: callback не содержит код авторизации")

        fields = {
            "client_id": cid,
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if csec:
            fields["client_secret"] = csec
        resp = _post_token_request(fields, timeout=config.REQUEST_TIMEOUT)
    finally:
        # Сервер закрывается в любом случае: успех, ошибка, таймаут, отмена.
        server.shutdown()
        server.server_close()

    access_token = resp.get("access_token")
    if not access_token:
        raise RuntimeError(f"Google Drive: ответ без access_token: {resp}")
    return {
        "access_token": access_token,
        "refresh_token": resp.get("refresh_token", ""),
        "expires_at": int(time.time()) + int(resp.get("expires_in", 3600)),
        "client_id": cid,
        "client_secret": csec,
    }


# ---------- хранение bundle токенов (DPAPI через storage) ----------

def save_gdrive_bundle(bundle: Dict[str, Any]) -> Optional[str]:
    """Сохраняет bundle токенов Google Drive как JSON в DPAPI-хранилище
    (gdrive_token.json через storage.save_token, provider_id=PROVIDER_GDRIVE).
    Возвращает None при успехе или текст OSError при сбое записи."""
    return storage.save_token(json.dumps(bundle, ensure_ascii=False),
                              provider_id=config.PROVIDER_GDRIVE)


def load_gdrive_bundle() -> Optional[Dict[str, Any]]:
    """Читает и расшифровывает bundle токенов Google Drive; при отсутствии
    файла, битом JSON или неверной структуре возвращает None."""
    raw = storage.read_token(provider_id=config.PROVIDER_GDRIVE)
    if not raw:
        return None
    try:
        bundle = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    return bundle if isinstance(bundle, dict) else None


# ---------- обновление access_token по refresh_token ----------

def refresh_access_token(bundle: Dict[str, Any],
                         timeout: float = config.REQUEST_TIMEOUT
                         ) -> Dict[str, Any]:
    """Обновляет access_token по refresh_token (grant_type=refresh_token),
    сохраняет новый bundle в DPAPI-хранилище и возвращает его.
    Бросает RuntimeError/URLError при отказе Google или сети."""
    refresh_token = bundle.get("refresh_token") or ""
    if not refresh_token:
        raise RuntimeError("Google Drive: в bundle нет refresh_token")
    fields = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": bundle.get("client_id") or config.GDRIVE_CLIENT_ID,
    }
    client_secret = bundle.get("client_secret") or config.GDRIVE_CLIENT_SECRET
    if client_secret:
        fields["client_secret"] = client_secret
    resp = _post_token_request(fields, timeout)
    access_token = resp.get("access_token")
    if not access_token:
        raise RuntimeError(
            "Google Drive: refresh вернул ответ без access_token")

    new_bundle = dict(bundle)
    new_bundle["access_token"] = access_token
    new_bundle["expires_at"] = int(time.time()) + int(resp.get("expires_in", 3600))
    # refresh_token может не прийти (Google отдаёт его не всегда) — храним старый
    if resp.get("refresh_token"):
        new_bundle["refresh_token"] = resp["refresh_token"]
    save_gdrive_bundle(new_bundle)
    return new_bundle


def get_valid_access_token(force_refresh: bool = False,
                           timeout: float = config.REQUEST_TIMEOUT
                           ) -> Optional[str]:
    """Актуальный access_token Google Drive из DPAPI-хранилища или None.

    Обновляет токен по refresh_token, если force_refresh=True или до
    истечения access_token осталось меньше 60 секунд. Если обновление
    не удалось — возвращает текущий токен, пока он не просрочен, иначе None.
    """
    bundle = load_gdrive_bundle()
    if not bundle:
        return None
    access_token = bundle.get("access_token") or ""
    if not access_token:
        return None
    needs_refresh = (force_refresh
                     or time.time() >= bundle.get("expires_at", 0) - 60)
    if needs_refresh and bundle.get("refresh_token"):
        try:
            bundle = refresh_access_token(bundle, timeout)
            return bundle.get("access_token") or None
        except (RuntimeError, OSError, ValueError):
            # Сбой обновления: отдаём текущий токен, если он ещё жив,
            # иначе None — вызывающий сам решит, переподключаться ли.
            if time.time() < bundle.get("expires_at", 0):
                return access_token
            return None
    return access_token