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

import json
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

from config import (
    DATA_FILE, OLD_DATA_FILE, TOKEN_FILE, SYNC_FILE, SETTINGS_FILE,
    BACKUP_FILES, SNAPSHOT_DIR, SNAPSHOT_KEEP,
)

# Кольцо резервных копий данных — BACKUP_FILES в config.py.


# ---------- миграция старых файлов ----------

def migrate_old_file() -> None:
    """Переименовывает старый файл данных в новое имя, если новый ещё не создан."""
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


# ---------- состояние синхронизации: notes_sync.json ----------

def load_sync_info() -> Dict[str, Any]:
    """Читает notes_sync.json; при любой проблеме — пустой словарь."""
    try:
        with open(SYNC_FILE, "r", encoding="utf-8") as f:
            info = json.load(f)
        return info if isinstance(info, dict) else {}
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}


def save_sync_info(info: Dict[str, Any],
                   data: Optional[List[Dict[str, Any]]] = None) -> None:
    """Сохранить состояние синхронизации. С данными (v50) — обновить снимок
    заметок (базовую линию) из переданной базы.
    v55: вместе со снимком сохраняется список имён ВСЕХ разделов (включая
    пустые) — по ключам заметок пустые разделы не видны, и без этого списка
    их удаление на другой машине невозможно отследить."""
    if data is not None:
        info = dict(info)
        info["notes_baseline"] = _baseline_snapshot(data)
        info["sections_baseline"] = [s.get("name", "")
                                     for s in _iter_sections(data)
                                     if s.get("name")]
    tmp_path = f"{SYNC_FILE}.{os.getpid()}.tmp"  # PID в имени — процессы не пересекаются
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())  # данные дойдут до диска до замены
        os.replace(tmp_path, SYNC_FILE)  # атомарная замена целевого файла
    except OSError:
        try:
            os.remove(tmp_path)
        except OSError:
            pass   # временный файл не остаётся мусором


# ---------- токен Яндекс Диска: yd_token.json ----------

def read_token() -> Optional[str]:
    """Читает OAuth-токен; если файла нет или он пуст — None."""
    try:
        with open(TOKEN_FILE, "r", encoding="utf-8") as f:
            token = f.read().strip()
        return token if token else None
    except (FileNotFoundError, OSError):
        return None


def save_token(token: str) -> Optional[str]:
    """Записывает OAuth-токен. При успехе возвращает None; при ошибке —
    текст OSError (интерфейс показывает его пользователю)."""
    try:
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(token)
        return None
    except OSError as e:
        return str(e)


def remove_credentials() -> None:
    """Удаляет токен и состояние синхронизации (отключение Диска);
    отсутствие файлов не ошибка."""
    for path in (TOKEN_FILE, SYNC_FILE):
        try:
            os.remove(path)
        except OSError:
            pass