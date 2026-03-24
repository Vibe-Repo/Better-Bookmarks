# Better-Collection

CLI tool to clean Pixiv bookmarks by removing entries that match AI-related rules, custom tags, or deleted/non-public works.

## What it does

- Authenticates to Pixiv using browser login (`gppt` flow)
- Scans your bookmarked illustrations
- Deletes items that match these conditions:
  - tagged with `AI`
  - tagged with your custom tags
  - AI level match (`Normal`/`Advance`)
  - deleted, private, or otherwise non-public entries
- Writes a cleanup log file like `cleanup_YYYYMMDD_HHMMSS.log`

## Requirements

- Python 3.10+
- `uv` installed (`https://docs.astral.sh/uv/`)
- A Pixiv account you can log in with in browser

## Run Tutorial

1. Sync dependencies with `uv`.

```bash
uv sync
```

2. Run the CLI with `uv`.

```bash
uv run main.py
```

3. Follow prompts in terminal:

- `AI level [Normal/Advance]` (default: `Normal`)
- `Workspace [Public/Private/Both]` (default: `Public`)
- `Extra tags to match (comma-separated, optional)`

The tool opens a browser for Pixiv login if needed, then starts scanning and deleting matching bookmarks.

## Output Files

- `auth_cache.json`: cached auth token and cookies for reuse
- `cleanup_*.log`: list of removed bookmark IDs, titles, and author IDs

## Safety Notes

- Deletions are real and immediate.
- Start with `Workspace = Public` if you want a safer first run.
- Keep `auth_cache.json` private.
