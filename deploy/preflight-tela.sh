#!/usr/bin/env bash
# 启动前硬性自检（systemd ExecStartPre）：缺模型/缺 tela/无独显时明确报错，不伪造就绪。
set -euo pipefail

TELA_BIN="${STORYVISION_TELA_BIN:-/home/user/.local/bin/tela}"
MODELS_ROOT="${TELA_MODELS:-/home/user/.tela/models}"
GPU_EXPECT_MATCH="${TELA_EXPECT_GPU:-RTX 4060}"

fail() { echo "[preflight-tela] ERROR: $*" >&2; exit 1; }

[ -x "$TELA_BIN" ] || fail "tela 未安装或不可执行: $TELA_BIN"
command -v ffmpeg >/dev/null 2>&1 || fail "缺少 ffmpeg"
command -v ffprobe >/dev/null 2>&1 || fail "缺少 ffprobe"

check_file() {
  local rel="$1" expected="$2" path size
  path="$MODELS_ROOT/$rel"
  [ -f "$path" ] || fail "模型文件缺失: $path"
  size=$(stat -c '%s' "$path")
  if [ -n "$expected" ] && [ "$size" != "$expected" ]; then
    fail "模型文件大小不符: $path (got=$size expected=$expected)，可能下载未完成"
  fi
  echo "[preflight-tela] OK $rel ($size bytes)"
}

check_file "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors" "20970379616"
check_file "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors" "27141342152"
check_file "loras/pi_h3_1_5_2step_dwd_adapter_int8_convrot.safetensors" "2192176240"

for vae in "vae/minimax_h3_video_vae_int8_convrot.safetensors" "vae/minimax_h3_audio_vae_fp32.safetensors"; do
  [ -f "$MODELS_ROOT/$vae" ] || echo "[preflight-tela] WARN 可选 VAE 缺失: $vae" >&2
done

command -v nvidia-smi >/dev/null 2>&1 || fail "缺少 nvidia-smi"
# 开机早期 GPU 驱动/设备可能稍晚就绪：最多等待 60s，失败明确退出（由 systemd 退避重启）
ready=0
for i in $(seq 1 30); do
  out="$(nvidia-smi --query-gpu=name,uuid --format=csv,noheader 2>&1 || true)"
  if printf '%s\n' "$out" | grep -q "$GPU_EXPECT_MATCH"; then
    echo "[preflight-tela] GPU ready: $out"
    ready=1
    break
  fi
  echo "[preflight-tela] waiting GPU ($i/30): $out" >&2
  sleep 2
done
[ "$ready" = "1" ] || fail "未检测到 NVIDIA 独显 $GPU_EXPECT_MATCH（驱动/设备未就绪）"

# 明确显示本次启动将固定的 CUDA 设备掩码（UUID），不打印其它敏感环境
echo "[preflight-tela] CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-<unset>}"
echo "[preflight-tela] PASS"
