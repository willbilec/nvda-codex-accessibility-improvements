# Development Notes

## Source Control

- Commit source, tests, packaging metadata, and documentation.
- Do not commit `codex-html-reference/`; it is local reference material.
- Do not commit `dist/`; build artifacts belong in GitHub releases instead.

## Build Checklist

1. Run `python .\tests\test_codex_accessibility.py`.
2. Run `python .\build_addon.py`.
3. Confirm the expected package appears in `dist\`.

## Release Checklist

1. Create or update the GitHub release tag for the add-on version.
2. Upload the matching `dist\codexAccessibility-<version>.nvda-addon` package.
3. Keep `manifest.ini`, `addonInfo.py`, and the release tag version aligned.
