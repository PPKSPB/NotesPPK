# -*- coding: utf-8 -*-
"""Сетевое взаимодействие с API Яндекс Диска и логика слияния баз
(шаг 3 модульного рефакторинга, уровни L1/L2).

Модуль собирает всё, что связано с сетью: нижние HTTP-помощники
(api_json, http_simple, net_ok), операции REST Яндекс Диска (скачивание,
выгрузка, сверка метаданных, создание папки) и логику слияния баз
(plan_merge, _merge_apply).

v55: слияние сохраняет разделы, созданные на любой из сторон относительно
базовой линии (notes_baseline); выгрузка на Диск защищена заголовком
If-Match с ETag (из полей etag/md5/revision метаданных или заголовка
ETag ответа) — HTTP 412/409 трактуются как обнаружение чужой версии
(RemoteChanged → ветка слияния), сервер без поддержки If-Match работает
как раньше (fallback на «второй GET»); все запросы к API получили
экспоненциальный бэкофф на HTTP 429 (2 → 4 → 8 с, учитывается
Retry-After, не более 3 повторов).

Ограничения импорта: только стандартная библиотека (json, os, socket,
time, urllib), config.py (уровень L0) и storage.py (уровень L1).
Импорт tkinter и любые прямые вызовы интерфейса (окна, диалоги,
messagebox, прогресс-бары) ЗАПРЕЩЕНЫ: модуль не знает про GUI. Статусы
и ошибки возвращаются значениями — событием-кортежем вида (kind,
payload) или парой (bool, сообщение); промежуточные уведомления идут
через необязательные callback-функции (например, on_upload_starting).

Контракт событий (kind, payload), которые возвращают run_*-функции —
те же имена, что раньше клал в очередь UI-класс:
    ("ready", текст)        — всё синхронизировано;
    ("locked", причина)     — блокировка редактирования (нет связи, HTTP);
    ("auth", None)          — токен не принят сервером;
    ("download", remote_modified) — облако новее, скачивать;
    ("conflict", remote_modified) — изменено с обеих сторон, нужно слияние;
    ("no_baseline", remote_modified) — базовой линии нет, решает человек;
    ("merge", словарь)      — план слияния для диалогов UI;
    ("downloaded", ...)     — см. do_download;
    ("pushfail", причина)   — сбой выгрузки во время работы;
    ("upload_starting", None) — промежуточное: PUT начался (callback).
"""

import copy
import json
import os
import socket
import time
import urllib.request
import urllib.error
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Tuple

# Уровень L0 — константы и пути; уровень L1 — локальная файловая/JSON-логика.
from config import DATA_FILE, REMOTE_DIR, REMOTE_PATH, API_ROOT, REQUEST_TIMEOUT
from storage import (
    daily_snapshot, rotate_data_backups,
    load_sync_info, save_sync_info,
    _iter_sections, _notes_index, _base_key,
)

# Событие для UI-очереди: (имя события, полезная нагрузка).
Event = Tuple[str, Any]
# Ключ заметки: (имя раздела, заголовок).
NoteKey = Tuple[str, str]


# ---------- нижние сетевые помощники (всё с таймаутом) ----------

# v55 (В): HTTP 429 (Too Many Requests) — экспоненциальный бэкофф:
# 2 -> 4 -> 8 секунд (или Retry-After от сервера), максимум BACKOFF_RETRIES
# повторов, прежде чем вернуть ошибку вызывающему.
BACKOFF_BASE_S = 2.0
BACKOFF_RETRIES = 3


class RemoteChanged(Exception):
    """v55 (Б): сервер отклонил выгрузку по If-Match (HTTP 412/409) — на
    ЯДиске чужая версия файла. Вызывающий переводит операцию в ветку
    конфликта/слияния вместо перезаписи чужих правок."""


def _retry_after_seconds(e: urllib.error.HTTPError) -> Optional[float]:
    """Пауза в секундах из заголовка Retry-After (только числовой формат;
    HTTP-date не разбирается — вернётся None, сработает свой бэкофф)."""
    try:
        value = e.headers.get("Retry-After") if e.headers else None
    except AttributeError:
        return None
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


def _run_with_backoff(do_open: Callable[[], Tuple[Optional[int], Any]],
                      extra_errors: Tuple[type, ...] = ()
                      ) -> Tuple[Optional[int], Any]:
    """Общая сетевая обёртка (v55 В): на HTTP 429 ждёт с увеличивающейся
    паузой (2 -> 4 -> 8 с либо Retry-After сервера) и повторяет запрос —
    не более BACKOFF_RETRIES раз; прочие HTTP-ошибки возвращаются как
    код статуса, сетевые/ошибки разбора — как (None, None)."""
    delay = BACKOFF_BASE_S
    for attempt in range(BACKOFF_RETRIES + 1):
        try:
            return do_open()
        except urllib.error.HTTPError as e:
            # HTTPError — подкласс URLError/OSError, ловим раньше их
            if e.code == 429 and attempt < BACKOFF_RETRIES:
                wait = _retry_after_seconds(e)
                time.sleep(wait if wait is not None else delay)
                delay *= 2
                continue
            return e.code, None
        except extra_errors:
            return None, None
    return None, None  # теоретически недостижимо


def api_json(token: Optional[str], method: str, url: str,
             body: Optional[Dict[str, Any]] = None,
             timeout: float = REQUEST_TIMEOUT,
             resp_headers: Optional[Dict[str, str]] = None
             ) -> Tuple[Optional[int], Any]:
    """Запрос к API Диска. Возвращает (status, объект json). status=None — нет сети.
    resp_headers (v55 Б) — необязательный словарь: recebe заголовки ответа
    (например, ETag), если сервер их прислал."""
    def do_open():
        req = urllib.request.Request(url, method=method)
        if token:
            req.add_header("Authorization", "OAuth " + token)
        if body is not None:
            req.add_header("Content-Type", "application/json")
            req.data = json.dumps(body).encode("utf-8")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8")
            if resp_headers is not None and resp.headers:
                for name, value in resp.headers.items():
                    resp_headers[name] = value
            return resp.status, (json.loads(text) if text else None)
    return _run_with_backoff(do_open, (urllib.error.URLError, OSError, ValueError))


def http_simple(method: str, url: str, data: Optional[bytes] = None,
                timeout: float = REQUEST_TIMEOUT,
                headers: Optional[Dict[str, str]] = None,
                resp_headers: Optional[Dict[str, str]] = None
                ) -> Tuple[Optional[int], Optional[bytes]]:
    """Скачивание/выгрузка файла по готовой ссылке. Возвращает (status, bytes).
    headers (v55 Б) — дополнительные заголовки запроса (If-Match с ETag);
    resp_headers — необязательный словарь для заголовков ответа (ETag)."""
    def do_open():
        req = urllib.request.Request(url, method=method, data=data)
        if data is not None:
            # urllib по умолчанию ставит "application/x-www-form-urlencoded",
            # на котором эндпоинт выгрузки Диска отвечает HTTP 500
            req.add_header("Content-Type", "application/octet-stream")
        if headers:
            for name, value in headers.items():
                req.add_header(name, value)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    return _run_with_backoff(do_open, (urllib.error.URLError, OSError))


def _q(path: str) -> str:
    """Кодирование пути для query-параметра REST API."""
    return urllib.parse.quote(path)


def net_ok() -> bool:
    """Дешёвая проверка связи: не тратить запросы API, пока сеть недоступна."""
    try:
        socket.create_connection(("cloud-api.yandex.net", 443), timeout=3).close()
        return True
    except OSError:
        return False


def _meta_url() -> str:
    """URL метаданных файла на ЯДиске: дата изменения и md5 (v55 Б: контрольная
    сумма служит ETag для защиты выгрузки заголовком If-Match)."""
    return f"{API_ROOT}/resources?path={_q(REMOTE_PATH)}&fields=modified,md5"


def _extract_etag(meta: Any) -> str:
    """Актуальный ETag файла из JSON-метаданных (v55 Б): поле etag, иначе
    md5, иначе revision; ничего не найдено — пустая строка."""
    if not isinstance(meta, dict):
        return ""
    for field in ("etag", "md5", "revision"):
        value = meta.get(field)
        if isinstance(value, str) and value:
            return value
    return ""


def _header_etag(headers: Optional[Dict[str, str]]) -> str:
    """ETag из заголовков HTTP-ответа (v55 Б): регистр имени не важен,
    кавычки вокруг значения снимаются; нет заголовка — пустая строка."""
    if not headers:
        return ""
    for name, value in headers.items():
        if str(name).lower() == "etag" and value:
            return str(value).strip('"')
    return ""


# ---------- логика слияния баз (без сети и без GUI) ----------

def _base_sections_set(baseline: Optional[Dict[str, Any]],
                       sections_baseline: Optional[Any] = None) -> set:
    """Множество имён разделов базовой линии (v55). Собирает имена из
    sections_baseline (список разделов, сохранённый вместе со снимком,
    включая пустые) и из префиксов до \\x1f ключей словаря baseline —
    для совместимости со старым notes_sync.json, где списка разделов нет."""
    secs = set()
    if isinstance(sections_baseline, (list, set, tuple, frozenset)):
        secs.update(name for name in sections_baseline
                    if isinstance(name, str) and name)
    if isinstance(baseline, dict):
        for bk in baseline:
            if isinstance(bk, str) and "\x1f" in bk:
                secs.add(bk.split("\x1f", 1)[0])
    return secs


def plan_merge(local: List[Dict[str, Any]], remote: List[Dict[str, Any]],
               baseline: Optional[Dict[str, Any]] = None,
               sections_baseline: Optional[Any] = None
               ) -> Tuple[List[NoteKey], List[NoteKey], List[NoteKey],
                          List[NoteKey], List[NoteKey]]:
    """План слияния двух версий базы по заметкам.

    Возвращает пять списков ключей (раздел, заголовок):
    (download, upload, conflicts, deletes, del_conflicts).

    v52: deletes — заметки для молчаливого удаления здесь: они есть в
    снимке базовой линии, их нет на ЯДиске, а локально они не менялись
    (значит, их удалили на другой машине). del_conflicts — конфликты
    «удаление/правка»: одна сторона удалила заметку, другая её изменила;
    решает пользователь.

    v50: с базовой линией конфликт «изменено с обеих сторон» — и локальная,
    и облачная версия отличаются от снимка. Даты больше не решают: правка
    с двух сторон всегда спрашивает пользователя (вариант 3), а не молча
    отдаёт победу «новее». Равные даты при разном тексте тоже конфликт —
    как раньше. Заметки, которых нет в снимке, считаются изменёнными
    с обеих сторон; если их тексты совпали — разъедутся мирно выгрузкой.
    Без базовой линии удаление неотличимо от «заметки не было» — действует
    прежняя логика: новее по времени побеждает; равное время при разном
    тексте — конфликт.
    """
    li, ri = _notes_index(local), _notes_index(remote)
    download, upload, conflicts = [], [], []
    deletes, del_conflicts = [], []
    base = baseline if isinstance(baseline, dict) and baseline else None
    for key in sorted(set(li) | set(ri)):
        l, r = li.get(key), ri.get(key)
        lt = (l or {}).get("modified") or 0.0
        rt = (r or {}).get("modified") or 0.0
        if l is None:
            if base is not None and _base_key(key) in base:
                # заметка есть в снимке, но нет локально — здесь её удалили
                braw = base.get(_base_key(key))
                b = tuple(braw) if isinstance(braw, (list, tuple)) and len(braw) == 2 else None
                r_changed = True if b is None else (b != ((r.get("text") or ""), rt))
                if r_changed:
                    del_conflicts.append(key)  # удалена здесь, изменена там
                # ЯДиск не менялся — удаление уйдёт ближайшей выгрузкой
                # целым файлом (без воскрешения); включаем в upload, чтобы
                # слияние запланировало выгрузку (зелёный был бы ложью)
                upload.append(key)
            else:
                download.append(key)      # есть только на ЯДиске
            continue
        if r is None:
            if base is not None and _base_key(key) in base:
                # заметка есть в снимке, но нет на ЯДиске — её удалили
                # на другой машине
                braw = base.get(_base_key(key))
                b = tuple(braw) if isinstance(braw, (list, tuple)) and len(braw) == 2 else None
                if b is None:
                    # v55: заметки нет и в снимке — она СОЗДАНА здесь после
                    # базовой линии (а не просто правлена). Удаление её
                    # раздела на другой машине не может её тронуть: ключ
                    # остаётся в снимке baseline, чтобы вопрос повторился
                    # при следующей сверке, пока пользователь не ответит
                    del_conflicts.append(key)  # новая здесь, удалена там
                    continue
                l_changed = b != ((l.get("text") or ""), lt)
                if l_changed:
                    del_conflicts.append(key)  # изменена здесь, удалена там
                else:
                    deletes.append(key)        # локально не менялась — удалить молча
            else:
                upload.append(key)        # есть только локально
            continue
        if base is None:
            if abs(lt - rt) > 1e-9:
                (upload if lt > rt else download).append(key)
            elif (l.get("text") or "") != (r.get("text") or ""):
                conflicts.append(key)     # время равное, тексты разные — решает человек
            continue
        braw = base.get(_base_key(key))
        b = tuple(braw) if isinstance(braw, (list, tuple)) and len(braw) == 2 else None
        l_state = ((l.get("text") or ""), lt)
        r_state = ((r.get("text") or ""), rt)
        if b is None:
            l_changed = r_changed = True
        else:
            l_changed = b != l_state
            r_changed = b != r_state
        if l_changed and r_changed:
            if (l.get("text") or "") == (r.get("text") or ""):
                upload.append(key)        # тексты совпали — мирно уйдёт выгрузкой
            else:
                conflicts.append(key)     # изменено с обеих сторон — решает человек
        elif l_changed:
            upload.append(key)
        elif r_changed:
            download.append(key)
        # ни одна сторона не изменилась — в списки не попадает
    # v55: удаление пустых разделов. Пустой раздел невидим для ключей
    # заметок, поэтому сравниваем имена разделов с базовой линией: если
    # раздел удалён локально и в облаке в нём нет заметок (пустой или его
    # там уже нет) — ставим маркер (имя раздела, "") в upload, чтобы
    # слияние запланировало выгрузку удаления пустого раздела на ЯДиск.
    if base is not None or sections_baseline:
        b_secs = _base_sections_set(base, sections_baseline)
        l_secs = {s.get("name", "") for s in _iter_sections(local)}
        r_secs = {s.get("name", "") for s in _iter_sections(remote)}
        # разделы, где в облаке реально есть заметки (r_secs ⊇ r_note_secs)
        r_note_secs = {name for name in r_secs
                       if any(isinstance(n, dict)
                              for s in _iter_sections(remote)
                              if s.get("name", "") == name
                              for n in s.get("notes", []))}
        for sec in sorted(b_secs - l_secs):
            if sec not in r_note_secs:
                upload.append((sec, ""))
    return download, upload, conflicts, deletes, del_conflicts


def _merge_apply(data: List[Dict[str, Any]], remote: List[Dict[str, Any]],
                 download_keys: List[NoteKey],
                 resolutions: Dict[NoteKey, str],
                 delete_keys: Optional[List[NoteKey]] = None,
                 baseline: Optional[Dict[str, Any]] = None,
                 sections_baseline: Optional[Any] = None
                 ) -> Tuple[int, int]:
    """Применяет план слияния к локальным данным (на месте).
    v52: дополнительно удаляет заметки (delete_keys) и убирает разделы,
    опустевшие после этого удаления, которых нет на ЯДиске (на той машине
    удалён целый раздел).
    v55 (А): сохраняет разделы, созданные на другой машине относительно
    базовой линии — включая пустые. Разделы снимка notes_baseline не
    отслеживаются напрямую, но имя из ключей снимка означает, что раздел
    существовал на последней синхронизации: если его нет локально, он
    удалён здесь (удаление уйдёт выгрузкой) и из облака не воскрешается.
    Возвращает (число изменённых/добавленных, число удалённых)."""
    del_set = set(delete_keys or ())
    adopt = set(download_keys) | {k for k, v in resolutions.items() if v == "remote"}
    count = 0
    created = set()
    for rs in _iter_sections(remote):
        rname = rs.get("name", "")
        todo = [n for n in rs.get("notes", [])
                if isinstance(n, dict) and (rname, n.get("title")) in adopt]
        if not todo:
            continue
        target = next((s for s in _iter_sections(data) if s.get("name", "") == rname), None)
        if target is None:
            if rname in created:
                continue
            data.append({"name": rname, "notes": [dict(n) for n in todo]})
            created.add(rname)
            count += len(todo)
            continue
        for n in todo:
            old = next((x for x in target["notes"] if x.get("title") == n.get("title")), None)
            if old is None:
                target["notes"].append(dict(n))
            else:
                old["text"] = n.get("text", "")
                old["modified"] = n.get("modified")
            count += 1
    # v55 (А): разделы, созданные на другой машине относительно базовой
    # линии, попадают в итоговую структуру даже без заметок в плане
    # (пустой новый раздел планом не покрывается вообще). Имя, которое
    # встречается среди ключей снимка baseline, означает «раздел был на
    # последней синхронизации»: если его нет локально — он удалён здесь,
    # удаление уйдёт выгрузкой, из облака не воскрешаем.
    # v55: базовые разделы — из sections_baseline и из ключей снимка
    # (старый notes_sync.json), см. _base_sections_set.
    base_sections = _base_sections_set(baseline, sections_baseline)
    local_names = {s.get("name", "") for s in _iter_sections(data)}
    for rs in _iter_sections(remote):
        rname = rs.get("name", "")
        if rname in local_names or rname in created or rname in base_sections:
            continue
        notes = [dict(n) for n in rs.get("notes", []) if isinstance(n, dict)]
        data.append({"name": rname, "notes": notes})
        created.add(rname)
        local_names.add(rname)
        count += len(notes)
    deleted = 0
    if del_set:
        emptied = set()
        for s in _iter_sections(data):
            sname = s.get("name", "")
            before = len(s.get("notes", []))
            s["notes"] = [n for n in s.get("notes", [])
                          if not (isinstance(n, dict)
                                  and (sname, n.get("title")) in del_set)]
            removed_here = before - len(s["notes"])
            deleted += removed_here
            if removed_here and not s["notes"]:
                emptied.add(sname)
        if emptied:
            rnames = {s.get("name", "") for s in _iter_sections(remote)}
            data[:] = [s for s in data
                       if not (isinstance(s, dict) and not s.get("notes")
                               and s.get("name", "") in emptied
                               and s.get("name", "") not in rnames)]
    # v55: разделы, удалённые на другой машине (есть в базовой линии, но нет
    # в облаке), не воскрешаются локально, если сейчас они пусты. Удаляем их
    # из data и увеличиваем счётчик deleted — UI узнаёт об изменении
    # структуры и перерисовывает дерево разделов.
    if base_sections:
        remote_names = {s.get("name", "") for s in _iter_sections(remote)}
        removed_on_remote = base_sections - remote_names
        if removed_on_remote:
            for s in [x for x in data if isinstance(x, dict)]:
                if s.get("name", "") in removed_on_remote and not s.get("notes"):
                    data.remove(s)
                    deleted += 1
    return count, deleted


# ---------- операции REST Яндекс Диска (возвращают события, без GUI) ----------

def do_download(token: Optional[str], remote_modified: str) -> Event:
    """Скачать облачную версию в notes_data.json и зафиксировать базовую
    линию (снимок, резервные копии и атомарная запись — в storage.py).
    Возвращает ("downloaded", remote_modified) либо ("locked", причина)."""
    try:
        status, dmeta = api_json(
            token, "GET", f"{API_ROOT}/resources/download?path={_q(REMOTE_PATH)}")
        if status is None:
            return ("locked", "нет связи при скачивании")
        if status != 200 or not dmeta or not dmeta.get("href"):
            return ("locked", f"HTTP {status} при получении ссылки")
        # v55 (Б): ETag скачанной версии — из заголовка HTTP-ответа; если
        # сервер его не прислал, прежний etag в notes_sync.json сохраняется
        hdrs: Dict[str, str] = {}
        st, data = http_simple("GET", dmeta["href"], resp_headers=hdrs)
        if st is None:
            return ("locked", "нет связи при скачивании файла")
        if st != 200:
            return ("locked", f"HTTP {st} при скачивании файла")
        try:
            remote_parsed = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return ("locked", "скачан повреждённый файл")
        daily_snapshot()           # v46: снимок локального состояния до перезаписи
        rotate_data_backups()      # текущая локальная версия уходит в резерв
        tmp = f"{DATA_FILE}.{os.getpid()}.tmp"  # PID в имени — процессы не пересекаются
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, DATA_FILE)
        save_sync_info({"remote_modified": remote_modified,
                        "remote_etag": (_header_etag(hdrs)
                                        or load_sync_info().get("remote_etag", "")),
                        "local_synced_mtime": os.path.getmtime(DATA_FILE)},
                       remote_parsed)
        return ("downloaded", remote_modified)
    except Exception as e:
        return ("locked", str(e))


def remote_state_for_put(token: Optional[str],
                         timeout: float = REQUEST_TIMEOUT) -> Tuple[str, str]:
    """«Второй GET» перед PUT (правка 04.12.2026): сверить метаданные файла
    на ЯДиске с записанным remote_modified. Возвращает пару (state, remote_etag):
      state:
        "same"    — ЯДиск не менялся (или файла ещё нет): выгружаем как раньше;
        "changed" — на ЯДиске чужие правки: выгрузку заменяет слияние
                    (авто-выгрузка и Ctrl+S) или отмена (закрытие, выключение ПК);
        "auth"    — токен недействителен;
        "error"   — нет связи/сбой сервера: v56 строгий fail-closed —
                    выгрузка запрещена, облако вслепую не перезаписываем;
      remote_etag — актуальный ETag с «второго GET» (или ""), вызывающий
                    передаёт его в do_upload() единым заголовком If-Match
                    (v56: повторный GET метаданных внутри do_upload удалён).
    Между проверкой и PUT остаётся миллисекундная гонка; v55 (Б) сужает
    её до минимума: PUT уходит с заголовком If-Match (известный ETag),
    и сервер сам отклоняет выгрузку чужой версии (HTTP 412/409 →
    RemoteChanged → ветка слияния)."""
    try:
        status, meta = api_json(token, "GET", _meta_url(), timeout=timeout)
    except Exception:
        return "error", ""
    if status is None:
        return "error", ""
    if status == 401:
        return "auth", ""
    if status == 404:
        return "same", ""  # файла на ЯДиске ещё нет — выгрузка создаст его
    if status != 200 or not meta:
        return "error", ""
    remote_modified = meta.get("modified", "")
    remote_etag = _extract_etag(meta)
    info = load_sync_info()
    if not info.get("remote_modified"):
        # базовой линии нет (notes_sync.json удалён/старый): затирать
        # чужое состояние нельзя — уходим в слияние, там решит
        # plan_merge (без линии — по датам правок)
        return ("changed", remote_etag) if remote_modified else ("same", remote_etag)
    # v55 (Б): расхождение ETag — тоже чужая правка, даже если дата
    # изменения совпала (быстрая правка в ту же секунду)
    known_etag = info.get("remote_etag")
    if known_etag and remote_etag and remote_etag != known_etag:
        return "changed", remote_etag
    if remote_modified != info["remote_modified"]:
        return "changed", remote_etag
    return "same", remote_etag


def do_upload(token: Optional[str], data: List[Dict[str, Any]],
              snapshot_data: Optional[List[Dict[str, Any]]] = None,
              payload_bytes: Optional[bytes] = None,
              local_mtime: Optional[float] = None,
              remote_etag: Optional[str] = None,
              first_time: bool = False, quick: bool = False,
              timeout: Optional[float] = None) -> Tuple[bool, str]:
    """Выгрузить локальный notes_data.json на ЯДиск и зафиксировать
    состояние синхронизации. Возвращает (успех, сообщение).
    v56: payload берётся из готовых байт payload_bytes (или сериализуется
    из замороженного снимка snapshot_data) — DATA_FILE с диска не
    перечитывается, поэтому baseline и отправленные байты соответствуют
    друг другу; remote_etag передаётся вызывающим из «второго GET»
    (remote_state_for_put), повторный GET метаданных внутри удалён.
    v55 (Б): если сервер отклонил выгрузку по If-Match (HTTP 412/409 —
    чужая версия на ЯДиске), бросает RemoteChanged: вызывающий переводит
    операцию в ветку конфликта/слияния вместо перезаписи.
    quick=True — одна попытка без пауз (закрытие окна, выключение ПК);
    timeout — таймаут параметром вызова, а не правкой глобала (№5)."""
    try:
        to = REQUEST_TIMEOUT if timeout is None else timeout
        # v56: заморозка — снимок и байты payload из одного состояния данных
        snap = data if snapshot_data is None else snapshot_data
        if payload_bytes is None:
            payload_bytes = json.dumps(snap, ensure_ascii=False,
                                       indent=2).encode("utf-8")
        if local_mtime is None:
            # заранее снятый mtime не передан — фиксируем текущий (только
            # метаданные файла, содержимое DATA_FILE не читается)
            try:
                local_mtime = os.path.getmtime(DATA_FILE)
            except OSError:
                local_mtime = None
        if not os.path.exists(DATA_FILE):
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump([], f, ensure_ascii=False, indent=2)
        if first_time:
            st, _ = api_json(token, "PUT", f"{API_ROOT}/resources?path={_q(REMOTE_DIR)}", timeout=to)
            if st is None:
                return False, "нет связи (создание папки)"
            # 201 — папка создана, 409 — уже существует: оба случая нормальные
            if st not in (201, 409):
                return False, f"HTTP {st} при создании папки"
        status, umeta = None, None
        for attempt in range(3):
            status, umeta = api_json(
                token, "GET",
                f"{API_ROOT}/resources/upload?path={_q(REMOTE_PATH)}&overwrite=true", timeout=to)
            if status is None or status >= 500:
                if attempt < 2 and not quick:
                    time.sleep(2)          # сбой сервера/связи — повтор через 2 с
                    continue
                if status is None:
                    return False, "нет связи (запрос ссылки выгрузки)"
                return False, f"Ошибка сервера Яндекса (HTTP {status}) — повтор не помог"
            break
        if status == 404:
            return do_upload(token, data, snapshot_data=snap,
                             payload_bytes=payload_bytes,
                             local_mtime=local_mtime,
                             remote_etag=remote_etag, first_time=True,
                             quick=quick, timeout=timeout)  # папку снесли — создадим
        if status != 200 or not umeta or not umeta.get("href"):
            return False, f"HTTP {status} при получении ссылки выгрузки"
        # v55 (Б): If-Match с известным ETag — защита от гонки «второй GET»:
        # сервер отклонит PUT, если на ЯДиске уже чужая версия.
        # v56: ETag берётся только из параметра вызова (единый источник —
        # «второй GET» в remote_state_for_put); повторный GET метаданных
        # внутри удалён. Если ETag неизвестен — сервер может его не
        # поддерживать: заголовок просто не ставится.
        known_etag = (remote_etag if remote_etag is not None
                      else (load_sync_info().get("remote_etag") or ""))
        put_headers = {"If-Match": known_etag} if known_etag else None
        st = None
        for attempt in range(3):
            st, _ = http_simple("PUT", umeta["href"], data=payload_bytes,
                                timeout=to, headers=put_headers)
            if st in (409, 412):
                # чужая версия на ЯДиске: не перезаписываем и не повторяем —
                # вызывающий переводит операцию в ветку слияния
                raise RemoteChanged(
                    f"ЯДиск отклонил выгрузку (HTTP {st}): чужая версия файла")
            if st is None or st >= 500:
                if attempt < 2 and not quick:
                    time.sleep(2)          # сбой сервера/связи — повтор через 2 с
                    continue
                if st is None:
                    return False, "нет связи (выгрузка файла)"
                return False, f"Ошибка сервера Яндекса (HTTP {st}) — повтор не помог"
            break
        if st not in (201, 202):
            return False, f"HTTP {st} при выгрузке файла"
        # зафиксировать состояние как синхронизированное
        # (v55 Б: плюс ETag; v56: baseline и mtime — строго по отправленным
        # payload_bytes/snapshot_data, а не по перечитанному с диска файлу)
        mstatus, meta = api_json(token, "GET", _meta_url(), timeout=to)
        new_etag = _extract_etag(meta) if mstatus == 200 else ""
        saved = {
            "remote_modified": (meta.get("modified", "")
                                if mstatus == 200 and meta
                                else load_sync_info().get("remote_modified", "")),  # 2.2: сбой мета-запроса не стирает базу
            "remote_etag": (new_etag
                            or load_sync_info().get("remote_etag", "")),  # нет etag — прежний не стираем
        }
        if local_mtime is not None:
            saved["local_synced_mtime"] = local_mtime
        elif "local_synced_mtime" in load_sync_info():
            saved["local_synced_mtime"] = load_sync_info()["local_synced_mtime"]
        save_sync_info(saved, snap)
        return True, "Синхронизировано"
    except Exception as e:
        return False, str(e)


def run_start_sync(token: Optional[str], data: List[Dict[str, Any]],
                   baseline_choice: Optional[str] = None) -> Event:
    """Полная стартовая сверка: один фоновый вызов — одно итоговое событие
    (раньше это был метод _sync_worker UI-класса, который сам клал события
    в очередь). baseline_choice — решение пользователя после события
    "no_baseline": "download" или "upload"."""
    try:
        remote_modified = ""
        status, meta = api_json(token, "GET", _meta_url())
        if status is None:
            return ("locked", "нет связи с сервером")
        if status == 401:
            return ("auth", None)
        if status == 404:
            # файла на Диске ещё нет — это первый запуск
            ok, msg = do_upload(token, data, first_time=True)
            return (("ready", "Синхронизировано (первая выгрузка выполнена)")
                    if ok else ("locked", msg))
        if status != 200 or not meta:
            return ("locked", f"HTTP {status} при чтении метаданных")

        info = load_sync_info()
        remote_modified = meta.get("modified", "")
        remote_etag = _extract_etag(meta)   # v56: etag сверяется наравне с датой
        has_baseline = bool(info.get("remote_modified"))
        # v56: remote_changed — и по дате, и по ETag/md5 (аналогично
        # remote_state_for_put: расхождение контрольной суммы — чужая
        # правка, даже если дата изменения совпала)
        known_etag = info.get("remote_etag") or ""
        remote_changed = (remote_modified != info.get("remote_modified", "")
                          or bool(known_etag and remote_etag
                                  and remote_etag != known_etag))
        try:
            local_mtime = os.path.getmtime(DATA_FILE)
        except OSError:
            local_mtime = None
        local_changed = (info.get("local_synced_mtime") is not None
                         and local_mtime is not None
                         and abs(local_mtime - info["local_synced_mtime"]) > 1e-6)

        if not has_baseline:
            if not _iter_sections(data):
                # v55: локальная база пуста — единственно верное действие
                # скачать базу с ЯДиска, иначе выгрузка затрёт облако
                # пустотой (вопрос «чем начать» тут не нужен)
                return ("download", remote_modified)
            if baseline_choice == "download":
                return ("download", remote_modified)
            if baseline_choice == "upload":
                ok, msg = do_upload(token, data, remote_etag=remote_etag)
                if ok:  # базовая линия считается только после успешной выгрузки
                    save_sync_info({"remote_modified": remote_modified,
                                    # v55 Б: etag, записанный do_upload, не стираем
                                    "remote_etag": load_sync_info().get("remote_etag", ""),
                                    "local_synced_mtime": os.path.getmtime(DATA_FILE)},
                                   data)
                return ("ready", msg) if ok else ("locked", msg)
            # 2.3: молчаливое скачивание запрещено — решает пользователь
            return ("no_baseline", remote_modified)
        if remote_changed and local_changed:
            # v46: конфликт «изменено и там, и там» решается тем же
            # слиянием, что и «Обновить с ЯДиска»
            return ("conflict", remote_modified)
        if remote_changed:
            return ("download", remote_modified)
        if local_changed:
            ok, msg = do_upload(token, data, remote_etag=remote_etag)
            return ("ready", msg) if ok else ("locked", msg)
        return ("ready", "Синхронизировано")
    except RemoteChanged:
        # v55 (Б): сервер отклонил выгрузку по If-Match — на ЯДиске чужая
        # версия; уходим в слияние, где её решит пользователь
        return ("conflict", remote_modified)
    except Exception as e:  # непредвиденная ошибка не должна вешать поток
        return ("locked", str(e))


def run_pull(token: Optional[str], local_data: List[Dict[str, Any]]) -> Event:
    """«Обновить с ЯДиска» в фоне: скачать облачную базу, построить план
    слияния с локальной и вернуть событие ("merge", план) для диалогов UI.
    При сбое — ("locked", причина) или ("auth", None).
    Раньше это был метод _pull_worker UI-класса."""
    try:
        status, meta = api_json(token, "GET", _meta_url())
        if status is None:
            return ("locked", "нет связи с сервером")
        if status == 401:
            return ("auth", None)
        if status != 200 or not meta:
            return ("locked", f"HTTP {status} при чтении метаданных")
        remote_modified = meta.get("modified", "")
        remote_etag = _extract_etag(meta)   # v55 Б: etag уйдёт в payload слияния
        status, dmeta = api_json(
            token, "GET", f"{API_ROOT}/resources/download?path={_q(REMOTE_PATH)}")
        if status is None or status != 200 or not dmeta or not dmeta.get("href"):
            return ("locked", f"HTTP {status} при получении ссылки")
        st, data = http_simple("GET", dmeta["href"])
        if st is None:
            return ("locked", "нет связи при скачивании файла")
        if st != 200:
            return ("locked", f"HTTP {st} при скачивании файла")
        try:
            remote = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return ("locked", "скачан повреждённый файл")
        sync_info = load_sync_info()
        base = sync_info.get("notes_baseline")
        base_dict = base if isinstance(base, dict) else None
        # v55: список разделов базовой линии (включая пустые) — для
        # отслеживания удаления пустых разделов на другой машине
        sec_base = sync_info.get("sections_baseline")
        download, upload, conflicts, deletes, del_conflicts = plan_merge(
            local_data, remote, base_dict, sec_base)
        return ("merge", {"remote": remote,
                          "remote_modified": remote_modified,
                          # v55 Б: etag облачной версии — UI сохраняет его в
                          # notes_sync.json вместе с базовой линией
                          "remote_etag": remote_etag,
                          # v55 А: базовая линия — для сохранения разделов,
                          # созданных на другой машине относительно снимка
                          "baseline": base_dict,
                          "sections_baseline": sec_base,
                          "download": download,
                          "conflicts": conflicts,
                          "deletes": deletes,
                          "del_conflicts": del_conflicts,
                          "upload": len(upload)})
    except Exception as e:
        return ("locked", str(e))


def run_push(token: Optional[str], data: List[Dict[str, Any]],
             snapshot_data: Optional[List[Dict[str, Any]]] = None,
             payload_bytes: Optional[bytes] = None,
             local_mtime: Optional[float] = None,
             on_upload_starting: Optional[Callable[[], None]] = None) -> Event:
    """Фоновая выгрузка локальных правок (раньше — замыкание worker в
    push_to_cloud UI-класса). Перед PUT делает «второй GET»: чужие правки
    на ЯДиске не затираются — вместо выгрузки возвращается ("conflict",
    None), UI поднимет слияние.
    on_upload_starting — необязательный callback без аргументов: вызывается
    непосредственно перед началом PUT, чтобы UI поставил честный баннер
    «Выгружаю на Яндекс Диск…» (v53fix2 B).
    Возвращает итоговое событие: ("ready"|"pushfail", сообщение) либо
    ("auth", None) / ("conflict", None).
    v56: строгий fail-closed — при state == "error" («второй GET» не
    прошёл) переход к do_upload запрещён, правки остаются в очереди."""
    try:
        state, remote_etag = remote_state_for_put(token)
        if state == "auth":
            return ("auth", None)
        if state == "changed":
            return ("conflict", None)
        if state == "error":
            # v56 fail-closed: состояние облака неизвестно — выгрузка
            # запрещена, чтобы вслепую не перезаписать чужие правки;
            # данные остаются локально и уйдут при следующей попытке
            return ("pushfail", "нет связи с Яндекс Диском — выгрузка "
                                "отменена, правки останутся в очереди")
        if on_upload_starting is not None:
            on_upload_starting()
        # v56: заморозка снимка — payload и baseline из одного состояния;
        # UI-поток может передать готовый снимок (правка гонки payload/baseline)
        if snapshot_data is None:
            snapshot_data = copy.deepcopy(data)
        if payload_bytes is None:
            payload_bytes = json.dumps(snapshot_data, ensure_ascii=False,
                                       indent=2).encode("utf-8")
        if local_mtime is None:
            try:
                local_mtime = os.path.getmtime(DATA_FILE)
            except OSError:
                local_mtime = None
        ok, msg = do_upload(token, data, snapshot_data=snapshot_data,
                            payload_bytes=payload_bytes,
                            local_mtime=local_mtime,
                            remote_etag=remote_etag)
        return ("ready", msg) if ok else ("pushfail", msg)
    except RemoteChanged:
        # v55 (Б): сервер отклонил PUT по If-Match (HTTP 412/409) — чужая
        # версия на ЯДиске; UI поднимет слияние, как при «втором GET»
        return ("conflict", None)
    except Exception as e:  # поток не должен умирать молча — UI получит pushfail
        return ("pushfail", str(e))