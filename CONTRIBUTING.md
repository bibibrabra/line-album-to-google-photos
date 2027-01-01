# Contributing

Thanks for helping improve this tool.

## Setup

```bash
bash setup.sh
.venv/bin/python -m unittest discover -s tests -v
```

Tests mock HTTP and never call the Google Photos API.

## Guidelines

- Keep the runtime dependency-light and compatible with Python 3.9+.
- Do not commit `client_secret*.json`, `token.json`, `state.json`, `failures*.csv`, or anything under `exports/`.
- Use generic album names in docs, tests, and sample output.
- Prefer a failing unit test before changing upload, resume, or quota behavior.

## Pull requests

Describe the user-facing change, how you tested it, and any Google Photos API constraint that motivated the edit.
