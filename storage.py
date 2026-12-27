# -*- coding: utf-8 -*-
"""Локальное хранилище NotesPPK (шаг 2 модульного рефакторинга, уровень L1).

Здесь собрана вся файловая и JSON-логика приложения:
  • notes_data.json — атомарная запись, кольцо резервных копий (.bak/.bak2/.bak3),
    суточные снимки в snapshots/, чтение с восстановлением из копий,
    валидация и миграция структуры базы;
  • app_settings.json — настройки (чтение, запись, точечное обновление);
  • notes_sync.json — состояние синхронизации и базовая линия (v50);
  • yd_token.json — OAuth-токен Яндекс Диска (чтение, запись, удаление).

Уровень L1: модуль импортирует только стандартную библиотеку (json, os, re,
shutil, time, typing) и config.py (уровень L0). Импорт tkinter, urllib и
любых сетевых/GUI-вызовов ЗАПРЕЩЁН — хранилище не знает ни про интерфейс,
ни про сеть, поэтому тестируется и переиспользуется независимо.
"""

import base64
import binascii
import json
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

# v57, шаг 2: Windows DPAPI (crypt32/kernel32) для шифрования локальных
# секретов (yd_token.json). Импорт ctypes — только на Windows; на других
# платформах обёртки dpapi_protect/dpapi_unprotect работают впрямую
# (передача токена как есть / отказ от расшифровки).
if os.name == "nt":
    import ctypes
    from ctypes import wintypes

from config import (
    DATA_FILE, OLD_DATA_FILE, TOKEN_FILE, SYNC_FILE, SETTINGS_FILE,
    BACKUP_FILES, SNAPSHOT_DIR, SNAPSHOT_KEEP,
    BASE_DIR, DATA_DIR, IS_PORTABLE,
    PROVIDER_YANDEX, PROVIDER_GDRIVE, DEFAULT_CLOUD_PROVIDER, GDRIVE_TOKEN_FILE,
    GDRIVE_SYNC_FILE, E2E_KEY_FILE,
)

# Кольцо резервных копий данных — BACKUP_FILES в config.py.


# ---------- каталог данных и перенос из BASE_DIR (v57, шаг 1.2) ----------

def ensure_data_dir() -> None:
    """Гарантированно создаёт DATA_DIR перед любой записью; ошибки гасятся —
    если каталог создать нельзя, вызывающий код получит обычную OSError
    при открытии файла и обработает её по месту."""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
    except OSError:
        pass


def migrate_user_data_to_appdata() -> None:
    """v57, шаг 1.2: безопасная ОДНОКРАТНАЯ миграция пользовательских файлов
    из BASE_DIR (рядом с exe/скриптом) в DATA_DIR (%LOCALAPPDATA%\\NotesPPK).

    Копирует (НЕ переносит — исходники остаются на месте) данные и снимки,
    затем ставит маркер .migrated_from_base. Пропускается в portable-режиме,
    когда BASE_DIR == DATA_DIR, при наличии маркера, а также если в DATA_DIR
    уже есть хоть один пользовательский файл (значит, миграция была или уже
    идут записи — затачивать ничего нельзя)."""
    if IS_PORTABLE or os.path.normcase(
            os.path.abspath(BASE_DIR)) == os.path.normcase(os.path.abspath(DATA_DIR)):
        return
    marker = os.path.join(DATA_DIR, ".migrated_from_base")
    if (os.path.exists(marker) or os.path.exists(DATA_FILE)
            or os.path.exists(SETTINGS_FILE) or os.path.exists(OLD_DATA_FILE)):
        return
    file_names = (
        "notes_data.json", "заметки_data.json", "app_settings.json",
        "notes_sync.json", "yd_token.json",
        "notes_data.json.bak", "notes_data.json.bak2", "notes_data.json.bak3",
    )
    src_snap_dir = os.path.join(BASE_DIR, "snapshots")
    # в BASE_DIR должно быть что-то из данных — иначе мигрировать нечего
    if (not any(os.path.isfile(os.path.join(BASE_DIR, name))
                for name in file_names)
            and not os.path.isdir(src_snap_dir)):
        return
    ensure_data_dir()
    # файлы: копируем только если в DATA_DIR их ещё нет (ничего не затираем)
    for name in file_names:
        src = os.path.join(BASE_DIR, name)
        dst = os.path.join(DATA_DIR, name)
        if os.path.isfile(src) and not os.path.exists(dst):
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass
    # каталог суточных снимков
    if os.path.isdir(src_snap_dir):
        try:
            snap_names = os.listdir(src_snap_dir)
        except OSError:
            snap_names = []
        try:
            os.makedirs(SNAPSHOT_DIR, exist_ok=True)
        except OSError:
            snap_names = []  # каталог не создать — снимки копировать некуда
        for name in snap_names:
            src = os.path.join(src_snap_dir, name)
            dst = os.path.join(SNAPSHOT_DIR, name)
            if os.path.isfile(src) and not os.path.exists(dst):
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    pass
    # маркер выполненной миграции: исходные файлы в BASE_DIR НЕ удаляются
    try:
        with open(marker, "w", encoding="utf-8"):
            pass
    except OSError:
        pass


# ---------- миграция старых файлов ----------

def migrate_old_file() -> None:
    """Переименовывает старый файл данных в новое имя, если новый ещё не создан."""
    ensure_data_dir()
    if os.path.exists(OLD_DATA_FILE) and not os.path.exists(DATA_FILE):
        try:
            os.rename(OLD_DATA_FILE, DATA_FILE)
        except OSError:
            shutil.copy2(OLD_DATA_FILE, DATA_FILE)


# ---------- настройки: app_settings.json ----------

def load_settings() -> Dict[str, Any]:
    """Читает app_settings.json; при любой проблеме — пустой словарь
    (приложение работает с умолчаниями)."""
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}


def save_settings(settings: Dict[str, Any]) -> None:
    """Записывает app_settings.json целиком; ошибки гасятся — без настроек
    приложение всё равно работает с умолчаниями."""
    ensure_data_dir()
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def update_settings(updates: Dict[str, Any]) -> None:
    """Точечное обновление настроек: меняет только перечисленные ключи,
    прочие (например, «Заметка на старте») не затираются."""
    settings = load_settings()
    if isinstance(settings, dict):
        settings.update(updates)
    else:
        settings = dict(updates)
    save_settings(settings)


def get_cloud_provider_id() -> str:
    """Возвращает идентификатор выбранного облачного провайдера
    ("yandex" или "gdrive"). Если в настройках нет ключа «cloud_provider»
    или сохранено неизвестное значение — возвращается DEFAULT_CLOUD_PROVIDER."""
    settings = load_settings()
    provider = settings.get("cloud_provider") if isinstance(settings, dict) else None
    if provider not in (PROVIDER_YANDEX, PROVIDER_GDRIVE):
        return DEFAULT_CLOUD_PROVIDER
    return provider


def set_cloud_provider_id(provider_id: str) -> None:
    """Сохраняет выбранный облачный провайдер в настройки. Недопустимое
    значение (не "yandex" и не "gdrive") игнорируется — настройки не меняются."""
    if provider_id not in (PROVIDER_YANDEX, PROVIDER_GDRIVE):
        return
    update_settings({"cloud_provider": provider_id})


def _token_file_for(provider_id: Optional[str] = None) -> str:
    """Файл токена провайдера: у Google Drive — gdrive_token.json,
    у Яндекс Диска (и по умолчанию для активного провайдера) — yd_token.json.
    provider_id=None — активный провайдер из настроек."""
    pid = provider_id or get_cloud_provider_id()
    return GDRIVE_TOKEN_FILE if pid == PROVIDER_GDRIVE else TOKEN_FILE


def _sync_file_for(provider_id: Optional[str] = None) -> str:
    """Файл состояния синхронизации провайдера (шаг 3.4a): у Google Drive —
    notes_sync_gdrive.json, у Яндекс Диска (и по умолчанию для активного
    провайдера) — notes_sync.json (100% обратная совместимость).
    provider_id=None — активный провайдер из настроек."""
    pid = provider_id or get_cloud_provider_id()
    return GDRIVE_SYNC_FILE if pid == PROVIDER_GDRIVE else SYNC_FILE


def switch_cloud_provider(new_provider: str) -> bool:
    """Переключает облачного провайдера. Возвращает False, если значение
    недопустимо или провайдер уже активен; иначе сохраняет выбор.
    Шаг 3.4a: файлы состояния синхронизации больше не удаляются — каждый
    провайдер хранит свой бейзлайн (notes_sync.json / notes_sync_gdrive.json)
    и при возврате на старый провайдер трёхстороннее слияние работает корректно.
    notes_data.json и файлы токенов не трогаются."""
    if new_provider not in (PROVIDER_YANDEX, PROVIDER_GDRIVE):
        return False
    if new_provider == get_cloud_provider_id():
        return False
    set_cloud_provider_id(new_provider)
    return True


# ---------- данные: кольцо копий, снимки, атомарная запись ----------

def rotate_data_backups() -> None:
    """Сдвигает кольцо резервных копий перед перезаписью основного файла:
    bak (свежая) ← bak2 ← bak3 ← текущий файл."""
    if not os.path.exists(DATA_FILE):
        return
    bak1, bak2, bak3 = BACKUP_FILES
    try:
        if os.path.exists(bak2):
            os.replace(bak2, bak3)
        if os.path.exists(bak1):
            os.replace(bak1, bak2)
        shutil.copy2(DATA_FILE, bak1)
    except OSError:
        pass  # резерв не критичен — не мешаем основной работе


def daily_snapshot() -> None:
    """Суточный снимок базы (v46): первая запись за день копирует ещё не
    перезаписанный notes_data.json в snapshots/notes_ГГГГ-ММ-ДД.json —
    точка отката на вчерашний день (кольцо .bak слишком короткое: три
    правки уже затирают его). Хранятся последние SNAPSHOT_KEEP снимков.
    Самое первое создание базы снимок не фиксирует — нечего сохранять.
    Ошибка снимка работу не блокирует."""
    try:
        if os.path.exists(DATA_FILE):
            snap = os.path.join(SNAPSHOT_DIR,
                                f"notes_{time.strftime('%Y-%m-%d')}.json")
            if not os.path.exists(snap):
                os.makedirs(SNAPSHOT_DIR, exist_ok=True)
                shutil.copy2(DATA_FILE, snap)
        # подрезка старых снимков выполняется при каждом вызове, а не только
        # при создании нового — иначе накопившееся лишнее живёт до завтра
        try:
            names = os.listdir(SNAPSHOT_DIR)
        except OSError:
            names = []
        old = sorted(n for n in names
                     if re.fullmatch(r"notes_\d{4}-\d{2}-\d{2}\.json", n))
        for name in old[:-SNAPSHOT_KEEP]:
            try:
                os.remove(os.path.join(SNAPSHOT_DIR, name))
            except OSError:
                pass
    except OSError:
        pass


def write_data_file(data: Any) -> bool:
    """Атомарно записывает notes_data.json: сначала во временный файл,
    затем мгновенная замена. Перед записью сдвигаются резервные копии.
    flush/fsync — внутри блока записи (hotfix v45: раньше были после закрытия
    файла, и каждая запись падала). Если на диске уже ровно это содержимое —
    запись пропускается (кольцо копий не разбавляется дублями).
    Возвращает True при успехе."""
    ensure_data_dir()
    tmp = f"{DATA_FILE}.{os.getpid()}.tmp"  # PID в имени — процессы не пересекаются
    try:
        try:
            new_text = json.dumps(data, ensure_ascii=False, indent=2)
        except (TypeError, ValueError):
            return False   # данные несериализуемы — писать нечего
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                if f.read() == new_text:
                    return True   # на диске уже ровно это
        except (OSError, ValueError):
            pass
        daily_snapshot()  # v46: снимок ДО сдвига копий — фиксирует вчерашнее состояние
        rotate_data_backups()
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(new_text)
            f.flush()
            os.fsync(f.fileno())  # данные дойдут до диска даже при пропадании питания
        os.replace(tmp, DATA_FILE)
        return True
    except (OSError, TypeError, ValueError):
        try:
            os.remove(tmp)
        except OSError:
            pass   # временный файл не остаётся мусором
        return False


# ---------- данные: чтение, восстановление из копий, валидация ----------

def _parse_data_text(raw: str) -> Optional[List[Any]]:
    """Разбирает текст JSON (со слоями сериализации) в список или None."""
    obj = raw
    for _ in range(3):
        try:
            obj = json.loads(obj)
        except (json.JSONDecodeError, ValueError):
            return None
        if not isinstance(obj, str):
            break
    return obj if isinstance(obj, list) else None


def load_data_raw() -> List[Dict[str, Any]]:
    """Читает notes_data.json; если JSON сериализован слоями — распаковывает.
    Если основной файл не читается или повреждён — пробует резервные копии
    от свежей к старой; если ни один не подошёл, возвращает пустой список."""
    for path in [DATA_FILE] + BACKUP_FILES:
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = f.read()
        except (FileNotFoundError, OSError, ValueError):
            continue
        parsed = _parse_data_text(raw)
        if parsed is not None:
            return parsed
    return []


def validate_data(data: Any) -> List[Dict[str, Any]]:
    """Оставляет только корректные разделы и заметки — защита от битых файлов."""
    if not isinstance(data, list):
        return []
    sections, seen = [], set()
    for s in data:
        if not isinstance(s, dict):
            continue
        name = s.get("name")
        if not isinstance(name, str) or not name.strip() or name in seen:
            continue
        notes = []
        raw_notes = s.get("notes")
        if isinstance(raw_notes, list):
            for n in raw_notes:
                if isinstance(n, dict) and isinstance(n.get("title"), str):
                    text = n.get("text")
                    entry = {"title": n["title"],
                             "text": text if isinstance(text, str) else ""}
                    if isinstance(n.get("modified"), (int, float)):
                        entry["modified"] = float(n["modified"])
                    sessions = n.get("edit_sessions")
                    if isinstance(sessions, list):
                        sessions = [float(t) for t in sessions
                                    if isinstance(t, (int, float))]
                        if sessions:
                            entry["edit_sessions"] = sessions
                    notes.append(entry)
        entry = {"name": name, "notes": notes}
        if isinstance(s.get("modified"), (int, float)):
            entry["modified"] = float(s["modified"])
        seen.add(name)
        sections.append(entry)
    return sections


def fill_missing_modified(data: List[Dict[str, Any]],
                          default_ts: float) -> List[Dict[str, Any]]:
    """Проставляет дату изменения тем, у кого её нет (старые файлы данных):
    заметкам и разделам — дату файла данных как приближение."""
    for s in data:
        if not isinstance(s.get("modified"), (int, float)):
            s["modified"] = default_ts
        for n in s["notes"]:
            if not isinstance(n.get("modified"), (int, float)):
                n["modified"] = default_ts
    return data


# ---------- структура базы: помощники (используются и слиянием) ----------

def _iter_sections(data: Any) -> List[Dict[str, Any]]:
    """Список словарей-разделов из базы (данные — список разделов)."""
    if not isinstance(data, list):
        return []
    return [s for s in data
            if isinstance(s, dict) and isinstance(s.get("notes"), list)]


def _notes_index(data: Any) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Индекс заметок базы по ключу (раздел, заголовок)."""
    m = {}
    for s in _iter_sections(data):
        for n in s.get("notes", []):
            if isinstance(n, dict) and isinstance(n.get("title"), str):
                m[(s.get("name", ""), n["title"])] = n
    return m


def _base_key(key: Tuple[str, str]) -> str:
    """Ключ заметки в снимке базовой линии: раздел и заголовок через
    разделитель \x1f (в JSON ключи — строки)."""
    return key[0] + "\x1f" + key[1]


def _baseline_snapshot(data: Any) -> Dict[str, List[Any]]:
    """Снимок заметок для базовой линии (v50): {ключ: [текст, дата]} —
    состояние на момент последней успешной синхронизации. С ним сравниваются
    обе стороны, чтобы честно увидеть «изменено и там, и там»."""
    snap = {}
    for s in _iter_sections(data):
        for n in s.get("notes", []):
            if isinstance(n, dict) and isinstance(n.get("title"), str):
                snap[_base_key((s.get("name", ""), n["title"]))] = [
                    n.get("text") or "", n.get("modified") or 0.0]
    return snap


# ---------- состояние синхронизации: notes_sync.json / notes_sync_gdrive.json ----------

def load_sync_info(provider_id: Optional[str] = None) -> Dict[str, Any]:
    """Читает файл состояния синхронизации провайдера (_sync_file_for;
    None — активный провайдер); при любой проблеме — пустой словарь."""
    try:
        with open(_sync_file_for(provider_id), "r", encoding="utf-8") as f:
            info = json.load(f)
        return info if isinstance(info, dict) else {}
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}


def save_sync_info(info: Dict[str, Any],
                   data: Optional[List[Dict[str, Any]]] = None,
                   provider_id: Optional[str] = None) -> None:
    """Сохранить состояние синхронизации (файл — _sync_file_for(provider_id)).
    С данными (v50) — обновить снимок заметок (базовую линию) из переданной
    базы. v55: вместе со снимком сохраняется список имён ВСЕХ разделов
    (включая пустые) — по ключам заметок пустые разделы не видны, и без этого
    списка их удаление на другой машине невозможно отследить."""
    ensure_data_dir()
    sync_file = _sync_file_for(provider_id)
    if data is not None:
        info = dict(info)
        info["notes_baseline"] = _baseline_snapshot(data)
        info["sections_baseline"] = [s.get("name", "")
                                     for s in _iter_sections(data)
                                     if s.get("name")]
    tmp_path = f"{sync_file}.{os.getpid()}.tmp"  # PID в имени — процессы не пересекаются
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())  # данные дойдут до диска до замены
        os.replace(tmp_path, sync_file)  # атомарная замена целевого файла
    except OSError:
        try:
            os.remove(tmp_path)
        except OSError:
            pass   # временный файл не остаётся мусором


# ---------- Windows DPAPI: шифрование локальных секретов (v57, шаг 2) ----------
# Токен Яндекс Диска хранится на диске зашифрованным через DPAPI
# (привязка к пользователю Windows). Формат файла: "DPAPI1:" + base64.
# Старые открытые токены v56 мигрируются автоматически при первом чтении.

_DPAPI_PREFIX = "DPAPI1:"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1  # не показывать UI и не кэшировать в памяти

if os.name == "nt":
    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_byte))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # argtypes/restype ОБЯЗАТЕЛЬНЫ для 64-битного Python: без явных типов
    # ctypes считает возвращаемые указатели 32-битными числами и обрезает
    # адреса (крахи/порча памяти при работе с HLOCAL и DATA_BLOB).
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p,
        ctypes.POINTER(_DATA_BLOB), wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p,
        ctypes.POINTER(_DATA_BLOB), wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _make_blob(data: bytes) -> "_DATA_BLOB":
        """DATA_BLOB из байтов Python; буфер удерживается ссылкой в вызывающем
        коде до конца обращения к crypt32."""
        buf = ctypes.create_string_buffer(data, len(data))
        return _DATA_BLOB(len(data),
                          ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))


def dpapi_protect(plaintext: str) -> str:
    """Шифрует строку через CryptProtectData (Windows); вне Windows
    возвращает строку как есть. При сбое — OSError('CryptProtectData failed')."""
    if os.name != "nt":
        return plaintext
    in_blob = _make_blob(plaintext.encode("utf-8"))
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(in_blob), None, None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob))
    if not ok:
        raise OSError("CryptProtectData failed")
    try:
        cipher = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)  # память выделял crypt32 — освобождаем
    return _DPAPI_PREFIX + base64.b64encode(cipher).decode("ascii")


def dpapi_unprotect(stored: str) -> str:
    """Расшифровывает строку формата 'DPAPI1:' + base64; при любой проблеме
    (не тот префикс, не Windows, битый base64, сбой crypt32) возвращает ''."""
    if not isinstance(stored, str) or not stored.startswith(_DPAPI_PREFIX):
        return stored if isinstance(stored, str) else ""
    if os.name != "nt":
        return ""
    try:
        cipher = base64.b64decode(stored[len(_DPAPI_PREFIX):])
    except (ValueError, binascii.Error):
        return ""
    in_blob = _make_blob(cipher)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob))
    if not ok:
        return ""
    try:
        plain = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)
    try:
        return plain.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return ""


# ---------- токен Яндекс Диска: yd_token.json ----------

def read_token(provider_id: Optional[str] = None) -> Optional[str]:
    """Читает OAuth-токен провайдера (None — активный); если файла нет или
    он пуст — None.

    Содержимое с префиксом 'DPAPI1:' расшифровывается (пустая расшифровка —
    None). Старый открытый токен v56 (без префикса) автоматически мигрируется
    в шифртекст и возвращается как есть."""
    path = _token_file_for(provider_id)
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read().strip()
    except (FileNotFoundError, OSError):
        return None
    if not raw:
        return None
    if raw.startswith(_DPAPI_PREFIX):
        token = dpapi_unprotect(raw)
        return token if token else None
    # открытый токен v56: молча переходим на шифрованный формат
    save_token(raw, provider_id)
    return raw


def save_token(token: str, provider_id: Optional[str] = None) -> Optional[str]:
    """Записывает OAuth-токен провайдера (None — активный): на Windows —
    шифрованным через DPAPI, атомарно (временный файл + flush/fsync +
    os.replace). При успехе возвращает None; при ошибке — текст OSError
    (интерфейс показывает его пользователю)."""
    ensure_data_dir()
    path = _token_file_for(provider_id)
    tmp_path = f"{path}.{os.getpid()}.tmp"  # PID в имени — процессы не пересекаются
    try:
        encrypted = dpapi_protect(token.strip())
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(encrypted)
            f.flush()
            os.fsync(f.fileno())  # данные дойдут до диска до замены
        os.replace(tmp_path, path)  # атомарная замена целевого файла
        return None
    except OSError as e:
        try:
            os.remove(tmp_path)
        except OSError:
            pass   # временный файл не остаётся мусором
        return str(e)


# ---------- мастер-пароль E2E: e2e_key.json (шаг 4.1) ----------
# Пароль шифруется тем же DPAPI, что и токены облака; запись атомарная
# (временный файл + flush/fsync + os.replace) — как у save_token.

def save_e2e_password(password: str) -> Optional[str]:
    """Записывает мастер-пароль E2E: шифрует через DPAPI и атомарно кладёт
    в E2E_KEY_FILE. При успехе возвращает None; при ошибке — текст OSError
    (интерфейс показывает его пользователю)."""
    ensure_data_dir()
    tmp_path = f"{E2E_KEY_FILE}.{os.getpid()}.tmp"  # PID в имени — процессы не пересекаются
    try:
        encrypted = dpapi_protect(password)
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(encrypted)
            f.flush()
            os.fsync(f.fileno())  # данные дойдут до диска до замены
        os.replace(tmp_path, E2E_KEY_FILE)  # атомарная замена целевого файла
        return None
    except OSError as e:
        try:
            os.remove(tmp_path)
        except OSError:
            pass   # временный файл не остаётся мусором
        return str(e)


def read_e2e_password() -> Optional[str]:
    """Читает мастер-пароль E2E из E2E_KEY_FILE; если файла нет, он пуст или
    расшифровка DPAPI не удалась — None."""
    try:
        with open(E2E_KEY_FILE, "r", encoding="utf-8") as f:
            raw = f.read().strip()
    except (FileNotFoundError, OSError):
        return None
    if not raw:
        return None
    password = dpapi_unprotect(raw)
    return password if password else None


def remove_e2e_password() -> None:
    """Безопасно удаляет E2E_KEY_FILE (отключение E2E); отсутствие файла —
    не ошибка."""
    try:
        os.remove(E2E_KEY_FILE)
    except OSError:
        pass


# ---------- флаг E2E в настройках: app_settings.json (шаг 4.1) ----------

def is_e2e_enabled() -> bool:
    """Включено ли E2E-шифрование (ключ «e2e_enabled» в app_settings.json;
    по умолчанию выключено)."""
    return bool(load_settings().get("e2e_enabled", False))


def set_e2e_enabled(enabled: bool) -> None:
    """Сохраняет флаг E2E-шифрования в настройки точечным обновлением."""
    update_settings({"e2e_enabled": bool(enabled)})


def remove_credentials(provider_id: Optional[str] = None) -> None:
    """Удаляет токен и состояние синхронизации провайдера (отключение Диска);
    отсутствие файлов не ошибка. provider_id=None — активный провайдер из
    настроек (шаг 3.4a: файлы выбираются по провайдеру — _token_file_for и
    _sync_file_for)."""
    for path in (_token_file_for(provider_id), _sync_file_for(provider_id)):
        try:
            os.remove(path)
        except OSError:
            pass