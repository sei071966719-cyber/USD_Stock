# -*- coding: utf-8 -*-
"""共通言語（spu マテリアル言語）v2。

  ① 意味層   schema.py  … OpenPBR Surface 1.1.2 のパラメータ＋単位（units.py）
  ② ノード層 graph.py   … MaterialX の語彙＋spu: 拡張（P2 で追加）
  ③ 母語層   cm["native"] … 各ホストが持つ原文（今までどおり）

設計と出典は docs/RELEASE_PLAN.md §2。pxr / DCC に依存しない純 Python にしておく（どこでも単体テストできるように）。
"""
from . import units, schema  # noqa: F401
from .schema import SCHEMA_VERSION, upgrade, to_v1, for_host, from_host, validate  # noqa: F401
