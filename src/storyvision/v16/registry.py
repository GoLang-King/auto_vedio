"""StoryVision V16 统一注册表（Registry Layer — Sections 05, 06, 09）。

提供：
1. `SourceProviderRegistry`：检索/下载/提取来源适配器注册表（新增来源只需注册，核心调度与页面零新增专属 if/else 分支）；
2. `SeriesTemplateRegistry`：系列化模板注册表（支持存取、版本锁定、偏好排序、回滚与新增第三条扩展模板）；
3. `LocalEnhancerRegistry`：本地补强模型开关、健康检查、失败回退策略与卸载入口；
4. `SharedCommandRegistry`：网页按钮、CLI (`storyvision-agent`)、MCP 工具适配器共享的单一命令/查询目录。
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from storyvision.v16.domain import SeriesTemplate
from storyvision.v16.vault import credential_health_summary

V16_MODELS_VENV = Path.home() / ".cache" / "storyvision" / "venv_v16_models"
CHATTTS_VENV = Path.home() / ".cache" / "storyvision" / "venv_chattts"


@dataclass
class SourceAdapterSpec:
    provider_id: str
    label_zh: str
    kinds: list[str]  # ["image", "video", "reference"]
    supports_keyword_search: bool
    supports_url_import: bool
    supports_direct_download: bool
    supports_asset_extraction: bool
    license_note: str
    requires_key: str = ""
    search_fn: Callable[[str, str, int], tuple[list[dict[str, Any]], dict[str, Any]]] | None = None


@dataclass
class EnhancerSpec:
    enhancer_id: str
    category: str
    label_zh: str
    model_id: str
    license_spdx: str
    publish_scope: str
    enabled: bool
    fallback_id: str
    venv_path: str
    uninstall_hint: str


@dataclass
class CommandSpec:
    command_id: str
    title_zh: str
    kind: LiteralStringType
    required_inputs: list[str]
    affected_scope: str
    estimated_duration_s: float
    estimated_cost_note: str
    recovery_hint: str


LiteralStringType = str


class StudioRegistry:
    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._sources: dict[str, SourceAdapterSpec] = {}
        self._series_defaults: dict[str, SeriesTemplate] = {}
        self._commands: dict[str, CommandSpec] = {}
        self._enhancer_toggles_path = self.state_dir / "enhancer_toggles.json"
        self._enhancers: dict[str, EnhancerSpec] = self._default_enhancers()
        self._load_toggles()

    def _default_enhancers(self) -> dict[str, EnhancerSpec]:
        v16_py = str(V16_MODELS_VENV / "bin" / "python")
        chat_py = str(CHATTTS_VENV / "bin" / "python")
        return {
            "funasr_aligner": EnhancerSpec(
                enhancer_id="funasr_aligner",
                category="chinese_alignment",
                label_zh="FunASR 中文强制时间戳对齐 (fa-zh + fsmn-vad + pypinyin)",
                model_id="iic/speech_timestamp_prediction-v1-16k-offline",
                license_spdx="MIT / Apache-2.0",
                publish_scope="commercial_publishable",
                enabled=True,
                fallback_id="rms_pinyin_syllable_aligner",
                venv_path=v16_py,
                uninstall_hint="rm -rf ~/.cache/modelscope/hub/models/iic/speech_timestamp_prediction*",
            ),
            "qwen3_tts_06b": EnhancerSpec(
                enhancer_id="qwen3_tts_06b",
                category="emotional_tts",
                label_zh="Qwen3-TTS-12Hz-0.6B-CustomVoice (可商用多角色中文语音)",
                model_id="Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
                license_spdx="Apache-2.0",
                publish_scope="commercial_publishable",
                enabled=True,
                fallback_id="edge_tts_standard",
                venv_path=v16_py,
                uninstall_hint="rm -rf ~/.cache/huggingface/hub/models--Qwen--Qwen3-TTS-12Hz-0.6B-CustomVoice",
            ),
            "chattts_verbatim": EnhancerSpec(
                enhancer_id="chattts_verbatim",
                category="emotional_tts",
                label_zh="ChatTTS 0.2.5 逐字情绪语音 (仅非商用研究试听)",
                model_id="2Noise/ChatTTS",
                license_spdx="AGPL-3.0 / CC-BY-NC-4.0",
                publish_scope="research_audition_only",
                enabled=True,
                fallback_id="qwen3_tts_06b",
                venv_path=chat_py,
                uninstall_hint="rm -rf ~/.cache/storyvision/venv_chattts ~/.cache/huggingface/hub/models--2Noise--ChatTTS",
            ),
            "tela_native_forced_audio": EnhancerSpec(
                enhancer_id="tela_native_forced_audio",
                category="cgi_lipsync",
                label_zh="Tela Ref2VA 原生干声强制对齐驱动 (encode_audio_ref_aligned)",
                model_id="minimax-h3-ref2va-int4 + minimax_h3_audio_vae_fp32",
                license_spdx="Upstream Model License",
                publish_scope="commercial_publishable",
                enabled=True,
                fallback_id="region_jaw_articulation_with_rollback",
                venv_path="/home/user/.local/bin/tela",
                uninstall_hint="保留既有 Tela 生产服务，可在开关中回退至无音频模式",
            ),
            "pyscenedetect_splitter": EnhancerSpec(
                enhancer_id="pyscenedetect_splitter",
                category="continuity_extraction",
                label_zh="PySceneDetect 镜头切点与转场检测",
                model_id="scenedetect==0.7.4",
                license_spdx="BSD-3-Clause",
                publish_scope="commercial_publishable",
                enabled=True,
                fallback_id="ffmpeg_hist_scene_cut",
                venv_path=v16_py,
                uninstall_hint=f"{V16_MODELS_VENV}/bin/pip uninstall -y scenedetect",
            ),
            "openclip_semantic_vault": EnhancerSpec(
                enhancer_id="openclip_semantic_vault",
                category="continuity_extraction",
                label_zh="OpenCLIP ViT-B-32 跨镜一致性与本地语义资产索引 (Immich 同源架构)",
                model_id="laion2b_s34b_b79k (ViT-B-32)",
                license_spdx="MIT",
                publish_scope="commercial_publishable",
                enabled=True,
                fallback_id="hsv_orb_histogram_matcher",
                venv_path=v16_py,
                uninstall_hint=f"{V16_MODELS_VENV}/bin/pip uninstall -y open-clip-torch",
            ),
            "sam2_subject_extractor": EnhancerSpec(
                enhancer_id="sam2_subject_extractor",
                category="continuity_extraction",
                label_zh="SAM 2.1 Hiera Tiny 主体遮罩与背景重建提取",
                model_id="facebook/sam2.1-hiera-tiny",
                license_spdx="Apache-2.0",
                publish_scope="commercial_publishable",
                enabled=True,
                fallback_id="grabcut_foreground_mask",
                venv_path=v16_py,
                uninstall_hint="rm -rf ~/.cache/huggingface/hub/models--facebook--sam2.1-hiera-tiny",
            ),
        }

    def _load_toggles(self) -> None:
        if self._enhancer_toggles_path.is_file():
            try:
                saved = json.loads(self._enhancer_toggles_path.read_text("utf-8"))
                for eid, en in saved.items():
                    if eid in self._enhancers:
                        self._enhancers[eid].enabled = bool(en)
            except Exception:
                pass

    def set_enhancer_enabled(self, enhancer_id: str, enabled: bool) -> dict[str, Any]:
        if enhancer_id not in self._enhancers:
            raise KeyError(f"未知本地补强模块: {enhancer_id}")
        self._enhancers[enhancer_id].enabled = bool(enabled)
        toggles = {k: v.enabled for k, v in self._enhancers.items()}
        self._enhancer_toggles_path.write_text(json.dumps(toggles, indent=2), "utf-8")
        return self.enhancer_health(enhancer_id)

    def enhancer_health(self, enhancer_id: str = "") -> dict[str, Any]:
        items = [self._enhancers[enhancer_id]] if enhancer_id else list(self._enhancers.values())
        out: list[dict[str, Any]] = []
        for sp in items:
            bin_ok = Path(sp.venv_path).is_file() or shutil.which(sp.venv_path) is not None
            out.append({
                "enhancer_id": sp.enhancer_id,
                "category": sp.category,
                "label_zh": sp.label_zh,
                "model_id": sp.model_id,
                "license_spdx": sp.license_spdx,
                "publish_scope": sp.publish_scope,
                "enabled": sp.enabled,
                "binary_ready": bin_ok,
                "effective_mode": "active" if (sp.enabled and bin_ok) else f"fallback:{sp.fallback_id}",
                "fallback_id": sp.fallback_id,
                "uninstall_hint": sp.uninstall_hint,
            })
        return {"checked_at": time.time(), "enhancers": out, "credentials": credential_health_summary()}

    def register_source(self, spec: SourceAdapterSpec) -> None:
        self._sources[spec.provider_id] = spec

    def list_sources(self, kind: str = "") -> list[dict[str, Any]]:
        creds = credential_health_summary()
        out = []
        for sp in self._sources.values():
            if kind and kind not in sp.kinds:
                continue
            key_ok = True
            key_status = "ready"
            if sp.requires_key:
                cinfo = creds.get(sp.requires_key, {})
                key_ok = bool(cinfo.get("configured"))
                key_status = str(cinfo.get("status") or "missing_api_key")
            out.append({
                "provider_id": sp.provider_id,
                "label_zh": sp.label_zh,
                "kinds": sp.kinds,
                "supports_keyword_search": sp.supports_keyword_search,
                "supports_url_import": sp.supports_url_import,
                "supports_direct_download": sp.supports_direct_download,
                "supports_asset_extraction": sp.supports_asset_extraction,
                "license_note": sp.license_note,
                "requires_key": sp.requires_key,
                "key_configured": key_ok,
                "status": key_status,
            })
        return out

    def get_source(self, provider_id: str) -> SourceAdapterSpec | None:
        return self._sources.get(provider_id)

    def register_series_default(self, tpl: SeriesTemplate) -> None:
        self._series_defaults[tpl.series_id] = tpl

    def list_series_defaults(self) -> dict[str, SeriesTemplate]:
        return dict(self._series_defaults)

    def load_extension_plugins(self, root_dir: Path) -> list[str]:
        """自动发现并加载 `storyvision/v16/extensions/ext_*.py` 扩展模块（Section 06 零核心入侵注册机制）。"""
        import importlib.util

        ext_dir = Path(__file__).parent / "extensions"
        loaded: list[str] = []
        if not ext_dir.is_dir():
            return loaded
        for py_file in sorted(ext_dir.glob("ext_*.py")):
            mod_name = f"storyvision.v16.extensions.{py_file.stem}"
            spec = importlib.util.spec_from_file_location(mod_name, py_file)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                reg_fn = getattr(mod, "register_v16_extension", None)
                if callable(reg_fn):
                    reg_fn(self, root_dir)
                    loaded.append(py_file.stem)
        return loaded

    def register_command(self, cmd: CommandSpec) -> None:
        self._commands[cmd.command_id] = cmd

    def discover_capabilities(self) -> dict[str, Any]:
        from storyvision.v16 import VERSION, VERSION_DISPLAY

        return {
            "version": VERSION,
            "version_display": VERSION_DISPLAY,
            "commands": [
                {
                    "command_id": c.command_id,
                    "title_zh": c.title_zh,
                    "kind": c.kind,
                    "required_inputs": c.required_inputs,
                    "affected_scope": c.affected_scope,
                    "estimated_duration_s": c.estimated_duration_s,
                    "estimated_cost_note": c.estimated_cost_note,
                    "recovery_hint": c.recovery_hint,
                }
                for c in self._commands.values()
            ],
            "sources": self.list_sources(),
            "series_templates": [t.series_id for t in self._series_defaults.values()],
            "enhancers": self.enhancer_health()["enhancers"],
        }
