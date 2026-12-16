# 進捗ログ

新しい順に書く。1 項目 = 日付・フェーズ・やったこと・次にやること。

## 2026-12-16 P1 着手（ブランチ v4-dev）
- 追加: `stock_paste_usd/matlang/`（`schema.py` 意味層・`units.py` 単位）、`tests/test_matlang_schema.py`（10 本 OK、pxr 不要）
- 決めたこと（出典つき）
  - パラメータは OpenPBR 1.1.2 の 37 個そのまま。長さ cm・薄膜 µm・発光 nits
  - 発光の基準: 単位なし 1.0 = 1000 nits（Arnold Core 7.3.4.0 の nits_per_unit 既定値。v3.x の Maya/Max 実装と同じ）
  - v1 → v2 で既定値が変わる 2 つ（sheen_roughness 0.3→fuzz 0.5、coat_ior 1.5→1.6）は、ローブが効いているときだけ v1 の値を明示して意味を保つ
- 移行の方式: 保存は v2。ホストは `MATLANG = 2` を宣言するまで `schema.for_host()` で v1 の写しを受け取る（v2 だけの値は `_v2_only` に退避）→ 全ホスト初日から壊れない
- **次**: ① core.py のストック／ペースト経路に `from_host` / `for_host` を入れる ② usdkit に mtlx（ND_open_pbr_surface_surfaceshader）render context の書き出し・読み込み ③ PC 上の mayapy / Blender で pxr 込みテスト ④ ホストを 1 本ずつ v2 化（Maya → Blender → Max → Houdini → Unreal → Unity）

## 2026-12-16 計画作成
- `docs/RELEASE_PLAN.md`・`CLAUDE.md` を作成。ユーザー指示: 「全部やる。根本の共通言語を最初に」
- 接続確認の結果（作業前の状態）
  - Unity 6000.6.9f1（My project）: MCP 接続 OK、C# 実行 OK、Stock USD メニュー OK
  - Unreal 5.7.4（MyProject）: 接続 OK、Python OK、StockUSD メニュー OK、pxr 0.25.8
  - Houdini 21.0.631: 接続 OK、**Apprentice ライセンス**（ストック＝書き出し不可、ペースト可）
- 次: P0（テスト基盤）→ P1（共通言語 v2 意味層＋単位）
