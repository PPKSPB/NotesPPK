# -*- coding: utf-8 -*-
"""Модульные автотесты ядра NotesPPK (tests/test_core_logic.py).

Строго stdlib + unittest: БЕЗ tkinter и без запуска GUI. Покрыты:
  • e2e_crypto.py — NPPK1 (Encrypt-then-MAC): roundtrip, кириллица,
    пустой payload, is_encrypted_blob, неверный пароль, подмена байта
    в шифротексте и в MAC-теге;
  • importer.py — разбор синтетического .enex (ENML: ссылки, списки,
    <en-todo>, теги, даты), .txt/.md в UTF-8 и cp1251, merge_imported_notes
    (авторазрешение имён и режимы выбора раздела);
  • storage.py — атомарная запись и восстановление из резервной копии,
    DPAPI, токены и мастер-пароль E2E, раздельные файлы провайдеров,
    switch_cloud_provider;
  • sync.py — plan_merge/_merge_apply (авто-слияние, конфликты правок,
    удаления), run_start_sync (первый запуск и baseline_choice),
    run_push (конфликт ETag, RemoteChanged, pushfail).

Изоляция (AGENTS.md, раздел 5): в setUp каждого теста DATA_DIR/BASE_DIR и
все производные пути подменяются на tempfile.TemporaryDirectory во всех
модулях проекта (config, storage, sync, importer); сеть полностью
блокируется (urllib.request.urlopen, socket.create_connection, webbrowser,
методы YandexDiskProvider/GoogleDriveProvider, gdrive_oauth). Реальные
пользовательские файлы не читаются и не изменяются.

Запуск: python tests/test_core_logic.py
Отчёт:  Test_Results/core_report.md
"""

import contextlib
import os
import socket
import sys
import tempfile
import time
import unittest
import urllib.request
from unittest import mock

# Каталог проекта — в начало sys.path, чтобы модули импортировались
# и при запуске из каталога tests, и при обнаружении unittest.
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import config          # noqa: E402
import storage         # noqa: E402
import sync            # noqa: E402
import importer        # noqa: E402
import e2e_crypto      # noqa: E402
import gdrive_oauth    # noqa: E402

REPORT_DIR = os.path.join(APP_DIR, "Test_Results")
REPORT_PATH = os.path.join(REPORT_DIR, "core_report.md")

# Состояние отчёта (наполняется прогоном, записывается в core_report.md)
CORE_REPORT = {
    "tests": {},        # имя теста -> (статус, сообщение, длительность, с)
    "started": None,
    "finished": None,
    "report_written": False,
}
def _deny_network(*args, **kwargs):
    """Заглушка, запрещающая сеть: любое сетевое обращение в тестах —
    ошибка (правило AGENTS.md о полной блокировке сети)."""
    raise AssertionError("Сетевой доступ заблокирован во время автотестов")


def _noop(*args, **kwargs):
    """Пустая заглушка для отключённых системных вызовов."""
    return None


def new_path_values(data_dir, base_dir):
    """Новые значения всех path-констант проекта для изолированного
    каталога (те же имена, что в config.py)."""
    data_file = os.path.join(data_dir, "notes_data.json")
    return {
        "BASE_DIR": base_dir,
        "_BASE_DIR": base_dir,
        "DATA_DIR": data_dir,
        "DATA_FILE": data_file,
        "OLD_DATA_FILE": os.path.join(data_dir, "заметки_data.json"),
        "TOKEN_FILE": os.path.join(data_dir, "yd_token.json"),
        "SYNC_FILE": os.path.join(data_dir, "notes_sync.json"),
        "SETTINGS_FILE": os.path.join(data_dir, "app_settings.json"),
        "BACKUP_FILES": [data_file + ".bak", data_file + ".bak2",
                         data_file + ".bak3"],
        "SNAPSHOT_DIR": os.path.join(data_dir, "snapshots"),
        "GDRIVE_TOKEN_FILE": os.path.join(data_dir, "gdrive_token.json"),
        "GDRIVE_SYNC_FILE": os.path.join(data_dir, "notes_sync_gdrive.json"),
        "E2E_KEY_FILE": os.path.join(data_dir, "e2e_key.json"),
        "IS_PORTABLE": False,
    }


# Модули проекта, в которых лежат (или могут лежать) константы путей.
_PATH_MODULES = (config, storage, sync, importer)
class IsolatedTestCase(unittest.TestCase):
    """Базовый класс: временный каталог данных + подмена путей во всех
    модулях + полная блокировка сети в каждом тесте."""

    def setUp(self):
        self._stack = contextlib.ExitStack()
        self.addCleanup(self._stack.close)
        self.tmp_dir = self._stack.enter_context(
            tempfile.TemporaryDirectory(prefix="notesppk_core_"))
        data_dir = os.path.join(self.tmp_dir, "data")
        base_dir = os.path.join(self.tmp_dir, "base")
        os.makedirs(data_dir, exist_ok=True)
        os.makedirs(base_dir, exist_ok=True)

        # 1) пути во всех загруженных модулях проекта
        values = new_path_values(data_dir, base_dir)
        for module in _PATH_MODULES:
            for name, value in values.items():
                if hasattr(module, name):
                    self._stack.enter_context(
                        mock.patch.object(module, name, value))

        # 2) полная блокировка сети
        self._stack.enter_context(
            mock.patch("urllib.request.urlopen", side_effect=_deny_network))
        self._stack.enter_context(
            mock.patch("socket.create_connection", side_effect=_deny_network))
        self._stack.enter_context(
            mock.patch("webbrowser.open", side_effect=_deny_network))
        for cls in (sync.YandexDiskProvider, sync.GoogleDriveProvider):
            for meth in ("net_ok", "get_meta", "download_bytes",
                         "upload_bytes", "delete_remote"):
                self._stack.enter_context(
                    mock.patch.object(cls, meth, side_effect=_deny_network))
        self._stack.enter_context(
            mock.patch.object(gdrive_oauth, "start_oauth_pkce_flow",
                              side_effect=_deny_network))
        self._stack.enter_context(
            mock.patch.object(gdrive_oauth, "get_valid_access_token",
                              side_effect=_deny_network))

        # 3) миграции storage не должны трогать реальные каталоги
        self._stack.enter_context(mock.patch.object(
            storage, "migrate_user_data_to_appdata", _noop))
        self._stack.enter_context(
            mock.patch.object(storage, "migrate_old_file", _noop))

        # страховка изоляции: все рабочие файлы — во временном каталоге
        for path in (storage.DATA_FILE, storage.SETTINGS_FILE,
                     storage.SYNC_FILE, storage.E2E_KEY_FILE):
            self.assertTrue(
                os.path.realpath(path).startswith(
                    os.path.realpath(self.tmp_dir)),
                "Путь вышел за пределы временного каталога: {}".format(path))

    # -- помощник --
    def write_file(self, name, content):
        """Создаёт файл в изолированном DATA_DIR (str или bytes) и
        возвращает его путь."""
        path = os.path.join(storage.DATA_DIR, name)
        if isinstance(content, bytes):
            with open(path, "wb") as f:
                f.write(content)
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        return path
# ======================================================================
#  1. e2e_crypto.py — шифрование NPPK1 (Encrypt-then-MAC)
# ======================================================================

class TestE2ECrypto(IsolatedTestCase):
    """Шифрование NPPK1: roundtrip, детект блока, отказ по паролю и MAC."""

    PASSWORD = "Мастер-пароль 123"  # фиктивный пароль теста

    def test_encrypt_decrypt_roundtrip_unicode_and_empty(self):
        """encrypt_bytes -> decrypt_bytes: кириллица и пустой payload."""
        payload = "Привет, NotesPPK! Ёжик и абзацы\nвторая строка".encode("utf-8")
        blob = e2e_crypto.encrypt_bytes(payload, self.PASSWORD)
        self.assertTrue(e2e_crypto.is_encrypted_blob(blob),
                        "Зашифрованный блок не распознан как NPPK1")
        self.assertEqual(e2e_crypto.decrypt_bytes(blob, self.PASSWORD), payload)
        # пустой payload: заголовок + MAC, расшифровка — пустые байты
        blob_empty = e2e_crypto.encrypt_bytes(b"", self.PASSWORD)
        self.assertEqual(blob_empty[:5], config.E2E_MAGIC)
        self.assertEqual(e2e_crypto.decrypt_bytes(blob_empty, self.PASSWORD), b"")
        # разные соль/nonce -> разные шифротексты одного и того же текста
        self.assertNotEqual(e2e_crypto.encrypt_bytes(payload, self.PASSWORD), blob)

    def test_is_encrypted_blob_true_false(self):
        """is_encrypted_blob: True на шифротексте, False на обычном JSON."""
        blob = e2e_crypto.encrypt_bytes("данные".encode("utf-8"), self.PASSWORD)
        self.assertTrue(e2e_crypto.is_encrypted_blob(blob))
        json_raw = '{"name": "Раздел"}'.encode("utf-8")
        self.assertFalse(e2e_crypto.is_encrypted_blob(json_raw))
        # обрезанный блок (меньше заголовка + MAC) — тоже не NPPK1
        self.assertFalse(e2e_crypto.is_encrypted_blob(blob[:20]))

    def test_empty_password_rejected(self):
        """encrypt_bytes с пустым паролем — ValueError."""
        with self.assertRaises(ValueError):
            e2e_crypto.encrypt_bytes(b"data", "")

    def test_wrong_password_raises_value_error(self):
        """Неверный пароль при расшифровке — ValueError."""
        blob = e2e_crypto.encrypt_bytes("секретные данные".encode("utf-8"),
                                        self.PASSWORD)
        with self.assertRaises(ValueError):
            e2e_crypto.decrypt_bytes(blob, "неверный пароль")

    def test_corrupted_ciphertext_or_mac_raises_value_error(self):
        """Подмена хотя бы 1 байта в середине шифротекста или в MAC-теге —
        ValueError (Encrypt-then-MAC детектирует любую модификацию)."""
        payload = b"A" * 200  # длинный payload: середина заведомо в ciphertext
        blob = e2e_crypto.encrypt_bytes(payload, self.PASSWORD)

        # подмена байта в середине шифротекста
        mid = e2e_crypto.HEADER_LEN + (len(blob) - e2e_crypto.HEADER_LEN
                                       - e2e_crypto.MAC_LEN) // 2
        corrupted = bytearray(blob)
        corrupted[mid] ^= 0xFF
        with self.assertRaises(ValueError):
            e2e_crypto.decrypt_bytes(bytes(corrupted), self.PASSWORD)

        # подмена байта в MAC-теге (последние 32 байта)
        corrupted_mac = bytearray(blob)
        corrupted_mac[-1] ^= 0xFF
        with self.assertRaises(ValueError):
            e2e_crypto.decrypt_bytes(bytes(corrupted_mac), self.PASSWORD)

        # контроль: неизменный блок расшифровывается штатно
        self.assertEqual(e2e_crypto.decrypt_bytes(blob, self.PASSWORD), payload)
# ======================================================================
#  2. importer.py — импорт Evernote и простых файлов
# ======================================================================

# Синтетический экспорт Evernote: ссылка, маркированный список, чекбоксы,
# теги и даты создания/обновления (UTC-формат .enex).
ENEX_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE en-export SYSTEM "http://xml.evernote.com/pub/evernote-export3.dtd">
<en-export>
<note>
<title>Моя заметка</title>
<content><![CDATA[<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE en-note SYSTEM "http://xml.evernote.com/pub/enml2.dtd">
<en-note><div>Ссылка: <a href="https://example.com">пример</a>.</div><ul><li>первый пункт</li><li>второй <a href="https://example.com">пункт</a></li></ul><div><en-todo checked="true"/>Готово</div><div><en-todo/>Не готово</div></en-note>]]></content>
<created>20240115T101500Z</created>
<updated>20240116T110000Z</updated>
<tag>работа</tag>
<tag>важное</tag>
</note>
</en-export>
"""


class TestImporter(IsolatedTestCase):
    """parse_enex / parse_plain_file / merge_imported_notes."""

    def test_parse_enex_full(self):
        """Разбор синтетического .enex: ENML-текст (ссылка, список,
        en-todo), теги и дата создания в локальном формате."""
        path = self.write_file("export_test.enex", ENEX_SAMPLE)
        notes = importer.parse_enex(path)
        self.assertEqual(len(notes), 1)
        note = notes[0]
        self.assertEqual(note["title"], "Моя заметка")
        # теги идут первой строкой
        self.assertTrue(note["text"].startswith("Теги: #работа #важное"),
                        "Теги не в начале текста: {!r}".format(note["text"]))
        # ссылка: текст + адрес в скобках
        self.assertIn("пример (https://example.com)", note["text"])
        # маркированный список
        self.assertIn("• первый пункт", note["text"])
        self.assertIn("• второй пункт", note["text"])
        # чекбоксы: отмеченный и пустой
        self.assertIn("[x] Готово", note["text"])
        self.assertIn("[ ] Не готово", note["text"])
        # даты .enex (UTC YYYYMMDDTHHMMSSZ) -> локальный формат %d.%m.%Y %H:%M
        self.assertEqual(note["created_at"], "15.01.2024 10:15")
        self.assertEqual(note["updated_at"], "16.01.2024 11:00")
        # раздел-источник — имя файла без расширения
        self.assertEqual(note["source_section"], "export_test")

    def test_parse_enex_without_tags(self):
        """include_tags=False: строка «Теги: …» не добавляется."""
        path = self.write_file("export_nt.enex", ENEX_SAMPLE)
        notes = importer.parse_enex(path, include_tags=False)
        self.assertFalse(notes[0]["text"].startswith("Теги:"))

    def test_parse_plain_file_utf8_and_cp1251(self):
        """.txt/.md в UTF-8 и cp1251: заголовок — имя файла (или первая
        строка «# …» для .md), текст читается без потерь."""
        # UTF-8
        path_utf8 = self.write_file("заметка.txt", "Первый файл\nвторая строка")
        note = importer.parse_plain_file(path_utf8)[0]
        self.assertEqual(note["title"], "заметка")
        self.assertIn("Первый файл", note["text"])
        self.assertIn("вторая строка", note["text"])
        self.assertEqual(note["source_section"], "заметка")

        # cp1251: байты не валидны как UTF-8 — срабатывает fallback
        cp1251_bytes = "Привет, мир! Ёжик".encode("cp1251")
        path_cp1251 = self.write_file("old_file.txt", cp1251_bytes)
        note_cp = importer.parse_plain_file(path_cp1251)[0]
        self.assertEqual(note_cp["title"], "old_file")
        self.assertEqual(note_cp["text"], "Привет, мир! Ёжик")

        # .md: первая строка «# Заголовок» становится заголовком заметки
        path_md = self.write_file("guide.md", "# Заголовок из md\n\nТело заметки")
        note_md = importer.parse_plain_file(path_md)[0]
        self.assertEqual(note_md["title"], "Заголовок из md")
        self.assertEqual(note_md["text"], "Тело заметки")
    def test_merge_imported_notes_name_dedup(self):
        """Авторазрешение конфликтов имён: «Заметка» -> «Заметка (2)»,
        «Заметка (3)» в существующем разделе."""
        sections = [{"name": "Раздел A",
                     "notes": [{"title": "Заметка", "text": "исходная",
                                "modified": 1.0}],
                     "modified": 1.0}]
        imported = [
            {"title": "Заметка", "text": "импорт 1", "created_at": "",
             "updated_at": "", "source_section": "file1"},
            {"title": "Заметка", "text": "импорт 2", "created_at": "",
             "updated_at": "", "source_section": "file2"},
        ]
        stats = importer.merge_imported_notes(sections, imported, "current",
                                              custom_section="Раздел A")
        self.assertEqual(stats["added"], 2)
        titles = [n["title"] for n in sections[0]["notes"]]
        self.assertEqual(titles, ["Заметка", "Заметка (2)", "Заметка (3)"])

    def test_merge_imported_notes_section_modes(self):
        """Режимы выбора раздела: file_name (раздел = source_section),
        custom (имя из custom_section), current (создание при отсутствии);
        имя из одних пробелов — раздел не создаётся."""
        sections = []
        imported = [{"title": "Импорт-1", "text": "t", "created_at": "",
                     "updated_at": "", "source_section": "МойФайл"},
                    {"title": "Импорт-2", "text": "t", "created_at": "",
                     "updated_at": "", "source_section": "МойФайл"}]
        # file_name: создаётся раздел с именем source_section
        stats = importer.merge_imported_notes(sections, imported, "file_name")
        self.assertEqual(stats["added"], 2)
        self.assertEqual(stats["sections_created"], ["МойФайл"])
        self.assertEqual([s["name"] for s in sections], ["МойФайл"])
        # custom: новый раздел с переданным именем
        stats = importer.merge_imported_notes(sections, imported[:1], "custom",
                                              custom_section="Новый раздел")
        self.assertEqual(stats["sections_created"], ["Новый раздел"])
        # current: раздел уже существует — новый не создаётся
        stats = importer.merge_imported_notes(sections, imported[:1], "current",
                                              custom_section="Новый раздел")
        self.assertEqual(stats["sections_created"], [])
        # current с пробельным именем — заметки не добавляются
        stats = importer.merge_imported_notes(sections, imported[:1], "current",
                                              custom_section="   ")
        self.assertEqual(stats["added"], 0)
# ======================================================================
#  3. storage.py — хранилище, DPAPI, токены, провайдеры
# ======================================================================

@unittest.skipUnless(os.name == "nt", "DPAPI доступен только под Windows")
class TestStorageAndDPAPI(IsolatedTestCase):
    """Атомарная запись/восстановление, DPAPI, токены и E2E-пароль,
    раздельные файлы провайдеров и switch_cloud_provider."""

    DATA_V1 = [{"name": "Раздел",
                "notes": [{"title": "N1", "text": "t1", "modified": 1.0}]}]
    DATA_V2 = [{"name": "Раздел",
                "notes": [{"title": "N1", "text": "t2", "modified": 2.0}]}]

    def test_write_and_load_roundtrip(self):
        """write_data_file + load_data_raw: атомарная запись и чтение."""
        self.assertTrue(storage.write_data_file(self.DATA_V1))
        self.assertEqual(storage.load_data_raw(), self.DATA_V1)
        # повторная запись того же содержимого — идемпотентна (успех)
        self.assertTrue(storage.write_data_file(self.DATA_V1))
        self.assertEqual(storage.load_data_raw(), self.DATA_V1)

    def test_recovery_from_backup_on_corruption(self):
        """Повреждение основного DATA_FILE — load_data_raw восстанавливает
        данные из самой свежей резервной копии (.bak)."""
        self.assertTrue(storage.write_data_file(self.DATA_V1))
        self.assertTrue(storage.write_data_file(self.DATA_V2))
        # первая версия обязана уйти в кольцо резервных копий
        self.assertTrue(os.path.isfile(storage.BACKUP_FILES[0]))
        # «поломка» основного файла мусором
        with open(storage.DATA_FILE, "w", encoding="utf-8") as f:
            f.write("{это точно не JSON")
        self.assertEqual(storage.load_data_raw(), self.DATA_V1,
                         "Восстановление из .bak не сработало")
        # если сломать и все копии — пустой список (без исключения)
        for bak in storage.BACKUP_FILES:
            with open(bak, "w", encoding="utf-8") as f:
                f.write("мусор")
        self.assertEqual(storage.load_data_raw(), [])
    def test_dpapi_protect_unprotect(self):
        """dpapi_protect -> префикс DPAPI1: + base64; dpapi_unprotect —
        обратное преобразование; открытый текст возвращается как есть."""
        secret = "секрет-токен-123"
        stored = storage.dpapi_protect(secret)
        self.assertTrue(stored.startswith("DPAPI1:"))
        self.assertNotIn(secret, stored)
        self.assertEqual(storage.dpapi_unprotect(stored), secret)
        # значение без префикса — возвращается как есть (открытый токен v56)
        self.assertEqual(storage.dpapi_unprotect("plain-token"), "plain-token")
        # битый base64 после префикса — пустая строка
        self.assertEqual(storage.dpapi_unprotect("DPAPI1:не-base64!!!"), "")

    def test_save_read_token(self):
        """save_token/read_token: файл зашифрован DPAPI, токен читается;
        отсутствие файла — None."""
        self.assertIsNone(storage.read_token(),
                          "Без файла токена должен быть None")
        self.assertIsNone(storage.save_token("yd-token-123"))
        # на диске — только шифртекст, открытого токена нет
        with open(storage.TOKEN_FILE, "r", encoding="utf-8") as f:
            raw = f.read()
        self.assertTrue(raw.startswith("DPAPI1:"))
        self.assertNotIn("yd-token-123", raw)
        self.assertEqual(storage.read_token(), "yd-token-123")

    def test_save_read_e2e_password(self):
        """save_e2e_password/read_e2e_password + флаг e2e_enabled."""
        self.assertIsNone(storage.read_e2e_password())
        self.assertFalse(storage.is_e2e_enabled())
        self.assertIsNone(storage.save_e2e_password("master-pass"))
        self.assertEqual(storage.read_e2e_password(), "master-pass")
        storage.set_e2e_enabled(True)
        self.assertTrue(storage.is_e2e_enabled())
        storage.remove_e2e_password()
        self.assertIsNone(storage.read_e2e_password())

    def test_provider_files_and_switch(self):
        """Раздельное хранение yandex/gdrive: свои файлы токена и состояния
        синхронизации; switch_cloud_provider валидирует значение и не
        удаляет файлы прежнего провайдера (шаг 3.4a)."""
        # по умолчанию — Яндекс
        self.assertEqual(storage.get_cloud_provider_id(),
                         config.PROVIDER_YANDEX)
        self.assertEqual(storage._token_file_for(), storage.TOKEN_FILE)
        self.assertEqual(storage._sync_file_for(), storage.SYNC_FILE)
        # раздельные токены провайдеров
        self.assertIsNone(storage.save_token("yd-secret",
                                             config.PROVIDER_YANDEX))
        self.assertIsNone(storage.save_token("gd-secret",
                                             config.PROVIDER_GDRIVE))
        self.assertEqual(storage.read_token(config.PROVIDER_YANDEX), "yd-secret")
        self.assertEqual(storage.read_token(config.PROVIDER_GDRIVE), "gd-secret")
        self.assertEqual(storage._token_file_for(config.PROVIDER_GDRIVE),
                         storage.GDRIVE_TOKEN_FILE)
        # переключение: валидное значение — True, повтор — False,
        # недействительное — False
        self.assertTrue(storage.switch_cloud_provider(config.PROVIDER_GDRIVE))
        self.assertEqual(storage.get_cloud_provider_id(),
                         config.PROVIDER_GDRIVE)
        # состояние синхронизации gdrive лежит в своём файле
        storage.save_sync_info({"remote_modified": "m-gd"},
                               provider_id=config.PROVIDER_GDRIVE)
        self.assertTrue(os.path.isfile(storage.GDRIVE_SYNC_FILE))
        self.assertFalse(storage.switch_cloud_provider(config.PROVIDER_GDRIVE))
        self.assertFalse(storage.switch_cloud_provider("dropbox"))
        # возврат на Яндекс: файлы прежнего провайдера НЕ удаляются
        self.assertTrue(storage.switch_cloud_provider(config.PROVIDER_YANDEX))
        self.assertTrue(os.path.isfile(storage.GDRIVE_SYNC_FILE),
                        "notes_sync_gdrive.json удалён при возврате — "
                        "нарушение шага 3.4a")
        self.assertEqual(storage.load_sync_info(config.PROVIDER_GDRIVE)
                         .get("remote_modified"), "m-gd")
# ======================================================================
#  4. sync.py — слияние баз и сценарии run_*
# ======================================================================

class MockProvider(sync.CloudProvider):
    """Мок-провайдер облака: программируемые ответы, запись всех вызовов.
    Сети не касается — все ответы заданы в конструкторе теста."""

    provider_id = "mock"

    def __init__(self, meta_response=("not_found", "", ""),
                 download_response=("ok", b"[]", ""),
                 upload_result=(True, "etag-new"),
                 upload_exc=None):
        self.meta_response = meta_response
        self.download_response = download_response
        self.upload_result = upload_result
        self.upload_exc = upload_exc
        self.upload_calls = []

    def net_ok(self):
        return True

    def get_meta(self, token, timeout=config.REQUEST_TIMEOUT):
        return self.meta_response

    def download_bytes(self, token, timeout=config.REQUEST_TIMEOUT):
        return self.download_response

    def upload_bytes(self, token, payload, remote_etag=None,
                     first_time=False, timeout=config.REQUEST_TIMEOUT,
                     quick=False):
        self.upload_calls.append({"payload": payload,
                                  "remote_etag": remote_etag,
                                  "first_time": first_time})
        if self.upload_exc is not None:
            raise self.upload_exc
        return self.upload_result

    def delete_remote(self, token, timeout=config.REQUEST_TIMEOUT,
                      filename=None):
        return True, ""


def _sections(*notes_by_section):
    """Структура базы: (имя раздела, заметка или список заметок)
    -> список словарей формата notes_data.json. Заметка передаётся
    либо одним кортежем ("заголовок", "текст", modified), либо списком
    таких кортежей."""
    result = []
    for name, notes in notes_by_section:
        if notes and isinstance(notes[0], str):
            notes = [notes]  # одиночная заметка передана плоским кортежем
        result.append({
            "name": name,
            "notes": [{"title": t, "text": txt, "modified": mod}
                      for t, txt, mod in notes],
            "modified": max([mod for _t, _x, mod in notes], default=0.0),
        })
    return result
class TestSyncMerge(IsolatedTestCase):
    """plan_merge/_merge_apply и сценарии run_start_sync/run_push."""

    # ---------- автоматическое слияние без конфликтов ----------

    def test_plan_merge_auto_no_conflicts(self):
        """Новая заметка локально + новая заметка в облаке: план без
        конфликтов; _merge_apply добавляет облачную заметку локально."""
        key_a = ("Раздел", "Заметка A")
        base = {storage._base_key(key_a): ["общий текст", 100.0]}
        local = _sections(("Раздел",
                           [(key_a[1], "общий текст", 100.0),
                            ("Заметка B", "локальная новая", 200.0)]))
        remote = _sections(("Раздел",
                            [(key_a[1], "общий текст", 100.0),
                             ("Заметка C", "облачная новая", 200.0)]))
        download, upload, conflicts, deletes, del_conflicts = sync.plan_merge(
            local, remote, base, ["Раздел"])
        self.assertEqual(download, [("Раздел", "Заметка C")])
        self.assertEqual(upload, [("Раздел", "Заметка B")])
        self.assertEqual(conflicts, [])
        self.assertEqual(deletes, [])
        self.assertEqual(del_conflicts, [])
        # применение плана: локальная база получает заметку C, B сохраняется
        count, deleted = sync._merge_apply(local, remote, download, {},
                                           baseline=base,
                                           sections_baseline=["Раздел"])
        self.assertGreaterEqual(count, 1)
        self.assertEqual(deleted, 0)
        titles = [n["title"] for n in local[0]["notes"]]
        self.assertEqual(sorted(titles),
                         ["Заметка A", "Заметка B", "Заметка C"])

    # ---------- конфликт одновременного редактирования ----------

    def test_edit_conflict_local_and_remote_choices(self):
        """Одна заметка изменена с обеих сторон — конфликт; выбор «remote»
        замещает текст облачной версией, выбор «local» сохраняет локальный."""
        key = ("Раздел", "Заметка")
        base = {storage._base_key(key): ["старый текст", 100.0]}
        remote = _sections(("Раздел", (key[1], "удалённая правка", 200.0)))

        # план: конфликт «изменено с обеих сторон»
        local_r = _sections(("Раздел", (key[1], "локальная правка", 200.0)))
        _dl, _up, conflicts, deletes, del_conflicts = sync.plan_merge(
            local_r, remote, base, ["Раздел"])
        self.assertEqual(conflicts, [key])
        self.assertEqual((deletes, del_conflicts), ([], []))

        # выбор «remote»: облачная версия замещает локальную
        sync._merge_apply(local_r, remote, [], {key: "remote"},
                          baseline=base, sections_baseline=["Раздел"])
        self.assertEqual(local_r[0]["notes"][0]["text"], "удалённая правка")
        self.assertEqual(local_r[0]["notes"][0]["modified"], 200.0)

        # выбор «local»: локальный текст остаётся нетронутым
        local_l = _sections(("Раздел", (key[1], "локальная правка", 200.0)))
        sync._merge_apply(local_l, remote, [], {key: "local"},
                          baseline=base, sections_baseline=["Раздел"])
        self.assertEqual(local_l[0]["notes"][0]["text"], "локальная правка")

    # ---------- конфликты удаления ----------

    def test_delete_conflict_remote_deleted_local_modified(self):
        """Заметку удалили в облаке, а локально её изменили —
        del_conflicts (решает человек), а не тихое удаление."""
        key = ("Раздел", "Заметка")
        base = {storage._base_key(key): ["исходный", 100.0]}
        local = _sections(("Раздел", (key[1], "локальная правка", 200.0)))
        remote = _sections(("Раздел", ()))  # заметку в облаке удалили
        _dl, _up, _cf, deletes, del_conflicts = sync.plan_merge(
            local, remote, base, ["Раздел"])
        self.assertEqual(del_conflicts, [key])
        self.assertEqual(deletes, [])

    def test_delete_silent_and_local_delete(self):
        """Заметка удалена в облаке и локально не менялась — тихое
        удаление (deletes) с применением через delete_keys; обратный
        случай (удалили локально, облако не менялось) — уходит выгрузкой."""
        key = ("Раздел", "Заметка")
        base = {storage._base_key(key): ["исходный", 100.0]}
        remote = _sections(("Раздел", ()))  # в облаке заметки нет
        # локально не менялась — тихое удаление
        local_same = _sections(("Раздел", (key[1], "исходный", 100.0)))
        _dl, _up, _cf, deletes, del_conflicts = sync.plan_merge(
            local_same, remote, base, ["Раздел"])
        self.assertEqual(deletes, [key])
        self.assertEqual(del_conflicts, [])
        _count, deleted = sync._merge_apply(local_same, remote, [], {},
                                            delete_keys=[key],
                                            baseline=base,
                                            sections_baseline=["Раздел"])
        self.assertEqual(deleted, 1)
        self.assertEqual(local_same[0]["notes"], [])
        # удалили локально, в облаке без изменений — del_conflicts нет,
        # удаление уйдёт ближайшей выгрузкой (ключ в upload)
        local_deleted = _sections(("Раздел", ()))
        remote_same = _sections(("Раздел", (key[1], "исходный", 100.0)))
        _dl, upload, _cf, deletes, del_conflicts = sync.plan_merge(
            local_deleted, remote_same, base, ["Раздел"])
        self.assertEqual(del_conflicts, [])
        self.assertEqual(deletes, [])
        self.assertIn(key, upload)
    # ---------- run_start_sync: первый запуск и baseline_choice ----------

    def test_run_start_sync_first_run_uploads(self):
        """Первый запуск: файла в облаке нет — выполняется первая выгрузка,
        базовая линия фиксируется в notes_sync.json."""
        provider = MockProvider(meta_response=("not_found", "", ""))
        data = _sections(("Раздел", ("Заметка A", "текст", 1.0)))
        event = sync.run_start_sync("token", data, provider=provider)
        self.assertEqual(event[0], "ready", "Событие: {}".format(event))
        self.assertEqual(len(provider.upload_calls), 1)
        self.assertTrue(provider.upload_calls[0]["first_time"])
        info = storage.load_sync_info()
        self.assertIn(storage._base_key(("Раздел", "Заметка A")),
                      info.get("notes_baseline", {}))

    def test_run_start_sync_no_baseline_choices(self):
        """Облако не пустое, базовой линии нет: выбор пользователя
        («download» / «upload» / нет решения) обрабатывается корректно."""
        data = _sections(("Раздел", ("Заметка A", "текст", 1.0)))
        meta = ("ok", "etag-r", "20260101T000000Z")

        # нет решения — спрашиваем пользователя
        provider = MockProvider(meta_response=meta)
        event = sync.run_start_sync("token", data, provider=provider)
        self.assertEqual(event, ("no_baseline", "20260101T000000Z"))
        self.assertEqual(provider.upload_calls, [])

        # выбор «download» — событие скачивания
        provider = MockProvider(meta_response=meta)
        event = sync.run_start_sync("token", data, baseline_choice="download",
                                    provider=provider)
        self.assertEqual(event, ("download", "20260101T000000Z"))

        # выбор «upload» — выгрузка и фиксация базовой линии
        provider = MockProvider(meta_response=meta,
                                upload_result=(True, "etag-up"))
        event = sync.run_start_sync("token", data, baseline_choice="upload",
                                    provider=provider)
        self.assertEqual(event[0], "ready", "Событие: {}".format(event))
        info = storage.load_sync_info()
        self.assertEqual(info.get("remote_modified"), "20260101T000000Z")
        self.assertIn(storage._base_key(("Раздел", "Заметка A")),
                      info.get("notes_baseline", {}))

    # ---------- run_push: ETag-конфликт, RemoteChanged, pushfail ----------

    def test_run_push_etag_conflict(self):
        """«Второй GET» показал чужой ETag — выгрузка запрещена,
        run_push возвращает («conflict», None) и не трогает облако."""
        storage.save_sync_info({"remote_modified": "m1", "remote_etag": "e1"})
        provider = MockProvider(meta_response=("ok", "e2", "m2"))
        event = sync.run_push("token", _sections(
            ("Раздел", ("Заметка", "правка", 10.0))), provider=provider)
        self.assertEqual(event, ("conflict", None))
        self.assertEqual(provider.upload_calls, [],
                         "Облако не должно получать PUT при конфликте ETag")

    def test_run_push_remote_changed_exception(self):
        """Сервер отклонил PUT по If-Match (RemoteChanged) — run_push
        переводит операцию в ветку слияния («conflict», None)."""
        storage.save_sync_info({"remote_modified": "m1", "remote_etag": "e1"})

        def _raises(token, timeout=config.REQUEST_TIMEOUT, provider=None):
            raise sync.RemoteChanged("ЯДиск отклонил выгрузку (HTTP 412)")

        with mock.patch.object(sync, "remote_state_for_put", _raises):
            provider = MockProvider(meta_response=("ok", "e1", "m1"))
            event = sync.run_push("token", _sections(
                ("Раздел", ("Заметка", "правка", 10.0))), provider=provider)
        self.assertEqual(event, ("conflict", None))

    def test_run_push_success_and_no_net(self):
        """Успешная выгрузка: («ready», …), PUT состоялся, базовая линия
        обновлена; при «нет связи» — («pushfail», …) без PUT."""
        data = _sections(("Раздел", ("Заметка", "правка", 10.0)))
        # успешный путь: состояние облака совпадает с записанным
        storage.save_sync_info({"remote_modified": "m1", "remote_etag": "e1"})
        provider = MockProvider(meta_response=("ok", "e1", "m1"),
                                upload_result=(True, "e2"))
        started = []
        event = sync.run_push("token", data, provider=provider,
                              on_upload_starting=lambda: started.append(1))
        self.assertEqual(event[0], "ready", "Событие: {}".format(event))
        self.assertEqual(len(provider.upload_calls), 1)
        self.assertEqual(started, [1],
                         "Callback on_upload_starting не вызван")
        self.assertIn(storage._base_key(("Раздел", "Заметка")),
                      storage.load_sync_info().get("notes_baseline", {}))
        # нет связи: fail-closed — выгрузка отменяется
        provider_net = MockProvider(meta_response=("no_net", "", ""))
        event = sync.run_push("token", data, provider=provider_net)
        self.assertEqual(event[0], "pushfail")
        self.assertEqual(provider_net.upload_calls, [])
# ======================================================================
#  Отчёт и запуск
# ======================================================================

class _CoreTestResult(unittest.TextTestResult):
    """TestResult, заполняющий CORE_REPORT["tests"] статусами и длительностью."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._timings = {}  # id(test) -> время старта (собственный таймер)

    @staticmethod
    def _name(test):
        name = test.id()
        return name.split(".", 1)[1] if "." in name else name

    def startTest(self, test):
        self._timings[id(test)] = time.time()
        super().startTest(test)

    def addSuccess(self, test):
        super().addSuccess(test)
        CORE_REPORT["tests"][self._name(test)] = ("PASS", "", None)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        CORE_REPORT["tests"][self._name(test)] = (
            "FAIL", self._exc_info_to_string(err, test).strip(), None)

    def addError(self, test, err):
        super().addError(test, err)
        CORE_REPORT["tests"][self._name(test)] = (
            "ERROR", self._exc_info_to_string(err, test).strip(), None)

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        CORE_REPORT["tests"][self._name(test)] = ("SKIP", reason, None)

    def stopTest(self, test):
        started = self._timings.pop(id(test), None)
        duration = (time.time() - started) if started else None
        rec = CORE_REPORT["tests"].get(self._name(test))
        if rec is not None:
            CORE_REPORT["tests"][self._name(test)] = (rec[0], rec[1], duration)
        super().stopTest(test)


def _first_line(text, limit=200):
    """Первая строка сообщения без переносов (для markdown-таблицы)."""
    text = (text or "").strip()
    if not text:
        return ""
    line = text.splitlines()[0].strip()
    return line.replace("|", "\\|")[:limit] + ("…" if len(line) > limit else "")


def write_core_report():
    """Формирует и сохраняет отчёт Test_Results/core_report.md: время
    выполнения и статус каждого теста."""
    if CORE_REPORT["report_written"]:
        return
    CORE_REPORT["report_written"] = True
    os.makedirs(REPORT_DIR, exist_ok=True)
    statuses = list(CORE_REPORT["tests"].items())
    n_pass = sum(1 for v in CORE_REPORT["tests"].values() if v[0] == "PASS")
    n_fail = sum(1 for v in CORE_REPORT["tests"].values()
                 if v[0] in ("FAIL", "ERROR"))
    n_skip = sum(1 for v in CORE_REPORT["tests"].values() if v[0] == "SKIP")
    lines = []
    lines.append("# Отчёт модульных автотестов ядра NotesPPK")
    lines.append("")
    lines.append("- Скрипт: `tests/test_core_logic.py` "
                 "(отчёт `Test_Results/core_report.md`)")
    lines.append("- Дата: {}".format(time.strftime("%d.%m.%Y %H:%M:%S")))
    lines.append("- Приложение: {} ({})".format(
        getattr(config, "APP_VERSION", "?"),
        getattr(config, "APP_RELEASE_DATE", "")))
    lines.append("- Python: {}, платформа: {} (os.name = {})".format(
        sys.version.split()[0], sys.platform, os.name))
    if CORE_REPORT["started"] and CORE_REPORT["finished"]:
        lines.append("- Начало: {}, окончание: {}".format(
            time.strftime("%H:%M:%S",
                          time.localtime(CORE_REPORT["started"])),
            time.strftime("%H:%M:%S",
                          time.localtime(CORE_REPORT["finished"]))))
        lines.append("- Время выполнения: {:.2f} с".format(
            CORE_REPORT["finished"] - CORE_REPORT["started"]))
    lines.append("- Итого: {} — PASS: {}, FAIL/ERROR: {}, SKIP: {}".format(
        len(statuses), n_pass, n_fail, n_skip))
    lines.append("")
    lines.append("## Статусы тестов")
    lines.append("")
    lines.append("| Тест | Статус | Время, с | Сообщение |")
    lines.append("|------|--------|----------|-----------|")
    for name, (status, message, duration) in statuses:
        dur = "{:.3f}".format(duration) \
            if isinstance(duration, (int, float)) else "—"
        lines.append("| {} | {} | {} | {} |".format(
            name, status, dur, _first_line(message)))
    lines.append("")
    lines.append("## Изоляция прогона")
    lines.append("")
    lines.append("DATA_DIR/BASE_DIR и все производные пути (DATA_FILE, "
                 "TOKEN_FILE, SYNC_FILE, SETTINGS_FILE, BACKUP_FILES, "
                 "SNAPSHOT_DIR, GDRIVE_TOKEN_FILE, GDRIVE_SYNC_FILE, "
                 "E2E_KEY_FILE) подменены на временный каталог "
                 "tempfile.TemporaryDirectory в модулях config, storage, "
                 "sync и importer. Сеть заблокирована: "
                 "urllib.request.urlopen, socket.create_connection, "
                 "webbrowser.open, сетевые методы "
                 "YandexDiskProvider/GoogleDriveProvider и gdrive_oauth; "
                 "в тестах sync используется MockProvider(CloudProvider). "
                 "GUI не запускался, tkinter не импортировался. Реальные "
                 "пользовательские файлы не читались и не изменялись.")
    lines.append("")
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    CORE_REPORT["started"] = time.time()
    suite = unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2, resultclass=_CoreTestResult)
    run_result = runner.run(suite)
    CORE_REPORT["finished"] = time.time()
    write_core_report()
    print("Отчёт сохранён: {}".format(REPORT_PATH))
    sys.exit(0 if run_result.wasSuccessful() else 1)
