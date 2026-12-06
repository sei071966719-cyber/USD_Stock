// Stock Paste USD: 内蔵のトゥーンシェーダー（lilToon が無いプロジェクト用）
// ビルトイン / URP の両方で動くように、パイプライン固有のインクルードを使わずに書いています（Unity 2019.4 〜 Unity 6）。
// プロパティ名は lilToon に合わせてあるので、あとから lilToon に切り替えても値がそのまま引き継がれます。
Shader "StockPasteUSD/Toon"
{
    Properties
    {
        _MainTex ("メイン", 2D) = "white" {}
        _Color ("色", Color) = (1,1,1,1)
        [Toggle] _UseBumpMap ("ノーマルマップを使う", Float) = 0
        [Normal] _BumpMap ("ノーマルマップ", 2D) = "bump" {}
        _BumpScale ("ノーマルの強さ", Float) = 1
        _ShadowColor ("影の色", Color) = (1,0.91,0.92,1)
        _ShadowBorderColor ("影の境界の色", Color) = (1,0.79,0.85,1)
        _ShadowStrength ("影の強さ", Range(0,1)) = 1
        _ShadowBorder ("影の境界", Range(0,1)) = 0.5
        _ShadowBlur ("影のぼかし", Range(0,1)) = 0.1
        _ShadowBorderRange ("境界の色の幅", Range(0,1)) = 0.08
        [Toggle] _UseRim ("リムライト", Float) = 1
        _RimColor ("リムの色", Color) = (1,1,1,0.325)
        _RimBorder ("リムの境界", Range(0,1)) = 0.5
        _RimBlur ("リムのぼかし", Range(0,1)) = 0.65
        _RimFresnelPower ("リムのフレネル", Range(0.01,50)) = 3.5
        [Toggle] _UseEmission ("発光", Float) = 0
        _EmissionMap ("発光マップ", 2D) = "white" {}
        [HDR] _EmissionColor ("発光の色", Color) = (0,0,0,1)
        _LightMinLimit ("最低の明るさ", Range(0,1)) = 0.05
        _LightMaxLimit ("最大の明るさ", Range(0,10)) = 1
        _OutlineWidth ("アウトラインの太さ (cm)", Range(0,1)) = 0.1
        _OutlineColor ("アウトラインの色", Color) = (0.2075,0.2075,0.2075,1)
        _Cutoff ("アルファのしきい値", Range(0,1)) = 0
        [Enum(UnityEngine.Rendering.CullMode)] _Cull ("カリング", Float) = 0
        [Enum(UnityEngine.Rendering.BlendMode)] _SrcBlend ("Src", Float) = 1
        [Enum(UnityEngine.Rendering.BlendMode)] _DstBlend ("Dst", Float) = 0
        [Enum(Off,0,On,1)] _ZWrite ("ZWrite", Float) = 1
    }

    CGINCLUDE
    #include "UnityCG.cginc"
    #include "UnityLightingCommon.cginc"
    sampler2D _MainTex; float4 _MainTex_ST; float4 _Color;
    sampler2D _BumpMap; float _BumpScale, _UseBumpMap;
    float4 _ShadowColor, _ShadowBorderColor; float _ShadowStrength, _ShadowBorder, _ShadowBlur, _ShadowBorderRange;
    float _UseRim; float4 _RimColor; float _RimBorder, _RimBlur, _RimFresnelPower;
    float _UseEmission; sampler2D _EmissionMap; float4 _EmissionColor;
    float _LightMinLimit, _LightMaxLimit, _OutlineWidth; float4 _OutlineColor; float _Cutoff;
    // URP が設定するメインライト（ビルトインでは使わない）
    float4 _MainLightPosition; float4 _MainLightColor;

    struct appdata { float4 vertex : POSITION; float3 normal : NORMAL; float4 tangent : TANGENT; float2 uv : TEXCOORD0; };
    struct v2f
    {
        float4 pos : SV_POSITION; float2 uv : TEXCOORD0; float3 wpos : TEXCOORD1;
        float3 n : TEXCOORD2; float3 t : TEXCOORD3; float3 b : TEXCOORD4; float3 amb : TEXCOORD5;
    };

    // URP はメインライトを _MainLightPosition に入れる。ビルトインでは設定されない（= 0）
    bool IsUrp() { return dot(_MainLightPosition.xyz, _MainLightPosition.xyz) > 1e-6 || dot(_MainLightColor.rgb, 1) > 0; }

    v2f vert(appdata v)
    {
        v2f o;
        o.pos = UnityObjectToClipPos(v.vertex);
        o.uv = TRANSFORM_TEX(v.uv, _MainTex);
        o.wpos = mul(unity_ObjectToWorld, v.vertex).xyz;
        o.n = UnityObjectToWorldNormal(v.normal);
        o.t = UnityObjectToWorldDir(v.tangent.xyz);
        o.b = cross(o.n, o.t) * v.tangent.w * unity_WorldTransformParams.w;
        o.amb = IsUrp() ? 0 : max(ShadeSH9(float4(0, 1, 0, 1)), 0);   // ビルトインは環境光（上方向）も明るさに入れる
        return o;
    }

    void MainLight(out float3 dir, out float3 col)
    {
        if (IsUrp()) { dir = _MainLightPosition.xyz; col = _MainLightColor.rgb; }
        else { dir = _WorldSpaceLightPos0.xyz; col = _LightColor0.rgb; }
        if (dot(dir, dir) > 1e-6) dir = normalize(dir);
        if (dot(dir, dir) < 1e-6) dir = normalize(float3(0.3, 1, 0.4));   // ライトが無いとき
    }

    float4 fragToon(v2f i, float facing)
    {
        float4 tex = tex2D(_MainTex, i.uv) * _Color;
        clip(tex.a - _Cutoff - 1e-5 * step(0.0001, _Cutoff));
        float3 n = normalize(i.n);
        if (_UseBumpMap > 0.5)
        {
            float3 tn = UnpackNormal(tex2D(_BumpMap, i.uv)); tn.xy *= _BumpScale; tn = normalize(tn);
            n = normalize(tn.x * i.t + tn.y * i.b + tn.z * i.n);
        }
        n *= facing;                                   // 両面表示の裏側
        float3 L, lc;
        MainLight(L, lc);
        // lilToon と同じ考え方: ライトの色を「最低 〜 最大」に収める（ライトの強さでテクスチャの色が崩れない）
        float3 light = clamp(max(lc, i.amb), _LightMinLimit, _LightMaxLimit);
        if (max(light.r, max(light.g, light.b)) <= _LightMinLimit + 1e-4 && max(lc.r, max(lc.g, lc.b)) < 1e-4) light = _LightMaxLimit;
        float h = dot(n, L) * 0.5 + 0.5;
        float lit = smoothstep(_ShadowBorder - _ShadowBlur * 0.5, _ShadowBorder + _ShadowBlur * 0.5, h);
        float3 shadowTint = lerp(1, _ShadowColor.rgb, _ShadowStrength);
        float border = saturate(1 - abs(h - _ShadowBorder) / max(_ShadowBorderRange, 1e-4)) * (1 - lit) * _ShadowStrength;
        float3 shade = lerp(shadowTint, 1, lit);
        shade = lerp(shade, _ShadowBorderColor.rgb, border * 0.5);
        float3 col = tex.rgb * shade * light;
        if (_UseRim > 0.5)
        {
            float3 V = normalize(_WorldSpaceCameraPos - i.wpos);
            float f = pow(1 - saturate(dot(n, V)), _RimFresnelPower);
            float rim = smoothstep(_RimBorder - _RimBlur * 0.5, _RimBorder + _RimBlur * 0.5, f) * _RimColor.a * lerp(0.5, 1, lit);
            col += _RimColor.rgb * light * rim;
        }
        if (_UseEmission > 0.5) col += tex2D(_EmissionMap, i.uv).rgb * _EmissionColor.rgb;
        return float4(col, tex.a);
    }

    // アウトライン（裏面を法線方向に押し出す）
    struct v2fo { float4 pos : SV_POSITION; float2 uv : TEXCOORD0; };
    v2fo vertOutline(appdata v)
    {
        v2fo o;
        float3 w = mul(unity_ObjectToWorld, v.vertex).xyz;
        float3 n = UnityObjectToWorldNormal(v.normal);
        w += n * _OutlineWidth * 0.01;               // cm → m
        o.pos = mul(UNITY_MATRIX_VP, float4(w, 1));
        o.uv = TRANSFORM_TEX(v.uv, _MainTex);
        return o;
    }
    float4 fragOutline(v2fo i) : SV_Target
    {
        float4 tex = tex2D(_MainTex, i.uv) * _Color;
        clip(tex.a - _Cutoff - 1e-5 * step(0.0001, _Cutoff));
        clip(_OutlineWidth - 1e-4);
        float3 L, lc; MainLight(L, lc);
        float3 light = clamp(lc, _LightMinLimit, _LightMaxLimit);
        if (max(lc.r, max(lc.g, lc.b)) < 1e-4) light = _LightMaxLimit;
        return float4(tex.rgb * _OutlineColor.rgb * light, 1);
    }

    // 影を落とす・深度
    struct v2fs { float4 pos : SV_POSITION; float2 uv : TEXCOORD0; };
    v2fs vertShadow(appdata v)
    {
        v2fs o;
        o.pos = UnityObjectToClipPos(v.vertex);
        #if defined(UNITY_REVERSED_Z)
        o.pos.z = min(o.pos.z, o.pos.w * UNITY_NEAR_CLIP_VALUE);
        #else
        o.pos.z = max(o.pos.z, o.pos.w * UNITY_NEAR_CLIP_VALUE);
        #endif
        o.uv = TRANSFORM_TEX(v.uv, _MainTex);
        return o;
    }
    float4 fragShadow(v2fs i) : SV_Target
    {
        clip((tex2D(_MainTex, i.uv) * _Color).a - _Cutoff - 1e-5 * step(0.0001, _Cutoff));
        return 0;
    }
    ENDCG

    // ---------------- URP ----------------
    SubShader
    {
        Tags { "RenderPipeline" = "UniversalPipeline" "RenderType" = "Opaque" "Queue" = "Geometry" }
        Pass
        {
            Name "Forward"
            Tags { "LightMode" = "UniversalForward" }
            Cull [_Cull] ZWrite [_ZWrite] Blend [_SrcBlend] [_DstBlend]
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 3.0
            float4 frag(v2f i, float facing : VFACE) : SV_Target { return fragToon(i, facing >= 0 ? 1 : -1); }
            ENDCG
        }
        Pass
        {
            Name "Outline"
            Tags { "LightMode" = "SRPDefaultUnlit" }
            Cull Front ZWrite [_ZWrite]
            CGPROGRAM
            #pragma vertex vertOutline
            #pragma fragment fragOutline
            ENDCG
        }
        Pass
        {
            Name "ShadowCaster"
            Tags { "LightMode" = "ShadowCaster" }
            Cull [_Cull] ZWrite On ColorMask 0
            CGPROGRAM
            #pragma vertex vertShadow
            #pragma fragment fragShadow
            ENDCG
        }
        Pass
        {
            Name "DepthOnly"
            Tags { "LightMode" = "DepthOnly" }
            Cull [_Cull] ZWrite On ColorMask 0
            CGPROGRAM
            #pragma vertex vertShadow
            #pragma fragment fragShadow
            ENDCG
        }
    }

    // ---------------- ビルトイン ----------------
    SubShader
    {
        Tags { "RenderType" = "Opaque" "Queue" = "Geometry" }
        Pass
        {
            Name "Forward"
            Tags { "LightMode" = "ForwardBase" }
            Cull [_Cull] ZWrite [_ZWrite] Blend [_SrcBlend] [_DstBlend]
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 3.0
            float4 frag(v2f i, float facing : VFACE) : SV_Target { return fragToon(i, facing >= 0 ? 1 : -1); }
            ENDCG
        }
        Pass
        {
            Name "Outline"
            Tags { "LightMode" = "Always" }
            Cull Front ZWrite [_ZWrite]
            CGPROGRAM
            #pragma vertex vertOutline
            #pragma fragment fragOutline
            ENDCG
        }
        Pass
        {
            Name "ShadowCaster"
            Tags { "LightMode" = "ShadowCaster" }
            Cull [_Cull]
            CGPROGRAM
            #pragma vertex vs
            #pragma fragment fs
            #pragma multi_compile_shadowcaster
            struct v2s { V2F_SHADOW_CASTER; float2 uv : TEXCOORD1; };
            v2s vs(appdata_base v) { v2s o; TRANSFER_SHADOW_CASTER_NORMALOFFSET(o) o.uv = TRANSFORM_TEX(v.texcoord.xy, _MainTex); return o; }
            float4 fs(v2s i) : SV_Target { clip((tex2D(_MainTex, i.uv) * _Color).a - _Cutoff - 1e-5 * step(0.0001, _Cutoff)); SHADOW_CASTER_FRAGMENT(i) }
            ENDCG
        }
    }
    Fallback Off
}
