# Stock Paste USD — Codex 用の作業ルール

返答・記録はすべて日本語。**このリポジトリの作業ルールの本体は `CLAUDE.md`。最初に全部読み、書いてあることをすべて守ること**（「Claude」と書いてある所は自分のことと読み替える）。
続けて `docs/RELEASE_PLAN.md`（計画）→ `docs/PROGRESS.md`（先頭から、どこまで終わったか・次に何をするか）→ `docs/HANDOFF.md`（引き継ぎの約束）を読む。

## あなた（Codex）の担当（2026-12-19）
- **UI の実装と確認作業**。範囲と点検の約束は CLAUDE.md の「役割分担」。UI 以外のコードは変えない（見つけた問題は `D:\StockPasteUSD\_review\` に書いて Claude Code に渡す）

- **自分で書いたコードは、Claude の確認（`D:\StockPasteUSD\_review\codex_code_checked.md` に記録）が済むまで実行しない**

## Codex が引き継いだときの追加ルール
- **Claude Code と同時に動かない。** 作業を始める前に `docs/HANDOFF.md` の「いま作業中」欄を確認し、`Codex` に書き換えてから始める。Claude Code が作業中なら何も変えずに止まる
- `docs/PROGRESS.md` に書く項目の見出しには `（Codex）` を付ける。直したファイルは全部列挙する（この PC には git が無く、後で Claude が見直すため）
- Claude Code の途中の作業を引き継ぐときは、`PROGRESS.md` の「次」から始める。やり方を大きく変えたくなったら、変えずにメモを残して止まる
- DCC の操作は MCP の `dcc` サーバー（Maya / Blender / 3ds Max / Painter / Unity / Unreal / Nuke）で行う。ユーザーのシーン・プロジェクトは変えない（CLAUDE.md）
- GitHub への push・Release はしない
- 区切りで止めるときは `docs/HANDOFF.md` の「いま作業中」を `なし` に戻し、「次にやること」を書く
