# 回帰テスト一覧（過去に壊れた機能）

直した不具合を 1 件ずつ、再発したら落ちるテストに結び付けた表。出典は `docs/PROGRESS.md`・`_test/matrix/*.md`・`_review/triage_*.md`。

## 流し方

| いつ | コマンド | 中身 | 時間 |
|---|---|---|---|
| 普段（変更のたび） | `python tests/dcc/run_regression.py` | `tests/test_*.py`（pxr が要るので Blender 同梱の Python で）＋ `test_install_files.ps1` | 約 5 秒 |
| リリース前（全部） | `python tests/dcc/run_regression.py --full --strict` | 上 ＋ Blender（画面なし）・mayapy・3dsmaxbatch を新しく起動 ＋ 起動中の Unity / Unreal のテスト用プロジェクト。`--strict` は SKIP（ソフトが起動していないなど）が 1 件でもあれば未完了（終了コード 3） | 約 6 分（70 件余り） |

- Python は `C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe -I` で動かす（pxr が入っている）
- Blender / Maya / Max はテストのためにプロセスを新しく起動する。ユーザーが開いているものには触らない
- Unity / Unreal は dcc-mcp のブリッジで流す。開いているプロジェクトが `D:\StockPasteUSD\_test\` の中（`SPU_REG_TESTROOT` で変えられる）でなければ SKIP（パスの途中に `\_test\` があるだけの別のプロジェクトは使わない。何かを送る前に毎回確かめる）。Unity はテスト用プロジェクトに開発版の C# を写してから流す
- 各ソフトのテストは最後に「最後まで流れた」印を書く。印が無ければ（途中で落ちた・時間切れ）「(途中で止まった) ERROR」になる
- 保存先は `D:\StockPasteUSD\_test\stocks`。テストで作ったストックは最後に消す
- テストが使うストック（`_test\stocks\stocks\<ID>`）と、そこから期待する値は `_test\matrix\` の実測から取った

## 表（自動テストあり）

| ID | 不具合 | いつ | 原因 | 直したファイル | テスト |
|---|---|---|---|---|---|
| R01 | テクスチャのキャッシュが別の画像に置き換わる（ハードリンク・内容の取り違え） | 12-17 レビュー No.1 | 名前だけでキャッシュを共有していた | usdkit.py `bundle_texture` | `test_texcache.test_old_stock_keeps_image` / `test_same_image_shares_cache` / `test_udim_set` |
| R02 | コピーに失敗すると、無いパスを書いた | 12-17 No.6 | 例外のあとも複写先を返していた | usdkit.py | `test_texcache.test_copy_failure_keeps_source_path` |
| R03 | コピー中に画像が書き換わると、別の画像がハッシュのフォルダに入る | 12-19 自動 No.5 | ハッシュを取ってからコピーするまでの間 | usdkit.py | `test_texcache.test_changed_during_copy` |
| R04 | SSS の半径の倍率（subsurface_radius_scale）が色として色空間変換された | P1 | 色の 3 要素と同じ扱い | usdkit.py `NON_COLOR_TRIPLES` | `test_regression_core.test_r04_subsurface_scale_is_not_a_color` |
| R05 | v1 の暗黙の既定値（coat_ior など）が v2 で落ちた | P1 | upgrade が既定値を書かなかった | matlang/schema.py | `test_matlang_schema.test_v1_implied_defaults_are_kept` |
| R06 | Max の OpenPBR を Arnold で描くと発光が 2.09 倍 | P3 | 1000 nit/単位で入れていた（Arnold は 477.7） | host_max.py `_opbr_nits_per_unit`・matlang/units.py | `test_regression_core.test_r11_max_openpbr_nits`・`max X02_openpbr_arnold_nits` |
| R07 | Unreal の RectLight が 2 倍・SSS 半径 0 が 1 cm・重み 0 の SSS が付いた | P4・12-17 No.7 | 定数の誤り・`or 1` で 0 を消した | host_unreal.py | `test_regression_core.test_r12_r13_unreal_constants_and_sss_zero` |
| R08 | .uproject の書き込みが途中で切れるとプロジェクトが開けない | 12-19 自動 No.3 | その場で上書き | host_unreal.py `_enable_in_uproject` | `test_regression_core.test_r14_uproject_write_is_atomic` |
| R09 | 動きの fps の貼り方（time / scene / frames）が混ざる・変な値で落ちる | v4.1.0 | — | core.py | `test_regression_core.test_r15_paste_fps_modes`・`blender B06`・`maya M04` |
| R10 | Max のストックのボーンのパスが絶対パスで、Blender / Unity で骨が付かない | P7 | Max の書き出しが `/root/...` で書く | core.py / usdkit.py | `test_skel_joints`（3 件） |
| R11 | 正投影カメラが透視で渡る（Maya の書き出し・Blender / Max / Unreal の貼り付け） | P6-2 | 幅の単位と投影の読み落とし | host_maya / host_blender / host_max / host_unreal / track.py | `test_track_ortho`（2 件）・`blender B03`・`maya M02 / M03`・`max X03`・`unreal E02` |
| R12 | 平面のボーン（3 本が一直線）のコントローラーが鏡像になる・外れ値でずれる | 12-17 rig_controls | 行列式の符号・平均に外れ値 | controls.py | `test_controls`（5 件） |
| R13 | ストック一覧が壊れた日付で落ちる | 12-19 Codex | `ValueError` | core.py | `test_stock_list.test_list` |
| R14 | 保存先を移した（別の PC・別のドライブ）ストックの画像が見つからない | P5 | 絶対パスで保存 | core.py | `test_stock_list.test_portable_root` |
| R15 | 材質の警告（共通マテリアルが無い・元の材質を確認）が出ない | 12-19 Codex | — | core.py | `test_material_status` |
| R16 | インストーラで入れる場所と入れる元が同じだと中身が消える | 12-17 No.3 | 先に消してから写した | install.ps1 | `test_install_files.ps1` |
| R17 | 頂点キャッシュとカメラが同じストックだと、Blender のカメラが 100 倍動く | P7-2 | キャッシュの読み込みの倍率がカメラにも掛かった | host_blender.py | `blender B01_vertexcache_and_camera` |
| R18 | Blender のカメラとボーンの動きがずれる（基準） | P6-1 | — | host_blender.py | `blender B02_camera_and_skin_rigcam` |
| R19 | 弱い発光（Emission Strength < 1）が 1 になる | P1 | `max(1, …)` | host_blender.py | `blender B04_weak_emission` |
| R20 | UV の変換（Mapping の Scale）が読み書きされない | P1 | 対応していなかった | host_blender.py | `blender B05_uv_transform` |
| R21 | Maya で他のツールを通って戻ると SG が増える（xxxSG → xxxSGSG） | P1 | USD のマテリアル名が SG の名前 | host_maya.py `_fix_names` | `maya M01_sg_name_growth` |
| R22 | 強さ 0 のバンプ・法線が 1 で渡る | 12-17 No.8 | `or 1.0` | host_max.py `_bump` | `max X01_bump_zero` |
| R23 | Max が頂点キャッシュを読まない | P7-1 | Max の USD 読み込みの制限 → PC2 と Point Cache | host_max.py | `max X04_point_cache` |
| R24 | 24 fps の動きを 30 fps の Max に貼ると時間がずれる | P7 / v4.1.1 | 整数フレームに丸めた | host_max.py | `max X05_maya_anim_into_30fps` |
| R25 | Maya で動く物を 1 つだけストックすると Unity で動かない | v4.1.1 | 既定のプリムがその物自身のとき FindPrim が 1 段ずれた | unity/StockPasteUsdAnim.cs `FindPrim` | `unity U01_single_prim_anim`（修正を外すと落ちるのを確認済み） |
| R26 | 全角名のストックを貼ると隣の一時フォルダの中身まで消える | 12-19 自動 No.2・12-17 No.2 | 決まった名前の一時フォルダを消していた | unity/StockPasteUsdNames.cs | `unity U02_ascii_temp_keeps_others` |
| R27 | 一覧のあとで保存先が変わると、表示中のストックを貼れない | 12-19 自動 No.4 | 貼るときに保存先を引き直した | unity/StockPasteUsd.cs・MatStock.cs | `unity U03_paste_from_listed_dir` |
| R28 | Unity でカメラが飛ぶ（RestT）・腕が鏡像に曲がる（G の行列式） | P6-1 | 休みの姿勢の時刻・行列式 +1 だけを見ていた | unity/StockPasteUsdAnim.cs | `unity U04_rigcam_camera_and_skin` |
| R29 | Unity で動かないボーンのカーブを省いて 32 cm ずれる | 12-17 rig_all_dcc | 休みの姿勢と違う静止ボーンも省いた | unity/StockPasteUsdAnim.cs | `unity U05_rig_static_curves`（758 本） |
| R30 | 同じ大きさで描き直した画像が Unity にコピーされない | 12-17 No.5 | 大きさと時刻だけで判定 | unity/StockPasteUsd.cs `NeedsCopy` | `unity U06_needs_copy` |
| R31 | Unreal でレベルシーケンスが 2 つ置かれる | P7-5 | USD Stage Actor のシーケンスと別に作った | host_unreal.py | `unreal E01_single_level_sequence` |
| R32 | Unreal で同じメッシュを共有するアクターに別の材質が付く | P5 | override_materials を共有メッシュに書いた | host_unreal.py | `unreal E03_shared_mesh_materials` |
| R33 | Unreal の Control Rig がコントローラーの無いボーンの動きを消す | 12-17 rig_controls | コントロールの無いボーンを作らなかった | host_unreal.py | `unreal E04_control_rig_all_bones`（280 本・174/174） |
| R34 | テクスチャのハッシュを並列で先に測る（速さ）: 結果のフォルダ名が 1 枚ずつ測るときと同じ・置き換えた画像・その場で書き換えて時刻を戻した画像に古いハッシュを使わない | 12-19 速さ | — | usdkit.py `prehash_files`・`_file_sha1` | `test_texcache.test_prehash_same_as_serial` / `test_prehash_follows_replace` / `test_memo_only_from_prehash` |
| R35 | numpy の無い Python（Unreal）の頂点色・クォータニオン・メッシュの追加情報の一括処理が、numpy のときと同じ結果 | 12-19 速さ | — | usdkit.py `_point_colors_flat`・`_conv_quats_flat`・`write_mesh_extras` | `test_usdkit_fast`（9 件） |
| R36 | Max の動きだけ貼る: 親を動かしたキャラ・骨だけ選んだときに骨がずれる（1.0 m / 4.2 m）・同じプロセスで続けて貼ると MAXScript の GC エラーで止まる | 12-19 自動 1606 No.2/3・追加 2 | バインド時のメッシュの位置を見ていない・選んだメッシュの Skin だけ・pymxs で骨 1 本ずつ書いた | host_max.py `_skin_bind_tms`・`apply_animation` | `max X08_paste_animation`（＋ `_test\review_20261219\repro_1606_23_max.py` の B / C / A→B→C、手で流す） |
| R37 | Max のストック: インスタンスを書き出しの間だけ個別にする処理で、個別にできない・戻せないが黙って隠れていた（成功扱い・ログだけ） | 12-19 ユーザー指示 | 失敗を `pass` / ログだけにしていた・`pymxs.undo` が例外を握りつぶす | host_max.py `_uniquify_instances`・`_restore_instances`・書き出し、core.py（`o["warnings"]` を「要確認」に） | `max X09_export_instances_failures`（失敗を起こして、知らせることと、失敗なしで必ずインスタンスに戻ることを確かめる） |
| R38 | Max のマテリアルのストックの割り当て: 1 つ組めないと残りも割り当てられず、知らせも無かった | 12-19 ユーザー指示 | `pymxs.undo` が例外を握りつぶす | host_max.py `assign_materials` | `max X10_assign_materials_failures` |
| R39 | Max の動きだけ貼る: Skin のバインド時の行列を読めないボーンを今の姿勢で黙って代わりにした / 書き込みが途中で止まると MAXScript のグローバルにノードが残った | 12-19 Codex 通し点検 No.3・No.7 | 失敗と「Skin に使われていない」を区別していない・解放が finally に無い | host_max.py `_SKIN_BIND_MXS`・`_skin_bind_tms`・`apply_animation` | `max X11_skin_bind_unreadable` / `X12_anim_failure_releases_ctx`（直す前のコードで FAIL を確認: `_test\review_20261219\repro_codex1219_max.py`） |
| R40 | Unity: マテリアルのストック（割り当て・作るだけ）と UDIM のタイルごとの .mat に貼ったときの記録（origin）が無く、書き出すと SSS・コートなどが消えた | 12-19 Codex No.1・No.4 | `RememberOrigin` を呼んでいない・`tile == null` のときだけ | unity/StockPasteUsdMatStock.cs `Load`・`Builder.Get`、StockPasteUsdMaterials.cs `Apply` | `unity U14_matstock_and_udim_keep_origin`（UDIM の確認用ストック `20261219_200000_udim01`） |
| R41 | Unity で粗さだけ変えても、変えていない基本色に SSS の色寄せ（近似）を持ち帰った | 12-19 Codex No.2 | 書き出し先が表現できるものは全部今の値にしていた | matlang/schema.py `carry`・unity/StockPasteUsdMatLang.cs `Carry`（変えたものだけ今の値。発光の色と強さ・基本色と不透明度は組で） | `test_matlang_schema.test_carry_partial_edit_keeps_unedited_origin`・`unity U15_edit_roughness_only_keeps_base_color` |
| R42 | v2 → v1 → v2 で、省略した coat_ior（1.6）・fuzz_roughness（0.5）が 1.5・0.3 に変わる / `"schema": 2.0` を Python は v1、C# は v2 と読む | 12-19 Codex No.5・No.10 | to_v1 が省略を残した・版を int だけで見た | matlang/schema.py `to_v1`・`version`、MatLang.cs `ToV1`・`Version` | `test_matlang_schema.test_v2_v1_v2_keeps_omitted_defaults` / `test_schema_version_float`・`unity U16_matlang_version_and_defaults` |
| R43 | 頂点カラーのセットの選び方が numpy の有無で違う（先頭からの差 / 最大 − 最小） | 12-19 Codex No.11 | numpy の無い遅い道だけ先頭からの差で見ていた | usdkit.py `_point_colors` | `test_usdkit_fast.test_two_sets_choice_same_as_numpy` |
| R44 | 実行役: `--only` の書き間違いでも成功（終了コード 0）・SKIP があっても成功 | 12-19 Codex No.8 | 知らない名前を見ていない・SKIP を数えていない | tests/dcc/run_regression.py（知らない名前は 2、`--strict` で SKIP があれば 3） | 手で: `--full --only mayaa` が 2 |
| R45 | Unreal: 貼ったアニメーションがプロジェクト既定の ACL（非可逆）で圧縮され、骨が最大 0.018 cm・0.19°、変形した点が 0.97 cm ずれた（圧縮前のキーは 0.0001 cm 以内で一致） | 12-19 ue57_accuracy | USD Importer の AnimSequence に圧縮設定を付けていなかった | host_unreal.py `_set_lossless_bone_compression`（BitwiseCompressOnly だけの設定 `/Game/StockPasteUSD/Master/SPU_BoneCompression_Lossless`。`set_editor_property` で再圧縮まで。動きだけ貼るも同じ） | E07_anim_lossless_compression・E09_accuracy_スキン＋骨 |
| R46 | Unreal: 正投影の幅のアニメーション（Maya 1200 → 600 cm）が最初の値だけで、終わりで 600 cm ずれた | 12-19 ue57_accuracy | USD Importer が幅を動かさない | host_unreal.py `_ortho_width_track`（レベルシーケンスに OrthoWidth の float トラック・USD の時刻ごとに線形のキー） | E08_ortho_width_animation・E09_accuracy_カメラ |
| R48 | 3ds Max: 「動きだけ貼る」が途中で止まると、書きかけのキーが残った（実リグで 297 ノードにキーが 6 個ずつ） | 12-20 ユーザー指示 | 止まったときに戻していなかった | host_max.py `_AnimRollback`・`_apply_animation_body`（元に戻すの記録が開いていなければ theHold.Begin → 失敗で Cancel。開いていれば貼る前の写し: キーの無かったノードはキーを消してコントローラーの値を戻す・キーのあったノードは写したコントローラー） | X13_anim_failure_rolls_back（キー・姿勢とも差 0）・X13b_…_hold_open（キーは同じ・姿勢は相対 1e-5 以内＝表示の有効 6 桁） |
| R49 | 3ds Max: 骨だけ選んで動きを貼るとき、選んでいないメッシュの Skin を読めないと、行列の取れない骨を今の姿勢で代わりにした / インスタンスを調べられないノードを警告に出さない / ストックが後から失敗するとホストの警告が消えた | 12-19 自動レビュー 2153 | — | host_max.py `_skin_bind_tms`・`_uniquify_instances`、core.py `stock_copy` | `_test\review_20261219\repro_auto2153_*.py`（DCC 無し） |
| R47 | Unreal の貼り付け精度（モデル・スキン＋骨・カメラ・ライト・材質・頂点キャッシュ）を ue57_accuracy.md の合格案で測る | 12-19 | — | tests/dcc/ue_accuracy.py（比べる側・pxr）・tests/dcc/unreal_accuracy.py（Unreal の中） | E09_accuracy_<機能>（「仕様の制限」は PASS 扱い。理由は結果の備考と ue57_accuracy.md の「結果」） |

## Unreal の貼り付け精度（2026-12-19 に足したもの）

`--full` で `tests/dcc/ue_accuracy.py model skin camera light material geocache` を流し、機能ごとに 1 行（E09_accuracy_<機能>）。
全部の項目が「合格」か「仕様の制限」なら PASS。Python から読めない項目（Geometry Cache の頂点）は数えない。
Control Rig（`control`）は骨の位置が基準外（最大 0.023 cm）で原因を調べている途中なので、まだ入れていない（手で `ue_accuracy.py control`）。
仕様の制限として扱うもの（自動で判定）:
- 法線: UE の既定は 8 bit（量子化で約 0.3°）。16 bit で作り直したときの値（0.0013°）が基準内なら仕様の制限
- 骨: 自分か親の UE の局所回転がほぼ 180°（|w| < 0.001）。UE はアニメの回転を w を省いた単精度で持つ（最大 約 0.04°）
- 基本色: 元の色が Rec.709 の外（負の成分）。UE の基本色は負を持てない

## 共通言語 v2 の統一（2026-12-19 に足したもの）

| ID | 確かめること | テスト |
|---|---|---|
| L01 | `schema_v2.json` から作った表が、JSON にする前の schema.py の表と同じ | `test_matlang_json.test_json_reproduces_old_tables` |
| L02 | C# の `MatLang`（unity/StockPasteUsdMatLang.cs）の表が JSON と同じ | `test_matlang_json.test_csharp_matches_json`（ソースを読む）・`unity U07_matlang_matches_json`（Unity の中で） |
| L03 | 見本の材質（`tests/fixtures/materials/` 金属・ガラス・SSS 肌・発光・コート・布）が v1 ⇄ v2・USD の往復で欠けない | `test_matlang_json.test_fixtures_valid_and_v1_roundtrip` / `test_fixtures_usd_roundtrip` |
| L04 | 書き出し先で表現できない値が残る（carry / native_for） | `test_matlang_json.test_keep_unexpressible_maya_unity_maya` / `test_keep_through_every_fixture` |
| L05 | Unity に貼って書き出しても、見本の材質が欠けない（変えなければ元の値＋元のソフトの母語層。変えたら変えた値だけ Unity の値） | `unity U08_fixtures_keep_through_unity`（書き出しの Carry を外すと落ちるのを確認済み） |
| L06 | Unity が materials_v2 を C# で読んだ結果が、Python の v1 の写しと同じ（テスト用の全ストック） | `unity U09_csharp_tov1_equals_python`（49 ストック・713 マテリアル） |
| L07 | Maya の SSS・コートの aiStandardSurface → Unity → Maya で元のシェーダー・値に戻る | `maya>unity>maya MUM1〜3`（`tests/dcc/maya_unity_maya.py`） |

## 実リグの動き（2026-12-19 に足したもの）

Maya の実リグ（scene2_girl・骨 280 本・212 フレーム・24 fps）を各ソフトに貼り、8 本の骨（腰・頭・左右の手首・左右の足首・右膝・左肘）の
ワールド位置を 6 フレーム（1・30・60・100・150・212）で、**元のストックの USD を pxr で計算した位置**（`tests/dcc/rig_reference.py`）と比べる。許容差 1 mm。
過去の「Unity で 32 cm ずれた（静止カーブの省略）」「鏡像に曲がる」「Max で回転が 2 倍」「Control Rig がコントローラーの無いボーンの動きを消す」の種類はここで落ちる。

| ID | ソフト | ストック | 結果（2026-12-19） |
|---|---|---|---|
| B07_rig_motion | Blender（画面なし） | 20261214_215153_7c92e7 | 最大 0.02 mm |
| M05_rig_motion | Maya（mayapy） | 同上 | 0.00 mm |
| X06_rig_motion | 3ds Max（30 fps のシーン。24 fps の f = Max の f × 1.25） | 同上 | 0.00 mm |
| U10_rig_motion | Unity URP | 同上 | 0.00 mm |
| E05_rig_motion_control_rig | Unreal（Control Rig にベイクした結果） | 20261217_152852_273585（コントローラー付き） | 0.08 mm |
| E06_rig_motion_anim_only | Unreal（コントローラー無し） | 20261214_215153_7c92e7 | 0.08 mm |

- 基準（pxr で計算）に 8 本 × 6 フレームが揃わない・ストックが無いときは、そのテストだけ ERROR にして続ける。骨が欠ける・座標が NaN のときは FAIL
- E05 は Control Rig のトラック（ベイクしたキー）があることを確かめ、元のアニメーションのトラックを止めて Control Rig だけで測る（ベイクに失敗しても元のアニメーションで骨が合ってしまうため。自動点検 1232 No.2）。E06 はアニメーションのトラックが必要
- Unreal は Sequencer でフレームを合わせて骨の位置を読む。**Sequencer の評価は Unreal のウィンドウが前面のときしか進まない**ので、実行役が測る間だけ Unreal を前面に出し、終わったら元のウィンドウに戻す（`--full` のとき数秒、画面が切り替わる）
- 座標の対応: Unreal = USD の (x, z, y) × 100 cm、Unity = (−x, y, z) m、Blender / Max = (x, −z, y) m、Maya = × 100 cm

## 頂点キャッシュ・動きだけ貼る・Humanoid の名前替え（2026-12-19 に足したもの）

| ID | 確かめること | ストック | 結果（2026-12-19） |
|---|---|---|---|
| B08 / M06 / X07 / U11 `_point_cache` | 頂点キャッシュ（Blender の波 441 頂点）を貼り、6 フレーム（4・8・12・16・20・24）の全頂点のワールド位置を元の USD（`tests/dcc/pc_reference.py`）と比べる。許容差 0.5 mm。頂点を分けるソフト（Unity）もあるので、最初のフレームで近い頂点に対応付け、基準の頂点が全部対応することも確かめる。同じ名前の頂点アニメーションのメッシュが 2 つあると基準を作らない | 20261217_072624_3ce27b | 4 ソフトとも最大 0.000 mm |
| B09 / M07 / X08 `_paste_animation` | 動きだけ貼る（P7 で Max がボーンを nkey で探せない・回転が 2 倍）。実リグを Maya で貼って動きだけのストックを作り（`tests/dcc/maya_anim_stock.py`）、各ソフトで実リグを貼って動きを消してから貼り直し、8 本 × 6 フレームを元の USD と比べる（1 mm） | 20261214_215153_7c92e7 から作る（テストの最後に消す） | Blender 0.01 mm・Maya 0.00 mm・Max 0.00 mm（**Max は直す前 4.7 m ずれた**） |
| U12 `_humanoid_renamed_targets` | P7 C-4: Humanoid 用の名前の付け替え（"<名前>_Skeleton"・"<名前>_2"）のあと、頂点キャッシュ・ボーンの動きの付け先が見つからなかった。Humanoid オンで貼り、付け替えが起きたこと・カーブが全部シーンの物を指すこと・「見つかりません」が出ないこと・波と腕（スキンで曲げた形）が動くことを確かめる | 20261217_084209_19d88d | PASS（**直す前は「/final_blender/pc_wave/pc_wave が見つかりません」で落ちた**） |

このテストで見つかって直した不具合（2026-12-19）:

| 不具合 | 原因 | 直したファイル |
|---|---|---|
| Max: 動きの付いたキャラ・途中の姿勢のキャラに動きだけ貼ると、骨が何 m もずれる | ボーンの向きの補正に「今の姿勢」をバインド時の姿勢として使っていた | host_max.py `_skin_bind_tms`・`apply_animation`（Skin が覚えているバインド時の行列 skinUtils.GetBoneBindTM を使う） |
| Unity: Humanoid オンで、ルートと同じ名前の子が "_2" に改名され、頂点キャッシュの付け先が見つからない | FindPrim の「一番上の prim が子にあるか」の判定が改名後の名前を見ていなかった | unity/StockPasteUsdAnim.cs `Renamed`・`FindPrim` |

- Max の頂点キャッシュ（PC2）は Max の fps（30）で持つので、24 fps の間のフレーム（1 → 1.25 など）は直線の補間で最大 1.7 mm ずれる（実測。Max の再生・レンダーは整数のフレームなので不具合ではない）。そのため測るフレームは 4 の倍数（Max で整数）
- Unreal の頂点キャッシュ（Geometry Cache）は Python から頂点を読めないので、手の確認のまま（`_test\matrix\material_v2_unreal.md`）
- テスト用 Unreal は、貼ったアセットを消しても 1 回の --full で約 3 GB メモリが残る。20 GB を超えていると Unreal のテストは SKIP（再起動してから流す）

## まだ自動テストが無いもの（手で確認したもの）

実機の見た目・時間・手順で確かめたもの。テストにするには描画の比較か長い時間が要るので、今は `_test\matrix\` の記録で確かめる。

| 不具合 | いつ | 直したファイル | 確認の記録 |
|---|---|---|---|
| Unity の発光がリニアでない・ACEScg の画像を sRGB 扱い | P2 | unity/StockPasteUsdMat*.cs | `_test\matrix\material_v2_unity.md` |
| HDRP のエリアライトの範囲 10 m・Diffusion Profile の再利用・SSS の透過 | P4 | unity/StockPasteUsdLights.cs ほか | `_test\matrix\lights_unity_hdrp.md` |
| Unreal の ACEScg の色空間・カメラの本体メッシュを書き出す | P4 / P6 | host_unreal.py | `_test\matrix\lights_unreal.md`・`camera_skin_p6.md` |
| Max の Arnold の表の抜け・テクスチャのキャッシュのキーが UV の変換を見ない・thin_walled を常にオフ | P3 | host_max.py | `_test\matrix\materials_exit_1217.md` |
| Blender の透過色・base_weight が落ちる | P1 | host_blender.py | `_test\matrix\material_v2_semantic.md` |
| Unreal の Control Rig が遅い（212 秒 → 9 秒）・親の順・1 本に複数のコントローラー | 12-17 | host_unreal.py | `_test\matrix\rig_controls.md` |
| Unreal の USD Importer を自動で有効にして再起動 | 12-18 | host_unreal.py | `_test\matrix\ue_usd_importer_restart.md`（再起動を伴うので自動にしない） |
| Unity の書き出しで別フォルダの同じ名前の画像が 1 つになる | 12-17 No.4 | unity/StockPasteUsdExport.cs | `_review\triage_20261217.md` |
