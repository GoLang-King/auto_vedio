"""Original, selectable production routes inspired by common studio planning patterns."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StyleRoute:
    id: str
    title: str
    medium: str
    palette: str
    lighting: str
    framing: str
    texture: str
    narrative: str

    def context(self) -> dict:
        return vars(self)


ROUTES = {
    x.id: x for x in (
        StyleRoute("drama", "写实短剧", "live-action dramatic realism",
                   "restrained blue-grey shadows and warm practical highlights",
                   "motivated window light with readable faces and controlled contrast",
                   "alternating establishing, reaction, detail and consequence shots",
                   "natural skin and cloth, no waxy face",
                   "visible goal, resistance, choice and consequence"),
        StyleRoute("noir", "悬疑电影", "cinematic live-action suspense",
                   "slate blacks with a single amber accent",
                   "strong practical source, partial shadow and fog only where physically justified",
                   "spatial reveal through foreground obstruction and selective close-ups",
                   "fine grain, textured wet surfaces, restrained bloom",
                   "clue, uncertainty, physical action and delayed reveal"),
        StyleRoute("animation", "二维动画", "hand-drawn animation",
                   "limited, coordinated color script",
                   "painted highlights with consistent direction",
                   "silhouette-first action and expressive reaction framing",
                   "ink edges, textured painted backgrounds, intentional held poses",
                   "clear action beats with expressive key poses"),
        StyleRoute("stylized3d", "风格化三维", "stylized 3D animation",
                   "harmonized complementary palette",
                   "soft key and rim lights with stable character shading",
                   "strong silhouettes and depth-separated staging",
                   "deliberate material roughness and controlled subsurface response",
                   "expressive performance and legible cause-and-effect"),
        StyleRoute("documentary", "自然纪实", "naturalistic documentary",
                   "true-to-scene colors with modest contrast",
                   "available light and believable atmosphere",
                   "observational wide shot followed by meaningful details",
                   "honest camera texture, no artificial plastic sheen",
                   "reveal a fact through observable action, not empty spectacle"),
        StyleRoute("collage", "拼贴片头", "mixed-media editorial collage",
                   "two ink colors plus paper-neutral ground",
                   "graphic contrast rather than simulated studio light",
                   "layered cutouts and motivated parallax",
                   "paper fibers, torn edges and restrained type treatment",
                   "objects transform to connect story beats; exact text is overlaid in post"),
    )
}


def route_context(name: str) -> dict | None:
    return ROUTES[name].context() if name in ROUTES else None
