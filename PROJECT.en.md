# PROJECT.en.md — NotesPPK project overview

The "where are we now" document, updated once per session or at
milestones. What is being built and what is not — see SPEC.md
(Russian). The full version history — see CHANGELOG.md (Russian).

Updated: 28.12.2026 — v59 closed: multi-cloud — the CloudProvider
interface, YandexDiskProvider (100% backward compatible) and
GoogleDriveProvider in the hidden appDataFolder; OAuth 2.0 PKCE
S256 via a local HTTP server on 127.0.0.1 (gdrive_oauth.py);
optional NPPK1 end-to-end cloud encryption (e2e_crypto.py); live
provider switching; the "Exit" item in the Options menu.
Entry point — note_app_v60.py. 9-module structure.
Full version history v06–v59 — see CHANGELOG.md.

Updated: 29.12.2026 — v60, Stage 3 closed (automated audit + UI
theme): 3.1) automated UI and logic audit — tests/test_ui_audit.py
(5 UI checks) + tests/test_core_logic.py (25 logic checks), 30
tests in total, all PASS; reports in Test_Results/audit_report.md
and Test_Results/core_report.md; 3.2) local Forest-ttk-theme
integration — themes/ folder (forest-light / forest-day /
forest-dark + PNG assets, MIT, author rdbende —
themes/LICENSE_Forest.txt), the apply_forest_ttk_theme() module
function with a reliable clam-engine fallback, THEMES palettes
synced with LauncherPPK (accents #217346 / #C97A16), the themes/
folder added to NotesPPK.spec.

Updated: 29.12.2026 — v60 release and build verification: note
import from Evernote (.enex / ENML) and text files (.txt, .md)
implemented and verified; 30 isolated automated tests added
(tests/test_ui_audit.py and tests/test_core_logic.py); the local
Forest-ttk-theme integrated (author rdbende, MIT) with the three
themes synced with LauncherPPK; the standalone dist\NotesPPK.exe
build successfully created and verified (PyInstaller 6.22.3,
~13.07 MB). Next in the plans: replacing the totoro.ico
placeholder with the official NotesPPK.ico icon.

Updated: 29.12.2026 — the Google Drive + E2E (NPPK1) live test is
closed: bugs found during the live run are fixed — _gdrive_etag is
now built only from id:md5Checksum (the unstable version field is
excluded), delete_cloud_file accepts a filename= parameter (exactly
one file is removed), the stale .enc etag is reset when toggling E2E
and the encryption menu item is refreshed after the toggle; the
hardcoded "Yandex.Disk" name is fully removed from progress banners
and conflict dialogs. The final read-only cloud check confirmed the
sync: appDataFolder holds the up-to-date notes_data.json (25,761
bytes); E2E was switched off after the test. 38 automated tests —
all PASS; the standalone dist\NotesPPK.exe was rebuilt.

## Status

- **Current version: v59 (closed, released 28.12.2026).**
  Modular structure of 9 modules, pure Python standard library
  + tkinter, no third-party packages:
  config.py, storage.py, sync.py, localization.py, gdrive_oauth.py,
  e2e_crypto.py, dialogs.py, win_integration.py,
  note_app_v60.py (entry point);
  APP_VERSION = "v60" in config.py.
- **Multi-cloud (v59):** the CloudProvider interface and the
  YandexDiskProvider extraction (100% backward compatible with
  yd_token.json and /NotesPPK/notes_data.json on Yandex.Disk);
  GoogleDriveProvider stores notes_data.json in the hidden
  appDataFolder, version conflicts are emulated by an etag check
  before upload; OAuth 2.0 PKCE (S256) through a one-shot local
  HTTP server on 127.0.0.1 (gdrive_oauth.py, pure stdlib), automatic
  access_token refresh via refresh_token, DPAPI protection of
  gdrive_token.json; cloud choice in the first-run wizard and live
  switching in "Options → Sync" (with confirmation and optional
  cleanup of the previous cloud's data); separate sync state files:
  notes_sync.json (Yandex.Disk) and notes_sync_gdrive.json
  (Google Drive).
- **E2E cloud encryption (v59):** the e2e_crypto.py module (pure
  stdlib), NPPK1 binary format (Encrypt-then-MAC): magic (5) |
  salt (16) | nonce (16) | ciphertext | tag (32); key derivation
  PBKDF2-HMAC-SHA256, 200,000 iterations (enc_key 32 + mac_key 32),
  keystream-XOR encryption on HMAC-SHA256 (CTR); the ciphertext
  notes_data.enc in the cloud; the master password protected by
  Windows DPAPI (e2e_key.json); setup (e2e_setup_dialog) and
  unlock (e2e_unlock_dialog) dialogs; 100% compatible with
  javax.crypto on Android 11.
- **Options menu (v59):** the "Exit" item at the bottom of the menu —
  convenient quitting while the "Close to tray" option is active
  (the standard _quit_app method, the same one used by the tray's
  "Exit" item).
- **Localization (v58):** the localization.py module (L2) —
  LocalizationManager; localization.json in DATA_DIR
  (%LOCALAPPDATA%\NotesPPK, or next to the program in portable
  mode) with the "_help" block, a localization.json.bak backup and a
  modal recovery dialog; OS language auto-detection via
  GetUserDefaultUILanguage; built-in ru/en (187 UI keys) plus
  custom languages, up to 16 language blocks in total; live language
  switching of menus, dialogs, banners and the tray menu without
  restart; the language is stored in app_settings.json.
- **Windows integration (v56):** system tray (Shell_NotifyIconW,
  3-item menu), single instance, autostart via the registry
  (pythonw.exe and sys.frozen supported), clamp_window_to_monitors().
- **Reliable sync (v55–v56):** atomic writes (.tmp with PID + fsync +
  os.replace), a backup ring (.bak/.bak2/.bak3), daily snapshots
  (snapshots/, 7 days), three-way merge against notes_baseline,
  ETag/If-Match, exponential backoff on HTTP 429, strict fail-closed
  on pre-check errors.
- **DPAPI token encryption (v57):** yd_token.json, gdrive_token.json
  and e2e_key.json are encrypted with Windows DPAPI
  (CryptProtectData / CryptUnprotectData, the file format is
  "DPAPI1:" + base64).
- **PyInstaller support (v57):** paths via get_base_dir() /
  get_resource_dir() in config.py (sys.frozen, sys._MEIPASS),
  BASE_DIR / DATA_DIR / IS_PORTABLE constants, portable mode via
  portable.flag.
- **Local Forest-ttk-theme (v60, Stage 3.2):** the three appearance
  themes ("Standard Windows" / "Day" / "Night") are built on the
  local Forest-ttk-theme in the themes/ folder (author: rdbende,
  MIT license — themes/LICENSE_Forest.txt), loaded via
  tk.call("source", …) by apply_forest_ttk_theme() without any
  third-party pip packages; on any failure the app falls back to
  the clam engine, and unified paddings keep the layout stable
  when switching themes; the THEMES palettes are synced with
  LauncherPPK (accents #217346 / #C97A16).
- **Automated audit (v60, Stage 3.1):** tests/test_ui_audit.py +
  tests/test_core_logic.py — 30 tests in total, all PASS (hidden
  Tk window, all themes × ru/en, "Cancel" button on the right,
  Esc, raw localization keys; core logic — storage, DPAPI, merge,
  importer, E2E); reports in Test_Results/.

## Data files (DATA_DIR)

Since v57 the data lives in %LOCALAPPDATA%\NotesPPK (portable mode
with portable.flag — next to the program):

- `notes_data.json` — the database (+ `.bak`/`.bak2`/`.bak3` backups,
  atomic writes, daily snapshots in `snapshots/`);
- `app_settings.json` — settings (sort, startup note, geometry,
  theme, language, cloud_provider, first_run_shown);
- `notes_sync.json` — Yandex.Disk sync state (notes_baseline,
  sections_baseline, remote_etag);
- `notes_sync_gdrive.json` (v59) — Google Drive sync state (separate
  from notes_sync.json);
- `yd_token.json` — Yandex.Disk OAuth token (DPAPI-encrypted);
- `gdrive_token.json` (v59) — Google Drive OAuth token bundle
  (DPAPI-encrypted);
- `e2e_key.json` (v59) — the E2E master password (DPAPI-encrypted);
- `localization.json` (v58) — language files (built-in ru/en plus
  custom languages, a .bak backup and a recovery dialog).

In the cloud: `/NotesPPK/notes_data.json` (or `/NotesPPK/notes_data.enc`
when E2E encryption is on) on Yandex.Disk; notes_data.json /
notes_data.enc in the hidden appDataFolder on Google Drive.

## Architecture (9 modules, levels L0–L2)

UI → L1/L2 → L0 (lower levels know nothing about upper ones;
circular imports are impossible). Python 3.8+, standard library only.

- **L0 — config.py.** Version, path constants, cloud and E2E
  parameters (PROVIDER_YANDEX / PROVIDER_GDRIVE, E2E_MAGIC = b"NPPK1",
  E2E_PBKDF2_ITERS = 200000), timers, fonts, THEMES.
- **L1 — storage.py.** All local JSON I/O; atomic writes, the backup
  ring, daily snapshots, DPAPI secret encryption, E2E master password
  storage, the selected cloud provider; tkinter/urllib imports
  forbidden.
- **L1/L2 — sync.py.** The CloudProvider interface and the provider
  registry; YandexDiskProvider and GoogleDriveProvider; three-way
  merge (plan_merge / _merge_apply); transparent NPPK1 encryption on
  upload and decryption on download.
- **L2 — localization.py.** LocalizationManager, localization.json,
  OS language detection, tr() with the fallback
  "active → en → ru → key".
- **L2 — gdrive_oauth.py.** Google Drive OAuth 2.0 PKCE (S256,
  RFC 7636), a one-shot local HTTP server on 127.0.0.1, token bundle
  storage and automatic refresh.
- **L2 — e2e_crypto.py.** NPPK1 encryption/decryption
  (encrypt_bytes / decrypt_bytes / is_encrypted_blob), Encrypt-then-MAC.
- **UI — dialogs.py.** All custom themed modal dialogs on Toplevel:
  gdrive_connect_dialog, e2e_setup_dialog, e2e_unlock_dialog,
  connect_dialog, first_run_wizard, show_message / ask_confirm, etc.
- **L1 — win_integration.py.** System tray, single instance,
  autostart, clamp_window_to_monitors(); stdlib + ctypes + winreg.
- **UI — note_app_v60.py (entry point).** The main window: editor,
  search, themes, event queue, the Options menu (Sync, Sort, Startup
  note, Theme, Language, Windows, Exit).

All network calls run in a background thread; the UI updates through
an event queue; any request timeout is 10 s (REQUEST_TIMEOUT).

## Roadmap

1. **v60 (current milestone) — desktop polish + Evernote import +
   NotesPPK.exe:**
   - Stage 1: an import module for Evernote notes (.enex — XML/ENML)
     and .txt/.md files on pure stdlib (xml.etree.ElementTree +
     html.parser), preserving titles, paragraphs, lists and dates,
     plus the "Options → Import notes…" menu item and ru/en
     localization keys;
   - Stage 2: create a free OAuth Client ID (Desktop app) in Google
     Cloud Console and run a live test of Google Drive appDataFolder
     + NPPK1 E2E encryption;
   - Stage 3: migrate the user's real note base from Evernote, daily
     battle testing, fix all found bugs and UX remarks, and a test
     build of the standalone NotesPPK.exe (PyInstaller).
2. **v61 — NotesPPK client for Android 11:**
   - set up a lightweight console Android build environment (JDK +
     Android SDK Command-Line Tools + Gradle, without the heavy
     Android Studio);
   - implement the Android client with full compatibility: the
     notes_data.json format, the NPPK1 container (notes_data.enc via
     the standard javax.crypto), the Yandex.Disk and Google Drive
     appDataFolder clouds, the three-way merge algorithm and the
     localization.json keys.
3. **v62 — final release of the whole NotesPPK ecosystem v1.0:**
   a full security and stability audit; the final distributions
   NotesPPK.exe (Windows) and NotesPPK.apk (Android); final
   documentation (README.md, PROJECT.md, SPEC.md).
