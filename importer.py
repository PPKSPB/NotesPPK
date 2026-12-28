# -*- coding: utf-8 -*-
"""Импорт заметок из Evernote и простых файлов (v60, уровень L2).

Модуль читает три формата и приводит их к структуре заметок NotesPPK:
  • Evernote .enex (XML/ENML) — потоковый разбор <en-export> -> <note>
    через xml.etree.ElementTree; ENML-текст конвертируется в обычный
    текст классом ENMLToTextParser (html.parser): абзацы, списки,
    чекбоксы <en-todo>, вложения <en-media>, HTML-сущности;
  • .txt и .md — UTF-8 с fallback на cp1251.

Строка импорта — словарь:
    {"title": str, "text": str, "created_at": str, "updated_at": str,
     "source_section": str}
created_at / updated_at — локальный формат «%d.%m.%Y %H:%M» (даты .enex
хранятся в UTC-формате YYYYMMDDTHHMMSSZ; при отсутствии — текущее время).

Уровень графа зависимостей: L2. Импорт tkinter ЗАПРЕЩЁН: модуль должен
покрываться CLI-тестами без GUI.
"""

import base64
import binascii
import hashlib
import io
import re
import time
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree as ET

# Формат дат в .enex (UTC) и локальный формат дат NotesPPK
_ENEX_DATE_FMT = "%Y%m%dT%H%M%SZ"
_LOCAL_DATE_FMT = "%d.%m.%Y %H:%M"

# нумерованный маркер пункта списка «N. » — для схлопывания пустых строк
_LIST_NUM_RE = re.compile(r"^\d+\.\s")


# ---------- утилиты ----------

def _local_date(dt_str: Optional[str]) -> str:
    """Переводит дату Evernote (YYYYMMDDTHHMMSSZ, UTC) в локальный формат
    NotesPPK «%d.%m.%Y %H:%M». При отсутствии или сбое — текущее время."""
    if dt_str:
        try:
            ts = time.mktime(time.strptime(dt_str.strip(), _ENEX_DATE_FMT))
            return time.strftime(_LOCAL_DATE_FMT, time.localtime(ts))
        except (ValueError, OverflowError):
            pass
    return time.strftime(_LOCAL_DATE_FMT, time.localtime())


def _clean_xml_text(text: str) -> str:
    """Убирает символы, запрещённые в XML 1.0 (управляющие и суррогаты):
    в экспортах Evernote встречаются обрывки бинарных вставок, из-за
    которых ElementTree падает на всём файле."""
    if not text:
        return ""
    return "".join(ch for ch in text
                   if ch == "\t" or ch == "\n" or ch == "\r"
                   or ord(ch) >= 0x20)


def _read_text_file(filepath: str) -> str:
    """Читает текстовый файл: UTF-8 (включая BOM), иначе cp1251."""
    raw = Path(filepath).read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    # последний резерв — utf-8 с заменой битых байков
    return raw.decode("utf-8", errors="replace")


# ---------- конвертер ENML -> текст ----------

class ENMLToTextParser(HTMLParser):
    """Конвертирует ENML-текст заметки Evernote в обычный текст.

    Правила переносов: <p>, <div>, <h1>–<h6>, <tr> завершают абзац
    (между абзацами ровно одна пустая строка); <br> — перенос строки;
    <ul><li> — «• текст», <ol><li> — «1. текст» (нумерация внутри списка);
    <en-todo checked="true"/> — «[x] », <en-todo/> — «[ ] »;
    <en-media ...> — «[Вложение: <имя файла>]» (имя подставляется
    снаружи через set_media_names по MD5-хэшу, иначе — «[Вложение: <type>]»);
    <a href="...">текст</a> — «текст (адрес)», если текст отличается от
    адреса, иначе просто адрес; ссылки javascript: и пустые href
    в текст не попадают;
    HTML-сущности (&nbsp;, &quot; и др.) декодируются в handle_data
    (convert_charrefs внутри CDATA не срабатывает), лишние пробелы
    внутри строк схлопываются.
    """

    # теги, после закрытия которых нужен перевод абзаца
    _BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._out: List[str] = []          # строки готового текста
        self._line: List[str] = []         # текущая строка
        self._need_break = False           # требуется пустая строка до вывода
        self._stack: List[str] = []        # стек открытых тегов
        self._ol_counters: List[int] = []  # номера пунктов по каждому <ol>
        self._media_names: Dict[str, str] = {}  # hash -> имя файла
        # стек открытых <a>: href и накопленный текст каждой ссылки
        # (текст копим отдельно, т.к. в _line он уже перемешан с другим)
        self._link_hrefs: List[str] = []
        self._link_texts: List[List[str]] = []

    # -- сервисные --

    def set_media_names(self, mapping: Dict[str, str]) -> None:
        """Задаёт соответствие hash вложения -> имя файла (для <en-media>)."""
        self._media_names = mapping

    def _flush_line(self) -> None:
        """Завершает текущую строку; пустые строки схлопываются.

        Разделители списков (• / «N. ») уже стоят в начале строки —
        перед ними пустая строка не нужна, иначе между пунктами
        списка получались бы лишние пустые абзацы.
        """
        text = "".join(self._line)
        self._line = []
        if not text.strip():
            # пустая строка допустима только как одна пустая между абзацами
            if self._out and self._out[-1] != "":
                self._out.append("")
            return
        stripped = text.lstrip()
        is_list_item = stripped.startswith("• ") or bool(
            _LIST_NUM_RE.match(stripped))
        if self._need_break and self._out and not is_list_item:
            if self._out[-1] != "":
                self._out.append("")
        self._need_break = False
        # strip(), а не rstrip(): &nbsp; в начале абзаца Evernote не должен
        # оставлять лишний пробел перед текстом
        self._out.append(text.strip())

    def _unescape_entities(self, text: str) -> str:
        """Декодирует HTML-сущности (&nbsp;, &quot;, &amp; и др.).

        convert_charrefs HTMLParser не срабатывает внутри CDATA-секций
        (именно так ENML лежит в .enex), поэтому сущности декодируем
        сами; неизвестные сущности остаются как есть."""
        if "&" not in text:
            return text
        return unescape(text)

    # -- обработчики HTMLParser --

    def handle_starttag(self, tag: str, attrs):
        tag = tag.lower()
        self._stack.append(tag)
        adict = dict(attrs)
        if tag == "br":
            self._out.append("".join(self._line).rstrip())
            self._line = []
            self._need_break = False  # <br> — перенос внутри абзаца
            return
        if tag == "li":
            # список-родитель ищем в стеке СНАРУЖУ самого <li>: на Python
            # 3.15 вызывающий код получает <li> уже в self._stack, а на
            # 3.8–3.12 — ещё нет; единый срез [:-1] даёт одинаковый
            # результат на всех версиях
            parent = next((t for t in reversed(self._stack[:-1])
                           if t in ("ul", "ol")), "")
            # завершаем предыдущую строку ПЕРЕД вставкой маркера:
            # иначе маркер оказывался в хвосте уже завершённой строки.
            # Пустой буфер не сбрасываем — иначе между пунктами списка
            # появились бы лишние пустые строки
            if self._line:
                self._flush_line()
            self._need_break = False  # пункты списков идут подряд
            if parent == "ol" and self._ol_counters:
                # номер пункта — счётчик конкретного списка, а не глубина
                self._ol_counters[-1] += 1
                self._line.append(f"{self._ol_counters[-1]}. ")
            else:
                self._line.append("• ")
            return
        if tag == "ol":
            self._ol_counters.append(0)
            return
        if tag == "en-todo":
            checked = (adict.get("checked") or "").lower() == "true"
            self._line.append("[x] " if checked else "[ ] ")
            return
        if tag == "a":
            # решение о показе адреса принимаем в handle_endtag("a")
            self._link_hrefs.append(adict.get("href") or "")
            self._link_texts.append([])
            return
        if tag == "en-media":
            h = (adict.get("hash") or "").lower()
            name = self._media_names.get(h, "")
            label = name or adict.get("type") or "file"
            self._line.append(f"[Вложение: {label}]")
            return

    def handle_startendtag(self, tag: str, attrs):
        # одиночные теги (<en-todo/>, <br/>): на Python 3.13+ этот хук
        # не вызывается (браузерный fallback ведёт в handle_starttag),
        # но для 3.8–3.12 он основной путь — обрабатываем оба варианта
        if tag.lower() in ("en-todo", "br"):
            self.handle_starttag(tag, attrs)
            return
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if tag in self._stack:
            # закрыть все теги до matching (защита от пропущенных </tag>)
            while self._stack and self._stack.pop() != tag:
                pass
        if tag == "a":
            href = self._link_hrefs.pop() if self._link_hrefs else ""
            text = " ".join(self._link_texts.pop() if self._link_texts else [])
            self._append_link_text(href, text)
        elif tag == "ol" and self._ol_counters:
            self._ol_counters.pop()
        elif tag == "li":
            if self._line:
                self._flush_line()
            self._need_break = False  # пункты идут подряд без пустых строк
        elif tag in self._BLOCK_TAGS:
            self._flush_line()
            self._need_break = True

    def handle_data(self, data: str):
        # сущности декодируем сами: convert_charrefs HTMLParser не
        # срабатывает внутри CDATA-секций, а ENML всегда лежит в CDATA;
        # HTMLParser не различает текстовые ноды по типу parents, но
        # после тега <content> парсер находится внутри CDATA-обёртки —
        # проверяем по стеку: en-note ещё открыт => текст из CDATA
        text = self._unescape_entities(data)
        # переносы строк внутри исходного ENML — служебные, отбрасываем;
        # остальные пробелы схлопываются (пробелы внутри слов сохраняются)
        parts = text.split()
        if not parts:
            return
        if self._line and not self._line[-1].endswith(" "):
            self._line.append(" ")
        self._line.append(" ".join(parts))
        # текст внутри <a> копим отдельно — он нужен в handle_endtag("a")
        if self._link_texts:
            self._link_texts[-1].append(" ".join(parts))

    def _append_link_text(self, href: str, text: str) -> None:
        """Дописывает адрес ссылки в конец накопленного текста.

        Ссылки javascript: и пустые href пропускаем. Если текст ссылки
        совпадает с адресом (без учёта завершающего '/'), адрес уже есть
        в тексте — ничего не добавляем; если текст пуст, вставляем сам
        адрес; иначе показываем «текст (адрес)»."""
        href = href.strip()
        if not href or href.lower().startswith("javascript:"):
            return
        body = text.strip()
        if not body:
            piece = href
        elif body != href.rstrip("/"):
            piece = f"({href})"
        else:
            # текст ссылки уже равен адресу — ничего не добавляем
            return
        if self._line and not self._line[-1].endswith(" "):
            self._line.append(" ")
        self._line.append(piece)

    def get_text(self) -> str:
        """Финальный текст: хвостовые пустые строки убраны."""
        self._flush_line()
        while self._out and self._out[-1] == "":
            self._out.pop()
        return "\n".join(self._out)


def enml_to_text(enml: str, media_names: Optional[Dict[str, str]] = None) -> str:
    """Конвертирует ENML в текст; media_names — hash -> имя файла."""
    parser = ENMLToTextParser()
    if media_names:
        parser.set_media_names(media_names)
    try:
        parser.feed(enml)
        parser.close()
    except Exception:
        # битый ENML не должен ронять импорт: возвращаем что успели
        pass
    return parser.get_text()


# ---------- разбор .enex ----------

def _collect_resources(note_el) -> Dict[str, str]:
    """Собирает вложения <resource> заметки: MD5 (по декодированным байтам
    <data encoding="base64">) -> <file-name> из <resource-attributes>.
    При ошибке base64 или отсутствии данных вложение пропускается."""
    by_md5: Dict[str, str] = {}
    for res in note_el.iter("resource"):
        fname_el = res.find("resource-attributes/file-name")
        fname = (fname_el.text or "").strip() if fname_el is not None else ""
        data_el = res.find("data")
        if not fname or data_el is None or not data_el.text:
            continue
        enc = (data_el.get("encoding") or "").lower()
        if enc != "base64":
            continue
        try:
            digest = hashlib.md5(base64.b64decode(data_el.text)).hexdigest()
        except (binascii.Error, ValueError):
            continue
        by_md5.setdefault(digest, fname)
    return by_md5


def parse_enex(filepath: str, include_tags: bool = True) -> List[Dict[str, Any]]:
    """Разбирает файл .enex в список словарей заметок NotesPPK."""
    raw = _sanitize_enex(_read_text_file(filepath))
    source_section = Path(filepath).stem
    notes: List[Dict[str, Any]] = []
    # потоковый разбор: большие экспорты Evernote не грузятся целиком в DOM
    for _event, el in ET.iterparse(io.StringIO(raw), events=("end",)):
        if el.tag != "note":
            continue
        title_el = el.find("title")
        title = (title_el.text or "").strip() if title_el is not None else ""
        if not title:
            title = "Без названия"
        content_el = el.find("content")
        enml = (content_el.text or "") if content_el is not None else ""
        text = enml_to_text(enml, media_names=_collect_resources(el))
        if include_tags:
            tags = [(t.text or "").strip() for t in el.iter("tag")]
            tags = [t for t in tags if t]
            if tags:
                text = "Теги: " + " ".join(f"#{t}" for t in tags) \
                    + ("\n\n" + text if text else "")
        created_el = el.find("created")
        updated_el = el.find("updated")
        notes.append({
            "title": title,
            "text": text,
            "created_at": _local_date(created_el.text if created_el is not None
                                      else None),
            "updated_at": _local_date(updated_el.text if updated_el is not None
                                      else None),
            "source_section": source_section,
        })
        el.clear()  # освободить память на больших экспортах
    return notes


def _sanitize_enex(raw: str) -> str:
    """Чистит .enex от некорректных XML-символов перед разбором."""
    return _clean_xml_text(raw)


# ---------- разбор .txt / .md ----------

def parse_plain_file(filepath: str) -> List[Dict[str, Any]]:
    """Разбирает .txt/.md: заголовок — имя файла без расширения; для .md
    первая строка «# …» становится заголовком, а не телом заметки."""
    path = Path(filepath)
    text = _read_text_file(filepath)
    title = path.stem
    if path.suffix.lower() == ".md":
        lines = text.splitlines()
        if lines and lines[0].startswith("# "):
            first = lines[0][2:].strip()
            if first:
                title = first
            text = "\n".join(lines[1:]).lstrip("\n")
    stamp = time.strftime(_LOCAL_DATE_FMT,
                          time.localtime(path.stat().st_mtime))
    return [{
        "title": title,
        "text": text.strip("\n"),
        "created_at": stamp,
        "updated_at": stamp,
        "source_section": path.stem,
    }]


# ---------- публичная точка входа ----------

def parse_import_file(filepath: str,
                      include_tags: bool = True) -> List[Dict[str, Any]]:
    """Разбирает один файл импорта (.enex / .txt / .md) в список заметок.

    Неизвестное расширение или ошибка чтения — пустой список (batch-
    операция: один битый файл не должен срывать остальные).
    """
    ext = Path(filepath).suffix.lower()
    try:
        if ext == ".enex":
            return parse_enex(filepath, include_tags=include_tags)
        if ext in (".txt", ".md"):
            return parse_plain_file(filepath)
    except (OSError, ET.ParseError, ValueError):
        return []
    return []


# ---------- слияние в структуру NotesPPK ----------

def _unique_title(taken: set, title: str) -> str:
    """Разрешает конфликт заголовков суффиксами « (2)», « (3)», ...
    Пара (section, title) остаётся уникальной внутри раздела."""
    if title not in taken:
        return title
    n = 2
    while f"{title} ({n})" in taken:
        n += 1
    return f"{title} ({n})"


def merge_imported_notes(sections_data: List[Dict[str, Any]],
                         imported_notes: List[Dict[str, Any]],
                         target_mode: str,
                         custom_section: str = "") -> Dict[str, Any]:
    """Добавляет импортированные заметки в структуру данных NotesPPK.

    sections_data — текущая база [{"name", "notes": [...], ...}, ...];
    функция мутирует её и возвращает статистику
    {"added": int, "sections_created": [str, ...]}.

    target_mode:
      "current"   — в текущий раздел (имя передано в custom_section);
                    если раздела нет — создаётся с этим именем;
      "file_name" — раздел = source_section заметки (создаётся при
                    необходимости);
      "custom"    — раздел = custom_section (создаётся при необходимости).
    """
    added = 0
    created: List[str] = []
    now = time.time()

    def _section(name: str) -> Optional[Dict[str, Any]]:
        return next((s for s in sections_data if s.get("name") == name), None)

    def _ensure_section(name: str) -> Optional[Dict[str, Any]]:
        sec = _section(name)
        if sec is None:
            if not name or not name.strip():
                return None  # имя целиком из пробелов — раздел не создаём
            sec = {"name": name, "notes": [], "modified": now}
            sections_data.append(sec)
            created.append(name)
        return sec

    for note in imported_notes:
        if target_mode == "file_name":
            sec = _ensure_section(note.get("source_section") or "Импорт")
        else:  # "current" и "custom" — имя раздела из custom_section
            sec = _ensure_section(custom_section)
        if sec is None:
            continue
        taken = {n.get("title") for n in sec.get("notes", [])}
        title = _unique_title(taken, note.get("title") or "Без названия")
        # created_at/updated_at импорта в notes_data.json не хранятся —
        # в модель уходит modified-метка (unix-время), как у обычных заметок
        sec["notes"].append({
            "title": title,
            "text": note.get("text", ""),
            "modified": now,
        })
        sec["modified"] = now
        added += 1

    return {"added": added, "sections_created": created}