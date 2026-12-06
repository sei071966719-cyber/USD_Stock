// Stock Paste USD: メタルネスとラフネスを Unity 形式（R = メタル、A = スムースネス / HDRP は Mask Map）に詰め直す
Shader "Hidden/StockPasteUSD/Pack"
{
    Properties
    {
        _Metal ("Metal", 2D) = "black" {}
        _Rough ("Rough", 2D) = "black" {}
    }
    SubShader
    {
        Cull Off ZWrite Off ZTest Always
        Pass
        {
            CGPROGRAM
            #pragma vertex vert_img
            #pragma fragment frag
            #include "UnityCG.cginc"
            sampler2D _Metal, _Rough;
            float _UseMetal, _UseRough, _MetalVal, _RoughVal, _RoughInvert, _Hdrp;
            float4 _MetalCh, _RoughCh;
            float4 frag (v2f_img i) : SV_Target
            {
                float m = _UseMetal > 0.5 ? dot(tex2D(_Metal, i.uv), _MetalCh) : _MetalVal;
                float r = _UseRough > 0.5 ? dot(tex2D(_Rough, i.uv), _RoughCh) : _RoughVal;
                if (_RoughInvert > 0.5) r = 1 - r;
                float s = 1 - r;
                return _Hdrp > 0.5 ? float4(m, 1, 0, s) : float4(m, 0, 0, s);
            }
            ENDCG
        }
    }
}
