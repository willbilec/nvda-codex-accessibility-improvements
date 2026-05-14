# NVDA Codex Accessibility Improvements

NVDA Codex Accessibility Improvements is an NVDA add-on for the Codex desktop
app on Windows. It improves screen-reader access without modifying Codex's
accessibility tree directly.

The add-on focuses on:

- An accessible mirror of the top application menus.
- Project and thread browsing from Codex's saved local state.
- Transcript message navigation by role.
- Spoken Codex usage-limit summaries.

The package intentionally ships as a global plugin only. It does not install an
NVDA app module for `Codex.exe`, which avoids interfering with normal Codex
interaction.

## Features

- `NVDA+Alt+C` opens an accessible mirror of the Codex top menus.
- `NVDA+Alt+P` opens an accessible project picker with project and thread lists.
- `NVDA+Alt+DownArrow` moves to the next Codex transcript message.
- `NVDA+Alt+UpArrow` moves to the previous Codex transcript message.
- `NVDA+Alt+Space` repeats the current transcript message.
- `NVDA+Alt+U` reports current 5-hour and weekly Codex usage limits.
- `NVDA+Alt+D` reports transcript or debug information.

## How It Works

The working add-on is [`addon/globalPlugins/codexAccessibility.py`](./addon/globalPlugins/codexAccessibility.py).
It registers NVDA gestures, checks whether Codex is the active application when
needed, and reads Codex's saved session data to provide speech-only transcript
navigation.

Codex session logs are read from `%USERPROFILE%\.codex\sessions`. The add-on
extracts `response_item` records and speaks them as user, assistant, or system
messages without trying to rewrite the live Codex webview.

## Repository Layout

- `addon/globalPlugins/codexAccessibility.py`: main NVDA global plugin.
- `tests/test_codex_accessibility.py`: focused regression tests.
- `doc/en/readme.html`: packaged help shown by NVDA.
- `build_addon.py`: package builder for the distributable add-on.
- `docs/development.md`: repo-specific build and release notes.
- `dist/`: local build output, intentionally ignored in git.
- `codex-html-reference/`: local reference material, intentionally ignored in git.

## Build

```powershell
python .\build_addon.py
```

The generated `.nvda-addon` file is written to `dist`.

## Test

```powershell
python .\tests\test_codex_accessibility.py
```

## Install

1. Build the package or use the current file in `dist`.
2. Open the `.nvda-addon` file with NVDA.
3. Restart NVDA when prompted.
4. Focus Codex.
5. Press `NVDA+Alt+D` to confirm the add-on can read transcript data.

## Releases

GitHub releases should attach the current
`dist\codexAccessibility-<version>.nvda-addon` package as the downloadable
install asset.

## Known Limits

- Message navigation is based on Codex's local log files, not the live DOM.
- The add-on cannot create real headings in Codex's webview without Codex-side
  HTML or ARIA changes.
- The menu mirror can only activate commands that have reliable keyboard
  shortcuts.
- If Codex changes its local session log format or location, transcript
  navigation may need an update.
