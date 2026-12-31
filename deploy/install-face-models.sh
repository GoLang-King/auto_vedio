#!/usr/bin/env bash
# Pinned OpenCV Zoo YuNet + SFace. Check against the upstream Git LFS OIDs before installing.
set -euo pipefail
dest="${HOME}/.cache/storyvision/face_models"
mkdir -p "$dest"
staging=$(mktemp -d "$dest/.download.XXXXXXXX")
trap 'rm -rf -- "$staging"' EXIT
base="https://media.githubusercontent.com/media/opencv/opencv_zoo/48b10fa505aeb51fbd127fc60a5c660040e823b7/models"
while read -r model sha; do
  filename=${model##*/}
  if [[ -f "$dest/$filename" ]] && echo "$sha  $dest/$filename" | sha256sum --check --status; then continue; fi
  curl -fLsS --retry 2 --max-time 150 "$base/$model" -o "$staging/$filename"
  echo "$sha  $staging/$filename" | sha256sum --check
  mv "$staging/$filename" "$dest/$filename"
done <<'MODELS'
face_detection_yunet/face_detection_yunet_2023mar.onnx 8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4
face_recognition_sface/face_recognition_sface_2021dec.onnx 0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79
MODELS
