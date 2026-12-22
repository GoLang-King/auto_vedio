"""自然风景影视专用提示词编译器。

核心原则：
- 杜绝堆叠 cinematic / masterpiece / 8K / photorealistic 等空泛修饰词；
- 显式编译具体光学镜头参数、空间前中后景层次、太阳角度与自然色温、
  大气散射/雾气物理、水体/云层/植被连续物理运动及摄影机惯性运镜；
- 严禁人脸修复、人物乱入、游戏 CG 感与过度 HDR。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class LandscapeShotSpec:
    scene_type: str
    title_zh: str
    foreground: str
    midground: str
    background: str
    lighting_weather: str
    atmosphere_depth: str
    physical_motion: str
    camera_lens: str
    camera_motion: str
    color_exposure: str

    def to_dict(self) -> dict:
        return asdict(self)


LANDSCAPE_NEGATIVE_PROMPT = (
    "people, person, human, face, portrait, anime, cartoon, 3d render, CGI, unreal engine, "
    "artificial HDR, oversaturated, neon colors, plastic foliage, over-sharpened, halo, "
    "lens flare, fake vignette, text, watermark, subtitle, logo, blurry, lowres, frame border"
)

FIVE_LANDSCAPE_PRESETS: dict[str, LandscapeShotSpec] = {
    "alpine_cloud_sea": LandscapeShotSpec(
        scene_type="alpine_cloud_sea",
        title_zh="高山与云海",
        foreground="dark pine tree ridge silhouettes partially veiled by thin rising mist",
        midground="vast valley floor filled with dense layered stratocumulus cloud sea drifting slowly between rocky spurs",
        background="jagged granite and snow-dusted alpine peaks rising above the cloud deck under clear pale dawn sky",
        lighting_weather="low-angle 10-degree early sunrise sunlight grazing only the eastern rock faces, cool 7500K blue ambient light in shadowed valleys",
        atmosphere_depth="strong Rayleigh aerial perspective with progressively desaturated blue-gray distant ridges",
        physical_motion="cloud sea flows steadily like slow fluid over mountain saddles while valley mist curls gently upward; mountain geometry remains rock-solid",
        camera_lens="shot on medium-format 65mm cinema camera, 50mm prime lens at f/8, deep natural optical sharpness",
        camera_motion="slow continuous aerial gimbal glide forward with steady level horizon and smooth physical inertia",
        color_exposure="natural restrained documentary color grade, clean highlight roll-off on sunlit snow, rich uncrushed pine shadows",
    ),
    "forest_stream": LandscapeShotSpec(
        scene_type="forest_stream",
        title_zh="森林与溪流",
        foreground="wet dark river stones covered in damp velvet moss and overhanging green fern fronds",
        midground="clear cold mountain creek winding over terraced pebbles with white aerated ripples and specular reflections",
        background="tall old-growth cedar and fir trunks receding into soft translucent morning forest fog",
        lighting_weather="diffused overcast morning canopy light with subtle soft sun shafts breaking through humid woodland mist",
        atmosphere_depth="layered woodland fog separating dark foreground trunks from pale misty deep forest planes",
        physical_motion="cold stream water flows continuously downstream around stationary moss rocks with consistent foam trails; gentle breeze sways fern tips naturally",
        camera_lens="35mm cinema prime lens at f/4, natural optical depth of field keeping midground water sharp",
        camera_motion="locked tripod with imperceptible slow slider push forward along the stream bank",
        color_exposure="earthy natural greens and dark damp stone tones, authentic exposure without artificial saturation boost",
    ),
    "coastal_waves": LandscapeShotSpec(
        scene_type="coastal_waves",
        title_zh="海岸与海浪",
        foreground="wet dark volcanic basalt shoreline and smooth damp black sand reflecting sky luminance",
        midground="rolling Pacific ocean swells cresting into white foam lines and washing steadily across dark rocks",
        background="steep weathered sea cliff headland and distant hazy ocean horizon under low broken clouds",
        lighting_weather="late golden hour side light at 12 degrees elevation casting warm low reflections across wet sand and cool steel-blue sea troughs",
        atmosphere_depth="fine salt sea spray mist softening the distant cliff edge and horizon transition",
        physical_motion="ocean swells roll rhythmically toward shore, breaking with realistic water gravity, spray mist, and receding thin water sheets over sand",
        camera_lens="40mm anamorphic cinema lens at f/5.6, natural horizon flatness, zero digital edge ringing",
        camera_motion="slow weighted tripod pan following the breaking wave line with stable horizon",
        color_exposure="restrained warm-ochre highlights against cool slate-blue ocean shadows, natural filmic dynamic range",
    ),
    "rainy_mountain_road": LandscapeShotSpec(
        scene_type="rainy_mountain_road",
        title_zh="雨后山间公路",
        foreground="glistening dark wet asphalt mountain road with tire-track puddles and damp concrete guardrail",
        midground="curving two-lane mountain highway winding along steep wet rock cuts and rain-soaked cedar slopes",
        background="layered misty mountain ridges disappearing into low drifting rain clouds",
        lighting_weather="cool post-rain overcast diffused skylight at 6500K with realistic specular wet-surface reflections on asphalt and leaves",
        atmosphere_depth="thick wet valley fog rising from forested ravines, clear perspective depth lines along the road curve",
        physical_motion="fine lingering mist drifts slowly across the wet road surface and hillside trees; subtle rain ripples disturb roadside puddles while road geometry stays rigid",
        camera_lens="35mm cinema lens at f/5.6, deep architectural perspective and authentic wet asphalt micro-texture",
        camera_motion="slow steady dolly forward along the center-right lane with smooth damping",
        color_exposure="subdued cool slate, wet charcoal asphalt, and muted wet evergreen palette, zero neon or HDR glow",
    ),
    "golden_grassland": LandscapeShotSpec(
        scene_type="golden_grassland",
        title_zh="日出日落草原",
        foreground="tall wild meadow grass blades and seed heads backlit by warm low sun",
        midground="undulating open highland steppe stretching into rolling sunlit and shadowed hills",
        background="distant low mountain silhouette beneath expansive sunset sky with scattered cirrus clouds",
        lighting_weather="warm 3400K golden sunset grazing light from low right creating luminous rim light on grass blades and long soft ground shadows",
        atmosphere_depth="warm golden atmospheric haze softening the distant rolling hills and horizon line",
        physical_motion="steady wind sweeps visible coherent waves across the tall meadow grass from left to right while distant clouds drift imperceptibly",
        camera_lens="50mm cinema prime lens at f/2.8, natural shallow foreground blur transitioning to crisp sunlit midground meadow",
        camera_motion="gentle low-height lateral tracking glide over the grass tops with natural physical inertia",
        color_exposure="authentic warm amber-olive natural grassland tones, smooth exposure transition without clipped sky highlights",
    ),
}


def compile_landscape_prompts(spec: LandscapeShotSpec, *, consistency_anchors: list[str] | None = None) -> dict[str, str]:
    """将结构化自然风景规范编译为首帧生图提示词、视频运动提示词与专用负向提示词。"""
    anchors = ", ".join(a.strip() for a in (consistency_anchors or []) if a and a.strip())
    anchor_part = f"{anchors}. " if anchors else ""

    keyframe_prompt = (
        f"Authentic natural documentary landscape photograph. {anchor_part}"
        f"Foreground: {spec.foreground}. "
        f"Midground: {spec.midground}. "
        f"Background: {spec.background}. "
        f"Lighting: {spec.lighting_weather}. "
        f"Atmosphere: {spec.atmosphere_depth}. "
        f"Optics: {spec.camera_lens}. "
        f"Color and exposure: {spec.color_exposure}."
    )
    motion_prompt = (
        f"{spec.camera_motion}. {spec.physical_motion}. "
        f"Preserve natural exposure stability, authentic optical texture, and fixed geological terrain structure throughout the shot. "
        f"No cut, no artificial flicker, no people entering frame."
    )
    return {
        "scene_type": spec.scene_type,
        "title_zh": spec.title_zh,
        "keyframe_prompt": keyframe_prompt,
        "motion_prompt": motion_prompt,
        "negative_prompt": LANDSCAPE_NEGATIVE_PROMPT,
    }


def get_landscape_preset(scene_type: str) -> LandscapeShotSpec:
    if scene_type not in FIVE_LANDSCAPE_PRESETS:
        raise ValueError(f"未知自然风景场景: {scene_type}，可选: {list(FIVE_LANDSCAPE_PRESETS)}")
    return FIVE_LANDSCAPE_PRESETS[scene_type]
