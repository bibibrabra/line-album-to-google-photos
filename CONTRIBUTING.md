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

## Commit messages / Commit 訊息

This project follows [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/).
本專案採用 [Conventional Commits](https://www.conventionalcommits.org/zh-hant/v1.0.0/) 規範。

```
<type>(<optional scope>): <description>
```

- Write the description in the imperative mood: `add`, not `added` or `adds`.
  描述用英文祈使句（寫 `add`，不寫 `added` 或 `adds`）。
- Start lowercase, no trailing period, 50 characters or fewer (hard limit 72).
  小寫開頭、結尾不加句號，50 字元以內（最多 72）。
- Mark breaking changes with `!`, e.g. `feat!: drop Python 3.8 support`.
  會破壞舊用法的改動在類型後加 `!`，例如 `feat!: drop Python 3.8 support`。
- Optional scopes: `cli`, `upload`, `auth`, `readme`, `ci`.
  範圍可省略，常用：`cli`、`upload`、`auth`、`readme`、`ci`。

| Type 類型 | Use for 用途 | Example 範例 |
|---|---|---|
| `feat` | New feature 新功能 | `feat(cli): add --dry-run preview mode` |
| `fix` | Bug fix 修正錯誤 | `fix(upload): retry expired upload tokens` |
| `docs` | Documentation only 只改文件 | `docs: add dry-run demo GIF` |
| `test` | Tests 測試 | `test: cover resume after interruption` |
| `ci` | CI configuration 自動測試設定 | `ci: pin runner to Ubuntu 24.04 for Python 3.9` |
| `refactor` | Code change, same behavior 重構、功能不變 | `refactor: split auth into its own module` |
| `chore` | Maintenance, dependencies 雜務、套件更新 | `chore: bump google-auth to 2.x` |

## Pull requests / 合併申請

- Use the same format for the PR title. PRs are squash-merged, and the PR title becomes the single commit on `main`.
  PR 標題使用相同格式。本專案以 squash 合併，PR 標題會成為 `main` 上的那一筆 commit。
- If a PR mixes several kinds of change, pick the main type and list the rest in the description.
  一個 PR 含多種改動時，標題用最主要的類型，其餘寫在說明中。
- The PR description becomes the commit body, so use three sections:
  PR 說明會成為 commit 內文，請分三段：
  - **Summary** — what changed and why / 改了什麼、為什麼
  - **Test plan** — how you verified it / 如何驗證
  - **Notes** — anything reviewers should know, including Google Photos API constraints / 注意事項（含 Google Photos API 限制）

Example squash commit / squash 合併範例：

```
feat: package LINE album backup as an installable CLI (#1)

- feat(cli): add line-to-gphotos entry point with dry-run, resume, dedupe
- test: add 25 unit tests with mocked Google Photos API
- docs: add English + 繁中 README, MIT license, changelog
- ci: pin runner to Ubuntu 24.04 for Python 3.9
```
