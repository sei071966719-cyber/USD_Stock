# 進捗ログ

新しい順に書く。1 項目 = 日付・フェーズ・やったこと・次にやること。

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
