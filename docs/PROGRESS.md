# 進捗ログ

新しい順に書く。1 項目 = 日付・フェーズ・やったこと・次にやること。

## 2026-12-20 03:25 v4.3.1: Max の動きだけ貼るの自動の戻し・UI B（Stock の表記・点検 7 件）の取り込み（Claude Code。ここで止める）
### 1. 自動レビュー 2340（4 件・テスト用の道具）→ `_review\auto\triage_20261220_0215.md`
- 4 件とも本物。tests/dcc/unreal_accuracy.py（読み直しで記録が消える・作ったフォルダの後始末・自分の作ったものだけ高精度）、tests/dcc/ue_accuracy.py（失敗で後始末・部品の対応の重複/欠け・面の向きを三角形ごと）を直して同じ再現で確認
### 2. 3ds Max「動きだけ貼る」の自動の戻し（R48）
- 再現: テスト用シーン（実リグ）で 3 フレーム目にわざと例外 → 直す前は 297 ノードにキーが 6 個ずつ残った
- 直した: host_max.py `_AnimRollback`・`apply_animation`・`_apply_animation_body`・`_apply_animation_write`・`_ANIM_SIG_MXS`
  - 元に戻すの記録が開いていなければ theHold.Begin → 失敗で Cancel（キー・姿勢とも完全に元通り）
  - 開いていれば（スクリプトの中など。Cancel すると貼る前の操作まで戻ったので使わない）貼る前の写しで戻す: キーのあったノードは写したコントローラー、キーの無かったノードはキーを消してコントローラーの値を戻す
  - 戻せなかったものがあれば名前を出して知らせる。成功のときは前と同じ
- 試した中でだめだったもの（記録）: ノードの transform のコントローラーごと入れ替え → 凍結した変換で 4.1 単位ずれ／世界の行列で戻す → 1e-7 の丸め／末端のコントローラーだけ入れ替え → 回転がずれる
- 回帰テスト: X13_anim_failure_rolls_back（記録が開いていない: キー・姿勢とも差 0）、X13b_…_hold_open（記録が開いている: キーは同じ、姿勢は相対 9e-6 = MAXScript の表示の有効 6 桁の丸め以内、基準 1e-5）。REGRESSION.md に R48・R49
### 3. UI B（Codex の `_ui_b\work`: Store → Stock・`ui_a_review_20261219.md` の 7 件）
- 差分を全部読んだ: Python・.ms・Export.cs は文字列以外のトークン列が base と同一、StockPasteUsd.cs は表示 2 か所＋Settings の幅を CalcSize にする 3 行、BOM・改行・文字化けなし、変わった文字列はどこからも名前で参照されていない → `_review\codex_code_checked.md` に 4 行
- 取り込み: 11 ファイル（README・max/stockPasteUSD_startup.ms・host_blender/maya/nuke/painter/unreal.py・ui.py・ui_tk.py・unity/StockPasteUsd.cs・StockPasteUsdExport.cs）。3 方向で衝突 0、work と同一。docs は取り込まない
- 画面 `_test\matrix\ui_b\ui_b_capture.md`: Unity（Settings ▾ が欠けない・メニュー Stock Selection・コンパイル OK）・Unreal・Maya・Max・Blender すべて「Stock」。ユーザーのシーンには触れていない
### 4. 確認と配布物
- `--full --strict`: **85 件すべて PASS**（527 秒）`_test\regression_full_20261220_032017.log`
- 版 4.3.1: 1 ファイルずつ Edit（__init__.py・Maya プラグイン・Setup.cs 2 か所・StockPasteUsd.cs・install.ps1・Blender の bl_info・README の題と .mod の行と v4.3.1 の節）→ 書き換え前との差分が版の行だけ・構文 OK。Setup.exe 4.3.1.0
- `D:\StockPasteUSD\StockPasteUSD_v4.3.1.zip`（63 ファイル）SHA256 `AAB12B85D86C45A136923F7D3C21FE1DA79EB5DCC265FAF6E8B7EE99F8F01283`、`D:\StockPasteUSD\RELEASE_NOTES_v4.3.1.md`（v4.0.0 からのまとめ。GitHub の Release の本文にそのまま使える）
- 展開 `_test\unzip_v431_20261220_032025` → -List OK → ProgramData をバックアップ `_test\backup_programdata_20261220_032025` → `install.ps1 -Targets blender:5.2`（0）→ zip と一致（インストーラ自身の 8 個と .gitignore は前と同じく写さない）→ Setup.exe の題「Stock Paste USD 4.3.1 セットアップ」
- GitHub への push・Release はしていない（チャット側の Claude）
### 直したファイル
stock_paste_usd/host_max.py、tests/dcc/max_regression.py、tests/dcc/unreal_accuracy.py、tests/dcc/ue_accuracy.py、tests/REGRESSION.md、版の 7 ファイル、UI B の 11 ファイル、StockPasteUSD_Setup.exe
### 次にやること
- Codex: host_max.py の戻しの点検（Claude Code の変更）
- 要確認のまま: Control Rig の骨の位置 0.023 cm（v4.3.0 から）

## 2026-12-19 23:40 v4.3.0: UE 5.7 の精度・A 案（UI の英語化）の取り込み・自動レビュー 7 件（Claude Code。ここで止める）
### 1. UE 5.7 の精度（`_test\ue57_accuracy\ue57_accuracy.md` の末尾に「結果」の表 74 行）
- 測り方: `tests/dcc/ue_accuracy.py`（pxr で元の USD を評価）＋ `tests/dcc/unreal_accuracy.py`（テスト用 SPU_Test の中）。最終の通し `_test\ue57_accuracy\run_final_20261219_225910`
- 結果: モデル 16 合格＋仕様の制限 2（法線 8 bit 0.28°。16 bit で 0.0013°）／スキン＋骨 4 合格＋仕様の制限 1（f164 の w≈0 で 0.017 cm）／カメラ 18 合格／ライト 7 合格／材質 15 合格＋仕様の制限 1（Rec.709 外の基本色）／頂点キャッシュ 3 合格＋欠測 1（頂点を読む API 無し）／**Control Rig 5 合格＋不合格 1（骨の位置 0.023 cm。回転・変形した点は基準内）→ 要確認（原因未特定・直していない）**
- 直したもの（再現 → 直す → 同じ手順で再測定）:
  - アニメーションの圧縮が ACL（非可逆）で骨 0.19°・点 0.97 cm → 劣化しない圧縮設定を作って付ける（`_set_lossless_bone_compression`。set_editor_property で再圧縮まで）→ 0.027°・0.018 cm
  - 正投影の幅のアニメが最初の値だけ（600 cm ずれ）→ OrthoWidth の float トラック（`_ortho_width_track`）→ 0.00002 cm
- 回帰テスト: E07（圧縮設定）・E08（正投影の幅のトラック）・E09_accuracy_<機能>（--full で精度を測る。Control Rig は除く）、REGRESSION.md に R45〜R47 と「Unreal の貼り付け精度」の節
### 2. A 案（UI の英語化）
- Codex の `_ui_a\work` の差分 14 ファイルを全部読んだ（文字列以外のトークン列が base と同一・構文・BOM/改行・文字化けを機械照合、変わった文字列は全部目で確認）→ `_review\codex_code_checked.md` に 13 行
- 取り込み: コード 11 ファイル全部（v4.0 の host_unreal.py は UE 精度の修正と 3 方向で合成・衝突 0）、README は 92 行（6 行は取り込まず）。docs は取り込まない
- 直してほしいもの → `_review\ui_a_review_20261219.md`（Codex 向け: README の誤置換・過去の版の見出しの書き換え、Painter の日本語の残り、**Unity の「Settings」ボタンの幅が足りず切れる**）
- 画面の確認 `_test\matrix\ui_a\ui_a_capture.md`: Unreal・Unity はテスト用プロジェクトで撮影、Maya・Max は mayapy で ui.py の窓を組み立てて画像と全メニューの文字、Blender は自分で起動した Blender（新規・保存しない）。ユーザーの Maya / Max / Blender には触れていない
### 3. 自動レビュー 1833（3 件）・2153（4 件）の判定 → `_review\auto\triage_20261219_2318.md`
- 7 件とも再現して直し、同じ再現で確認（再現スクリプト `_test\review_20261219\repro_auto*.py`・`repro_auto_unity_udim.cs.txt`）。2153-2 は Max の API が実際に失敗する条件だけ要確認
### 4. 回帰テスト
- 単体: test_matlang_schema 17・test_usdkit_fast 10・test_regression_core 5 すべて PASS
- `--full --strict`（全部を直したあと）: **83 件すべて PASS**（FAIL・ERROR・SKIP 0、535 秒）`_test\regression_full_20261219_232959.log`。E07・E08・E09（モデル・スキン＋骨・カメラ・ライト・材質・頂点キャッシュ）、Max X08〜X12、Unity U14〜U16 を含む
- その前の通し（自動レビューの修正の前）は Unreal がメモリ 28 GB で SKIP → テスト用 Unreal を再起動して流し直した
### 5. v4.3.0 の配布物
- 版: 1 ファイルずつ Edit（stock_paste_usd/__init__.py・maya/plug-ins/stockPasteUSD.py・setup_src/StockPasteUSD_Setup.cs 2 か所・unity/StockPasteUsd.cs・install.ps1・blender の bl_info・README）→ 置き換え前との差分が版の行だけ・Python の構文・PowerShell の構文エラー 0 を確認。Setup.exe を build_setup.bat で作り直し（4.3.0.0）
- `D:\StockPasteUSD\StockPasteUSD_v4.3.0.zip`（63 ファイル。開発用は入れない）、SHA256 `CB0F7CF335D7DBFC243D231ABFE71689775C2B086301444396ADF442AE04CBA5`（`.sha256` も）、`D:\StockPasteUSD\RELEASE_NOTES_v4.3.0.md`
- 展開（`_test\unzip_v430_20261219_233927`）→ `install.ps1 -List` OK → ProgramData をバックアップ（`_test\backup_programdata_20261219_233927`）→ `install.ps1 -Targets blender:5.2`（終了コード 0）→ 入れたものが zip と一致（違うのはインストーラが自分では写さない install.ps1 など 8 個。12/06 のまま、前の版と同じ）→ Setup.exe が「Stock Paste USD 4.3.0 セットアップ」で起動
- GitHub への push・Release はしていない（ユーザーが後で）
### 次にやること
- Codex: `_review\ui_a_review_20261219.md` の 7 件（README の 6 行・Painter・Unity の Settings の幅）
- Control Rig の 0.023 cm の原因（要確認。ベイクの経路で局所回転に 0.016° の飛び）
- 自動レビュー 2153-2 の Max の API が実際に失敗する条件（要確認）
### 気づいたこと
- 画面に「オートデスク MAYA 2026 エラー報告」の窓が 30 個以上出たまま（今日の mayapy のテストで落ちたぶん。今回の撮影の試しで 1 つ増えた）。閉じてよいかはユーザーに任せる
- Blender の撮影の 1 回目で `bpy.ops.wm.quit_blender` を使ったため、Blender が `%TEMP%\quit.blend` を書いた（2 回目からは os._exit）
- テスト用 Unreal は 28 GB で SKIP になったので再起動した（「パッケージを復元」は Esc でスキップ。中身はテストの貼り付けの残りだけ）
### 直したファイル（全部）
- 本体: stock_paste_usd/host_unreal.py（圧縮設定・正投影の幅・メニューの英語名）・stock_paste_usd/core.py（失敗の知らせにホストの警告）・stock_paste_usd/host_max.py（インスタンスを調べられない記録・Skin を読めないときの判断・A 案の表示名）・
  stock_paste_usd/ui.py・ui_tk.py・host_blender.py・host_maya.py・host_nuke.py・host_painter.py（A 案の表示名）・stock_paste_usd/__init__.py（4.3.0）、
  unity/StockPasteUsd.cs（A 案・4.3.0）・unity/StockPasteUsdExport.cs（A 案・UDIM の 2 件）、max/stockPasteUSD_startup.ms（A 案）、maya/plug-ins/stockPasteUSD.py・blender/stock_paste_usd_addon/__init__.py・install.ps1・setup_src/StockPasteUSD_Setup.cs・StockPasteUSD_Setup.exe（4.3.0）、README.md
- テスト: tests/dcc/ue_accuracy.py・tests/dcc/unreal_accuracy.py（新規）・tests/dcc/unreal_regression.py（E07・E08）・tests/dcc/run_regression.py（E09・DONE の見方）・tests/dcc/run_speed.py・tests/dcc/speed_probe.py・tests/REGRESSION.md

## 2026-12-19 21:55 v4.2.0: Max の隠れた失敗・Codex 通し点検の判定・--full・配布物（Claude Code。ここで止める）
### 1. 3ds Max で失敗が黙って隠れていた 2 か所（ユーザー指示 19:14）
- 直す前に失敗を起こして再現（`max X09` / `X10` が FAIL）→ 直して同じテストで PASS
  - ストック時のインスタンスの一時的な個別化: 個別にしたその場で記録し、必ず finally で戻す。個別にできない・戻せないは「ストックを保存しました（要確認）」とストックの情報に出す（core が `o["warnings"]` を足す）。戻せずにストックも失敗したときは別に知らせる
  - マテリアルの割り当て: 組めないものだけ飛ばして残りは割り当て、最後に一覧で知らせる（前は pymxs.undo が例外を握りつぶし、残りも割り当てられず知らせも無かった）
### 2. Codex 通し点検 `_review\codex_verify_20261219_1911.md` の判定 → `_review\triage_codex_verify_20261219.md`
- 本物 9（01・02・03・04・05・08・09・10・11）→ 全部再現して直し、同じ手順で確認。07 は本物（グローバルの解放を直した）＋自動で戻すかは**要確認**。06 は誤り（上書きしても中身は同じバイト列、実測）
- Max の 03・07 と上の X09・X10 は、同じテストを**直す前のインストール版と開発版で流して比べた**（`_test\review_20261219\repro_codex1219_max.py`: 直す前 4 件 FAIL → 直した後 4 件 PASS）
- 直す途中で見つかったこと: UDIM のタイルの .mat に記録を付けると、書き出しの画像の入れ直しが `<UDIM>` のパスで「Illegal characters in path」で止まった（Unity の Mono）→ BundleSrc で `<UDIM>` を記号に置き換えて扱う。記録の画像の名前も書き出しと同じ `<UDIM>` の形に
- テスト用の UDIM のストックを作った: `_test\stocks\stocks\20261219_200000_udim01`（2 タイル・SSS とコート）
### 3. 回帰テスト
- `--full --strict`: 73 件中 72 PASS・ERROR 1（MUM1: mayapy が Arnold の読み込み中に止まった。揺れ）→ `--full --only maya,unity --strict` で 42 件全部 PASS（MUM1〜3 も）。普段の 12 件 PASS
- テスト用 Unreal のメモリが 21.7 GB で SKIP になったので、テスト用 Unreal（_test\unreal\SPU_Test）を再起動（「パッケージを復元」はスキップ。テストの残りのアセットだけ）→ Unreal も全部 PASS
- 実行役の直し: 書き間違えた `--only` は終了コード 2、`--strict` で SKIP があれば 3。mayapy が動きだけのストックを作れなかったら 1 回だけ流し直す（表示する）
### 4. v4.2.0 の配布物
- 版: stock_paste_usd/__init__.py・maya/plug-ins/stockPasteUSD.py・setup_src/StockPasteUSD_Setup.cs・unity/StockPasteUsd.cs・install.ps1・blender の bl_info・README（v4.2.0 の変更点・Maya の .mod の行）・StockPasteUSD_Setup.exe（4.2.0.0 を build_setup.bat で作り直し）
- `D:\StockPasteUSD\StockPasteUSD_v4.2.0.zip`（63 ファイル。CLAUDE.md・AGENTS.md・docs・tests・_claude_prompt*・.git・.claude・__pycache__ は入れない）、
  SHA256 `72D1163730EC3AC9874287DE260F444AEECD21CD3F9F89300C14D927018D11E9`（`.sha256` も置いた）、`D:\StockPasteUSD\RELEASE_NOTES_v4.2.0.md`
- 展開（`_test\unzip_v420_20261219_215214`）→ `install.ps1 -List` OK → ProgramData をバックアップ（`_test\backup_programdata_20261219_215214`）→ 展開したものから `install.ps1 -Targets blender:5.2`（終了コード 0）→ 入ったものが zip と一致・Setup.exe が「Stock Paste USD 4.2.0 セットアップ」で起動
- **注意（作業中の事故）**: 版の書き換えで PowerShell の配列が平たくなり、5 ファイル（install.ps1・Maya プラグイン・unity/StockPasteUsd.cs・Blender の __init__.py・stock_paste_usd/__init__.py）の 1 文字が全部置き換わった。
  壊す前と完全に同じ写し（ProgramData・4.1.1 の zip。同じ置き換えをすると今のファイルと一致することで確認）から戻し、版だけ Python で直した。Setup.cs は壊れていない（4.1.1 の zip との差は版の 2 行だけ）
- GitHub への push・Release はしていない（ユーザーが後で）
### 直したファイル（全部）
- 本体: stock_paste_usd/host_max.py・stock_paste_usd/core.py・stock_paste_usd/matlang/schema.py・stock_paste_usd/usdkit.py・stock_paste_usd/__init__.py、
  unity/StockPasteUsdMatLang.cs・StockPasteUsdMatStock.cs・StockPasteUsdMaterials.cs・StockPasteUsdExport.cs・StockPasteUsd.cs、maya/plug-ins/stockPasteUSD.py、blender/stock_paste_usd_addon/__init__.py、install.ps1、setup_src/StockPasteUSD_Setup.cs、StockPasteUSD_Setup.exe、README.md
- テスト: tests/dcc/max_regression.py（X09〜X12）・tests/dcc/unity_regression.cs.txt（U14〜U16・U09 の 0 件）・tests/dcc/run_regression.py・tests/test_matlang_schema.py（3 件）・tests/test_usdkit_fast.py（1 件）・tests/REGRESSION.md（R37〜R44）
- 記録・道具: _review/triage_codex_verify_20261219.md、_test/review_20261219/repro_codex1219_max.py、_test/stocks/stocks/20261219_200000_udim01
### 次（ユーザーに報告済み）
- 要確認: Max の「動きだけ貼る」が途中で止まったとき、書いたところまでのキーは残る（失敗は知らせる）。画面のある Max で Ctrl+Z 1 回で全部戻るか未確認。自動で戻すかはユーザーが決める
- Codex: 今回の本体の変更の点検（host_max.py・core.py・schema.py・Unity の C# 4 本）
- GitHub への push・Release（ユーザー）

## 2026-12-19 18:40 ストックとペーストの速さ・自動点検 1606 / 1625（Claude Code。ここで止める → Codex が点検）
### 直す前 → 直した後（秒。詳しくは `_test\matrix\speed.md`）
| ソフト・操作（実リグ rig） | 直す前 | 直した後 | 倍率 |
|---|---|---|---|
| Unreal ストック | 1.91 | 0.28 | 6.8 倍 |
| Blender ストック | 2.12 | 1.34 | 1.6 倍 |
| Maya ストック（mayapy） | 8.73 | 8.09 | 1.08 倍 |
| Max ストック | 1.71 | 1.62 | 1.06 倍 |
| Max 動きだけ貼る（適用） | 9.35 | 8.51 | 1.10 倍 |
| Unity ペースト（同じ時間帯に新旧の C# で） | 5.82 | 5.15 | 1.13 倍 |
| ペースト（Blender / Maya / Max / Unreal） | 1.3 / 2.5 / 14.7 / 14.5 | 変わらない | — |
- 速くならなかったところは、ほぼ各ソフトの USD の読み込み・画像のデコード・Max のキー作成（理由は speed.md の表）。
  前に書いた Unity の「13.45 秒」はエディターを起動して最初の貼り付けで、同じ条件で比べると 5.82 秒だった（画像の 2 回読み込みの差は小さかった）
- 直したこと: ① テクスチャのハッシュを並列に（usdkit `prehash_files`。覚えるのは 1 回のストックの中だけ）② numpy の無いときの一括処理（Unreal）
  ③ Unity: オパシティの画像をまとめて作る・画像の使い方を Refresh の前に決める ④ Max の動きの書き込みを MAXScript の 1 関数に（結果は差 0.0）
- **ついでに直った不具合**: Max で「キーを消す → 動きを貼る → リセット」で MAXScript の GC エラー 14 件・続けて貼ると止まる → ④で 0 件（triage の追加 2）
### 自動点検 1606 / 1625
- `_review\auto\triage_20261219_1650.md`: 1606-1〜5・1625-1〜3 すべて本物 → 直して同じ再現で確認。追加 1（pymxs.undo が例外を握りつぶす → apply_animation だけ `_undo_raise`）・追加 2（上）
- 要確認として報告: host_max.py のほかの `pymxs.undo`（書き出しのインスタンスの一時変更・マテリアルの割り当て）も例外を握りつぶしている。直すと振る舞いが変わるので今回は触っていない
### テスト
- `--full`: Unity / Unreal を含め 62 PASS ＋ ERROR 1（mayapy が動きだけのストックを作る途中で落ちた。直接流すと作れた → 揺れ）→ Blender / Maya / Max をもう一度 `--full`: 45 件全部 PASS（B09 / M07 / X08 も）。普段の 12 件 PASS
- インストール先を更新（バックアップ `_test\backup_programdata_20261219_183248`、install.ps1 -Targets blender:5.2）。版は 4.1.1 のまま、push・Release なし
### 直したファイル（全部）
- 本体: stock_paste_usd/usdkit.py・stock_paste_usd/host_max.py・unity/StockPasteUsd.cs・unity/StockPasteUsdMaterials.cs・unity/StockPasteUsdExport.cs・unity/StockPasteUsdAnim.cs
- テスト: tests/test_texcache.py・tests/test_usdkit_fast.py（新規）・tests/dcc/run_speed.py（新規）・tests/dcc/speed_probe.py（新規）・tests/dcc/unity_speed.cs.txt（新規）・
  tests/dcc/run_regression.py・tests/dcc/unreal_rig.py・tests/dcc/unreal_regression.py・tests/dcc/maya_unity_maya.py・tests/REGRESSION.md（R34〜R36）
- 記録: _test/matrix/speed.md・speed_*.jsonl、_review/auto/triage_20261219_1650.md、再現の道具 `_test\review_20261219\`（Codex は実行前に読むこと）
### 次
- Codex: 上の本体の変更の点検（特に host_max.py の MAXScript の関数・usdkit のハッシュの覚え方・Unity の PrepackBaseAlpha）
- 速さの残り（やるなら）: Unreal のテクスチャのまとめ読み込み（約 0.9 秒）、Maya の mayapy のときだけ並列評価（約 2.6 秒）

## 2026-12-19 16:30 続き: 見つかった不具合の修正と --full 全部 PASS（Claude Code）
- ユーザーがソフトを落としたので、Unity（_test\unity\SPU_Test_URP）・Unreal（_test\unreal\SPU_Test）・Blender・3ds Max を起動し直して再開
- 自動点検 `review_20261219_1248.md`（4 件）: 全部本物。再現 → 修正 → 同じ手順で確認。判定 `_review\auto\triage_20261219_1248.md`
  - unity/StockPasteUsdExport.cs（BundleSrc の ./textures/・src の画像・OriginDir）、unity/StockPasteUsdMaterials.cs（記録の dir をプロジェクトからの相対に）、tests/dcc/pc_reference.py（同じ名前のメッシュで止める）
- **新しいテストで見つかった不具合 2 件を修正**
  - 3ds Max の動きだけ貼る: 今の姿勢をバインドとみなして、骨が最大 4.7 m ずれた → Skin のバインド時の行列（skinUtils.GetBoneBindTM）を使う（host_max.py `_skin_bind_tms`・`apply_animation`）→ X08 0.00 mm
  - Unity の Humanoid オン: ルートと同じ名前の子が "_2" に改名され、頂点キャッシュの付け先が見つからない → unity/StockPasteUsdAnim.cs `Renamed`・`FindPrim` → U12 PASS
- テストの側の直し: Max の頂点キャッシュは 30 fps の間のフレームで補間により最大 1.7 mm ずれる（不具合ではない）→ 測るフレームを 4 の倍数に（pc_reference.py）。
  Unreal の測り方（評価が止まったら前面に出し直す・ウィンドウハンドルの型）、子プロセスの出力のバッファ（PYTHONUNBUFFERED）、Unreal のメモリが 20 GB を超えたら SKIP（tests/dcc/run_regression.py）、
  Unreal のテストが貼ったアセットを消す（unreal_rig.py・unreal_regression.py）、U12 は腕の形で動きを見る（unity_regression.cs.txt）、maya_unity_maya.py（flush）
- 結果: `--full` 65 件中 64 PASS・1 ERROR（MUM1: 出力のバッファ → 直して MUM だけ再実行し MUM1〜3 PASS）。
  頂点キャッシュ Blender / Maya / Max / Unity 0.000 mm、動きだけ貼る Blender 0.01・Maya 0.00・Max 0.00 mm、Unreal E05 / E06 0.08 mm
- インストール先を更新（バックアップ `_test\backup_programdata_20261219_162442`、install.ps1 -Targets blender:5.2）。版は 4.1.1 のまま、push・Release なし
- 次: Codex に今回の変更の点検を頼む（host_max.py・Unity の C#・tests\dcc）。UE 5.7 の精度の作業は保留のまま

## 2026-12-19 13:10 自動点検 1209/1232 の判定と修正・まだテストが無かったもののテスト（Claude Code。上限で途中まで）
- 判定: `_review\auto\triage_20261219_1240.md`（10 件とも本物、全部直して同じ再現で確認）
  - 直したファイル: stock_paste_usd/matlang/schema.py（edited: パス全体・ch/invert/cs・strength/flip_y/depth/scale）、unity/StockPasteUsdMatLang.cs（同じ）、
    unity/StockPasteUsdExport.cs（Rebundle/BundleSrc/DescribeForRecord、ReadOrigin の dir）、unity/StockPasteUsdMaterials.cs（RememberOrigin が dir を記録）、
    tests/dcc/_reg.py（DONE の印・wait_thumbnails）、tests/dcc/run_regression.py（TEST_ROOT・印の確認・run_until_done・基準の検証・NaN・頂点キャッシュ・動きだけ）、
    tests/dcc/unreal_rig.py（テスト用の判定・new_level の確認・Control Rig 必須・貼ったアセットの片付け）、tests/dcc/unreal_regression.py、tests/dcc/unity_regression.cs.txt、tests/test_matlang_json.py
- 新しいテスト: tests/dcc/pc_reference.py・maya_anim_stock.py、B08/M06/X07/U11（頂点キャッシュ）、B09/M07/X08（動きだけ貼る）、U12（Humanoid の名前替え）
- 結果（--full --only blender,maya,max）: B08・M06 0.000 mm、B09 0.01 mm・M07 0.00 mm で PASS
  - **X08（Max の動きだけ貼る）FAIL: 腰が f1 から数 m ずれる＝本物の不具合**（host_max.py `apply_animation` の skeletons の部分。調査: `_test\review_20261219\max_dbg.py` / `max_dbg.txt`。
    キーを消したあとの姿勢（f212）を「バインド」とみなす corr と、Maya のルートジョイントの扱いが怪しい）→ 次にこれを直す
  - X07 はテストの側の誤り（Max は形の名前が pc_wave001）→ 直した、未実行
- 次: ① host_max の動きだけ貼るを直す → X08 ② Unity（U11・U12）と Unreal（片付け込み）の --full ③ REGRESSION.md の __PC__/__ANIM__/__HUM__ を結果で埋める
- 注意: --full を重ねると Unreal（テスト用）のメモリが 30 GB になりメモリ不足で止まった → テスト用 Unreal を再起動し、テストが貼ったアセットを消すようにした。
  動きだけのストック 20261219_130150_0283c1（テスト用、調べ終わったら消す）が残っている

## 2026-12-19 実リグの動きの回帰テスト（Claude Code、ユーザーの依頼「リグも。UE が直近で必要」）
- Maya の実リグ（骨 280・212 フレーム）を Blender / Maya / Max / Unity / Unreal に貼り、8 本の骨 × 6 フレームのワールド位置を、
  元のストックの USD（pxr の UsdSkel で計算）と比べるテストを足した。**全部 1 mm 以内で通過**（Unreal: Control Rig あり 0.08 mm・なし 0.08 mm、Blender 0.02 mm、Maya / Max / Unity 0.00 mm）。表は `tests/REGRESSION.md`「実リグの動き」
- `--full` は全部で 52 件・PASS 52（約 3 分）。新しい不具合は見つからなかった
- Unreal の注意: Sequencer の評価は Unreal が前面のときしか進まない（前の記録と同じ）。実行役が測る間だけ前面に出して、元のウィンドウに戻す
- 新規: tests/dcc/rig_reference.py・unreal_rig.py。変更: tests/dcc/run_regression.py・blender_regression.py・maya_regression.py・max_regression.py・unity_regression.cs.txt・tests/REGRESSION.md（どれもテストだけ。本体のコードは変えていない）
- 未: 頂点キャッシュの形の値・動きだけの貼り付け・Humanoid の名前替えは、まだテストが無い
- 次: Codex が下の「共通言語の統一」とこのテストを点検 → UE 5.7 の精度

## 2026-12-19 壊れた機能の自動テスト・共通言語 v2 の統一（Claude Code、ユーザーの依頼 11:36「最優先」）
### 結果
- **テスト 52 件、全部通過**（普段用 11 ファイル・約 5 秒 ／ リリース前用 `--full` 41 件・約 2 分 ＋ U09）。一覧と流し方は `tests/REGRESSION.md`
  - 普段: `python tests/dcc/run_regression.py`（pxr があるので Blender 同梱の Python で）＝ tests/test_*.py 10 本 ＋ test_install_files.ps1
  - リリース前: `--full` ＝ 上 ＋ Blender 画面なし 6・mayapy 4・3dsmaxbatch 5・Unity 9・Unreal 4・Maya→Unity→Maya 3。
    Blender / Maya / Max は新しいプロセスを起動、Unity / Unreal は開いているプロジェクトのパスに `\_test\` が無ければ SKIP
- 過去の不具合 33 件（R01〜R33）をテストに結び付けた。描画の比較や再起動が要る 10 件は「まだ自動テストが無いもの」として記録の場所を書いた
- テストで見つかった新しい不具合: **無し**（落ちたのはテストの書き方の誤り 3 件: 画面なしの Maya で hyperShade が効かない・ai_bump2d の入力名・C# の Object のあいまいさ）。
  効くことの確認: Unity の FindPrim の修正を外す → U01 が落ちる、書き出しの Carry を外す → U08 が落ちる（どちらも元に戻した）
- **共通言語の統一**:
  - 定義を `stock_paste_usd/matlang/schema_v2.json` 1 か所に（パラメータ・既定値・範囲・単位・v1 の名前・v1 の暗黙値・Unity が表現できるもの）。schema.py・units.py はそこから読む（前の表と同じになることをテスト L01）
  - C# 版 `unity/StockPasteUsdMatLang.cs`（新規）: Upgrade / ToV1 / Carry / NativeFor / Json。JSON と同じ値（L02。ソースの照合と Unity の中の照合）
  - **Unity の書き出しを v2 に**（StockPasteUsdExport.cs）: stockPaste:material と materials.json の materials_v2 は v2（base_metalness・geometry_normal・emission_luminance [nit]・geometry_opacity）、materials は v1 の写し（v3.x のパッケージ用）。Python の書き出しと同じ形
  - **Unity の読み込みを v2 に**（StockPasteUsdMaterials.cs Apply・StockPasteUsdMatStock.cs）: materials_v2 を C# の ToV1 で読む。Python が書いた v1 の写しと同じになることを 49 ストック・713 マテリアルで確認（L06）
  - **表現できない値を残す**（schema.carry / native_for と C# の同じもの）: Unity は貼ったときの共通マテリアル（origin）と貼った直後の値（built）を .mat の meta の userData に覚える（ストックから作った .mat だけ）。書き出すとき、
    変えていなければ元の値そのまま＋元のソフトの母語層を natives に、変えていれば変えた値だけ Unity の値（edited に名前）。貼る側は natives に自分の母語層があれば native に戻す（core → schema.for_host、Unity → NativeFor）
  - 実機の通し: Maya の aiStandardSurface（SSS 1・半径 (1,0.35,0.2)・scale 0.7・コート 0.5）→ Unity URP に貼る → 書き出す → Maya に貼る → 元の aiStandardSurface「e2eSkinSSS」と全部の値に戻った（L07）
  - 見本 `tests/fixtures/materials/`（metal・glass・sss_skin・emission・coat・cloth）: v1⇄v2・USD・Unity を通しても欠けない（L03・L05）
### 直したファイル（Claude Code。**Codex の点検待ち**）
- 新規: stock_paste_usd/matlang/schema_v2.json、unity/StockPasteUsdMatLang.cs、tests/REGRESSION.md、tests/test_regression_core.py、tests/test_matlang_json.py、tests/fixtures/materials/*.json（6）、
  tests/dcc/_reg.py・run_regression.py・blender_regression.py・maya_regression.py・max_regression.py・unreal_regression.py・unity_regression.cs.txt・maya_unity_maya.py
- 変更: stock_paste_usd/matlang/schema.py（表を JSON から・carry / edited / native_for・for_host が native_for を通す）、stock_paste_usd/matlang/units.py（単位・基準 nits を JSON から）、
  unity/StockPasteUsdExport.cs（Look / ReadLook / Describe / ReadOrigin、v2 の materials.json）、unity/StockPasteUsdMaterials.cs（Apply が materials_v2 を読む・RememberOrigin）、unity/StockPasteUsdMatStock.cs（materials_v2）
- 先に（11:18 の自動レビューの判定 `_review\auto\triage_20261219_1118.md` で）直したもの: host_unreal.py（.uproject を一時ファイル経由で）、usdkit.py（コピー後にハッシュを測り直す）、unity/StockPasteUsd.cs・MatStock.cs（一覧のフォルダから貼る）、unity/StockPasteUsdNames.cs（一時フォルダを毎回新しく）、tests/test_texcache.py
- ProgramData に 1 回入れ直した（バックアップ `_test\backup_programdata_20261219_120813`）。版は 4.1.1 のまま、`StockPasteUSD_v4.1.1.zip` は触っていない（この変更は zip に入っていない）
### 残り・注意
- **UE 5.7 の精度（11:35 の依頼）は未着手**（優先度の指示で後回し。測定はまだ何もしていない。手順は `_test\ue57_accuracy\ue57_accuracy.md`）
- Python のホスト（Maya / Blender / Max / Unreal）の組み立ては今も v1 の名前で読む（`schema.for_host` の 1 か所で v2 → v1 の写し。v2 だけの値は `_v2_only`）。保存はどこも v2。
  各ホストを MATLANG = 2 にして v2 の名前で直接読むのは未（動きは同じなので急がない）
- 「表現できない値を残す」は Unity だけ。Python のホスト同士（例: Maya → Blender → Maya）は、Blender が自分で表現できない値を書き出しで落とす（前から）。同じ仕組み（貼ったときの origin を材質に覚える）を各ホストに入れるのが次
- Unity の origin の画像パスはストックからの相対パス。書き出し先が同じ保存先なら有効（別の保存先に書き出すと、Unity が表現できない値の画像は見つからないことがある）
- テスト用に Unity のテストプロジェクトに `Assets/StockPasteUSD/stocks/20261219_12*`（貼ったストックのコピー）が増えた（テスト用なので残した）
- 次: Codex が上のファイルを点検 → UE 5.7 の精度 → Python ホストの「表現できない値を残す」

## 2026-12-19 v4.1.1: Codex の変更の点検を完了・Unity の動きの不具合を修正（Claude Code）
- 点検の結果は `D:\StockPasteUSD\_review\triage_codex_changes_20261219.md`（11 件）。Codex の変更で壊れているものは無かった
  - **要確認（ユーザーが決める）**: 直接送受信の削除（動作は問題なし。戻すなら `_review\codex_stock_1217_fix01` から）／ Unreal → Maya で空の「Looks」ができる（前から、見た目だけ）
  - そのまま残す: 保存先の決め方・一覧の破損耐性・サムネイルのキー・材質の警告・リグのストックに画像を入れる・Unity の StockDir
- 通し確認（テスト用の Maya / Max / Unity URP / Unreal SPU_Test、背景の Blender）: Blender⇄Maya、Maya→Max、Maya・Max→Unity、Maya・Max→Unreal、Unreal→Maya。一覧ウィンドウ（Maya Qt / Unity / Unreal tk）の表示
- 直したファイル（Claude Code の担当）: unity/StockPasteUsdAnim.cs（Maya の動く物 1 つを Unity に貼ると動きが付かない。FindPrim）、houdini/python3.1x libs/uiready.py（コメントだけ）。**Codex の点検待ち**
- 版を 4.1.1 に（__init__.py・Maya プラグイン・Setup.cs / Setup.exe 4.1.1.0・Unity・install.ps1・Blender bl_info・README）
- 配布物: `D:\StockPasteUSD\StockPasteUSD_v4.1.1.zip`（SHA256 6A966D5C…8706）と `D:\StockPasteUSD\RELEASE_NOTES_v4.1.1.md`。展開して版とインストーラを確認。ProgramData に入れ直した（前のバックアップ `_test\backup_programdata_20261219_111030`）。4.1.0 の zip は使わない
- テスト用に起動した Maya / Max / Unity / Unreal は開いたまま（どれも保存していない。ユーザーの Blender pid 29844 には触っていない）
- 次: Codex が unity/StockPasteUsdAnim.cs の修正を点検 → GitHub への push・Release はチャット側の Claude

## 2026-12-17 v4.1.0: Blender の動きの fps の貼り方を選べるように（Claude Code、ユーザーの依頼）
- 設定 paste_fps（time = 今まで / scene = シーンの fps をストックに / frames = フレームをそのまま）。Blender のサイドバー「管理と設定 > 動きの fps」
- 直したファイル: core.py（DEFAULT_OPTS・_paste_dst_fps・_range_fps）、host_blender.py（set_scene_fps・apply_animation・SPU_Props.paste_fps・パネル）
- 確認: `_test\matrix\paste_fps_blender.md`（3 方式 × 普通のペースト・動きだけ貼る。パネルの登録と読み書き）
- 版を 4.1.0 に（__init__.py・Maya プラグイン・Setup.cs・Unity・install.ps1・Blender の bl_info・README の変更点）。Setup.exe を作り直した（4.1.0.0）
- 配布物: `D:\StockPasteUSD\StockPasteUSD_v4.1.0.zip`（SHA256 60A6B8B8…1423）。展開してインストーラが動くことを確認。ProgramData に入れ直した
- Maya → Unreal を通しで確認（実リグ・材質 16 スロット・アニメ・Control Rig。`_test\matrix\rig_all_dcc.md` の最後）
- zip と `D:\StockPasteUSD\RELEASE_NOTES_v4.1.0.md` をユーザーに渡した。GitHub への公開はユーザーが自分でする
- 次: Codex の変更の点検の続き（core.py は差分を読んだ。ui.py・ui_tk.py・host_blender.py・StockPasteUsd.cs・README が残り。`_review\diff_codex.txt`）
- 未: GitHub への push と Release（この PC に git / gh が無い。ユーザーが自分でする）。Codex が書いた変更（直接送受信の廃止など）の点検が済んでいないまま zip に入っている

## 2026-12-17 Unreal の USD Importer を自動で有効化・自動で再起動（Claude Code、ユーザーの依頼）
- ストックウィンドウ・ストック・ペーストを使ったとき、USD Importer が無効なら .uproject に自動で追加し、「今すぐ再起動しますか？」を 1 回だけ聞く。
  「はい」→ 保存の確認 → 閉じる → 同じプロジェクトを自動で開く → ストックウィンドウを開く。記録 `_test\matrix\ue_usd_importer_restart.md`
- 直したファイル: stock_paste_usd/host_unreal.py（ensure_usd_importer / restart_editor / ready）、stock_paste_usd/core.py（_host_ready を stock_copy・paste_stock・paste_animation の入口に）、README.md
- 確認: テスト用 `_test\unreal\SPU_NoUsd`（USD Importer 無効）で、有効化 → 自動で閉じる → 自動で開く → ウィンドウが開く まで。全テスト通過、ProgramData に入れ直した
- 未確認: 保存していない変更があるときの保存ダイアログ経由、終了をキャンセルしたとき
- 注意: この間に Codex がコードを変更していた（直接送受信の廃止・保存先の決め方・材質の確認）。ユーザー指示「Codex は確認だけ」に反するので、ユーザーに報告。戻してはいない
- 次: Codex の変更の点検（読む → 再現 → 確認）、HANDOFF の続き（UE で ctrl_real_materials を貼って見た目の確認）

## 2026-12-17 Claude Code への引き継ぎ準備（Codex）

- docs/HANDOFF.md に再開メモを追加。変更は同文書とこの docs/PROGRESS.md のみ。担当は「なし」で待機。自動フックは従来のまま。次の実装は Claude Code が担当し、Codex は新しい明示依頼までチェックのみ。
- 次: 提案（ideas）はユーザーが選ぶまで実装しない。Claude Code は再開指示後、UE のテストシーンでの外観確認と Maya 終了エラーの再検証から。既存のシーンは変更しない。

## 2026-12-17 リグの共通材質とバッチ終了の確認（Codex）

- テスト用 ctrl_real が materials=False で保存されていた。モデル・リグ・動き・材質・画像を有効化。コントローラー付きで画像同梱が有効な場合は textures 以下へ相対パスで保存。材質を指定したメッシュで共通材質が0件、または画像欠落の場合、保存時に「要確認」を表示。材質なしの既存ファイルは復元しない。
- 通常保存先に新規追加した ctrl_real_materials (PBR)（20261217_152852_273585）は標準バッチ終了0の出力を可搬化。48メッシュ全てに割り当て、USDと共通言語v2に16材質、画像22件、174コントローラー、1〜212の回転と移動各212サンプル。UE 5.7の一覧と読込処理で16材質を確認。既存シーンとストックは変更なし。UE再ペースト・外観の一致は未検証。
- mayapy は結果出力後にも 0xc0000409。通常評価の mayabatch でも途中異常終了が1回。原因未確定。テスト用別プロセスだけ逐次評価にし、親が終了コード、レポート、材質、フレームを検査。終了コード0を2回連続確認し両方のUSDを再読込。新規バッチでは明示的に開始終了フレームを渡す。ログにV-Ray chaser作成失敗と一部プラグイン未検出が残る。Maxの既存ストック20261217_152059_98c4a5はUSD自体に材質がない。原因は未確定。
- 開発版 stock_paste_usd/core.py（ProgramData同期）、tests/test_material_status.py、docs/PROGRESS.md、docs/HANDOFF.md（担当欄）、_test/tools/ctrl_real_stock.py、_test/tools/ctrl_batch.mel、_test/matrix/materials_exit_1217.md。Pythonテスト8本通過。検証用ストックとログは _test 内。失敗した .20261217_153354_382f45 は調査用の未完成データで再利用しない。
- 次: 提案（ideas）はユーザーが選ぶまで実装しない。実機の見た目を確認する場合は別のテストシーンを使う。

## 2026-12-17 ストック一覧と保存先の修正・直接送受信の廃止（Codex）

- UE、Maya、Max、Blender のテスト用保存先がセッション内に残っていた。通常の設定に戻し、4アプリで96件、UEの一覧で画像93件を確認。残る3件はUSDにメッシュがない。ユーザー設定、ストック、シーンは変更していない。
- UE の ctrl_real 3件は各48メッシュ、材質0、バインド0。選択中のメッシュは MI_DisplayColor_TwoSided のみ。通常ストック 20261214_215153_7c92e7 は52メッシュ、18材質、55バインド。別構成なので自動適用していない。
- 直接送受信と定期通知を削除。手動ストック・ペーストは維持。一覧の重複走査を削減し、画像の後着、BOM、破損日時、保存先の切替に対応。旧コードで不正日時による ValueError を再現、新テストで解消確認。
- 変更ファイル README.md、stock_paste_usd/core.py、stock_paste_usd/ui.py、stock_paste_usd/ui_tk.py、stock_paste_usd/host_blender.py、unity/StockPasteUsd.cs（以上 ProgramData にも同期）、tests/test_stock_list.py、docs/PROGRESS.md、docs/HANDOFF.md。検証記録は D:\StockPasteUSD\_test\matrix\stock_list_codex_1217.md。変更前は D:\StockPasteUSD\_review\codex_stock_1217_fix01。
- 既存Python 33件、新規一覧と保存先のテスト、インストール3件が通過。Unity 6000.6 URP/HDRP コンパイル成功。ドライブ切断とUNCは模擬。Unityプロジェクトへの再配置・実画面、別PC実機、全DCC間の再ペーストは未検証。
- 次: 提案（ideas）はユーザーが選ぶまで実装しない。次の作業時に相互確認を行う。ユーザーのシーンや既存プロジェクトへの自動適用は禁止。

## 2026-12-17 外部レビュー（Codex 13:40）の判定と修正
- 判定は `D:\StockPasteUSD\_review\triage_20261217.md`。指摘 9 件: 本物 8（全部直して同じ手順で確認）・要確認 1（No.9 VRayIES: この PC に V-Ray が無い）
- 直したもの: テクスチャのキャッシュを中身のハッシュ＋独立コピーに（usdkit）・コピー失敗時は元の場所（usdkit）・Unity の一時フォルダ削除（StockPasteUsdNames.cs）・
  インストール元 = 先でソースを消す（install.ps1）・Unity 書き出しの同名画像（StockPasteUsdExport.cs）・Unity のコピー判定（StockPasteUsd.cs）・
  Unreal の SSS の 0 と既定値（host_unreal）・Max のバンプ/法線の 0（host_max）
- テスト追加: tests/test_texcache.py（4）・tests/test_install_files.ps1（3）。全テスト通過、ProgramData に入れ直した
- 次: 提案（ideas）はユーザーが選ぶまで実装しない

## 2026-12-17 UI の見直し・Unreal のウィンドウ・リグのコントローラーを全ツールへ（ユーザーの依頼）

依頼: 「UE にストックウィンドウが無い」「UI が AI っぽいので参考を探して全体を直す」「コントローラー付きのリグを全 DCC で貼れるように」
（コントローラーは「形と FK 操作」を選んでもらった。Unity は骨だけ）

- Unreal のウィンドウ: `ui_tk.py`（tkinter。UE の Python に Qt が無い）。メニュー Stock USD から開く。全操作を確認
- UI: Unreal のコンテンツブラウザ・Blender のアセットブラウザ・Unity の Project ウィンドウを参考に、Qt（ui.py）・tk・Blender・Unity を同じ並びに。
  記録 `_test\matrix\ui_parity.md`
- コントローラー: `rigbake` が controls.json を書く → `controls.py`（空間の対応・形の当てはめ）→ 各ホストの `apply_controls`。
  合成リグ（6 個）は Blender / Maya / Max / Unreal で一致、実リグ（174 個）は Blender / Max で 0.01 cm 以内（IK など 10 個を除く）。
  Unreal は Control Rig（円・四角・箱で近似）を作って Sequencer でベイク。記録 `_test\matrix\rig_controls.md`
- Unity のアニメの 32 cm のずれを直した（StockPasteUsdAnim.cs）。記録 `_test\matrix\rig_all_dcc.md`
- テスト: `tests/test_controls.py`（5）追加
- Unreal の実リグ: 167 個中 159 個一致（残りは IK など）。途中で「Control Rig のトラックはコントローラーの無いボーンの動きを消す」
  不具合を見つけて直した（全ボーンにコントロール）。速さ 212 秒 → 9 秒
- install.ps1 で ProgramData に入れ直した（開発版と同じハッシュを確認）。起動中の Maya・Painter・Nuke は再起動で新しい版になる
- 未: Houdini（今回しない）、push / Release（ユーザーの確認後）

## 2026-12-17 SSS をエンジンでも合わせる（ユーザーの依頼「sss を合わせるには」→「作業初めて」）

**push・Release はしていない（ユーザーの確認待ち）。** 記録は `_test\matrix\sss_match.md`。

- 方針（ネットの資料から）: エンジンの SSS は画面上のぼかしなので、物の中を抜けて影側に出る光（透過）が足りない。
  基準の Arnold も方式（randomwalk / diffusion）で見た目が変わる（Arnold の文書）。→ まず基準のずれを測り、エンジンの透過で足す
- 測ったこと（半径 5 cm の球・横からの平行光源。影側の明るさ wrap = 影の所の SSS / 照らされた拡散面）
  - Arnold randomwalk 0.187 / diffusion 0.130、Cycles Random Walk 0.150（Cycles は半径の倍率では Arnold に合わない → 換算は変えない）
  - HDRP: Thick Object の透過で、厚み 5 mm が Arnold rw に最も近い（MFP ×0.25〜×2 でも最良かそれに近い）。大きさ・MFP・厚みを一緒に 2 倍 → 同じ結果
    → 厚み = メッシュの最も薄い向きの大きさ × 0.05
  - Unreal: Light の Transmission は Movable でないと効かない（UE の文書・実測）。Extinction Scale 0.1 が最良付近
  - Unreal のライトを Movable にしても、点・スポット・面光源は同じ明るさ（±2% のまま）、平行光源は理論値に近くなる（Stationary +2.4% → Movable −0.1%）
- 変えたもの
  - `unity/StockPasteUsdMaterials.cs`: Diffusion Profile を Thick Object・厚み 0〜50 mm、マテリアルの透過オン・_TransmissionMask = SSS の割合、
    貼ったあと `HdrpThickness` で厚みをメッシュの大きさから。使い回すのは透過の設定も同じプロファイルだけ。`UpdateCache` を呼ぶ（呼ばないと描画に入らない）
  - `stock_paste_usd/host_unreal.py`: ライト（Sky Light 以外）を Movable・Transmission オン、`SSS_EXTINCTION = 0.1`
  - README（v4.0.0 の変更点・既知の制限）
- 結果（実際の貼り付け）: wrap HDRP 0.071 → **0.184**、Unreal 0.026 → **0.166**（Arnold rw 0.187）。URP は SSS が無いので変更なし
- 確認: pyflakes・py_compile・単体テスト（schema 14・usd 5・ortho 2・joints 3）OK、Unity HDRP のコンパイル・2 回目の貼り付けでプロファイルを使い回す（7 → 7）
- テスト用に作った道具: `_test\tools\measure_sss2.py`・`sss_profile.py`・`sss_fit_hdrp.py`・`sss_fit_ue.py`・`ue_rows_to_exr.py`、
  Unity の `_test\unity\SPU_Test_HDRP\Assets\Editor\SpuSss.cs`
- ProgramData を入れ直した（install.ps1 終了コード 0、ログ `_test\matrix\install_programdata_v4_sss_log.txt`。変えた 2 ファイルが開発版と一致）
- 次: push・Release はユーザーの確認後

## 2026-12-17 最終報告（A 見直し・B 最適化・C 最終デバッグ・D ProgramData 入れ直し。ここで止める）

**push・Release はしていない（ユーザーの確認待ち）。** 実機の記録は `_test\matrix\final_p7.md`。

### ProgramData（ユーザーの返事 1）
- v3.5.0 を `D:\StockPasteUSD\_backup\ProgramData_v3.5.0` に退避（70 ファイル・3,372,546 バイト、元と全一致）→ install.ps1 で 4.0.0 を上書き
- 各ツールで 4.0.0 の読み込みを確認: Blender・3ds Max・Maya（プラグインも 4.0.0）は `C:\ProgramData\StockPasteUSD` から。
  Unreal はテストプロジェクトの Content/Python が開発版を先に読む（ProgramData と全ファイル一致）。Unity はプロジェクトごとの .cs（テストプロジェクトで 4.0.0）
- 最終版で入れ直し: 下の「D」
- **手作業が要るもの**: 古い v1 のファイル `C:\Program Files\Autodesk\Maya2026\bin\plug-ins\stockPasteUSD.py` が残っている（管理者権限が要るのでインストーラーは消さない）。
  今の Maya は .mod の 4.0.0 を読んでいるが、混乱のもとなので手で消すのがよい

### A. 見直しで見つけたこと
- pyflakes（全 Python）: 名前の未定義など実際の不具合は 0。使っていない import・変数・関数を整理（下の B）
  - 1 つは本物の食い違い: 3ds Max の動きだけ貼るで、ボーンを記号を落とした名前（nkey）で探していなかった（オブジェクトは探していた）→ そろえた
- シーンを壊す操作の点検（file new / save / reset / delete_asset / AssetDatabase.DeleteAsset）: 貼り付けの処理がユーザーのシーンを保存・新規にする箇所は無し。
  消すのは自分が作った一時物（USD Importer の仮マテリアル、Unity の古い Meshes.asset・Avatar・プローブ）だけ
- 最終テストで見つけた不具合 7 件（C で修正。下）

### B. 挙動を変えない最適化
- 使っていない関数を削除: host_blender `_key_prop` / `_is_packed`、lights `_ex`、rigbake `_moves`
- 使っていない import・変数を削除: host_max（lights ×3、math、`scale`、`mpu` の読み直し、`base`）、host_maya（`renderer_exp`、`ui`、lights・track）、
  host_painter（event・`workflow`）、host_blender（`ex`）、usdkit（copy・Vt・UsdGeom・Sdf・UsdShade・`out`）、rigbake（Sdf・Vt）
- Unity HDRP: Diffusion Profile List の取り出しを 1 つの関数（DiffusionProfileParam）にまとめた
- 残したもの: track の検査用の公開関数、core.wait_thumbnails、dict_std.std_to_v2（ドキュメントにある公開の入口）

### C. 最終デバッグ（Maya / Blender / Max / Unreal / Unity URP・HDRP。モデル・マテリアル・スキン＋アニメ・頂点キャッシュ・カメラ・ライト）
すべての組み合わせで揃った（表は final_p7.md）。見つけて直したもの:
1. **3ds Max に頂点キャッシュが付かない**（Max の USD 読み込みが非対応。Autodesk ヘルプに明記）→ PC2 を書いて Point Cache 修飾子で付ける。
   整数フレームごとに書く（小数の間隔だと Max の再生がずれる。実測）。全フレームで頂点の差 0
2. **Blender: 頂点キャッシュとカメラが同じストックだと、カメラの動きがキーにならず 100 倍動く** → 処理の順番を入れ替え
3. **3ds Max からのストックのボーンが Unity で動かない**（Max の書き出しがジョイント名を絶対パスで書く）→ ストックの仕上げで相対の名前に。単体テスト追加
4. **Unity: 頂点キャッシュ・動きの付け先が見つからない**（Humanoid 用の改名のあと）→ 改名後の名前も探す
5. **Unreal: レベルシーケンスが 2 つ置かれる**（Maya のストック）→ ルートのものだけ
6. **Unreal の書き出しがカメラの本体の形（エディター専用）を書く** → 除外
7. **Unity HDRP: Diffusion Profile がストックごとに増え、15 個の上限にすぐ達する** → 同じ値のものを使い回す

テスト: test_matlang_schema 14 / test_matlang_usd 5 / test_track_ortho 2 / **test_skel_joints 3（新規）** すべて OK、pyflakes 不具合 0、
インストーラーの自動テスト（ダミーの PC 7 台）**63 / 63**

### D. ProgramData を最終版で入れ直し
- install.ps1 を最終版で実行（終了コード 0。ログ _test\matrix\install_programdata_v4_final_log.txt）。全ツールに入った（Maya の .mod、Blender 8 フォルダ、Max 2026、Houdini 21.0、Nuke、Painter、UE_PYTHONPATH）
- C:\ProgramData\StockPasteUSD の中身が最終版と一致: stock_paste_usd の .py 21 個・unity 11 個すべて同じ
- 3ds Max（テスト用セッション）でインストール版を読み直し: 4.0.0、今回足した処理（_attach_point_caches・_relative_joint_paths）が入っている
- Setup.exe（4.0.0.0）は起動用の小さなプログラムで、ファイルを抱えていないため作り直しは不要

### 残っていること
- Houdini（計画どおり今回はしない）、Unity Built-in（Standard）の実機、Nuke の正投影（透視で入れて通知）
- Max からアニメーション付きでストックすると、全ノードに毎フレームの値が入る（Max の書き出しの仕様。見た目は同じ。README の既知の制限）
- Unity / Unreal からのストックは今のポーズだけ（従来どおり）。Unreal からはカメラ・ライトを書き出さない（従来どおり）
- **ユーザーの確認待ち**: GitHub への push・Release（README の変更点・Setup.exe 4.0.0.0 は用意済み）

## 2026-12-17 P6 の報告（push・Release・ProgramData への上書きの前で止める）
- 終わったこと: P6-1 カメラ・スキン再テスト（Unity の 2 つの不具合を修正）、P6-2 正投影カメラ（全ホスト）、P6-3 Unity HDRP の実測と Diffusion Profile、
  P6-4 版 4.0.0・README・Setup.exe、P6-5 クリーン環境のインストール（ダミーの PC で）
- テスト（最後に実行）: test_matlang_schema 14 / test_matlang_usd 5 / test_track_ortho 2 すべて OK、インストーラー 63 / 63、Setup.exe の画面テスト OK
- 最終報告（下）の「できなかったこと」のうち、HDRP・正投影カメラ・Unity / Unreal のカメラとスキンの再テスト・版と Setup・クリーン環境は済んだ
- まだのこと: Houdini（計画どおり）、Built-in（Standard）の実機、Nuke の正投影（透視で入れて通知）
- **ユーザーの確認が要ること**: ① `C:\ProgramData\StockPasteUSD`（今は v3.5）に v4.0.0 を入れるか ② GitHub への push・Release
  ③ dcc-mcp の変更を GitHub の dcc-mcp に反映するか ④ 下の最終報告の確認事項 1〜7（発光の 683 nit の尺度など）
  ⑤ HDRP の SSS で、プロジェクトの既定の Volume Profile の Diffusion Profile List に自動で足す動き（HDRP の決まりで必要。最大 15 個）でよいか

## 2026-12-17 P6（ユーザーの「止まらないで」で続行。push / Release / ProgramData への入れ直しはしない）
- P6-1 Unity / Unreal のカメラ・スキン＋ボーンアニメ（rig_cam）: Unity の休みの姿勢（RestT）と軸の鏡像（G は det +1 のみ）を直して全一致 → `_test\matrix\camera_skin_p6.md`
- P6-2 正投影カメラ: 全ホストで対応 → `_test\matrix\camera_ortho_p6.md`
  - track の約束: 正投影は hap / vap = 見える幅・高さ（ワールドの mm）。USD は projection = orthographic、幅 = アパーチャ × 0.1 シーン単位（pxr で実測）
  - Maya / Blender / Max の書き出し、Blender / Unreal / Max の貼り付けを修正。Maya・Unity は USD の読み込みのままで正しい
  - Max: Free カメラの targetDistance は baseObject から（ノードからは undefined）。貼り付けは物理カメラ（FOV 178°）を Free カメラの正投影に置き換え、幅のキーは秒で合わせる
  - Nuke は透視のまま入れて通知（制限）。Unreal は幅のアニメが最初の値だけ（制限）
  - 単体テスト追加: `tests/test_track_ortho.py`（pxr 要。Blender 同梱 Python で 2 件通過）
- P6-3 Unity HDRP の実測 → `_test\matrix\lights_unity_hdrp.md`（テスト用 `_test\unity\SPU_Test_HDRP` を URP 版から複製して作成）
  - 発光: 画素 1 = 683 nit の露出（EV100 9.1527）で 1.000 / 0.500 / 0.500（期待どおり）
  - ライト: Blender Cycles と ±3%（面光源もリアルタイム）。**修正**: 面光源の range が既定 10 m で遠くが 0.6 倍 → 100 m（StockPasteUsdLights.cs）
  - SSS: **新規** Diffusion Profile（StockPasteUsdMaterials.HdrpSubsurface）。d(mm) = MFP(cm)×10 / s(A)（Burley 式 (6)、出典 Cycles bssrdf.h）。
    既定の Volume Profile の Diffusion Profile List に登録（最大 15）。影側の回り込み 0.0188（Arnold 0.0443、Unreal 0.006〜0.022 = 画面空間 SSS の差）
- P6-4 版を 4.0.0 に（VERSION・Unity・Maya プラグイン・install.ps1 の .mod・Setup）、README に v4.0.0 の変更点、Setup.exe をビルド（4.0.0.0）
- P6-5 クリーン環境: Windows 11 Home で Sandbox が無いため、インストーラーのテスト用の仕組み（SPU_INSTALL_TEST＋ダミーのフォルダ）で確認
  → `_test\matrix\install_p6.md`。inst40_test 63 / 63、空の PC に入れて本物の Blender 5.2 でコピー・ペースト OK、Setup.exe の画面テスト OK
- **残り（ユーザーの確認待ち）**: ProgramData（v3.5）への上書きインストール、GitHub への push・Release、dcc-mcp の変更の反映

## 2026-12-17 最終報告（P0〜P5 終了。P6 の前で止める）

**P6（全体テスト・インストーラ・README・GitHub push / Release）はしていない。** ここから先はユーザーの確認後。
リポジトリ相当 `D:\StockPasteUSD\v4.0`（PC に git が無いので、変更はこのファイルと `_test\matrix\*.md` に記録）。

### できたこと
| フェーズ | 内容 | 記録 |
|---|---|---|
| P0 | テスト基盤（`_test\tools` の比較の道具・spu_dev・動物園シーン 19 マテリアル）、テスト用 Unity URP / Unreal 5.7 プロジェクト | 下の各項目 |
| P1 | 共通言語 v2 の意味層（OpenPBR 1.1、単位付き、v1 の写しの `_v2_only`）。Maya→Blender→Max→Maya の一周で差は transmission_depth のみ | `material_v2_semantic.md` |
| P2 | ノード層（graph.py＋Maya / Blender / Max の辞書、訳せないものは焼く、mtlx NodeGraph で書く）。一周の見た目の差 0.003〜0.021 | `material_v2_graph.md` |
| P3 | 発光・SSS の単位辞書を実測（Maya / Blender / Max）。**Max OpenPBR_Material の発光 2.09 倍のバグを修正** | `units_emission_sss.md` |
| P4 | dcc-mcp 5 項目（Unity ブリッジ 0.3.5、版の照合と WARNING、--project、README）。バックアップ `C:\tools\dcc-mcp\_backup_20261217` | `dcc_mcp_p4.md` |
| P5 Unreal | 発光 nit（×683）・Subsurface Profile・焼いた画像の色空間（ACEScg）・同じ形のメッシュのマテリアル取り違え・自分の親のインスタンスの読み戻し・書き出しのメッシュ名・**RectLight 2 倍の修正**。頂点キャッシュ（Geometry Cache）・ブレンドシェイプのアニメ・ライト ±2% を確認 | `material_v2_unreal.md` / `lights_unreal.md` |
| P5 Unity | 発光（[HDR] にリニア）・SSS の近似＋警告・つや無しのハイライト・ライトの 2 重・焼いた画像の色空間・**頂点キャッシュ（複数フレームのブレンドシェイプ）を新規実装**・HDRP の発光（Nits）。ライト 0.96〜0.97、install_project.ps1 を仮のプロジェクトで確認 | `material_v2_unity.md` / `lights_unreal.md` |

テスト（2026-12-17 最後に実行）: `tests/test_matlang_schema.py` 14 本 OK、`tests/test_matlang_usd.py` 5 本 OK、
dcc-mcp `test_fakes.py` / `test_e2e.py` ALL PASSED（本物の DCC がポートを使っているので、ポートを +1000 ずらす
ラッパー（作業用フォルダの run_shifted.py。テスト自体は変えていない）で実行）。host_unreal / host_max / units は構文確認のみ（UE / Max の実機で動作確認）

### できなかったこと・していないこと
- **Houdini**: 計画どおり今回はしない（ユーザーが学校のライセンスで後日）
- **HDRP**: テスト用 HDRP プロジェクトが無く未測定。発光（Nits ×683）は実装のみ、**Diffusion Profile は未実装**（URP と同じ近似＋警告）
- **Built-in（Standard）**: 今回は動かしていない（コードは v3.x のまま＋上の共通の修正）
- **Unity / Unreal のカメラ・スキン＋ボーンのアニメーション（対応表 ◎）**: v4 では再テストしていない（v3.x で確認済みのもの。今回の変更はマテリアル・ライト・頂点キャッシュ）→ P6 の全体テストで
- **正投影カメラ**: Maya のコピーが常に透視で書く（host_maya）。計画外なので直していない（既知の制限）
- **Unity URP / Built-in の面光源**: ベイク専用（Unity の仕様。ログを出す）
- **Unreal の SSS**: Arnold より影側への回り込みが弱い（画面空間の SSS の方式の差。換算は資料どおり）
- ノード層: 焼きの解像度は 1024 固定。mtlx の NodeGraph を他ツール（usdview / Houdini）で描いた確認はしていない。
  Max の辞書は少ない（RGB_Multiply / Mix / Output / Composite）。Blender の ColorRamp は負の値を 0 で切る
- dcc-mcp: パッケージの版（pyproject / .mcpb）は上げていない。dcc_status の WARNING は MCP サーバーの再起動後に出る
- README の変更履歴・`core.VERSION`（今は 3.5.0）・Setup.exe・ProgramData へのインストール: P6 でする
- クリーンな環境でのインストール確認（完了条件 4）: P6

### ユーザーの確認が必要なこと
1. **物理単位のエンジンの発光の尺度**: Unreal（と HDRP）では「画像の値 1 = 683 nit」（ライトの換算と同じ）で入れた。
   DCC の基準「1.0 = 1000 nits」とは数字が違うが、ライトとの明るさの比が元のツールと同じになるのはこちら（実測）。これで良いか
2. Unreal で、ユーザーが自分で作ったマテリアルの Emissive を読むときも ÷683 する（Emissive を nit として扱う）。これで良いか
3. Unreal の親マテリアルを `M_StockPasteUSD_v3` という新しい名前にした（古いプロジェクトの `_v2` 以前の親は残り、そのまま動く）
4. **Unreal RectLight の ×0.5** は実測（2.01 倍）で決めた。UE のドキュメントに係数の記載が無い。別の UE の版で変わる可能性
5. Unity の頂点キャッシュの方式（ブレンドシェイプの中間フレーム）でよいか。大きなメッシュ（頂点 × フレーム > 3000 万）は付けない上限を置いた
6. Max OpenPBR_Material（Arnold）の発光 477.7 nit/単位は実測値で、Autodesk の資料では理由が分からない
7. dcc-mcp の変更（ブリッジ 0.3.5 など）を GitHub の dcc-mcp 側にも反映するか
8. P6 に進むか（GitHub への push・Release はユーザーの確認後）

### テスト用に作ったもの（消してよい・ユーザーのものではない）
- `D:\StockPasteUSD\_test\unity\SPU_Test_URP`、`D:\StockPasteUSD\_test\unreal\SPU_Test`（レベルは未保存）
- `D:\StockPasteUSD\_test\stocks\stocks\2026121*`（テスト用ストック）、`_test\calib\out\*`
- ユーザーのシーン・プロジェクト（F:\stock_paste_usd、Unreal MyProject、Unity My project）は読んだだけで変えていない

## 2026-12-17 P5 Unity / Unreal 適用
- Unreal（host_unreal.py）: EMISSIVE_NITS 683 / 親を _v3 に / Subsurface Profile / override_materials / ACEScg の元の色空間 /
  自分の親のインスタンスをパラメーター名で読む（_extract_master）/ 書き出しの子 prim 名をアクター名に / RECT_CD_SCALE 0.5
- Unity: StockPasteUsd.cs（RootOverride）、Materials.cs（SetEmissive・ApproximateSubsurface・つや無し・LoadColor（ACEScg → Rec.709 のコピー）・HDRP 発光）、
  Export.cs（EmissiveLinear）、Lights.cs（RemoveImportedLights）、Anim.cs（頂点キャッシュ: MapPoints / PointCache）
- dcc-mcp: Unity ブリッジ 0.3.5（AssetImportWorker でポートを取らない）、client.EXPECTED_BRIDGE も 0.3.5
- テスト用の道具: `_test\tools\lights_compare.py`、`img_compare.py`、`measure_sss.py`、`row_profile.py`
- 記録: `_test\matrix\material_v2_unreal.md` / `material_v2_unity.md` / `lights_unreal.md` / `units_emission_sss.md`（P5 の行）

## 2026-12-17 P4 dcc-mcp 修正 5 項目（Unity 実機の確認は P5 で）
- バックアップ `C:\tools\dcc-mcp\_backup_20261217`。記録 `_test\matrix\dcc_mcp_p4.md`
- Unity ブリッジ 0.3.3 を配布物へ → 実行後に生成ファイルを空のスタブに戻す修正を入れて 0.3.4
- 版の照合（client.EXPECTED_BRIDGE、dcc_status に WARNING）、`setup_dccs.bat --project`（.gitignore 追記、Unreal は追記で上書きしない）、README 追記
- test_fakes / test_e2e とも ALL PASSED
- 次: P5（テスト用 Unity / Unreal プロジェクトを _test に作る。DCC の起動が要る）
- ソフト無しで調べた P5 の下準備:
  - Unity は v1 の "materials" を読む。ノード層の焼いた画像は v1 の写しの tex に入るので、そのまま使われるはず（実機で確認）
  - Unity の発光は URP では「1.0 = 画素値 1.0」の基準どおりのはず。HDRP は `_EmissiveColor` を nits として扱うので
    1000 倍が要る見込み → 露出を固定したテスト用シーンで実測してから決める（推測では入れない）
  - 正投影カメラ: Maya のコピーが常に perspective で書く（host_maya.py の track 部分）。正投影の対応は計画外 → 既知の制限として最終報告へ
- 2026-12-17 ユーザーの Maya のレンダリング待ち（ユーザーの指示: ソフトが要る作業はレンダリングが終わってから）

## 2026-12-17 P3 発光・SSS の実測（DCC 側の分は完了。Unreal / Unity は P5）
- 発光: 基準「単位なし 1.0 = 1000 nits = 画素値 1.0」を Maya Arnold / Blender Cycles / Max Arnold で実測して確認（±0.2%）。
  **Max の OpenPBR_Material を Arnold で描くと 2.09 倍に光る不具合**（v3.x から）を見つけ、実測値（1.0 = 477.7 nits）で修正
  → `matlang/units.py` に MAX_OPENPBR_ARNOLD_NITS_PER_UNIT、`host_max.py` に _opbr_nits_per_unit
- SSS: Maya Arnold と Blender Cycles で透け方を比べ、定義どおりの換算（×1）を採用（×0.5 / ×2 と比べて、差は単位でなくレンダラーの計算方法）
- 記録 `_test\matrix\units_emission_sss.md`。道具 `_test\tools\measure_emit.py / measure_sss.py`、シーン `_test\calib\make_*_maya.py`
- 見つけた別件: Maya の正投影カメラが Blender に透視で入る（P5 の前に調べる）
- 2026-12-17 ユーザーが Maya を閉じた（全 DCC 停止）→ ソフトの要らない作業（P4 の dcc-mcp 修正）を先に進める

## 2026-12-16 P2 ノード層 完了
- `matlang/graph.py`（新規）: 語彙（MaterialX 標準 15 種＋spu:ramp / spu:layer / spu:bake）、`space`（加工を計算した色空間）、
  simplify（同じ意味の形にそろえる）、convert_colors（木の中の色の定数の色空間変換）、evaluate（1 点の計算・テスト用）
- 各 DCC の辞書（読む・書く・訳せないものは焼く）:
  - Maya（host_maya）: ramp / colorCorrect / layeredTexture / reverse / multiplyDivide / plusMinusAverage / blendColors / clamp / luminance /
    setRange / condition。焼きは Arnold の Render to Texture（無ければ convertSolidTx＋警告）
  - Blender（host_blender）: ColorRamp / Hue Saturation / Mix / Map Range / Separate・Combine / Invert / RGB to BW / Math / Vector Math。
    焼きは Cycles（EMIT）。シーンの設定・選択は元に戻す
  - Max（host_max）: RGB_Multiply / Mix / Output（反転）/ CompositeTexturemap。焼きは renderMap
  - 組めない木は、焼いた画像のノードに元の木を付けて（Max AppData / Maya 文字列属性 / Blender カスタムプロパティ）次のストックへ受け渡す
- usdkit: P["node"] を mtlx の NodeGraph（MaterialX 標準ノード）で書く。書けないもの（spu:bake・別の色空間）は焼いた画像。
  iter_textures が木の中の画像も返す（同梱・パスの付け替え）。作業色空間の変換が木の中の色にも効く
- 一周（Maya→Blender→Max→Maya）で木が保たれ、見た目の差は 0.003〜0.021。記録 `_test\matrix\material_v2_graph.md`
- テスト: schema 14 / usd 5（mtlx を MaterialX 1.39.4 の nodedef と照合する `tests\mtlx_check.py` を追加）
- 実測で決めたこと（出典は記録ファイル）: Maya の HSV は作業色空間で計算 / convertSolidTx は色管理なし / Max Composite の blendMode 番号
- 次: P0 の残り（Unity / Unreal のテスト用プロジェクト）→ P3

## 2026-12-16 P0 完了・P1 実機確認 完了
- 動物園 `_test\zoo\zoo_maya.ma`（19 マテリアル）を作成。Maya→Blender→Max→Maya の一周で意味層の差は transmission_depth（Blender に無い）だけ。Maya→Max 直接は Arnold / OpenPBR とも差 0。v3.x のストック 3 件が開発版で貼れた。記録 `_test\matrix\material_v2_semantic.md`
- 変更したファイル: `host_blender.py`（v2 追加パラメータ・UV 変換 Mapping・透過色/base_weight の畳み込み・発光の下限 1 のバグ）、`host_max.py`（v2 追加パラメータ・Arnold 表の不足分・texmap キャッシュキー・W_Angle・thin_walled・SSS 等を使うものは OpenPBR_Material）、`host_maya.py`（SG 名が増えるバグ）、`usdkit.py`（NON_COLOR_TRIPLES）
- テスト用の道具: `_test\tools\rt_maya.py / rt_blender.py / rt_max.py`（貼ってストックし直す）、`show_cm.py`。`spu_dev.py` は自動再読み込みを止めるように（Blender で再読み込みにより保存先が実際の F: に戻った。ユーザーのストックは変わっていないことを確認済み）
- 出典を追加: MaterialX 変換グラフ（dict_std.py）、Blender の node_shader_bsdf_principled.cc（host_blender.py、Emission Strength 1.0 = 発光色そのまま、Thin Film は nm、Subsurface Scale は距離）
- 次: P2 ノード層

## 2026-12-16 P0 途中・Maya の v2 化（Claude Code。中断地点）
- 追加（テスト基盤 `D:\StockPasteUSD\_test\`）
  - `tools\diff_cm.py`（共通マテリアルの差。色 ΔE<1・数値 ±1%）/ `tools\diff_stage.py`（USD の差＋usdchecker）/ `tools\diff_image.py`（画像差・領域平均）。v3.x のストックで動作確認済み
  - `tools\spu_dev.py`: DCC のセッション内だけ開発版に入れ替え、保存先を `_test\stocks` に（config.json は変えない）
  - `zoo\make_textures.py`（実行済み → `zoo\tex\*.png` 7 枚）、`zoo\make_zoo_maya.py`（**未実行**。Maya の空シーンで作って `zoo\zoo_maya.ma` に保存する）
- 追加 `stock_paste_usd/matlang/dict_std.py`: Standard Surface ↔ OpenPBR の追加パラメータ（SSS・薄膜 nm↔µm・異方性・透過の深さ等）。出典 MaterialX 公式の変換グラフ（URL はファイル冒頭）
- `schema.py`: `extras()` 追加、`upgrade()` が v1 の写しの `_v2_only` を戻すように
- `host_maya.py`: `_extract_v2_extra` / `_Builder._v2_extra`（aiStandardSurface・standardSurface・openPBRSurface の v2 追加パラメータの読み書き）。`OPBR_EMISSION_SCALE` は units を参照
- `core.py`: `_hot_reload` が `matlang/` の更新も見て再読み込みするように（前は見ていなかった）
- 単体テスト: schema 12 本 / usd 4 本 OK
- **次**: Maya で `make_zoo_maya.py` を実行（dcc_run_script_file）→ spu_dev で開発版をストック → Blender → Max → Maya で往復、diff_cm で比較 → `_test\matrix\material_v2_*.md` に記録

## 2026-12-16 P1 core / usdkit に共通言語 v2 を通した（Claude Code）
- この PC の `python` は Store のスタブ。単体テストは `"C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe" -I tests\test_matlang_schema.py`（pxr 0.26.3 入り。mayapy 2026 は -I だと pxr 無し）
- 変更したファイル
  - `stock_paste_usd/core.py`: `_mats_from_host`（ホスト → v2）/ `_mats_for_host`（v2 → ホストの版）を export_usd・export_material_set・read_materials の 3 か所に。`materials.json` は `"materials"` = v1（v3.x の Unity パッケージ用）＋ `"materials_v2"` ＋ `"schema": 2`
  - `stock_paste_usd/usdkit.py`: `KIND / DEFAULT / COLOR_PARAMS` を v1＋v2 の両方の名前で引けるように。`author_material` は v2 を受けて、PreviewSurface は v1 の写しから（v3.x と同じ結果）、`_author_mtlx` は v2 の 37 パラメータをそのまま OpenPBR 入力に、`stockPaste:material` JSON は v2。`read_materials` / `finalize_stock` は `matlang.upgrade`。`_from_mtlx` は OpenPBR を v2 名のまま読む（v1 の暗黙の既定値を足さない）
  - 発光の mtlx への書き方は v3.x のまま「単位なし（nits/1000）」。理由: MaterialX 1.39 の open_pbr_surface 実装は emission_luminance を色に掛けるだけ。nits で書くと Karma 等で 1000 倍になる。P3 の実測（Houdini は後日）で再判断
  - 追加 `tests/test_matlang_usd.py`（pxr 要。4 本 OK）。引数に v3.x のストックを渡すと読めるか検査
- 確認: v3.x の実ストック 6 件（F:\stock_paste_usd、読むだけ。Maya 31 / Maya 18 / Blender 32 / Max 1 / Painter 1+1 マテリアル）がすべて v2 で読めた。validate の指摘 1 件は ACEScg→709 変換で負になる色（v3.x から仕様どおり・切り捨てない）
- 次: P0（_test\tools と動物園）→ 実機で Maya→Blender→Max→Maya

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
