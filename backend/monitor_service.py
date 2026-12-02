"""Real-time Windows system telemetry via psutil."""

from __future__ import annotations

import platform
import time
from datetime import datetime
from typing import Any

import psutil


def get_system_snapshot() -> dict[str, Any]:
    """Collect live CPU, memory, disk, battery, network, and top process metrics."""
    cpu_percent = psutil.cpu_percent(interval=0.1)
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\" if platform.system() == "Windows" else "/")
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    net = psutil.net_io_counters()
    boot_ts = psutil.boot_time()
    uptime_sec = max(0, int(time.time() - boot_ts))
    hours, rem = divmod(uptime_sec, 3600)
    minutes, _ = divmod(rem, 60)

    top_processes: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "memory_percent"]):
        try:
            info = proc.info
            if info.get("pid", 0) <= 4:
                continue
            top_processes.append(
                {
                    "pid": info["pid"],
                    "name": info.get("name") or "unknown",
                    "memory_percent": round(float(info.get("memory_percent") or 0.0), 2),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    top_processes.sort(key=lambda item: item["memory_percent"], reverse=True)

    return {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "hostname": platform.node(),
        "os": f"{platform.system()} {platform.release()}",
        "cpu_percent": round(cpu_percent, 1),
        "cpu_cores": psutil.cpu_count(logical=True) or 1,
        "ram_percent": round(vm.percent, 1),
        "ram_used_gb": round(vm.used / (1024**3), 2),
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "disk_percent": round(disk.percent, 1),
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "battery_percent": round(battery.percent, 0) if battery else None,
        "power_plugged": bool(battery.power_plugged) if battery else None,
        "net_sent_mb": round(net.bytes_sent / (1024**2), 1),
        "net_recv_mb": round(net.bytes_recv / (1024**2), 1),
        "uptime": f"{hours}h {minutes}m",
        "top_processes": top_processes[:8],
    }
