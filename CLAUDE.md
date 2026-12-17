# Stock Paste USD — 作業ルール（Claude / Claude Code 共通）

返答は必ず日本語。作業前に `docs/RELEASE_PLAN.md`（計画）と `docs/PROGRESS.md`（進捗）を読む。

## やってよいこと / いけないこと
- 承認範囲: P0〜P5（RELEASE_PLAN §1）。フェーズごとに止まらず進めてよい。Houdini の作業は今回しない（後日ユーザーが学校ライセンスで）
- 止まってユーザーに聞くのは: GitHub への push / Release、計画に無い大きな判断、ユーザーのファイルを消す・上書きするとき
- **ユーザーのシーン・プロジェクトを変更・保存しない**。検証は `D:\StockPasteUSD\_test\` 以下のテスト用シーン / テスト用 Unity・Unreal プロジェクトで行う
- GitHub への push・Release の更新はユーザーの確認後
- Houdini のライセンス制限（Apprentice/Indie の USD 書き出し制限）を回避する実装はしない
- 推測で数値（換算係数など）を決めない。出典 URL か実測記録を残す

## 外部レビュー（Codex / ChatGPT）の指摘の扱い ── 絶対に守る（ユーザー指示 2026-12-17）
- 指摘は `D:\StockPasteUSD\_review\codex_*.md` に置かれる。**指摘をそのまま直してはいけない**
- 1 件ずつ必ずこの順で: ① 指摘されたコードを自分で読む → ② 本当に起きるかを再現する（単体テスト・最小の USD・テスト用シーンで実際に動かす。再現できないものは直さない）→ ③ 再現できたものだけ直す → ④ 直ったことを同じ再現手順で確認する
- 判定を `D:\StockPasteUSD\_review\triage_<日付>.md` に 1 件 1 行で残す: 番号・判定（本物 / 誤り / 要確認）・根拠（再現手順と結果）・対応（直したファイル or 直さない理由）
- 「要確認」（再現に DCC の版・ライセンス・他人の PC 環境が要るもの等）は直さずに残し、ユーザーに報告する
- 提案（ideas）は実装しない。価値と手間の見立てを triage に書き、ユーザーが選んだものだけやる
- Codex にコードを書き換えさせない（Codex は読み取り専用で使う）

## Codex との引き継ぎ（2026-12-17）
- Claude の上限などで Codex（ChatGPT）に引き継ぐことがある。約束は `docs/HANDOFF.md`（同時に動かさない・「いま作業中」欄・相互チェック）。Codex 用のルールは `AGENTS.md`
- 区切りで止めるとき・上限が近いときは、`PROGRESS.md` の先頭に「どこまで・次に何を・直したファイル」を書いておく（いつ切り替わってもよいように）
- 戻ってきたら、`PROGRESS.md` の `（Codex）` の項目と、そこに列挙されたファイルを「外部レビューの扱い」と同じ手順で点検してから続ける

## 場所
- リポジトリ: github sei071966719-cyber/USD_Stock（MIT）。main = 最新リリース
- PC 側: 開発版 `D:\StockPasteUSD\v<版>\`（作業ドライブは D。過去版 v3.x は C:\Users\seiya719\StockPasteUSD）、インストール先 `C:\ProgramData\StockPasteUSD`、テスト `D:\StockPasteUSD\_test\`（過去のテスト資産は C:\Users\seiya719\StockPasteUSD\_test に残っている。読むのは可）
- dcc-mcp: `C:\tools\dcc-mcp`（別ツール。変更前にバックアップ）
- ポート: maya 52100 / blender 52101 / houdini 52102 / max 52103 / painter 52104 / unreal 52105 / unity 52106 / nuke 52107

## 技術的な注意（過去にハマったもの）
- Maya のブリッジから他ソフトを起動するときは環境変数 PXR_* / MAYA_* / PYTHON* / XBMLANGPATH / USD 系を消す（Blender の USD が Adsk の resolver で壊れる）。Maya は HOME を Documents にする点にも注意
- Unity への dcc_execute_python は C#。毎回再コンパイル。dcc_wait は Unity 不可
- Unreal はビューポート取得不可 → capture_window
- 頂点キャッシュは fps ごとに別ファイル（`pointcache_<up>_<fps>fps`）
- PowerShell 5 の `Out-File -Encoding UTF8` は BOM 付き。.pth や Python が読むファイルに BOM を付けない
- 共通マテリアルの v1 ↔ v2 変換は `stock_paste_usd/matlang/schema.py`（upgrade / to_v1 / for_host / from_host）の 1 か所に集める
- 単体テスト: `python tests/test_matlang_schema.py`（pxr 不要）。pxr 込みは mayapy / Blender で

## 進め方
1. 変更はリポジトリ（/home/claude/usd_stock）で行い、PC には `v<版>` フォルダへ反映 → install.ps1 で入れる
2. 各ホストの変更は MCP で実機確認。確認結果は `_test\matrix\<機能>_<DCC>.md` に残す
3. `docs/PROGRESS.md` を作業の区切りごとに更新（何を・どこまで・次に何を）
4. 版を上げたら README の変更履歴、`core.VERSION`、Setup.exe を更新
