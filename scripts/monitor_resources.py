#!/usr/bin/env python3
"""Record bounded Linux/GPU resource samples without loading ML frameworks."""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

from storyvision.core.resources import host_resources


def sample() -> dict:
    row = host_resources()
    row["cpu_ticks"] = [int(v) for v in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    vm = dict(line.split() for line in Path("/proc/vmstat").read_text().splitlines())
    row["swap_pages"] = {key: int(vm[key]) for key in ("pswpin", "pswpout")}
    row["disk_sectors"] = {
        v[2]: {"read": int(v[5]), "write": int(v[9]), "busy_ms": int(v[12])}
        for v in (line.split() for line in Path("/proc/diskstats").read_text().splitlines())
        if v[2].startswith(("nvme", "sd"))
    }
    row["temperatures_c"] = {}
    for path in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            row["temperatures_c"][(path.parent / "type").read_text().strip()] = int(path.read_text()) / 1000
        except OSError:
            continue
    processes = []
    for path in Path("/proc").glob("[0-9]*/status"):
        try:
            values = dict(line.split(":", 1) for line in path.read_text().splitlines())
            name = values["Name"].strip()
            if any(key in name.lower() for key in ("tela", "python", "ffmpeg", "llama", "vllm", "gnome-shell")):
                processes.append({"pid": int(path.parent.name), "name": name,
                                  "rss_kib": int(values.get("VmRSS", "0 kB").split()[0]),
                                  "swap_kib": int(values.get("VmSwap", "0 kB").split()[0])})
        except (OSError, ValueError):
            continue
    row["processes"] = processes
    command = ["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw,clocks.sm", "--format=csv,noheader,nounits"]
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=3)
        row["gpu_query"] = {"argv": command, "exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
        if result.returncode == 0:
            names = ("used_mib", "total_mib", "utilization_pct", "temperature_c", "power_w", "sm_mhz")
            row["gpu"] = {key: float(value.strip()) for key, value in zip(names, result.stdout.splitlines()[0].split(","))}
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        row["gpu_error"] = str(exc)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--interval", type=float, default=3)
    args = parser.parse_args()
    if args.seconds <= 0 or args.interval < .5:
        parser.error("seconds must be positive and interval at least 0.5")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + args.seconds
    count = 0
    with args.output.open("x", encoding="utf-8") as handle:
        while time.monotonic() < deadline:
            started = time.monotonic()
            handle.write(json.dumps(sample(), ensure_ascii=False) + "\n")
            handle.flush()
            count += 1
            time.sleep(max(0, min(args.interval - (time.monotonic() - started), deadline - time.monotonic())))
    with args.output.open("r", encoding="utf-8") as handle:
        first = handle.readline()
    print(json.dumps({"path": str(args.output.resolve()), "bytes": args.output.stat().st_size,
                      "samples": count, "first_sample_time": json.loads(first)["time"]}))


if __name__ == "__main__":
    main()
