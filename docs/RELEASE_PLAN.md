# Stock Paste USD 正式リリース計画（v4.0.0）

最終更新: 2026-12-16 / 作成: Claude（ユーザー承認: 「全部やってほしい、根本の共通言語を最初に」）

この文書は **作業者（Claude / Claude Code）が文脈を失っても同じ精度で再開するための台本**。
作業を始める前に必ず `CLAUDE.md`（作業ルール）→ この文書 → `docs/PROGRESS.md`（どこまで終わったか）の順に読む。

---

## 0. ゴールと完了の定義

**ゴール**: Maya / 3ds Max / Blender / Houdini / Unreal / Unity / Painter / Nuke の間で、
モデル・マテリアル・リグ・アニメーション・カメラ・ライトを「意味を保ったまま」コピー＆ペーストできるツールを、
他人の PC に配って動く品質で正式リリースする。

**リリースの完了条件（全部満たしたら v4.0.0）**

1. 共通言語 v2（意味層・ノード層・単位辞書）が全ホストで読み書きでき、v1 のストックも貼れる
2. 下の「対応表」の ◎ 欄がすべて実機テスト済み（テスト記録が `_test\matrix\` にある）
3. Unity / Unreal / Houdini で、Maya / Max / Blender と同じ範囲の機能が動く（できないものは理由と代替を README に明記）
4. クリーンな環境（別ユーザー or Windows サンドボックス）でインストール → 起動 → コピペが通る
5. README・変更履歴・GitHub Release が更新されている

---

## 1. 全体の順番

| 順 | フェーズ | 中身 | 理由 |
|---|---|---|---|
| P0 | 作業基盤 | テスト用プロジェクト・テスト素材・自動比較の仕組み | 以降のすべての検証をこれで回す。ユーザーのプロジェクトを汚さない |
| **P1** | **共通言語 v2：意味層＋単位** | OpenPBR 準拠のパラメータ表、単位付き、v1 互換 | **根本。ユーザー指定で最初** |
| **P2** | **共通言語 v2：ノード層** | テクスチャ加工ノードの語彙＋各 DCC 辞書＋訳せない部分は焼く | 根本の続き |
| **P3** | **単位翻訳辞書（発光・SSS）** | 資料からの換算式＋実測キャリブレーション | 根本の仕上げ |
| P4 | dcc-mcp の修正 | 接続確認で見つかった MCP 側の問題 | 以降の検証の精度に効く |
| P5 | Unity / Unreal / Houdini への適用 | 機能の穴埋め＋共通言語 v2 対応 | 正式リリースの本体 |
| P6 | リリース | 全体テスト・インストーラ・ドキュメント・公開 | |

**P0〜P5 はユーザー承認済み（2026-12-16「全部やって」）。フェーズごとに止まらず続けてよい。** 区切りごとに `docs/PROGRESS.md` を更新。\n**止まるのは P6 の GitHub push / Release の直前**（ユーザー確認）と、§6 に無い判断が要るとき。Houdini は今回やらない。

---

## 2. 共通言語 v2 の設計（P1〜P3）

### 2.1 三層構造

```
① 意味層   「何をしているか」  ← OpenPBR Surface のパラメータ ＋ 単位      … どの DCC にも必ず訳せる
② ノード層 「どう作っているか」← MaterialX の語彙 ＋ spu: 拡張ノード        … 訳せないものは焼いてテクスチャ化
③ 母語層   「その DCC の原文」  ← 元ノードの全設定（今の native）           … 同じ DCC に戻すときは原文を使う
```

貼るときの優先順位: **同じ DCC なら③ → ②＋① → ①だけ**。違う DCC なら **②＋① → ①**。

### 2.2 意味層（P1）

- **基準は OpenPBR Surface 1.1**（Arnold / V-Ray / Karma / 3ds Max 2026 既定 / MaterialX 1.39 が採用済み）。
  自前の新規マテリアルは作らない（＝誰も使わない規格を増やさない）。
- 今の `usdkit.PARAMS`（Standard Surface 寄り・19 項目）を v2 に拡張する。

| グループ | v2 パラメータ（OpenPBR 名） | v1 からの変化 |
|---|---|---|
| base | base_weight, base_color, base_metalness, base_diffuse_roughness | metalness / diffuse_roughness は別名として読む |
| specular | specular_weight, specular_color, specular_roughness, specular_roughness_anisotropy, specular_ior | anisotropy 追加 |
| transmission | transmission_weight, transmission_color, transmission_depth, transmission_scatter, transmission_scatter_anisotropy, transmission_dispersion_scale, transmission_dispersion_abbe_number | depth / scatter / 分散 追加 |
| **subsurface** | subsurface_weight, subsurface_color, subsurface_radius, subsurface_radius_scale, subsurface_scatter_anisotropy | **新規（v1 には無い）** |
| coat | coat_weight, coat_color, coat_roughness, coat_roughness_anisotropy, coat_ior, coat_darkening | ior / darkening 追加 |
| fuzz | fuzz_weight, fuzz_color, fuzz_roughness | v1 の sheen_* を別名として読む |
| thin film | thin_film_weight, thin_film_thickness, thin_film_ior | 新規 |
| **emission** | emission_luminance, emission_color | **v1 の emission_weight は単位なし → nits に換算して読む（P3 の辞書）** |
| geometry | geometry_opacity, geometry_thin_walled, geometry_normal, geometry_coat_normal, geometry_tangent | opacity を別名として読む |

- **単位を必ず持つ**: OpenPBR 1.1.2 の既定単位に合わせる。`cm["units"] = {"length": "cm", "thin_film": "um", "luminance": "nit"}`。
  長さ系（subsurface_radius, transmission_depth）はストック時に cm へ正規化、貼るときに貼り先のシーン単位へ。thin_film_thickness は µm。
  （仕様確認 2026-12-16: OpenPBR 1.1.2。subsurface_radius × subsurface_radius_scale = 平均自由行程 MFP、emission_luminance = cd/m²）
- **バージョン**: `cm["schema"] = 2`。読み込みは v1 / v2 両対応（`usdkit.upgrade_material(cm)` 1 か所で変換）。
- **USD への書き出し（1 マテリアルに複数の render context）**
  - `outputs:surface` … UsdPreviewSurface（どこでも読める最低限）
  - `outputs:mtlx:surface` … `ND_open_pbr_surface_surfaceshader`（Houdini / Max 2026 / Arnold / Omniverse がそのまま使える）
  - `stockPaste:material`（JSON）… 全情報（①②③）。自分のツール同士はこれを最優先で読む
- 実装場所: 新規 `stock_paste_usd/matlang/`（`schema.py` / `units.py` / `graph.py` / `dict_*.py`）。各 host は「母語 ↔ 共通言語」の辞書だけ持つ形に寄せる。

**P1 の受け入れ条件**
- `matlang` の単体テストが sandbox（pxr 無しでも動く部分）と mayapy/blender で通る
- テスト素材「マテリアル動物園」（§3）を Maya→Blender→Max→Maya と回して、意味層パラメータの誤差が許容内（色 ΔE<1、数値 ±1%）
- v3.x で作った既存ストックがそのまま貼れる

### 2.3 ノード層（P2）

- テクスチャ入力は「ファイル 1 枚」ではなく **小さなグラフ** で表す。
- **語彙（最小セット）**: MaterialX 標準ノードから
  `image`（UV 変換込み）/ `multiply` / `add` / `subtract` / `mix` / `invert` / `clamp` / `remap` / `smoothstep` /
  `extract`（チャンネル）/ `combine3` / `luminance` / `hsvadjust` / `normalmap` / `heighttonormal`(bump) / `ifgreater`
- **spu: 拡張**（MaterialX に無いが DCC でよく使う）: `spu:colorcorrect`（ゲイン/ガンマ/彩度）/ `spu:ramp`（キー n 個）/
  `spu:layer`（ブレンドモード付き重ね）/ `spu:triplanar` / `spu:bake`（訳せない部分を焼いた結果の参照）
- **各 DCC の辞書**（読む＝母語→語彙、書く＝語彙→母語）

| DCC | 主な対象ノード |
|---|---|
| Maya | file, place2dTexture, ramp, remapValue, reverse, multiplyDivide, layeredTexture, colorCorrect / aiColorCorrect, bump2d, aiNormalMap |
| Blender | Image Texture, Mapping, Mix, Invert, Color Ramp, Hue/Saturation, Bright/Contrast, Separate/Combine, Math, Normal Map, Bump |
| 3ds Max | Bitmap / OSLBitmap, Color Correction, Mix, Composite, Normal Bump, Output |
| Houdini | MaterialX ノードがほぼ母語そのもの（1:1） |
| Unreal | マスターマテリアルのパラメータ（グラフは読まない。書く側は焼いたテクスチャ＋パラメータ） |
| Unity | URP/HDRP Lit のプロパティ（グラフは持てない → 焼く） |

- **訳せないノード**（ノイズ・AO・ポインタ系・独自プラグイン）は **ストック時にその DCC で焼いてテクスチャにする**。
  焼けない DCC では元の値の近似＋警告を出す（黙って落とさない）。
- USD には `mtlx` context の nodegraph として書く。UsdPreviewSurface 側には焼いた 1 枚を繋ぐ。

**P2 の受け入れ条件**: 動物園の「加工つき」マテリアルが、Maya↔Blender↔Max↔Houdini で見た目差（同条件レンダーの差分）許容内。焼いたものは警告が出る。

### 2.4 単位翻訳辞書（P3）

「考え方は違うがやっていることは同じ」ものを、資料の定義から換算し、**実測で確かめた係数だけ採用**する。

**発光（基準: OpenPBR の emission_luminance = cd/m²（nits））**

| 相手 | 相手の量 | 換算の方針（要実測） |
|---|---|---|
| OpenPBR / MaterialX | nits | そのまま |
| Blender Cycles / EEVEE | Emission Strength（W/m²、Strength 1 = 画素値 1.0 の自発光） | 基準露出で「画素値 1.0 = 何 nits」を決めて比で換算 |
| Arnold standard_surface | emission × emission_color（単位なし、画素値に直結） | 同上 |
| V-Ray | Self-illumination（色×倍率、単位なし） | 同上 |
| Unreal | Emissive Color（物理単位: 露出 EV100 と組で nits 相当） | 基準 EV を決めて換算。自動露出オフで実測 |
| Unity HDRP / URP | HDRP: Nits / EV100 を選べる / URP: HDR 強度（単位なし） | HDRP は nits 直、URP は基準露出で換算 |

- 「基準」は **単位なし 1.0 = 1000 nits** に統一（出典: Arnold Core 7.3.4.0 の options.nits_per_unit 既定 1000。v3.x の Maya/Max 実装とも一致）。
- 実測: 各レンダラーで「発光平面を正面から撮った画素値」を測り、係数を `matlang/units.py` に **出典 URL＋測定日＋測定値** 付きで記録。

**SSS（基準: OpenPBR の subsurface_radius × radius_scale = 平均自由行程 MFP、長さ単位）**

| 相手 | 相手の量 | 換算 |
|---|---|---|
| Arnold standard_surface | subsurface_radius（MFP, RGB）× subsurface_scale | ほぼ直。単位（シーン単位）だけ合わせる |
| Blender Principled | Subsurface Radius（RGB）× Scale（シーン単位の距離） | ほぼ直。Random Walk 方式で実測確認 |
| RenderMan PxrSurface | DMFP（拡散平均自由行程） | Christensen–Burley の式で MFP ↔ DMFP（アルベド依存）。式と出典を明記 |
| V-Ray（VRayMtl SSS / FastSSS2） | Scatter radius（cm）等 | 定義を資料で確認 → 実測 |
| Unreal Subsurface Profile | Mean Free Path Color × Distance（cm） | 定義（DMFP か MFP か）を資料で確認 → 実測 |
| Unity HDRP Diffusion Profile | Scattering Distance × World Scale | 同上。URP は SSS 無し → 色を寄せる近似＋警告 |

**P3 の受け入れ条件**: 発光平面・SSS の球（動物園の該当マテリアル）を各レンダラーで撮り、基準からの差が許容内（発光: 画素値 ±5%、SSS: 透け具合の主観＋断面プロファイル比較）。係数すべてに出典と実測記録がある。

---

## 3. テスト素材と比較の仕組み（P0）

- **マテリアル動物園** `_test\zoo\`: 1 シーン 1 球 1 マテリアルで、意味層の各グループ（金属・ガラス・SSS 肌・発光・コート付き塗装・ファブリック fuzz・薄膜・異方性・カットアウト）＋ノード層（UV 変換・ランプ・色補正・重ね・バンプ・焼き対象ノイズ）。
  元データは Maya で作り、他 DCC 用はコピペで生成 → それ自体がテストになる。
- **モーション動物園**: 既存のテスト資産（scene2_girl_c01 ストック、ライト・リグのテストシーン）を流用。
- **自動比較** `_test\tools\`
  - `diff_cm.py` … 2 つの共通マテリアル JSON の差（パラメータ・単位・グラフ構造）
  - `diff_stage.py` … 2 つの USD の差（prim・xform・点・スキン・時間サンプル）。既存の usdchecker も通す
  - `diff_image.py` … 同条件レンダーの差分（平均・最大・差分画像）
- **テスト用プロジェクト**（ユーザーのプロジェクトは触らない）
  - Unity: `D:\StockPasteUSD\_test\unity\SPU_Test_URP`（6000.6.9f1）、必要なら HDRP 版も
  - Unreal: `D:\StockPasteUSD\_test\unreal\SPU_Test`（5.7）
  - 両方に dcc-mcp ブリッジと Stock Paste USD を入れる

---

## 4. dcc-mcp の修正（P4）

接続確認（2026-12-16）で見つかったもの。dcc-mcp 本体は `C:\tools\dcc-mcp`（MCP 0.8.0 / Python ブリッジ 0.6.0）。

1. 配布用 Unity ブリッジ `bridge\startup\unity\DccMcpBridge.cs` が v0.3.0。プロジェクト内の v0.3.3 が最新 → 配布物を更新
2. サーバー・Python ブリッジ・Unity ブリッジのバージョン照合が無い → 接続時に照合し、古ければ dcc_status で警告
3. Unity / Unreal のプロジェクトごと導入 → `setup_dccs.py` に「指定プロジェクトへ入れる」コマンドを追加（Unity: Assets\Editor\DccMcp ＋ .gitignore 追記、Unreal: Content\Python\init_unreal.py）
4. Unity の `DccMcpGenerated.cs` が残る → 実行後に空のスタブに戻す、または `Library` 側に置けないか検討
5. README の「うまくいかないとき」に日本語 Windows の Unreal PipInstall エラー（Epic 側、BOM 付き .pth）を追記

dcc-mcp は Stock Paste USD とは別ツール。変更前にバックアップ（`C:\tools\dcc-mcp\_backup_<日付>`）、変更後に `tests\test_e2e.py` / `test_fakes.py` を通す。

---

## 5. Unity / Unreal / Houdini への適用（P5）

### 5.1 対応表（◎ = リリースで必須・実機テスト、○ = 対応するが簡易確認、△ = 制限付き・README に明記）

| 機能 | Maya | Max | Blender | Houdini | Unreal | Unity |
|---|---|---|---|---|---|---|
| モデル コピー/ペースト | ◎ | ◎ | ◎ | ◎（コピーは要 Indie 以上 ※） | ◎ | ◎ |
| マテリアル（共通言語 v2） | ◎ | ◎ | ◎ | ◎（MaterialX OpenPBR で組む） | ◎（マスターマテリアル） | ◎（URP / HDRP / Built-in） |
| スキン＋ボーン | ◎ | ◎ | ◎ | ○（KineFX） | ◎（Skeletal Mesh） | ◎（Humanoid / Generic） |
| アニメーション（ボーン） | ◎ | ◎ | ◎ | ○ | ◎ | ◎ |
| 頂点キャッシュ（ブレンドシェイプ・焼き） | ◎ | ○ | ◎ | ○ | ○（Geometry Cache） | △（Alembic 相当が無い → 要調査） |
| カメラ | ◎ | ◎ | ◎ | ◎ | ◎（CineCamera） | ◎ |
| ライト | ◎ | ◎ | ◎ | ◎ | ◎ | ◎ |
| リグ焼き込み（コピー側） | ◎ | ○ | ○ | ○ | — | — |

※ Houdini Apprentice / Education は .usdnc しか書けない（SideFX の仕様）。Indie の扱い（.usdlc か通常 .usd か）を H21 で **要確認**。
  ライセンス制限を回避する実装（pxr で直接書く等）は **しない**。

### 5.2 ホストごとの宿題

- **Houdini**（`host_houdini.py` 465 行。他ホストより薄い）
  - マテリアルを MaterialX OpenPBR（`mtlxopen_pbr_surface`、H21 での名前を要確認）で組む。今は Standard Surface
  - アニメーション・頂点キャッシュ・カメラのペースト、母語層（native）の保存/復元
  - ライセンス判定のメッセージを Apprentice / Indie で正しく分ける
- **Unreal**（`host_unreal.py`）
  - 共通言語 v2 → マスターマテリアル（SSS は Subsurface Profile、発光は nits 換算）
  - ライトの見た目確認（v3.3 で未確認）、Geometry Cache 経由の頂点キャッシュ
  - .uproject のエンジン関連付けが GUID のプロジェクトでも動くこと（起動は UE 5.7 から直接）
- **Unity**（`unity/*.cs`）
  - 共通言語 v2 JSON → URP Lit / HDRP Lit / Built-in Standard（パイプライン自動判定）
  - HDRP は Diffusion Profile と nits 発光、URP は近似＋警告
  - ライトの見た目確認（v3.3 で未確認）、頂点キャッシュの方式を決める
  - 新しいプロジェクトへの導入手順（`install_project.ps1`）の確認

---

## 6. 決定事項（2026-12-16 ユーザー回答）

1. 発光の基準: 単位なし 1.0 = 1000 nits（Arnold nits_per_unit 既定値で確定）。各レンダラーで揃うかは P3 で実測
2. Unity: おまかせ → **URP と HDRP を正式サポート、Built-in は読み込みだけ（Standard シェーダーで近似）**
3. Unreal: おまかせ → **従来の Lit（マスターマテリアル）。Substrate は将来対応として README に記載**
4. Houdini: **後回し**。ユーザーが学校のライセンスで後日作業する。P5 の Houdini 項目は今回やらない
   （注意: 学校ライセンスが「Education」なら Apprentice と同じく .usdnc しか書けない。ペーストは可）
5. 版番号: **v4.0.0** で確定

## 7. 参考資料（換算式・仕様の出典。P1〜P3 で使う）

- OpenPBR Surface 仕様: https://academysoftwarefoundation.github.io/OpenPBR/
- MaterialX 仕様・標準ノード: https://materialx.org/
- UsdShade（render context）: https://openusd.org/release/api/usd_shade_page_front.html
- UsdPreviewSurface: https://openusd.org/release/spec_usdpreviewsurface.html
- Christensen & Burley 2015「Approximate Reflectance Profiles for Efficient Subsurface Scattering」（MFP ↔ DMFP）
- SideFX フォーラム（Apprentice/Indie の USD 書き出し制限）: https://www.sidefx.com/forum/topic/70662/
- 各 DCC の公式マニュアル（Arnold standard_surface / Blender Principled BSDF / V-Ray VRayMtl / Unreal Subsurface Profile / Unity HDRP Diffusion Profile）は、使った版の URL を `matlang/units.py` のコメントに残す
