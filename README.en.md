# NotesPPK

[Русский](README.md) | English

A desktop note organizer with cloud sync via Yandex.Disk or Google Drive
and optional end-to-end encryption (v60).

## Features
- no device limits: work with a single database from any number of PCs
  (Android devices are planned), without subscriptions or artificial
  limits;
- multi-step undo (Ctrl+Z, up to 100 steps);
- global search;
- single-file sync via Yandex.Disk or Google Drive
  (cloud choice and live switching between providers);
- optional end-to-end cloud encryption (NPPK1 binary format,
  compatible with Android 11);
- Russian and English interface (up to 16 custom languages via
  localization.json, live language switching without restart);
- three appearance themes ("Standard Windows" / "Day" / "Night") based
  on the local Forest-ttk-theme (author: rdbende, MIT license —
  [themes/LICENSE_Forest.txt](themes/LICENSE_Forest.txt)), without any
  third-party pip packages.

## Requirements
- Python 3.8+
- Tkinter (tk + ttk)
- Yandex.Disk REST API (cloud-api.yandex.net) or Google Drive
  (hidden appDataFolder, OAuth 2.0 PKCE)

## Quick start
1. Clone the repository: `git clone https://github.com/PPKSPB/NotesPPK.git`
2. Go to the folder: `cd NotesPPK`
3. Run: `python note_app_v60.py`

## Documentation
- Status and development plan: [PROJECT.en.md](PROJECT.en.md)
  (Russian: [PROJECT.md](PROJECT.md))
- Specification: [SPEC.md](SPEC.md)

## Authors

- Overall idea and architecture — Peter Porai-Koshits
- Supervision — Gemini
- Code review — GPT-6 Luna
- Code — Qwen4-35B-A3B (locally)
- UI theme — [Forest-ttk-theme](https://github.com/rdbende/Forest-ttk-theme)
  (author: rdbende, MIT license, see
  [themes/LICENSE_Forest.txt](themes/LICENSE_Forest.txt)); adapted to
  the 3 NotesPPK themes ("Standard Windows" / forest-light, "Day" /
  forest-day, "Night" / forest-dark) without any pip dependencies