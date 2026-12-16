# Stock Paste USD — 作業ルール（Claude / Claude Code 共通）

返答は必ず日本語。作業前に `docs/RELEASE_PLAN.md`（計画）と `docs/PROGRESS.md`（進捗）を読む。

## やってよいこと / いけないこと
- 承認範囲: P0〜P5（RELEASE_PLAN §1）。フェーズごとに止まらず進めてよい。Houdini の作業は今回しない（後日ユーザーが学校ライセンスで）
- 止まってユーザーに聞くのは: GitHub への push / Release、計画に無い大きな判断、ユーザーのファイルを消す・上書きするとき
- **ユーザーのシーン・プロジェクトを変更・保存しない**。検証は `C:\Users\seiya719\StockPasteUSD\_test\` 以下のテスト用シーン / テスト用 Unity・Unreal プロジェクトで行う
- GitHub への push・Release の更新はユーザーの確認後
- Houdini のライセンス制限（Apprentice/Indie の USD 書き出し制限）を回避する実装はしない
- 推測で数値（換算係数など）を決めない。出典 URL か実測記録を残す

## 場所
- リポジトリ: github sei071966719-cyber/USD_Stock（MIT）。main = 最新リリース
- PC 側: 開発版 `C:\Users\seiya719\StockPasteUSD\v<版>\`、インストール先 `C:\ProgramData\StockPasteUSD`、テスト `...\StockPasteUSD\_test\`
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
