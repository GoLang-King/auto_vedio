"""导演圣经：角色档案 / 场景档案 / 分镜镜头。

跨镜头一致性的唯一事实来源。所有视觉生成都从这里取提示词，
不允许各模块自行拼装角色外观。
"""

from __future__ import annotations

from typing import Annotated
from pydantic import BaseModel, Field

SafeId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]


class Relation(BaseModel):
    to: str = Field(description="目标角色 id")
    type: str = Field(description="关系：母女/恋人/敌对/陌生")


class Character(BaseModel):
    """角色档案。character_id 是跨镜头复用的锚点。"""

    id: SafeId
    name: str
    age: str = ""
    gender: str = Field(default="", description="性别：男/女，用于 TTS 选音")
    appearance: str = Field(default="", description="外貌：脸型/发色/体型/五官")
    costume: str = Field(default="", description="服装：材质/颜色/款式")
    hair: str = ""
    personality: str = ""
    voice: str = Field(default="", description="声音特质，用于 TTS 选音")
    forbidden: list[str] = Field(default_factory=list, description="禁止变化的视觉特征")
    relations: list[Relation] = Field(default_factory=list)
    ref_image: str | None = Field(default=None, description="定妆参考图路径")

    def prompt_block(self) -> str:
        """拼成英文提示词片段，供文生图复用。"""
        parts = [f"{self.age} {self.name}" if self.age else self.name]
        for v in (self.appearance, self.hair, self.costume):
            if v:
                parts.append(v)
        return ", ".join(parts)

    def negative_block(self) -> str:
        return ", ".join(self.forbidden)


class Scene(BaseModel):
    id: SafeId
    name: str
    time: str = ""
    lighting: str = ""
    description: str = Field(default="", description="空间：墙体/地板/家具/光源/色调")
    palette: str = ""
    ref_image: str | None = None

    def prompt_block(self) -> str:
        parts = [self.name]
        for v in (self.time, self.description, self.lighting, self.palette):
            if v:
                parts.append(v)
        return ", ".join(parts)


class Prop(BaseModel):
    id: SafeId
    name: str = Field(min_length=1, max_length=100)
    specification: str = Field(min_length=1, max_length=600)


class Dialogue(BaseModel):
    speaker: str
    line: str


class TimelineEvent(BaseModel):
    order: int
    event: str
    emotion: str = ""
    scene_id: str = ""


class StyleBible(BaseModel):
    palette: str = Field(default="", max_length=200)
    lighting: str = Field(default="", max_length=250)
    optics: str = Field(default="", max_length=200)
    texture: str = Field(default="", max_length=200)

    def prompt(self) -> str:
        return "; ".join(x for x in (self.palette, self.lighting, self.optics, self.texture) if x)


class MotionSpec(BaseModel):
    initial: str = Field(default="", max_length=420)
    event: str = Field(default="", max_length=520)
    result: str = Field(default="", max_length=420)
    camera: str = Field(default="", max_length=300)
    atmosphere: str = Field(default="", max_length=300)


class Shot(BaseModel):
    """分镜镜头。字段覆盖视觉、镜头语言、音频、连续性。"""

    shot_id: SafeId
    scene_id: str = ""
    characters: list[str] = Field(default_factory=list)
    props: list[SafeId] = Field(default_factory=list, max_length=8)
    shot_size: str = Field(default="中景", description="远/全/中/近/特写")
    camera_angle: str = Field(default="平视")
    camera_movement: str = Field(default="固定")
    source_text: str = Field(default="", description="可在原文精确定位的片段")
    visual: str = Field(default="", description="画面内容描述（中文）")
    action: str = Field(default="", description="首帧→动作→尾帧")
    emotion: str = ""
    lighting: str = ""
    duration: float = 3.0
    transition: str = Field(default="cut", description="cut/fade/dissolve")
    image_prompt: str = Field(default="", description="英文文生图提示词")
    motion: MotionSpec | None = None
    video_prompt: str = Field(default="", description="英文图生视频提示词")
    narration: str = ""
    dialogue: list[Dialogue] = Field(default_factory=list)
    audio: str = Field(default="", description="环境音/音效")
    continuity: str = ""

    def negative_prompt(self, bible: "StoryBible") -> str:
        bad: list[str] = [
            "blurry", "low quality", "watermark", "text", "logo",
            "extra fingers", "deformed hands", "distorted face",
            "multiple people" if len(self.characters) <= 1 else "",
        ]
        for cid in self.characters:
            ch = bible.char(cid)
            if ch:
                bad.append(ch.negative_block())
        return ", ".join(x for x in bad if x)


class StoryBible(BaseModel):
    """一章的完整导演圣经。"""

    title: str = ""
    logline: str = ""
    characters: list[Character] = Field(default_factory=list)
    scenes: list[Scene] = Field(default_factory=list)
    props: list[Prop] = Field(default_factory=list, max_length=120)
    timeline: list[TimelineEvent] = Field(default_factory=list)
    shots: list[Shot] = Field(default_factory=list)
    look: StyleBible | None = None
    style: str = Field(default="", description="全片视觉风格")
    aspect: str = "9:16"

    def char(self, cid: str) -> Character | None:
        return next((c for c in self.characters if c.id == cid), None)

    def scene(self, sid: str) -> Scene | None:
        return next((s for s in self.scenes if s.id == sid), None)

    def char_by_name(self, name: str) -> Character | None:
        return next((c for c in self.characters if c.name == name), None)

    def total_duration(self) -> float:
        return sum(s.duration for s in self.shots)
