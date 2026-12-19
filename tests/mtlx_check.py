# -*- coding: utf-8 -*-
"""USD の mtlx ネットワーク（info:id = ND_...）を MaterialX の標準ライブラリの nodedef と照らし合わせる。
pxr と MaterialX（python）が要る（Blender 5.x の python に両方ある）。
使い方: python -I tests/mtlx_check.py <stock.usdc ...>   / テストからは check(stage) を呼ぶ
"""
import sys

_LIB = None

# USD の型 → MaterialX の型
_TYPES = {"color3f": "color3", "float": "float", "float2": "vector2", "float3": "vector3", "float4": "vector4",
          "int": "integer", "bool": "boolean", "string": "string", "asset": "filename", "token": "string",
          "normal3f": "vector3", "vector3f": "vector3"}


def _lib():
    global _LIB
    if _LIB is None:
        import MaterialX as mx
        doc = mx.createDocument()
        mx.loadLibraries(mx.getDefaultDataLibraryFolders(), mx.getDefaultDataSearchPath(), doc)
        _LIB = doc
    return _LIB


def check(stage):
    """問題の一覧（日本語）。空なら OK"""
    from pxr import UsdShade
    lib = _lib()
    probs = []
    n = 0
    for prim in stage.Traverse():
        sh = UsdShade.Shader(prim)
        if not sh:
            continue
        nid = sh.GetIdAttr().Get() if sh.GetIdAttr() else None
        if not nid or not str(nid).startswith("ND_"):
            continue
        n += 1
        nd = lib.getNodeDef(str(nid))
        if nd is None:
            probs.append("%s: MaterialX に無いノード %s" % (prim.GetPath(), nid))
            continue
        for inp in sh.GetInputs():
            name = inp.GetBaseName()
            d = nd.getActiveInput(name)
            if d is None:
                probs.append("%s: %s に入力 %s はありません" % (prim.GetPath(), nid, name))
                continue
            t = _TYPES.get(str(inp.GetTypeName()), str(inp.GetTypeName()))
            if t != d.getType():
                probs.append("%s: %s.%s の型 %s（MaterialX は %s）" % (prim.GetPath(), nid, name, t, d.getType()))
        for out in sh.GetOutputs():
            o = nd.getActiveOutput(out.GetBaseName()) or (nd.getActiveOutputs() or [None])[0]
            t = _TYPES.get(str(out.GetTypeName()), str(out.GetTypeName()))
            if str(out.GetTypeName()) == "token" and o is not None and o.getType() in ("surfaceshader", "volumeshader",
                                                                                         "displacementshader"):
                continue        # USD ではシェーダーの出力は token で書く（UsdShade の決まり）
            if o is not None and t != o.getType():
                probs.append("%s: %s の出力の型 %s（MaterialX は %s）" % (prim.GetPath(), nid, t, o.getType()))
    return probs, n


if __name__ == "__main__":
    from pxr import Usd
    sys.stdout.reconfigure(encoding="utf-8")
    bad = 0
    for p in sys.argv[1:]:
        probs, n = check(Usd.Stage.Open(p))
        print("%s: ND_ ノード %d 個、問題 %d" % (p, n, len(probs)))
        for x in probs[:40]:
            print("  ", x)
        bad += len(probs)
    sys.exit(1 if bad else 0)
