# V11.4 checkpoint — 2026-12-23

Baseline checked against origin: develop 9c99552b8193e64a37f3266477acb8a1b6ceac68, master 0e3666fccc6264b89be35f52af21a8660181d9e0. Workbench remains V11.3; installed Tela CLI is 0.5.21 (ABI v5), not the preferred 0.5.4. No service or live configuration changes.

## Provenance increment

Tela HTTP writes a per-request *.prompt.json next to the output, records actual submitted text, sampler options, dimensions, seed, frames, and ordered reference field data. Inline media is represented by its wire hash, not copied into the log. A completed manifest records server job ID and output name. Frame lookup maps to the **shot-local** request, not a model-level per-frame prompt, canvas edit, exact final-edit timebase, planning description, or reconstructed analysis. Existing files are not retroactively labeled as traced.

Real smoke: existing Pi-H3 compatibility endpoint, job and media in outputs/v11.4/live-prompt.log; exact frame 17 context in frame-17-context.json. This is NOT a Ref2VA clip. No userdata sent to the screenshot gateway.

## Ref2VA candidate

Official tag documentation recommends Pika LoRA scale 1.0 `:branch` for W4A8 INT4; it is not the old DWD route. Pin the stock Ref2VA INT4 DiT and Qwen text encoder from sfumato-ai/MiniMax-H3-INT4 revision 8d84e5ea06fcb341efb78478c2f5a947452f34d9 and the Tela-named Comfy-Org converted Pika Ref2VA LoRA at 912b6e38b2092ec4d2e86d24183e0d59ea059d48. The three weight files total 28,454,924,336 bytes; local video/audio VAEs exist and were not downloaded again. Pika weights are Model Derivatives under MiniMax community terms, not Apache-2.0 code assets. Checkpoint hashes must match their pinned object IDs before loading.

Resume from the evidence folder script outputs/v11.4/fetch-verified.sh, retaining verified files and isolated partials. Check exact-version binary, scheduler, VAE and RAM/VRAM fit in a separate process under the shared flock; never point the running service at partial files. Default eligibility requires actual reference-conditioned output, comparison, and reliable recovery. No V11.4 default switch or second service is running.

Still open: real Ref2VA/Pika inference, reference combinations and A/B library; production prompt timeline/edit/re-render; cinematic skill registry; storyboard reverse analysis and exports; provider failover; React and three-workbench migration; 4K/60s; official browser and release acceptance.
