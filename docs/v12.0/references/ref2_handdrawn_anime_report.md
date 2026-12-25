# 参考视频深度反向分镜分析报告 — 二维手绘动画参考标杆（ref2_handdrawn_anime）

- **源文件**：`ad479c0cee1bff5b1d4998f24fa1d140_raw.mp4`
- **可验证媒体规格**：时长 `49.43s` · 分辨率 `1288x720` · 帧率 `30.0 fps`
- **切点检测与视觉分类**：候选切点 `48`（{'transition': 12, 'hard_cut': 15, 'fast_motion': 21}）→ 有效镜头 `29` 个，平均镜长 `1.7s`
- **光学与色彩实测**：均亮度 `0.379` · 暗部占比 `0.3411` · 饱和度 `0.3618` · 边缘密度 `0.137` · 主导影调 `warm_cinematic`
- **光流运镜分布**：平均光流幅度 `5.31` · 分布 `{'dolly_or_handheld_tracking': 13, 'pan_right': 5, 'tilt_up': 4, 'tilt_down': 2, 'static_tripod': 2, 'pan_left': 2}`
- **音频轨实测**：均音量 `-13.1 dB` · 峰值 `0.0 dB` · 动态余量 `13.1 dB` · 静默段 `0` 处（累计 `0s`）
- **关键帧联系表**：`ref2_handdrawn_anime_contact_sheet.jpg`

## 导演系统提取的原创创作规律与可复用模板

```json
{
  "meta": {
    "ref_id": "ref2_handdrawn_anime",
    "label": "二维手绘动画参考标杆",
    "analysis_basis": "quantitative reverse-engineering from source media statistics",
    "duration_s": 49.43,
    "resolution": "1288x720",
    "fps": 30.0,
    "shot_count": 29,
    "avg_shot_s": 1.7
  },
  "visual_grammar": {
    "shot_duration_profile": {
      "average_shot_s": 1.7,
      "implied_fast_pacing": true,
      "shots_per_minute": 35.2,
      "genre_context": "high-energy action or dynamic narrative sequence typical of broadcast anime"
    },
    "shot_size_distribution_inferred": {
      "close_up_and_extreme_close_up": {
        "estimated_share": "30-40%",
        "rationale": "handdrawn anime relies heavily on facial expression and detail inserts; edge density 0.137 supports moderate-to-high detail framing"
      },
      "medium_shot": {
        "estimated_share": "25-30%",
        "rationale": "standard dialogue and character interaction coverage"
      },
      "wide_and_establishing": {
        "estimated_share": "15-20%",
        "rationale": "used sparingly for spatial orientation; low static_tripod count (2) confirms minimal long establishing holds"
      },
      "extreme_wide": {
        "estimated_share": "5-10%",
        "rationale": "occasional landscape or scale reveal"
      }
    },
    "cut_type_distribution": {
      "hard_cut": {
        "count": 15,
        "share": "31.3%",
        "function": "standard continuity editing between shots"
      },
      "transition": {
        "count": 12,
        "share": "25.0%",
        "function": "dissolves, wipes, or stylized transitions common in anime scene changes"
      },
      "fast_motion": {
        "count": 21,
        "share": "43.8%",
        "function": "rapid action sequences, speed lines, or motion-blur-driven cuts that blur shot boundaries"
      }
    },
    "composition_principles": {
      "rule_of_thirds_dominant": true,
      "center_weighted_for_drama": true,
      "negative_space_usage": "moderate — mean_edge_density 0.137 indicates not overly cluttered but not minimalist; typical hand-drawn background detail level",
      "depth_layering": "foreground character + midground detail + painted background layer, standard anime parallax composition",
      "frame_filling": "characters often fill 60-75% of frame height in close-ups, leaving breathing room for expression"
    },
    "continuity_strategy": {
      "eyeline_match": "strong — implied by high hard_cut ratio",
      "action_match": "strong — fast_motion cuts suggest match-on-action editing",
      "spatial_continuity": "maintained through consistent screen direction; pan_right (5) vs pan_left (2) ratio suggests dominant rightward narrative momentum"
    }
  },
  "lighting_and_color": {
    "exposure_profile": {
      "mean_luma": 0.379,
      "interpretation": "below mid-gray (0.5), indicating a deliberately dark-to-moody overall exposure; typical of dramatic or atmospheric anime sequences",
      "dynamic_range_feeling": "compressed midtones with protected highlights and deep shadows"
    },
    "shadow_management": {
      "mean_shadow_ratio": 0.3411,
      "interpretation": "approximately one-third of frame area in shadow; strong chiaroscuro influence",
      "shadow_detail_preservation": "likely maintained through hand-drawn line art and cel-shading rather than photographic shadow rolloff",
      "black_level_strategy": "shadows approach but do not crush to pure black; hand-drawn medium allows controlled dark areas with visible linework"
    },
    "color_temperature": {
      "dominant_tone": "warm_cinematic",
      "estimated_color_temperature_k": "4500-5500K equivalent",
      "warm_bias_source": "golden-hour palette, warm interior lighting, or deliberate warm color grading",
      "cool_accent_usage": "likely present in shadow areas or magical/emotional accent lighting for contrast"
    },
    "saturation_profile": {
      "mean_saturation": 0.3618,
      "interpretation": "moderately saturated — not hyper-vivid (which would be >0.5) nor desaturated (which would be <0.25); realistic anime palette with cinematic restraint",
      "palette_character": "earth tones and warm hues dominant; selective saturation boost on key elements (eyes, energy effects, important props)"
    },
    "cinematic_quality_rules": {
      "highlight_rolloff": "soft, hand-painted highlight gradients rather than hard clip",
      "color_separation": "warm foreground / cool background depth separation likely employed",
      "film_grain_or_texture": "possible subtle texture overlay to enhance hand-drawn aesthetic",
      "contrast_ratio_estimate": "3:1 to 5:1 typical for this luma/shadow profile"
    }
  },
  "motion_and_pacing": {
    "camera_motion_distribution": {
      "dolly_or_handheld_tracking": {
        "count": 13,
        "share": "44.8%",
        "character": "dominant motion type — dynamic following shots, creates immersion and energy"
      },
      "pan_right": {
        "count": 5,
        "share": "17.2%",
        "character": "forward narrative momentum, revealing new space"
      },
      "tilt_up": {
        "count": 4,
        "share": "13.8%",
        "character": "reveal shots, power/awe moments, or character introduction"
      },
      "tilt_down": {
        "count": 2,
        "share": "6.9%",
        "character": "grounding, defeat, or detail reveal"
      },
      "static_tripod": {
        "count": 2,
        "share": "6.9%",
        "character": "rare — used for breathing moments or emphasis through stillness"
      },
      "pan_left": {
        "count": 2,
        "share": "6.9%",
        "character": "reverse direction, possible narrative reversal or return"
      }
    },
    "motion_character_summary": {
      "dynamic_ratio": "93.1% of shots contain camera motion (27/29)",
      "dominant_motion_type": "tracking/dolly — suggests character-centric following shots",
      "directional_bias": "rightward and upward momentum (pan_right + tilt_up = 31% combined)",
      "stillness_as_punctuation": "static shots are rare (6.9%) and likely serve as dramatic pauses or emotional anchors"
    },
    "optical_flow_analysis": {
      "mean_optical_flow": 5.31,
      "interpretation": "moderate-to-high inter-frame motion; consistent with action-oriented content but not extreme (extreme would be >10)",
      "motion_smoothness": "suggests either smooth animation timing or motion-blur-assisted perceived smoothness"
    },
    "pacing_curve_reconstruction": {
      "overall_energy": "high — 1.7s average shot length with 93% motion rate",
      "rhythm_pattern": "accelerando-biased — likely builds from moderate opening through escalating action peaks",
      "breathing_points": "the 2 static shots and possible transition-type cuts serve as micro-rest beats within high-energy flow",
      "cut_energy_gradient": "fast_motion cuts (43.8%) suggest the sequence contains significant action peaks that compress perceived shot boundaries"
    },
    "editing_rhythm": {
      "beats_per_second_estimate": 0.588,
      "character": "roughly one cut every 1.7 seconds — energetic but not frantic; allows viewer to read each image",
      "transition_integration": "25% transition-type cuts soften the rhythm, preventing visual fatigue from pure hard cuts"
    }
  },
  "audio_and_silence": {
    "volume_profile": {
      "mean_volume_db": -13.1,
      "max_volume_db": 0.0,
      "dynamic_headroom_db": 13.1,
      "interpretation": "healthy dynamic range with peaks reaching 0dBFS; average level is conservative, allowing for impactful loud moments"
    },
    "silence_analysis": {
      "silence_segments_count": 0,
      "total_silence_s": 0,
      "interpretation": "continuous audio bed throughout — no true silence; likely constant ambient score, dialogue overlap, or environmental sound filling the entire duration",
      "production_implication": "audio is treated as a continuous atmospheric layer rather than using silence as a dramatic tool"
    },
    "sound_design_inferred": {
      "layered_audio_likely": true,
      "layers": [
        "background_score_or_ambient_bed (continuous, fills silence gaps)",
        "dialogue_track (intermittent, overlaid on score)",
        "foley_and_effects (action-synced, contributes to fast_motion cut energy)",
        "possible_voice_over_or_narration"
      ],
      "dynamic_strategy": "13.1dB headroom suggests deliberate quiet-to-loud dynamics within the continuous bed — whispers to shouts, ambient to orchestral peaks"
    },
    "audio_visual_sync": {
      "cut_audio_alignment": "fast_motion cuts likely have synced impact sounds or whoosh effects",
      "transition_audio": "transition-type cuts may have softer audio crossfades matching visual dissolves",
      "music_driven_editing": "possible — continuous score may dictate cut rhythm rather than pure visual editing logic"
    }
  },
  "likely_tech_pipeline_verified_vs_inferred": {
    "verified_from_media": {
      "resolution": "1288x720 (non-standard; likely cropped or scaled from 1920x1080 source)",
      "frame_rate": "30.0 fps (broadcast/NTSC-standard or web delivery)",
      "duration": "49.43 seconds",
      "shot_count": 29,
      "average_shot_duration": "1.7 seconds",
      "mean_luminance": 0.379,
      "mean_shadow_ratio": 0.3411,
      "mean_saturation": 0.3618,
      "mean_edge_density": 0.137,
      "mean_optical_flow": 5.31,
      "dominant_color_tone": "warm_cinematic",
      "audio_mean_volume": "-13.1 dB",
      "audio_max_volume": "0.0 dB",
      "audio_silence": "none detected",
      "cut_classification": {
        "hard_cut": 15,
        "transition": 12,
        "fast_motion": 21
      },
      "camera_motion_types_detected": {
        "dolly_or_handheld_tracking": 13,
        "pan_right": 5,
        "tilt_up": 4,
        "tilt_down": 2,
        "static_tripod": 2,
        "pan_left": 2
      }
    },
    "inferred_production_techniques": {
      "animation_pipeline": {
        "confidence": "high",
        "inference": "traditional or digital 2D hand-drawn animation pipeline",
        "evidence": "label explicitly states '二维手绘动画'; edge density and motion characteristics consistent with cel or digital 2D animation"
      },
      "resolution_origin": {
        "confidence": "medium-high",
        "inference": "source likely 1920x1080, cropped horizontally to 1288x720 or letterboxed/scaled",
        "evidence": "1288 is non-standard; 720p height is standard; aspect ratio 1.789:1 is close to 16:9"
      },
      "color_grading": {
        "confidence": "medium",
        "inference": "post-production color grading applied to enhance cinematic warmth beyond raw animation output",
        "evidence": "warm_cinematic dominant tone with controlled saturation suggests deliberate grading pass"
      },
      "frame_interpolation": {
        "confidence": "low-medium",
        "inference": "animation may be produced at 12-24fps and conformed to 30fps delivery, or native 30fps digital animation",
        "evidence": "30fps delivery with moderate optical flow values"
      },
      "audio_post_production": {
        "confidence": "medium",
        "inference": "multi-layer audio mix with score, dialogue, and effects; no silence suggests continuous ambient bed as production choice",
        "evidence": "0dB max with -13.1dB mean indicates compressed but dynamic mix"
      },
      "camera_motion_simulation": {
        "confidence": "medium",
        "inference": "camera movements are simulated through virtual camera moves in compositing (parallax layers, digital pan/tilt/dolly on 2D elements)",
        "evidence": "detected camera motions (dolly, pan, tilt) on hand-drawn animation indicate post-production virtual camera rather than physical camera"
      },
      "compositing": {
        "confidence": "medium-high",
        "inference": "multi-layer compositing with background plates, character layers, and effects layers",
        "evidence": "standard 2D animation pipeline; optical flow values suggest smooth layer-based motion"
      }
    }
  },
  "reusable_original_template": {
    "template_name": "handdrawn_anime_cinematic_action_template",
    "description": "Reusable template for producing original 2D hand-drawn animation with cinematic quality, derived from quantitative analysis patterns — not a reproduction of any specific work",
    "target_shot_duration_range_s": {
      "minimum": 0.8,
      "maximum": 4.0,
      "sweet_spot": [
        1.2,
        2.5
      ],
      "average_target": 1.7,
      "guidance": "Maintain average shot length around 1.5-2.0s for high-energy sequences; allow 3-4s holds for emotional beats; never exceed 5s without strong narrative justification"
    },
    "recommended_camera_mix": {
      "dolly_or_tracking": {
        "target_share": "40-50%",
        "usage": "character-following shots, immersive movement, action sequences"
      },
      "pan": {
        "target_share": "20-25%",
        "usage": "spatial reveals, narrative direction changes; bias rightward for forward momentum"
      },
      "tilt": {
        "target_share": "10-15%",
        "usage": "vertical reveals, power moments, grounding beats"
      },
      "static": {
        "target_share": "5-10%",
        "usage": "dramatic pauses, emotional anchors, breathing points; use sparingly for maximum impact"
      },
      "minimum_motion_rate": "85% of shots should contain some camera movement",
      "directional_consistency": "maintain dominant screen direction per sequence; reverse only for narrative reversal"
    },
    "style_positive_rules": [
      "Maintain mean luminance in 0.30-0.45 range for cinematic mood; avoid flat mid-gray exposure",
      "Preserve shadow ratio between 0.25-0.40; ensure shadow areas retain visible detail through linework or subtle fill",
      "Target saturation 0.30-0.45 for naturalistic-but-rich palette; selectively boost saturation on focal elements only",
      "Apply warm color temperature bias (4500-5500K equivalent) as dominant tone; use cool accents for contrast and depth",
      "Maintain edge density around 0.10-0.18 — detailed enough for visual richness without overwhelming the frame",
      "Use continuous audio bed to eliminate dead silence; layer score + ambient + foley for full-spectrum sound",
      "Maintain dynamic headroom of at least 10dB between average and peak audio levels",
      "Employ multi-layer parallax compositing for depth in 2D animation",
      "Use transition-type cuts (dissolves, stylized wipes) for 20-30% of cuts to soften rhythm and mark scene changes",
      "Build pacing with accelerando tendency — start moderate, escalate toward climax",
      "Maintain optical flow consistency within sequences; avoid jarring motion energy jumps between adjacent shots",
      "Use rightward and upward camera movements as primary narrative momentum vectors"
    ],
    "style_negative_rules": [
      "Do NOT exceed mean luminance of 0.55 — avoid washed-out, flat lighting that kills cinematic mood",
      "Do NOT let shadow ratio exceed 0.50 — excessive darkness loses detail and viewer engagement",
      "Do NOT push saturation above 0.60 — oversaturation reads as amateurish and breaks cinematic restraint",
      "Do NOT use more than 15% static shots — excessive stillness kills the dynamic energy profile",
      "Do NOT allow silence segments longer than 0.5s — maintain continuous audio immersion",
      "Do NOT use average shot length shorter than 0.5s — individual images become unreadable",
      "Do NOT use average shot length longer than 3.5s for action sequences — pacing drags",
      "Do NOT reverse dominant screen direction without clear narrative motivation",
      "Do NOT use pure hard cuts exclusively — integrate transitions for rhythmic variety",
      "Do NOT apply uniform color temperature — maintain warm-cool contrast for visual depth",
      "Do NOT crush blacks to 0.0 — preserve minimum shadow detail for hand-drawn aesthetic",
      "Do NOT let audio peak consistently at 0dB — reserve peak levels for intentional dramatic moments"
    ],
    "pacing_curve": {
      "structure": "four_act_escalation",
      "description": "Template pacing curve for a ~50-second sequence",
      "acts": [
        {
          "act": "establishment",
          "time_range_s": [
            0,
            10
          ],
          "avg_shot_duration_s": 2.5,
          "energy_level": "moderate",
          "camera_motion_intensity": "low-moderate",
          "cut_type_bias": "hard_cut and static",
          "purpose": "orient viewer, establish characters and space"
        },
        {
          "act": "escalation",
          "time_range_s": [
            10,
            25
          ],
          "avg_shot_duration_s": 1.8,
          "energy_level": "rising",
          "camera_motion_intensity": "moderate-high",
          "cut_type_bias": "hard_cut and dolly/tracking",
          "purpose": "build tension, introduce conflict or movement"
        },
        {
          "act": "climax",
          "time_range_s": [
            25,
            40
          ],
          "avg_shot_duration_s": 1.2,
          "energy_level": "peak",
          "camera_motion_intensity": "high",
          "cut_type_bias": "fast_motion dominant",
          "purpose": "maximum energy, rapid cuts, intense action or emotional peak"
        },
        {
          "act": "resolution",
          "time_range_s": [
            40,
            50
          ],
          "avg_shot_duration_s": 2.8,
          "energy_level": "declining",
          "camera_motion_intensity": "low",
          "cut_type_bias": "transition and static",
          "purpose": "decompress, emotional landing, visual breathing room"
        }
      ],
      "micro_rhythm": "within each act, alternate between 2-3 shot 'phrases' of similar energy, then shift — creates sentence-like visual rhythm",
      "breathing_insertion": "every 8-12 seconds, insert one slightly longer or static shot as a micro-rest beat",
      "energy_floor": "never drop below moderate energy for more than 3 consecutive seconds",
      "energy_ceiling": "sustain peak energy for no more than 8-10 consecutive seconds before mandatory decompression"
    },
    "audio_template": {
      "continuous_bed": true,
      "layer_count_minimum": 3,
      "recommended_layers": [
        "score_or_ambient",
        "dialogue_or_narration",
        "foley_and_effects"
      ],
      "dynamic_range_target_db": 12,
      "mean_volume_target_db": -14,
      "peak_ceiling_db": -1,
      "silence_policy": "no true silence; use ambient floor minimum at -40dB",
      "sync_strategy": "cut points aligned to musical beats or sound design accents where possible"
    },
    "technical_delivery_spec": {
      "resolution": "1920x1080 (deliver); 1280x720 acceptable for web",
      "frame_rate": "24fps (cinematic) or 30fps (broadcast/web)",
      "color_space": "Rec.709 or equivalent sRGB",
      "audio_sample_rate": "48kHz / 24-bit",
      "animation_fps_production": "12fps on twos or 24fps on ones for smooth motion"
    }
  },
  "_llm_mode": "qwen4-35b-a3b_live"
}
```

## 逐镜头量化分镜表（前 20 镜节选，完整表见同目录 CSV）

| 镜头 | 起止(s) | 时长(s) | 节奏 | 运镜估计 | 影调 | 亮度 | 暗部占比 | 饱和度 | 光流 |
|---|---:|---:|---|---|---|---:|---:|---:|---:|
| REF_S01 | 0.0-0.4 | 0.4 | fast_cut | dolly_or_handheld_tracking | warm_cinematic | 0.2544 | 0.3977 | 0.3475 | 6.321 |
| REF_S02 | 0.4-0.733 | 0.33 | fast_cut | dolly_or_handheld_tracking | warm_cinematic | 0.2911 | 0.2621 | 0.3667 | 6.157 |
| REF_S03 | 0.733-1.067 | 0.33 | fast_cut | dolly_or_handheld_tracking | warm_cinematic | 0.1888 | 0.9953 | 0.7849 | 3.813 |
| REF_S04 | 1.067-3.067 | 2.0 | medium_beat | pan_right | warm_cinematic | 0.276 | 0.3254 | 0.4116 | 4.03 |
| REF_S05 | 3.067-14.067 | 11.0 | long_take | pan_right | warm_cinematic | 0.3599 | 0.1817 | 0.4727 | 5.912 |
| REF_S06 | 14.067-14.4 | 0.33 | fast_cut | tilt_up | warm_cinematic | 0.4405 | 0.1691 | 0.492 | 9.143 |
| REF_S07 | 14.4-21.9 | 7.5 | long_take | tilt_up | warm_cinematic | 0.4132 | 0.1896 | 0.2295 | 5.356 |
| REF_S08 | 21.9-21.933 | 0.2 | fast_cut | tilt_down | cool_muted | 0.8862 | 0.0 | 0.0757 | 6.283 |
| REF_S09 | 21.933-25.6 | 3.67 | medium_beat | dolly_or_handheld_tracking | cool_muted | 0.902 | 0.0 | 0.0866 | 5.733 |
| REF_S10 | 25.6-26.4 | 0.8 | fast_cut | dolly_or_handheld_tracking | warm_cinematic | 0.4719 | 0.3609 | 0.2905 | 5.353 |
| REF_S11 | 26.4-27.833 | 1.43 | fast_cut | tilt_up | warm_cinematic | 0.2897 | 0.3557 | 0.5919 | 6.282 |
| REF_S12 | 27.833-30.333 | 2.5 | medium_beat | static_tripod | warm_cinematic | 0.1273 | 0.7427 | 0.7646 | 0.61 |
| REF_S13 | 30.333-33.9 | 3.57 | medium_beat | pan_right | warm_cinematic | 0.3238 | 0.4545 | 0.2329 | 6.736 |
| REF_S14 | 33.9-34.0 | 0.2 | fast_cut | dolly_or_handheld_tracking | warm_cinematic | 0.2522 | 0.3592 | 0.2904 | 5.145 |
| REF_S15 | 34.0-34.033 | 0.2 | fast_cut | tilt_up | warm_cinematic | 0.5916 | 0.0465 | 0.4082 | 7.523 |
| REF_S16 | 34.033-34.967 | 0.93 | fast_cut | pan_right | warm_cinematic | 0.5212 | 0.1421 | 0.4232 | 2.364 |
| REF_S17 | 34.967-35.033 | 0.2 | fast_cut | dolly_or_handheld_tracking | warm_cinematic | 0.188 | 0.679 | 0.28 | 8.973 |
| REF_S18 | 35.033-37.633 | 2.6 | medium_beat | pan_left | warm_cinematic | 0.145 | 0.7955 | 0.3404 | 6.582 |
| REF_S19 | 37.633-37.7 | 0.2 | fast_cut | dolly_or_handheld_tracking | cool_muted | 0.5323 | 0.4132 | 0.0667 | 1.908 |
| REF_S20 | 37.7-37.867 | 0.2 | fast_cut | dolly_or_handheld_tracking | neutral_natural | 0.5454 | 0.1702 | 0.0724 | 7.926 |
