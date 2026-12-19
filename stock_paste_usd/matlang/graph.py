# -*- coding: utf-8 -*-
"""共通言語 v2 ── ノード層（テクスチャの加工）。RELEASE_PLAN §2.3

パラメータ P（意味層の 1 項目）は、次の 3 つを同時に持てる:
    P["value"]  定数（グラフを読めない相手のための近似値でもある）
    P["tex"]    「この 1 枚で見た目が合う」画像。加工つきのものは、ストックした DCC で焼いた画像
                （= グラフを読めないホスト・v1 のホスト・Unity / Unreal は今までどおりこれを貼るだけで合う）
    P["node"]   加工の式の木（このモジュールの語彙）。読めるホストはこれで元の加工を組み直す

ノード = dict。"type" と入力。入力はノード（dict）か定数（数 / [r, g, b]）:
  MaterialX 標準（名前・入力名も MaterialX 1.39 の標準ノードに合わせる https://materialx.org/ ）
    image       {"tex": T}                     T は v1 と同じテクスチャ記述（UV 変換・ch・invert を含む）
    constant    {"value": v}
    multiply / add / subtract   {"in1", "in2"}
    mix         {"fg", "bg", "mix"}            out = mix·fg + (1 - mix)·bg
    invert      {"in", "amount"=1}             out = amount - in
    clamp       {"in", "low"=0, "high"=1}
    remap       {"in", "inlow"=0, "inhigh"=1, "outlow"=0, "outhigh"=1}
    smoothstep  {"in", "low"=0, "high"=1}
    extract     {"in", "index"}                0..3
    combine3    {"in1", "in2", "in3"}
    luminance   {"in"}                         Rec.709 の係数（MaterialX の既定 lumacoeffs）
    hsvadjust   {"in", "amount"=[h, s, v]}     h は 1 = 1 回転（360°）の足し算、s・v は掛け算
    ifgreater   {"value1", "value2", "in1", "in2"}   value1 > value2 なら in1
    texcoord    {"index": 0 | 1}               0 = U、1 = V（ランプの座標）
  どのノードにも "space" を付けられる: その加工を計算した色空間（例 "acescg"）。無ければ lin_rec709。
    HSV の調整のように色空間で結果が変わる加工は、元の DCC の作業色空間で計算しないと同じにならない
    （2026-12-16 実測: Maya の colorCorrect の HSV は ACEScg で計算 → _test\\tools\\eval_graph.py）
  spu: 拡張（MaterialX に無いが DCC でよく使う）
    spu:ramp    {"in": 座標のノード, "keys": [[pos, [r, g, b]], ...], "interp": "linear" | "constant" | "smooth"}
    spu:layer   {"layers": [{"in", "alpha"=1, "mode"}...]}  下から順に重ねる。mode: over / multiply / add / screen /
                subtract / lighten / darken / difference
    spu:bake    {"source": "maya:noise" など}  訳せなかった（焼いた）ことの印。見た目は P["tex"] の画像
"""
import copy

VOCAB = ("image", "constant", "multiply", "add", "subtract", "mix", "invert", "clamp", "remap", "smoothstep", "extract",
         "combine3", "luminance", "hsvadjust", "ifgreater", "texcoord", "spu:ramp", "spu:layer", "spu:bake")
LAYER_MODES = ("over", "multiply", "add", "screen", "subtract", "lighten", "darken", "difference")
LUMA = (0.2126, 0.7152, 0.0722)      # MaterialX の luminance ノードの既定 lumacoeffs（Rec.709）

# ノードの入力名（定数とノードのどちらでも入るもの）
INPUTS = {
    "multiply": ("in1", "in2"), "add": ("in1", "in2"), "subtract": ("in1", "in2"), "mix": ("fg", "bg", "mix"),
    "invert": ("in", "amount"), "clamp": ("in", "low", "high"), "remap": ("in", "inlow", "inhigh", "outlow", "outhigh"),
    "smoothstep": ("in", "low", "high"), "extract": ("in",), "combine3": ("in1", "in2", "in3"), "luminance": ("in",),
    "hsvadjust": ("in",), "ifgreater": ("value1", "value2", "in1", "in2"), "spu:ramp": ("in",),
}


def is_node(x):
    return isinstance(x, dict) and "type" in x


def image(T):
    return {"type": "image", "tex": copy.deepcopy(T)}


def node(type_, **inputs):
    if type_ not in VOCAB:
        raise ValueError("ノード層の語彙にありません: %s" % type_)
    d = {"type": type_}
    d.update(inputs)
    return d


def walk(n):
    """木の中のノードを全部（深さ優先、親が先）"""
    if not is_node(n):
        return
    yield n
    for k in INPUTS.get(n["type"], ()):
        if is_node(n.get(k)):
            yield from walk(n[k])
    if n["type"] == "spu:layer":
        for L in n.get("layers") or []:
            for k in ("in", "alpha"):
                if is_node(L.get(k)):
                    yield from walk(L[k])


def iter_images(n):
    """木の中の画像のテクスチャ記述（T）"""
    for x in walk(n):
        if x["type"] == "image" and isinstance(x.get("tex"), dict):
            yield x["tex"]


# 色の定数として作業色空間を持つ入力（色空間の行列で変換してよいもの = 色そのもの・色の足し算）。
# multiply の in2（ゲイン）は掛け算なので行列では正しく移せない → 変換しない（チャンネルごとのゲインは近似になる）
_COLOR_SLOTS = {"constant": ("value",), "mix": ("fg", "bg"), "add": ("in1", "in2"), "subtract": ("in1", "in2"),
                "ifgreater": ("in1", "in2"), "clamp": ("low", "high"), "remap": ("outlow", "outhigh")}


def convert_colors(n, conv):
    """木の中の色の定数（3 要素）を conv([r, g, b]) で置き換える（作業色空間 → lin_rec709 など）。その場で書き換える"""
    for x in walk(n):
        t = x["type"]
        for k in _COLOR_SLOTS.get(t, ()):
            v = x.get(k)
            if isinstance(v, (list, tuple)) and len(v) >= 3 and not is_node(v):
                x[k] = list(conv(list(v[:3])))
        if t == "spu:ramp":
            x["keys"] = [[p, list(conv(list(c[:3])))] if isinstance(c, (list, tuple)) else [p, c]
                         for p, c in x.get("keys") or []]
        if t == "spu:layer":
            for L in x.get("layers") or []:
                v = L.get("in")
                if isinstance(v, (list, tuple)) and len(v) >= 3:
                    L["in"] = list(conv(list(v[:3])))
    return n


def simplify(n):
    """画像 1 枚で表せるもの（反転・チャンネルの取り出し）を T に畳み込む。元の木は変えない"""
    if not is_node(n):
        return n
    n = dict(n)
    for k in INPUTS.get(n["type"], ()):
        if is_node(n.get(k)):
            n[k] = simplify(n[k])
    if n["type"] == "spu:layer":
        n["layers"] = [dict(L, **{k: simplify(L[k]) for k in ("in", "alpha") if is_node(L.get(k))})
                       for L in n.get("layers") or []]
    t = n["type"]
    src = n.get("in")
    if t == "spu:layer":
        # 同じ意味の形をそろえる: 一番下が不透明な over で、その上が不透明な multiply / add / subtract なら 2 項の計算
        L = n.get("layers") or []
        while len(L) >= 2 and L[0].get("mode", "over") == "over" and L[0].get("alpha", 1.0) == 1.0 \
                and L[1].get("alpha", 1.0) == 1.0 and L[1].get("mode") in ("multiply", "add", "subtract"):
            L = [{"in": {"type": L[1]["mode"], "in1": L[0].get("in", 0.0), "in2": L[1].get("in", 0.0)}}] + L[2:]
        if len(L) == 1 and L[0].get("mode", "over") == "over" and L[0].get("alpha", 1.0) == 1.0:
            return L[0].get("in", 0.0) if is_node(L[0].get("in")) else {"type": "constant", "value": L[0].get("in", 0.0)}
        n["layers"] = L
        return n
    if t == "invert" and is_node(src) and src["type"] == "image" and float(n.get("amount", 1.0) if not isinstance(
            n.get("amount", 1.0), list) else 1.0) == 1.0 and not is_node(n.get("amount")):
        T = dict(src["tex"])
        T["invert"] = not T.get("invert")
        return {"type": "image", "tex": T}
    if t == "extract" and is_node(src) and src["type"] == "image" and (src["tex"].get("ch") or "rgb") == "rgb":
        T = dict(src["tex"])
        T["ch"] = "rgba"[int(n.get("index", 0))]
        return {"type": "image", "tex": T}
    return n


def is_trivial(n):
    """画像 1 枚だけ（UV 変換・ch・反転は T の中）か、定数だけ = 焼かなくてよい"""
    return not is_node(n) or n["type"] in ("image", "constant")


def has_untranslatable(n):
    return any(x["type"] == "spu:bake" for x in walk(n))


def types(n):
    return sorted(set(x["type"] for x in walk(n)))


def validate(n, path="node"):
    """おかしなところを日本語の文で返す"""
    msgs = []
    for x in walk(n):
        t = x.get("type")
        if t not in VOCAB:
            msgs.append("%s: 語彙に無いノード %r" % (path, t))
        if t == "image" and not (isinstance(x.get("tex"), dict) and x["tex"].get("file")):
            msgs.append("%s: image に tex.file がありません" % path)
        if t == "spu:ramp":
            keys = x.get("keys") or []
            if not keys:
                msgs.append("%s: spu:ramp にキーがありません" % path)
            if any(not (0.0 <= float(k[0]) <= 1.0) for k in keys):
                msgs.append("%s: spu:ramp の位置は 0〜1" % path)
        if t == "spu:layer":
            for L in x.get("layers") or []:
                if L.get("mode", "over") not in LAYER_MODES:
                    msgs.append("%s: spu:layer の mode %r" % (path, L.get("mode")))
    return msgs


# ---------------------------------------------------------------------------------------------
# 定数の計算（グラフを読めない相手に渡す近似値・テスト用）。画像は value_of_image で与える（無ければ 0.5 の灰色）
# ---------------------------------------------------------------------------------------------
def _v3(x):
    if isinstance(x, (list, tuple)):
        return [float(c) for c in list(x)[:3]] + [0.0] * (3 - len(x[:3]))
    return [float(x)] * 3


def _rgb2hsv(c):
    r, g, b = c
    mx, mn = max(c), min(c)
    v = mx
    s = 0.0 if mx <= 0 else (mx - mn) / mx
    if mx == mn:
        h = 0.0
    elif mx == r:
        h = ((g - b) / (mx - mn)) % 6.0
    elif mx == g:
        h = (b - r) / (mx - mn) + 2.0
    else:
        h = (r - g) / (mx - mn) + 4.0
    return [h / 6.0, s, v]


def _hsv2rgb(c):
    h, s, v = c
    h = (h % 1.0) * 6.0
    i = int(h)
    f = h - i
    p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    return [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][i % 6]


def blend(mode, a, b):
    """spu:layer の重ね方（a = 下、b = 上）。1 チャンネル"""
    if mode == "multiply":
        return a * b
    if mode == "add":
        return a + b
    if mode == "screen":
        return 1 - (1 - a) * (1 - b)
    if mode == "subtract":
        return a - b
    if mode == "lighten":
        return max(a, b)
    if mode == "darken":
        return min(a, b)
    if mode == "difference":
        return abs(a - b)
    return b


def evaluate(n, uv=(0.5, 0.5), image_value=None, convert=None):
    """木を 1 点で計算して [r, g, b] を返す（近似値・テスト用）。
    convert(rgb, src, dst) を渡すと "space" の付いたノードをその色空間で計算する"""
    if not is_node(n):
        return _v3(n if n is not None else 0.0)
    sp = n.get("space")
    if sp and sp != "lin_rec709" and convert and "in" in n:
        inner = dict(n)
        inner.pop("space")
        inner["in"] = {"type": "constant", "value": convert(evaluate(n["in"], uv, image_value, convert), "lin_rec709", sp)}
        return list(convert(evaluate(inner, uv, image_value, convert), sp, "lin_rec709"))
    t = n["type"]
    ev = lambda k, d=0.0: evaluate(n.get(k, d), uv, image_value, convert)  # noqa: E731
    if t == "constant":
        return _v3(n.get("value", 0.0))
    if t == "image":
        return _v3(image_value(n["tex"], uv) if image_value else 0.5)
    if t == "texcoord":
        return _v3(uv[int(n.get("index", 0))])
    if t in ("multiply", "add", "subtract"):
        a, b = ev("in1"), ev("in2", 1.0 if t == "multiply" else 0.0)
        return [x * y if t == "multiply" else x + y if t == "add" else x - y for x, y in zip(a, b)]
    if t == "mix":
        fg, bg, m = ev("fg"), ev("bg"), ev("mix", 0.0)
        return [m[i] * fg[i] + (1 - m[i]) * bg[i] for i in range(3)]
    if t == "invert":
        a, amt = ev("in"), ev("amount", 1.0)
        return [amt[i] - a[i] for i in range(3)]
    if t == "clamp":
        a, lo, hi = ev("in"), ev("low", 0.0), ev("high", 1.0)
        return [min(max(a[i], lo[i]), hi[i]) for i in range(3)]
    if t == "remap":
        a, il, ih, ol, oh = ev("in"), ev("inlow", 0.0), ev("inhigh", 1.0), ev("outlow", 0.0), ev("outhigh", 1.0)
        return [ol[i] + (a[i] - il[i]) * (oh[i] - ol[i]) / ((ih[i] - il[i]) or 1e-9) for i in range(3)]
    if t == "smoothstep":
        a, lo, hi = ev("in"), ev("low", 0.0), ev("high", 1.0)
        out = []
        for i in range(3):
            x = min(max((a[i] - lo[i]) / ((hi[i] - lo[i]) or 1e-9), 0.0), 1.0)
            out.append(x * x * (3 - 2 * x))
        return out
    if t == "extract":
        return _v3(ev("in")[min(int(n.get("index", 0)), 2)])
    if t == "combine3":
        return [ev("in1")[0], ev("in2")[0], ev("in3")[0]]
    if t == "luminance":
        a = ev("in")
        return _v3(sum(LUMA[i] * a[i] for i in range(3)))
    if t == "hsvadjust":
        a = ev("in")
        h, s, v = _rgb2hsv(a)
        amt = _v3(n.get("amount", [0.0, 1.0, 1.0]))
        return list(_hsv2rgb([h + amt[0], min(max(s * amt[1], 0.0), 1.0), v * amt[2]]))
    if t == "ifgreater":
        return ev("in1") if ev("value1")[0] > ev("value2")[0] else ev("in2")
    if t == "spu:ramp":
        x = ev("in")[0]
        keys = sorted(([float(p), _v3(c)] for p, c in n.get("keys") or [[0.0, 0.0]]), key=lambda k: k[0])
        if x <= keys[0][0]:
            return keys[0][1]
        for (p0, c0), (p1, c1) in zip(keys, keys[1:]):
            if x <= p1:
                if n.get("interp") == "constant":
                    return c0
                f = (x - p0) / ((p1 - p0) or 1e-9)
                if n.get("interp") == "smooth":
                    f = f * f * (3 - 2 * f)
                return [c0[i] + (c1[i] - c0[i]) * f for i in range(3)]
        return keys[-1][1]
    if t == "spu:layer":
        out = [0.0, 0.0, 0.0]
        for L in n.get("layers") or []:
            c = evaluate(L.get("in", 0.0), uv, image_value, convert)
            a = evaluate(L.get("alpha", 1.0), uv, image_value, convert)[0]
            mode = L.get("mode", "over")
            out = [out[i] * (1 - a) + blend(mode, out[i], c[i]) * a for i in range(3)]
        return out
    return [0.5, 0.5, 0.5]      # spu:bake（見た目は焼いた画像）
