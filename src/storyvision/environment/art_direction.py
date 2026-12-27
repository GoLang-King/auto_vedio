"""StoryVision V14.0-E — 专业环境美术 Skill (`environment-art-direction`) 执行引擎。

覆盖任务书第四、八节规定的六类原创真实场景：
1. chinese_commercial_street — 普通中国城市商业街
2. old_residential_compound  — 老旧居民小区
3. ordinary_home_interior    — 普通家庭室内
4. night_public_road         — 夜晚公共道路
5. after_rain_city_street    — 雨后城市街道
6. natural_landscape         — 自然风景

支持结构化确定性影视美术圣经 + 本地导演大模型 (qwen4-35b-a3b) 按剧本动态细化，
所有输出均为可执行的 `SceneEnvironmentSpec`，严禁堆砌泛化形容词。
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

from storyvision.environment.models import (
    CameraAngleSpec,
    LightingPhysics,
    LivedInDetail,
    MaterialSpec,
    SceneEnvironmentSpec,
    SpatialStructure,
)

SCENE_PRESETS: dict[str, dict[str, Any]] = {
    "chinese_commercial_street": {
        "title": "普通中国城市商业街",
        "location_context": "Mid-tier contemporary Chinese urban commercial street with mixed 4-6 story concrete buildings",
        "time_of_day": "late afternoon overcast daylight",
        "weather": "dry mild overcast with soft diffused sky",
        "narrative_mood": "authentic everyday bustling realism",
        "spatial_structure": SpatialStructure(
            architecture_layout=(
                "Two-point street perspective lined with 5-story tiled and painted concrete shop-houses, "
                "ground-floor glass storefronts with metal shutter tracks, aluminum-framed upper balconies with air-conditioner units"
            ),
            ground_geometry=(
                "Wide grey terrazzo sidewalk with yellow tactile paving strip, granite curbstone, "
                "two-lane weathered asphalt street with white crosswalk stripes and storm drain grates"
            ),
            foreground="Edge of a dark green metal street bollard, parked shared bicycle handlebar, and concrete planter curb",
            midground="Open pedestrian sidewalk zone (4m wide) in front of a bakery, pharmacy, and hardware shopfront with clear doorway thresholds",
            background="Receding commercial street canyon with overhead streetlamps, plane trees, parked white sedans, distant pedestrians, and mid-rise apartment blocks",
            character_zone="Midground sidewalk 2.5m in front of the glass storefront, feet firmly planted on terrazzo tiles",
            camera_position="Eye-level 1.55m street tripod 6m away looking slightly diagonal down the sidewalk",
        ),
        "materials": [
            MaterialSpec("sidewalk_tiles", "grey concrete paving slabs with yellow tactile blocks", "dust in joints, faint oil stains, minor chipped corners", "matte rough diffuse"),
            MaterialSpec("building_facade", "aged ceramic wall tiles and off-white exterior plaster", "rain streaks below AC brackets, weathered mortar lines", "low-sheen matte"),
            MaterialSpec("storefront_glass", "framed commercial plate glass", "subtle exterior street reflection with visible interior shelves behind glass", "semi-transparent specular"),
            MaterialSpec("asphalt_road", "dark aggregate asphalt", "pale tire wear tracks, patched tar seams, painted white lane markings", "rough matte"),
        ],
        "lived_in_details": [
            LivedInDetail("street_furniture", "neatly lined blue and yellow shared bicycles beside a stainless steel trash bin", "curb edge left midground", "anchors real Chinese street scale"),
            LivedInDetail("utilities", "external AC condenser units with condensate drain pipes and metal shutter boxes", "above ground-floor shopfronts", "eliminates sterile CG box look"),
            LivedInDetail("retail_life", "glass bakery display shelves, plastic stools by a noodle shop doorway, modest horizontal shop fascia", "right midground shopfronts", "lived-in neighborhood commerce"),
            LivedInDetail("background_life", "two distant pedestrians carrying shopping bags and a parked electric scooter", "15-30m down the sidewalk", "natural human scale without stealing focus"),
        ],
        "lighting_physics": LightingPhysics(
            key_light="broad soft overcast skylight from upper left providing even modeling",
            practical_lights=["warm interior fluorescent tubes inside storefronts", "subtle red-green traffic signal far downstreet"],
            color_temperature="5400K neutral daylight exterior balanced with 3800K warm shop interiors",
            contact_shadow_rule="crisp soft ambient-occlusion contact shadows under shoes, bicycle tires, bollards, and curb edges",
            reflections_and_occlusion="true storefront glass reflections showing opposite street trees and passing cars",
            weather_physics="gentle breeze rustling plane tree leaves",
            atmospheric_depth="subtle urban haze softening distant buildings 60m away while keeping midground crisp",
        ),
    },
    "old_residential_compound": {
        "title": "老旧居民小区",
        "location_context": "1990s northern/eastern Chinese walk-up brick-and-concrete residential courtyard",
        "time_of_day": "late morning gentle sun",
        "weather": "clear mild autumn air",
        "narrative_mood": "quiet grounded domestic memory",
        "spatial_structure": SpatialStructure(
            architecture_layout=(
                "Six-story weathered grey-ochre concrete residential building with recessed stairwell windows, "
                "rusted iron security grilles, dark green metal unit entrance door, and external laundry racks"
            ),
            ground_geometry=(
                "Cracked poured-concrete courtyard lane bordered by low red-brick flower beds, "
                "stone entrance step, and painted yellow parking lines"
            ),
            foreground="Low concrete wall edge with potted evergreens and a weathered bicycle wheel",
            midground="Courtyard walkway and unit entrance landing where residents pass and pause",
            background="Opposite residential block, mature locust trees, community bulletin board, and neatly bundled overhead utility cables",
            character_zone="Midground concrete walkway 3m from the unit doorway, standing naturally beside the brick planter",
            camera_position="Eye-level 1.5m handheld-stabilized camera across the courtyard lane",
        ),
        "materials": [
            MaterialSpec("building_wall", "pebble-dash cement plaster and aged paint", "damp discoloration near ground plinth, hairline cracks, faded paint patches", "rough matte"),
            MaterialSpec("courtyard_ground", "poured concrete pavement", "expansion joints, dry fallen leaves, worn smooth walking path", "matte textured"),
            MaterialSpec("metal_door_grilles", "painted dark green steel security door and window bars", "chipped paint edges, minor rust streaks around hinges", "semi-matte oxidized metal"),
        ],
        "lived_in_details": [
            LivedInDetail("residential_fixtures", "numbered metal mailboxes, wall-mounted utility meter box, and blue unit plaque", "beside unit entrance", "authenticates Chinese walk-up apartment"),
            LivedInDetail("everyday_props", "terracotta flowerpots with scallions and succulents, folded drying clothes on 2nd-floor balcony", "planter edge and upper balconies", "shows real habitation"),
            LivedInDetail("vehicles", "parked commuter e-bikes with rain covers under a simple corrugated shed", "far left courtyard edge", "natural everyday texture"),
        ],
        "lighting_physics": LightingPhysics(
            key_light="angled late-morning sunlight casting dappled tree-leaf shadows across the wall and concrete",
            practical_lights=["dim dusty stairwell bulb visible inside open entrance"],
            color_temperature="5200K warm-neutral morning sun with cool skylight fill in shadows",
            contact_shadow_rule="grounded directional foot shadow and crisp dark occlusion along curbstone and doorway step",
            reflections_and_occlusion="matte surfaces with subtle specular glints on metal mailboxes and window panes",
            weather_physics="light breeze swaying hanging laundry and dry leaves",
            atmospheric_depth="clear courtyard depth with layered shadow bands between buildings",
        ),
    },
    "ordinary_home_interior": {
        "title": "普通家庭室内",
        "location_context": "Lived-in contemporary Chinese middle-class apartment living room and dining alcove",
        "time_of_day": "afternoon natural window light",
        "weather": "partly cloudy outside balcony window",
        "narrative_mood": "intimate unpolished everyday domesticity",
        "spatial_structure": SpatialStructure(
            architecture_layout=(
                "Rectangular living room (4.5m x 6m) with matte off-white drywall, oak laminate flooring, "
                "sliding glass balcony door on left wall, doorway leading to hallway and kitchen on far right"
            ),
            ground_geometry=(
                "Continuous horizontal wood-plank floor boards leading in clear perspective toward the balcony door, "
                "white timber baseboards, low woven rug beneath the wooden coffee table"
            ),
            foreground="Edge of a wooden dining chair back and ceramic mug on table corner",
            midground="Fabric sofa, solid wood coffee table, floor lamp, and open walking path between sofa and TV cabinet",
            background="Hallway doorway, refrigerator edge with magnets, framed family photo on wall, sheer white curtain over balcony glazing showing outside apartment buildings",
            character_zone="Midground seated or standing near the wooden coffee table and balcony window light",
            camera_position="1.45m eye-level 35mm cinema camera positioned near the dining side looking toward the living room and balcony",
        ),
        "materials": [
            MaterialSpec("flooring", "warm oak wood-grain laminate planks", "subtle surface scuffs, plank seam reflections near window", "satin natural sheen"),
            MaterialSpec("walls", "matte off-white latex painted wall", "soft light falloff, white plastic wall light switch and power outlet with charger cord", "flat matte"),
            MaterialSpec("textiles", "woven grey cotton-linen sofa fabric and sheer polyester window curtain", "natural sitting creases and soft hanging folds", "soft diffuse"),
        ],
        "lived_in_details": [
            LivedInDetail("tabletop_items", "glass water pitcher, tissue box, TV remote, and folded newspaper", "on wooden coffee table", "everyday domestic authenticity"),
            LivedInDetail("electrical_details", "wall outlet with white power strip, router LED, air conditioner indoor unit mounted high on wall", "back wall and baseboard", "real Chinese apartment details"),
            LivedInDetail("entryway_clutter", "shoe cabinet with two pairs of house slippers neatly placed beside baseboard", "background hallway edge", "proves people live here"),
        ],
        "lighting_physics": LightingPhysics(
            key_light="soft directional natural daylight entering from left balcony glass door",
            practical_lights=["warm 3000K overhead ceiling lamp off or low, subtle refrigerator kitchen glow in back"],
            color_temperature="5500K cool-neutral window daylight with warm wood bounce",
            contact_shadow_rule="clear soft contact shadows beneath sofa legs, coffee table feet, slippers, and character shoes",
            reflections_and_occlusion="soft window highlight across oak floor planks and ceramic mug",
            weather_physics="gentle draft softly shifting the sheer balcony curtain",
            atmospheric_depth="clear indoor tonal separation between sunlit window zone and shaded hallway doorway",
        ),
    },
    "night_public_road": {
        "title": "夜晚公共道路",
        "location_context": "Contemporary Chinese urban arterial road and bus stop sidewalk at night",
        "time_of_day": "night around 22:00",
        "weather": "clear cool dry night",
        "narrative_mood": "quiet urban nocturnal realism",
        "spatial_structure": SpatialStructure(
            architecture_layout=(
                "Wide urban boulevard with metal pedestrian guardrail, glass-and-steel bus shelter, "
                "tall galvanized streetlights in rhythmic perspective, and lit office/residential towers across the road"
            ),
            ground_geometry=(
                "Textured concrete sidewalk with tactile paving, curbstone, bike lane with painted bicycle icon, "
                "and four-lane asphalt roadway with dashed white lines and cat's-eye reflectors"
            ),
            foreground="Dark steel guardrail post and concrete sidewalk edge",
            midground="Lit bus stop shelter bench, route map panel, and pedestrian waiting zone",
            background="Receding streetlight columns, distant sedan headlights and red taillights, elevated overpass or lit residential windows across the road",
            character_zone="Midground sidewalk beside the bus shelter, clearly illuminated by overhead shelter light",
            camera_position="1.55m eye-level 35mm camera aligned along the sidewalk showing deep roadway perspective",
        ),
        "materials": [
            MaterialSpec("asphalt", "coarse dark asphalt roadway", "tire polish lanes, faded painted road arrows, manhole cover", "rough low-specular"),
            MaterialSpec("bus_shelter", "brushed stainless steel frame and tempered glass panels", "faint fingerprints and city dust, crisp edge highlights", "metallic and glass specular"),
            MaterialSpec("sidewalk", "interlocking grey concrete pavers", "uneven joint dust, subtle streetlight pool gradients", "matte rough"),
        ],
        "lived_in_details": [
            LivedInDetail("transit_infra", "glass bus shelter with backlit route map, metal bench, and blue street name pole", "midground left", "anchors public urban infrastructure"),
            LivedInDetail("traffic_context", "pedestrian zebra crossing, yellow-black guardrail reflectors, distant passing hatchback car", "roadway midground/background", "real nocturnal city motion"),
            LivedInDetail("street_side", "convenience store doorway light 25m ahead and parked bicycles behind guardrail", "far right sidewalk", "authentic scale and depth"),
        ],
        "lighting_physics": LightingPhysics(
            key_light="overhead warm-white LED streetlight pools spaced along the sidewalk",
            practical_lights=["cool white backlit bus shelter map box", "distant warm apartment windows", "amber streetlamps and car taillights"],
            color_temperature="mixed 3600K warm streetlights and 5200K bus shelter light, true dark night sky without artificial brightness",
            contact_shadow_rule="distinct pool-of-light cast shadows beneath shoes, guardrail posts, and bus bench legs",
            reflections_and_occlusion="crisp specular highlights on car roofs, steel railings, and bus shelter glass",
            weather_physics="still cool night air with slight distant vehicle headlight beams",
            atmospheric_depth="deep nocturnal perspective with legible distant building silhouettes rather than black void or blurry blobs",
        ),
    },
    "after_rain_city_street": {
        "title": "雨后城市街道",
        "location_context": "Chinese city neighborhood street shortly after evening rain, wet pavements reflecting streetlamps",
        "time_of_day": "blue hour dusk just after rain stopped",
        "weather": "post-rain damp air, wet surfaces and shallow puddles",
        "narrative_mood": "crisp reflective urban realism after rain",
        "spatial_structure": SpatialStructure(
            architecture_layout=(
                "Corner subway exit glass canopy beside a 24-hour convenience store and four-story residential-commercial block, "
                "clear vertical columns, tiled entrance walls, and recessed shop awnings"
            ),
            ground_geometry=(
                "Wet granite sidewalk slabs with shallow rainwater puddles near curb grates, "
                "yellow tactile strip, wet dark asphalt street with crisp inverted reflections"
            ),
            foreground="Wet concrete curb edge with shallow puddle reflecting overhead streetlamp and fallen wet leaves",
            midground="Sidewalk zone in front of the subway exit steps and convenience store glass facade",
            background="Receding wet urban street with traffic lights, plane trees dripping water, parked cars, and lit apartment windows against deep blue dusk sky",
            character_zone="Midground wet sidewalk 3m outside the convenience store glass doorway, standing firmly with clear puddle reflection",
            camera_position="1.5m eye-level 35mm cinema camera angled diagonally along the wet sidewalk",
        ),
        "materials": [
            MaterialSpec("wet_sidewalk", "wet grey granite slabs and damp mortar seams", "uneven puddle film transitioning to damp matte patches, fallen wet leaves", "mixed specular puddle reflection and damp roughness"),
            MaterialSpec("wet_asphalt", "rain-darkened porous asphalt", "crisp elongated reflections of streetlights and brake lights, storm drain grating", "high wet grazing sheen"),
            MaterialSpec("canopy_and_glass", "steel-framed subway glass canopy and convenience store glazing", "beaded rainwater droplets on glass, condensation at lower edge", "wet transparent specular"),
        ],
        "lived_in_details": [
            LivedInDetail("storefront_reality", "convenience store interior aisles visible through glass, wet umbrella stand by door, damp doormat", "midground right", "believable post-rain urban detail"),
            LivedInDetail("street_context", "green metal utility box, bicycle rack with wet saddles, storm drain with wet leaves", "midground left curb", "real neighborhood texture"),
            LivedInDetail("background_life", "distant pedestrian folding an umbrella and a taxi driving slowly with wet tire spray", "20-40m downstreet", "natural post-rain activity"),
        ],
        "lighting_physics": LightingPhysics(
            key_light="cool deep blue-hour twilight sky illuminating upper facades",
            practical_lights=["warm-white convenience store interior light spilling onto wet sidewalk", "amber streetlamps", "red brake lights"],
            color_temperature="6500K twilight blue sky contrasting naturally with 3600K-4200K street and store lights",
            contact_shadow_rule="sharp dark shoe contact shadows merging naturally into wet pavement reflections",
            reflections_and_occlusion="physically plausible inverted reflections of shopfronts and lamps in puddles without neon-cyberpunk exaggeration",
            weather_physics="occasional water drips from awnings and subtle ripples in puddles",
            atmospheric_depth="clean humid post-rain air with crisp midground architectural detail and soft twilight horizon",
        ),
    },
    "natural_landscape": {
        "title": "自然风景",
        "location_context": "Unspoiled western Sichuan / alpine mountain valley with granite stream, spruce forest, and distant snow ridges",
        "time_of_day": "early morning golden-cool sunlight",
        "weather": "partly cloudy mountain air with drifting valley mist",
        "narrative_mood": "authentic documentary physical grandeur",
        "spatial_structure": SpatialStructure(
            architecture_layout=(
                "Layered geological terrain: foreground mossy granite boulders and wet pebble bank, "
                "midground winding glacial creek flanked by dark green spruce pines and golden meadow grass, "
                "distant stratified alpine rock peaks catching morning light"
            ),
            ground_geometry=(
                "Natural sloping riverbanks, irregular submerged river stones, eroded dirt trail along meadow edge"
            ),
            foreground="Wet lichen-covered granite boulders, damp pebbles, and swaying wild mountain grass",
            midground="Fast-flowing clear rocky mountain creek with white foam over stones and dark pine clusters",
            background="Layered misty mountain ridges and sunlit alpine peaks under drifting cumulus clouds",
            character_zone="Pure natural landscape (or optional small hiker figure on midground dirt trail for scale)",
            camera_position="1.4m tripod documentary 28mm cinema lens overlooking the creek bend toward the valley",
        ),
        "materials": [
            MaterialSpec("granite_rocks", "fractured wet and dry alpine granite boulders", "green moss patches, mineral veining, wet waterline darkening", "rough dry top / wet specular base"),
            MaterialSpec("mountain_water", "clear cold glacial creek water", "refracted riverbed pebbles, white turbulent foam around rocks, crisp sky reflection", "refractive dynamic specular"),
            MaterialSpec("foliage_grass", "wild alpine sedge grass and dark conifer needles", "irregular wind-bent stems, mixed dry brown and olive-green blades", "organic translucent matte"),
        ],
        "lived_in_details": [
            LivedInDetail("natural_ecology", "fallen weathered driftwood log wedged between creek rocks", "midground stream bank", "authentic geological irregularity"),
            LivedInDetail("micro_terrain", "pebble sandbar, exposed tree roots along eroded bank, scattered pine cones", "foreground riverbank", "eliminates synthetic game-engine terrain"),
        ],
        "lighting_physics": LightingPhysics(
            key_light="low angled morning sunlight raking across distant mountain ridges and touching treetops",
            practical_lights=[],
            color_temperature="4800K natural morning sun with cool 7000K blue sky shadows in the valley",
            contact_shadow_rule="deep natural rock crevices and crisp boulder shadows grounded in wet pebbles",
            reflections_and_occlusion="broken specular glints on moving creek ripples",
            weather_physics="continuous physical wind bending meadow grass and slow drifting valley mist",
            atmospheric_depth="true layered aerial perspective desaturating distant mountain ridges naturally",
        ),
    },
}


def _default_angles(scene_id: str, title: str, spatial: SpatialStructure) -> list[CameraAngleSpec]:
    return [
        CameraAngleSpec(
            angle_id="empty_wide",
            label_zh="无人物环境全景",
            framing="establishing",
            lens_mm=28,
            camera_height_m=1.55,
            view_direction="primary establishing diagonal axis",
            description_en=f"Empty uninhabited wide establishing view of {title}: {spatial.architecture_layout}. Ground: {spatial.ground_geometry}.",
        ),
        CameraAngleSpec(
            angle_id="front_medium",
            label_zh="正向机位场景图",
            framing="medium",
            lens_mm=35,
            camera_height_m=1.50,
            view_direction="forward along primary character axis",
            description_en=f"Forward eye-level medium plate of {title} looking past {spatial.foreground} into {spatial.midground}, with {spatial.background} clearly structured behind.",
        ),
        CameraAngleSpec(
            angle_id="reverse_angle",
            label_zh="反向机位场景图",
            framing="two_shot_dialogue",
            lens_mm=35,
            camera_height_m=1.50,
            view_direction="150-degree reverse angle within same physical space",
            description_en=f"Reverse-angle plate inside the exact same location ({title}), maintaining matching ground geometry ({spatial.ground_geometry}) and consistent light direction.",
        ),
        CameraAngleSpec(
            angle_id="side_lateral",
            label_zh="侧向机位场景图",
            framing="full_body",
            lens_mm=35,
            camera_height_m=1.50,
            view_direction="90-degree lateral profile across character zone",
            description_en=f"Lateral side-view plate across {spatial.character_zone}, clearly showing architectural depth, wall textures, and ground contact plane.",
        ),
    ]


def _call_local_llm_refinement(scene_type: str, brief: str, timeout_s: float = 25.0) -> dict[str, Any] | None:
    url = os.environ.get("STORYVISION_LLM_URL", "http://127.0.0.1:8899/v1/chat/completions")
    model = os.environ.get("STORYVISION_LLM_MODEL", "qwen4-35b-a3b")
    prompt = (
        f"你是影视环境美术指导专家（environment-art-direction）。请为场景类型 `{scene_type}` 补充具体、可执行、"
        f"无泛化形容词的现实环境细节（纯JSON）：\n需求：{brief[:600]}\n"
        f"返回键：narrative_mood, extra_lived_in_item(英文短句), extra_material_wear(英文短句), lighting_note(英文短句)。"
    )
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "输出精炼纯JSON，禁止使用cinematic/8K/ultra detailed等空洞词。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.25,
        "response_format": {"type": "json_object"},
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        content = str(d["choices"][0]["message"]["content"]).strip().strip("`")
        if content.lower().startswith("json"):
            content = content[4:].strip()
        return json.loads(content)
    except Exception:
        return None


def design_scene_environment(
    scene_type: str,
    *,
    scene_id: str | None = None,
    custom_brief: str = "",
    use_llm: bool = False,
) -> SceneEnvironmentSpec:
    """运行 environment-art-direction Skill，输出结构化、可验收的场景环境设计规范。"""
    key = scene_type if scene_type in SCENE_PRESETS else "chinese_commercial_street"
    preset = SCENE_PRESETS[key]
    sid = scene_id or f"ENV_{key.upper()}"

    spatial: SpatialStructure = preset["spatial_structure"]
    materials = list(preset["materials"])
    details = list(preset["lived_in_details"])
    lighting: LightingPhysics = preset["lighting_physics"]
    mood = str(preset["narrative_mood"])

    if use_llm and custom_brief.strip():
        refined = _call_local_llm_refinement(key, custom_brief)
        if isinstance(refined, dict):
            if refined.get("narrative_mood"):
                mood = str(refined["narrative_mood"])
            if refined.get("extra_lived_in_item"):
                details.append(
                    LivedInDetail(
                        category="script_specific",
                        item=str(refined["extra_lived_in_item"]),
                        placement="midground narrative zone",
                        narrative_purpose="customized from script brief",
                    )
                )
            if refined.get("extra_material_wear"):
                materials.append(
                    MaterialSpec(
                        surface="script_accent_surface",
                        material="contextual real-world material",
                        wear_and_imperfection=str(refined["extra_material_wear"]),
                        reflectance="physically plausible matte/specular mix",
                    )
                )

    return SceneEnvironmentSpec(
        scene_id=sid,
        scene_type=key,
        title=str(preset["title"]),
        location_context=str(preset["location_context"]),
        time_of_day=str(preset["time_of_day"]),
        weather=str(preset["weather"]),
        narrative_mood=mood,
        spatial_structure=spatial,
        materials=materials,
        lived_in_details=details,
        lighting_physics=lighting,
        angles=_default_angles(sid, str(preset["title"]), spatial),
    )


def list_supported_scene_types() -> list[dict[str, str]]:
    return [{"scene_type": k, "title": str(v["title"]), "location_context": str(v["location_context"])} for k, v in SCENE_PRESETS.items()]
