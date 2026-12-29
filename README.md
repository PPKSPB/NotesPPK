# NotesPPK

Русский | [English](README.en.md)

Десктопный блокнот-каталогизатор заметок с синхронизацией через Яндекс Диск
или Google Drive и опциональным сквозным E2E-шифрованием (v60).

## Особенности
- без ограничений на количество устройств: работа с одной базой с любого
  числа ПК (в планах — и Android-устройств), без подписок и искусственных
  лимитов;
- многошаговая отмена правок (Ctrl+Z, до 100 шагов);
- глобальный поиск;
- синхронизация одним файлом через Яндекс Диск или Google Drive
  (выбор облака и переключение на лету);
- опциональное E2E-шифрование облака (формат NPPK1, совместим с
  Android 11);
- интерфейс на русском и английском (до 16 пользовательских языков
  через localization.json, переключение без перезапуска);
- три темы оформления («Стандартная Windows» / «День» / «Ночь») на
  локальной теме Forest-ttk-theme (автор: rdbende, лицензия MIT —
  [themes/LICENSE_Forest.txt](themes/LICENSE_Forest.txt)), без
  сторонних pip-пакетов.

## Требования
- Python 3.8+
- Tkinter (tk + ttk)
- REST API Яндекс Диска (cloud-api.yandex.net) или Google Drive
  (скрытая папка appDataFolder, OAuth 2.0 PKCE)

## Как запустить
1. Клонируйте репозиторий: `git clone https://github.com/PPKSPB/NotesPPK.git`
2. Перейдите в папку: `cd NotesPPK`
3. Запустите: `python note_app_v60.py`

## Документация
- Статус и план развития: [PROJECT.md](PROJECT.md)
- Спецификация: [SPEC.md](SPEC.md)
- English documentation: [README.en.md](README.en.md), [PROJECT.en.md](PROJECT.en.md)

## Авторы

- Общая идея и архитектура — Peter Porai-Koshits
- Супервизор — Gemini
- Ревью кода — GPT-6 Luna
- Код — Qwen4-35B-A3B (локально)
- Тема оформления — [Forest-ttk-theme](https://github.com/rdbende/Forest-ttk-theme)
  (автор: rdbende, лицензия MIT, см.
  [themes/LICENSE_Forest.txt](themes/LICENSE_Forest.txt)); адаптирована
  под 3 темы NotesPPK («Стандартная Windows» / forest-light, «День» /
  forest-day, «Ночь» / forest-dark) без сторонних pip-зависимостей
