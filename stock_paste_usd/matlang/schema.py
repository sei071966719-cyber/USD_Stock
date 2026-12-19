# -*- coding: utf-8 -*-
"""共通言語 v2 ── 意味層（OpenPBR Surface 1.1.2 準拠）。

マテリアル 1 つ = dict（以下 cm）。形は v1 と同じ流儀:

    cm = {
      "schema": 2,
      "name": "skin",
      "units": {"length": "cm", "thin_film": "um", "luminance": "nit"},
      "base_color": {"value": [0.8, 0.6, 0.5], "tex": {...}},   # パラメータ = {"value"} か {"tex"} かその両方
      "subsurface_weight": {"value": 1.0},
      "geometry_normal": {"tex": {...}, "strength": 1.0, "flip_y": False},
      "bump": {"tex": {...}, "depth": 0.1},              # spu 拡張（OpenPBR の外）
      "displacement": {"tex": {...}, "scale": 1.0},      # spu 拡張（OpenPBR の外）
      "native": {...},                                   # 母語層（そのソフトの原文）
      ...その他（model / render_target / source_type など）はそのまま通す
    }

v1（v3.x まで）との違いは upgrade() / to_v1() の 2 関数に閉じ込める。
各ホストは「v2 を読める」と宣言（host.MATLANG = 2）するまで、to_v1() で作った v1 の写しを受け取る。
"""
import copy

from . import units

# 定義の元は schema_v2.json（C# の unity/StockPasteUsdMatLang.cs も同じ値。tests/test_matlang_json.py で照合）
DEF = units.DEF
SCHEMA_VERSION = int(DEF["schema"])


def _t(v):
    return tuple(v) if isinstance(v, list) else v


# (名前, 種類, 既定値)   種類: f = 数値 / c = 色(3) / b = 真偽
# 出典: OpenPBR Surface 1.1.2 のパラメータ表（schema_v2.json の "source"）
PARAMS = [(p["name"], p["kind"], _t(p["default"])) for p in DEF["params"]]
KIND = {n: k for n, k, _ in PARAMS}
DEFAULT = {n: d for n, _, d in PARAMS}
COLOR_PARAMS = [n for n, k, _ in PARAMS if k == "c"]
NAMES = [n for n, _, _ in PARAMS]

# 値ではなく「繋ぎ方」を持つ枠（パラメータ表の外）
GEOMETRY_SLOTS = tuple(DEF["geometry_slots"])

# ---------------------------------------------------------------------------------------------
# v1 ↔ v2
# ---------------------------------------------------------------------------------------------
# v1 の名前 → v2 の名前（値の意味は同じ）。emission_weight は単位が違う（nits）ので別に扱う
V1_RENAME = dict([(p["v1"], p["name"]) for p in DEF["params"] if p.get("v1") and not p.get("v1_scale")]
                 + [(v, k) for k, v in DEF["slot_v1"].items()])
V2_RENAME = {v: k for k, v in V1_RENAME.items()}

# v1 のパラメータ名（usdkit.PARAMS v3.x と同じ並び）
V1_NAMES = tuple(DEF["v1_names"])

# v1 では「書かれていなければこの値」だったが、v2 では既定値が変わったもの。
# v1 → v2 で、そのローブが効いているときだけ明示的に書いて意味を保つ。
#   sheen_roughness : v1 既定 0.3（usdkit.PARAMS v3.x） / OpenPBR fuzz_roughness 既定 0.5
#   coat_ior        : v1 には無く、各ホストは Standard Surface の既定 1.5 で組んでいた / OpenPBR 既定 1.6
_V1_IMPLIED = {p["name"]: (p["v1_implied"]["lobe"], p["v1_implied"]["value"]) for p in DEF["params"] if p.get("v1_implied")}

ORIGIN = DEF["keep"]["origin_key"]
NATIVES = DEF["keep"]["natives_key"]


def version(cm):
    if not isinstance(cm, dict):
        return 0
    v = cm.get("schema")
    # 整数で表せる有限の数だけを版とする（JSON の 2.0 も 2。C# の MatLang.Version と同じ。Codex 通し点検 1219 No.10）
    if isinstance(v, bool):
        return 1
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v == v and abs(v) != float("inf") and v.is_integer():
        return int(v)
    return 1


def _weight_on(cm, name):
    P = cm.get(name)
    if not isinstance(P, dict):
        return False
    if P.get("tex"):
        return True
    v = P.get("value")
    try:
        return float(v) > 0.0
    except (TypeError, ValueError):
        return False


def upgrade(cm):
    """どの版の共通マテリアルでも v2 にした新しい dict を返す（元の dict は変えない）。何度呼んでも同じ結果"""
    if not isinstance(cm, dict):
        return cm
    if version(cm) >= SCHEMA_VERSION:
        out = copy.deepcopy(cm)
        out.setdefault("units", dict(units.UNITS))
        return out
    out = {}
    for k, v in cm.items():
        if k in ("emission_weight", "_v2_only"):
            continue
        out[V1_RENAME.get(k, k)] = copy.deepcopy(v)
    # to_v1 で退避した v2 だけの値を戻す（ホストが読み書きしたものが優先）
    for k, v in (cm.get("_v2_only") or {}).items():
        out.setdefault(k, copy.deepcopy(v))

    # 発光: 単位なしの強さ → nits（1.0 = 1000 nits。units.DISPLAY_NITS_PER_UNIT の出典参照）
    ew = cm.get("emission_weight")
    if isinstance(ew, dict):
        P = copy.deepcopy(ew)
        if "value" in P and P["value"] is not None:
            P["value"] = units.weight_to_luminance(P["value"])
        elif P.get("tex"):
            P["value"] = units.weight_to_luminance(1.0)     # テクスチャの値 × 1000 nits
        out["emission_luminance"] = P

    for name, (lobe, v1_default) in _V1_IMPLIED.items():
        if name not in out and _weight_on(out, lobe):
            out[name] = {"value": v1_default}

    out["schema"] = SCHEMA_VERSION
    out["units"] = dict(units.UNITS)
    return out


def to_v1(cm):
    """v2 → v1 の写し（まだ v2 に対応していないホスト用）。v1 に無いパラメータは "_v2_only" に退避して残す"""
    if not isinstance(cm, dict) or version(cm) < 2:
        return copy.deepcopy(cm)
    out, extra = {}, {}
    for k, v in cm.items():
        if k in ("schema", "units"):
            continue
        if k == "emission_luminance":
            P = copy.deepcopy(v)
            if isinstance(P, dict) and P.get("value") is not None:
                P["value"] = units.luminance_to_weight(P["value"])
            out["emission_weight"] = P
            continue
        if k in KIND and k not in V2_RENAME and k not in V1_NAMES:
            extra[k] = copy.deepcopy(v)
            continue
        out[V2_RENAME.get(k, k)] = copy.deepcopy(v)
    # v2 で省略された値は v2 の既定値。v1 では同じ省略が別の値（_V1_IMPLIED）を意味するので、
    # ローブが効いていれば v2 の既定値を明示して残す（upgrade(to_v1(cm)) で意味が変わらない。Codex 通し点検 1219 No.5）
    for name, (lobe, v1_default) in _V1_IMPLIED.items():
        if name not in cm and _weight_on(cm, lobe) and not _same(DEFAULT.get(name), v1_default):
            if name in V2_RENAME or name in V1_NAMES:
                out[V2_RENAME.get(name, name)] = {"value": DEFAULT.get(name)}
            else:
                extra[name] = {"value": DEFAULT.get(name)}
    if extra:
        out["_v2_only"] = extra
    return out


def extras(cm):
    """v1 の 19 項目に無い v2 のパラメータ。v1 の写し（"_v2_only"）でも v2 の cm でも同じように取り出す"""
    if not isinstance(cm, dict):
        return {}
    if version(cm) >= 2:
        return {k: v for k, v in cm.items() if k in KIND and k not in V2_RENAME and k not in V1_NAMES}
    return dict(cm.get("_v2_only") or {})


def for_host(cm, host_module):
    """ホストが読める版に合わせて渡す。そのソフトの母語層が natives に残っていれば native に戻す（native_for）"""
    cm = native_for(upgrade(cm), getattr(host_module, "NAME", None))
    if getattr(host_module, "MATLANG", 1) >= 2:
        return cm
    return to_v1(cm)


# ---------------------------------------------------------------------------------------------
# 書き出し先で表現できない値を残す（schema_v2.json の "keep"）
#   例: Maya の SSS・コートの付いた材質 → Unity（URP Lit は SSS もコートも無い）→ Maya
#   Unity は貼ったときの共通マテリアル（origin）を材質に覚えておき、書き出すときに carry() で
#     ・Unity が表現できるパラメータ（基本色・金属・粗さ・法線・発光・不透明度）は今の Unity の値
#     ・表現できないもの（SSS・コート・透過など）は origin の値
#     ・Maya の母語層（native）は natives["maya"] に
#   を書く。Maya で貼ると native_for() が natives["maya"] を native に戻すので、元の Maya の材質に戻る。
#   Unity で値を変えていたら（edited）母語層は捨て、共通言語（変えた値 + 残した値）で組み直す
# ---------------------------------------------------------------------------------------------
_KEEP_KEYS = tuple(NAMES) + tuple(GEOMETRY_SLOTS)
# 書き出し先で 1 つの値・画像にまとめて表すもの（発光の色と強さ = Unity の HDR 色。基本色と不透明度 = 基本色画像の α）
_CARRY_GROUPS = (("emission_color", "emission_luminance"), ("base_color", "geometry_opacity"))


def _same(a, b, tol=1e-4):
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    try:
        return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(a)), abs(float(b)))
    except (TypeError, ValueError):
        return a == b


def _tex_key(P):
    """画像の同一性: パス全体（フォルダも。同じ名前の別の画像を見分ける。自動点検 1209 No.3）と読み方（チャンネル・反転・色空間）"""
    T = P.get("tex") if isinstance(P, dict) else None
    if not isinstance(T, dict) or not T.get("file"):
        return None
    return (T["file"].replace("\\", "/").lower(), T.get("ch"), bool(T.get("invert")), T.get("cs"))


# 値（value）のほかに比べる枠の設定（法線の強さ・緑の反転・バンプの深さ・ディスプレイスメントの倍率）
_SLOT_FIELDS = ("strength", "flip_y", "depth", "scale")


def edited(cm, origin, expressible):
    """origin から、書き出し先が表現できるパラメータの値・画像・枠の設定が変わったか（変わったものの名前の一覧）"""
    a, o = upgrade(cm), upgrade(origin)
    out = []
    for k in expressible:
        P, Q = a.get(k), o.get(k)
        if not isinstance(P, dict) and not isinstance(Q, dict):
            continue
        P, Q = P or {}, Q or {}
        va = P.get("value", DEFAULT.get(k)) if k in KIND else P.get("value")
        vo = Q.get("value", DEFAULT.get(k)) if k in KIND else Q.get("value")
        if va is not None and vo is not None and not _same(va, vo):
            out.append(k)
        elif _tex_key(P) != _tex_key(Q):
            out.append(k)
        elif any(not _same(P.get(f), Q.get(f)) for f in _SLOT_FIELDS if P.get(f) is not None or Q.get(f) is not None):
            out.append(k)
    return out


def carry(cm, origin, expressible, app=None, built=None):
    """書き出したマテリアル cm に、書き出し先で表現できない値を origin から戻した v2 を返す（C# の MatLang.Carry と同じ）。
    expressible = 書き出し先が値を持てるパラメータ名。app = 書き出し先のソフト名（cm の native の app と同じ）。
    built = 貼った直後の材質を書き出したもの（無ければ origin と比べる）。
    変わっていなければ origin の値をそのまま使い（書き出し先の近似を持ち帰らない）、元のソフトの母語層を natives に残す。
    変わっていれば、表現できるものは今の値・できないものは origin の値で、母語層は捨てる（edited に変えた名前）"""
    out = upgrade(cm)
    if not isinstance(origin, dict):
        return out
    org = upgrade(origin)
    exp = set(expressible)
    changed = edited(out, built if isinstance(built, dict) else org, exp)
    natives = {}
    if not changed:
        for k in _KEEP_KEYS:
            out.pop(k, None)
            if k in org:
                out[k] = copy.deepcopy(org[k])
        natives.update(copy.deepcopy(org.get(NATIVES) or {}))
        nat = org.get("native")
        if isinstance(nat, dict) and nat.get("app"):
            natives[nat["app"]] = copy.deepcopy(nat)
    else:
        # 表現できないものは origin。表現できるものも、変えていないものは origin（書き出し先の近似 = SSS の色寄せなどを
        # 持ち帰らない。Codex 通し点検 1219 No.2）。いっしょに表すもの（_CARRY_GROUPS）は、1 つ変えたら全部今の値
        now = set(changed)
        for g in _CARRY_GROUPS:
            if now & set(g):
                now |= set(g)
        for k in _KEEP_KEYS:
            if k in exp and k in now:
                continue
            out.pop(k, None)
            if k in org:
                out[k] = copy.deepcopy(org[k])
        out["edited"] = changed
    natives.pop(app or (out.get("native") or {}).get("app"), None)
    if natives:
        out[NATIVES] = natives
    else:
        out.pop(NATIVES, None)
    return out


def native_for(cm, app):
    """cm の母語層が別のソフトのもので、natives にそのソフト（app）の母語層が残っていれば、それを native にした写し"""
    if not isinstance(cm, dict) or not app:
        return cm
    nat = cm.get("native")
    if isinstance(nat, dict) and nat.get("app") == app:
        return cm
    keep = (cm.get(NATIVES) or {}).get(app)
    if not isinstance(keep, dict):
        return cm
    out = dict(cm)
    out["native"] = copy.deepcopy(keep)
    return out


def from_host(cm, host_module):
    """ホストが返したマテリアルを v2 にする（v1 ホストなら v1 として扱う）"""
    if isinstance(cm, dict) and getattr(host_module, "MATLANG", 1) < 2:
        cm = dict(cm)
        cm.pop("schema", None)
    return upgrade(cm)


# ---------------------------------------------------------------------------------------------
# 読み書きの小道具
# ---------------------------------------------------------------------------------------------
def value(cm, name, default=None):
    """パラメータの定数値（無ければ OpenPBR の既定値）"""
    P = cm.get(name) if isinstance(cm, dict) else None
    if isinstance(P, dict) and P.get("value") is not None:
        return P["value"]
    return DEFAULT.get(name, default) if default is None else default


def texture(cm, name):
    P = cm.get(name) if isinstance(cm, dict) else None
    return P.get("tex") if isinstance(P, dict) else None


def set_value(cm, name, v):
    if name not in KIND:
        raise KeyError("共通言語 v2 に無いパラメータです: %s" % name)
    P = cm.setdefault(name, {})
    k = KIND[name]
    if k == "c":
        v = [float(x) for x in (v if isinstance(v, (list, tuple)) else (v, v, v))][:3]
    elif k == "b":
        v = bool(v)
    else:
        v = float(v)
    P["value"] = v
    return P


def set_length(cm, name, v, scene_mpu):
    """長さ系パラメータをシーン単位の値から入れる（中では cm で持つ）"""
    if name not in units.LENGTH_PARAMS:
        raise KeyError("長さのパラメータではありません: %s" % name)
    return set_value(cm, name, units.to_canonical_length(v, scene_mpu))


def get_length(cm, name, scene_mpu):
    """長さ系パラメータをシーン単位で取り出す"""
    return units.from_canonical_length(value(cm, name), scene_mpu)


def validate(cm):
    """おかしなところを日本語の文で返す（空なら問題なし）。値の範囲は OpenPBR の物理的な範囲で見る"""
    msgs = []
    if version(cm) != SCHEMA_VERSION:
        msgs.append("schema が %r です（v2 ではありません）" % cm.get("schema"))
    u = cm.get("units") or {}
    for k, want in units.UNITS.items():
        if u.get(k) != want:
            msgs.append("単位 %s が %r です（%s のはず）" % (k, u.get(k), want))
    for k, P in cm.items():
        if k in V1_RENAME or k == "emission_weight":
            msgs.append("v1 の名前が残っています: %s" % k)
        if k not in KIND:
            continue
        if not isinstance(P, dict):
            msgs.append("%s が dict ではありません" % k)
            continue
        v = P.get("value")
        if v is None:
            continue
        kind = KIND[k]
        if kind == "c":
            if not (isinstance(v, (list, tuple)) and len(v) == 3):
                msgs.append("%s は 3 要素の色のはずです: %r" % (k, v))
                continue
            if min(v) < 0:
                msgs.append("%s に負の値があります: %r" % (k, v))
        elif kind == "f":
            try:
                fv = float(v)
            except (TypeError, ValueError):
                msgs.append("%s が数値ではありません: %r" % (k, v))
                continue
            lo, hi = _RANGE.get(k, (0.0, 1.0))
            if (lo is not None and fv < lo) or (hi is not None and fv > hi):
                msgs.append("%s = %g が範囲外です（%s〜%s）" % (k, fv, lo, hi))
    return msgs


# 物理的な範囲（OpenPBR の表の range 列。None = 上限/下限なし）。表に無いものは [0, 1]
_RANGE = {p["name"]: tuple(p["range"]) for p in DEF["params"] if p.get("range")}
