"""Hardware inventory & cgroup-aware enforceable resource measurement provider.

Separates:
- Installed / modeled hardware profiles (explicitly marked in demo/VM fixtures)
- Actually enforceable OS / cgroup v2 CPU and memory quotas
- Medium vs Strong performance tiers and proportional resource budgets
- Verified GPU / VRAM execution providers (0 in CPU-only labs; simulated labels kept separate)
- Full structured inventory with `source`, `units`, `observed_at_utc`, and `validity`
  (`measured | modeled | simulated | unavailable | inapplicable`)
- Thermal, battery, scratch disk, and memory-pressure safety vetoes
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import time
from pathlib import Path
from typing import Any

import psutil

from endpoint_agent.models import HardwareSnapshot, HardwareThresholds, utcnow
from endpoint_agent.policy_provider import classify_hardware, classify_performance_tier

logger = logging.getLogger("computegrid.hardware")

MODEL_WORKING_SET_GIB = 0.45
USER_RAM_RESERVE_GIB = 1.0
MIN_SCRATCH_FREE_GIB = 0.5
MAX_SAFE_TEMP_C = 85.0


def _read_cgroup_v2_cpu_quota() -> float | None:
    cpu_max = Path("/sys/fs/cgroup/cpu.max")
    if not cpu_max.exists():
        return None
    try:
        parts = cpu_max.read_text(encoding="utf-8").strip().split()
        if len(parts) == 2 and parts[0] != "max":
            quota = int(parts[0])
            period = int(parts[1])
            if quota > 0 and period > 0:
                return round(quota / period, 2)
    except Exception:
        return None
    return None


def _read_cgroup_v2_cpu_usage_usec() -> int | None:
    cpu_stat = Path("/sys/fs/cgroup/cpu.stat")
    if not cpu_stat.exists():
        return None
    try:
        for line in cpu_stat.read_text(encoding="utf-8").splitlines():
            if line.startswith("usage_usec "):
                return int(line.split()[1])
    except Exception:
        return None
    return None


def _read_cgroup_v2_memory_bytes() -> tuple[int | None, int | None]:
    mem_max = Path("/sys/fs/cgroup/memory.max")
    mem_cur = Path("/sys/fs/cgroup/memory.current")
    limit_b: int | None = None
    cur_b: int | None = None
    try:
        if mem_max.exists():
            raw = mem_max.read_text(encoding="utf-8").strip()
            if raw != "max":
                limit_b = int(raw)
        if mem_cur.exists():
            cur_b = int(mem_cur.read_text(encoding="utf-8").strip())
    except Exception:
        return None, None
    return limit_b, cur_b


def detect_verified_gpus(*, allow_gpu_policy: bool = False) -> list[str]:
    """Return ONLY physically verified, supported GPU execution providers when permitted by policy.

    Never infers GPU capacity from a label, executable name, or provider list alone.
    """
    if not allow_gpu_policy:
        return []
    try:
        import onnxruntime as ort

        providers = set(ort.get_available_providers())
    except Exception:
        return []

    verified: list[str] = []
    if "CUDAExecutionProvider" in providers and shutil.which("nvidia-smi"):
        verified.append("CUDAExecutionProvider")
    elif "ROCmExecutionProvider" in providers and shutil.which("rocm-smi"):
        verified.append("ROCmExecutionProvider")
    return verified


def _detect_cpu_model() -> str:
    proc = platform.processor() or platform.machine() or "x86_64"
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        try:
            for line in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.lower().startswith("model name"):
                    parts = line.split(":", 1)
                    if len(parts) == 2 and parts[1].strip():
                        return parts[1].strip()
        except Exception as exc:
            logger.debug("Ignoring /proc/cpuinfo read error: %s", exc)
    return proc


def _detect_network_link() -> tuple[bool, float, str]:
    try:
        stats = psutil.net_if_stats()
        best_speed = 0.0
        best_if = "unknown"
        any_up = False
        for iface, st in stats.items():
            if iface.lower().startswith(("lo", "loopback")):
                continue
            if st.isup:
                any_up = True
                spd = float(st.speed) if st.speed and st.speed > 0 else 1000.0
                if spd >= best_speed:
                    best_speed = spd
                    best_if = iface
        if any_up:
            return True, best_speed if best_speed > 0 else 1000.0, best_if
    except Exception as exc:
        logger.debug("Network link speed probe fallback: %s", exc)
    return True, 100.0, "virtual_nic"


class HardwareInventoryProvider:
    """Provides honest, cgroup-aware capacity measurements, structured inventory, and resource-budget vetoes."""

    def __init__(
        self,
        *,
        profile: dict[str, Any],
        thresholds: HardwareThresholds | None = None,
        demo_fixture_classification: bool = True,
        scratch_dir: Path | None = None,
        max_cpu_policy_cores: float | None = None,
        allow_gpu_policy: bool = False,
    ) -> None:
        self.profile = profile
        self.thresholds = thresholds or HardwareThresholds()
        self.demo_fixture_classification = demo_fixture_classification
        self.scratch_dir = scratch_dir or Path(".")
        self.max_cpu_policy_cores = max_cpu_policy_cores
        self.allow_gpu_policy = allow_gpu_policy

        self._last_cgroup_usec: int | None = None
        self._last_cgroup_mono: float | None = None
        self._simulated_temp_c: float | None = None
        self._simulated_on_battery: bool = False
        self._simulated_overload: bool = False
        self._simulated_scratch_free_gb: float | None = None
        self._verified_gpus: list[str] = detect_verified_gpus(allow_gpu_policy=allow_gpu_policy)
        self._cpu_model: str = _detect_cpu_model()

    def set_simulated_conditions(
        self,
        *,
        temperature_c: float | None = None,
        clear_temperature: bool = False,
        on_battery: bool | None = None,
        overload: bool | None = None,
        scratch_free_gb: float | None = None,
        clear_scratch: bool = False,
    ) -> None:
        if clear_temperature:
            self._simulated_temp_c = None
        elif temperature_c is not None:
            self._simulated_temp_c = temperature_c
        if on_battery is not None:
            self._simulated_on_battery = on_battery
        if overload is not None:
            self._simulated_overload = overload
        if clear_scratch:
            self._simulated_scratch_free_gb = None
        elif scratch_free_gb is not None:
            self._simulated_scratch_free_gb = max(0.0, float(scratch_free_gb))

    def _sample_cgroup_cpu_percent(self, quota_cores: float) -> float | None:
        usage = _read_cgroup_v2_cpu_usage_usec()
        if usage is None or quota_cores <= 0:
            return None
        now = time.monotonic()
        if self._last_cgroup_usec is None or self._last_cgroup_mono is None:
            self._last_cgroup_usec = usage
            self._last_cgroup_mono = now
            return 0.0
        dt = max(0.05, now - self._last_cgroup_mono)
        du = max(0, usage - self._last_cgroup_usec)
        self._last_cgroup_usec = usage
        self._last_cgroup_mono = now
        pct = (du / (dt * 1_000_000.0 * quota_cores)) * 100.0
        return round(max(0.0, min(100.0, pct)), 1)

    def _read_temperature(self) -> tuple[float | None, str]:
        if self._simulated_temp_c is not None:
            return self._simulated_temp_c, "simulated"
        try:
            if hasattr(psutil, "sensors_temperatures"):
                temps = psutil.sensors_temperatures()
                if temps:
                    for entries in temps.values():
                        for entry in entries:
                            if entry.current and entry.current > 10.0:
                                return round(float(entry.current), 1), "measured"
        except Exception:
            return None, "unavailable"
        return None, "unavailable"

    def _read_battery_status(self) -> tuple[bool, str]:
        if self._simulated_on_battery:
            return True, "simulated"
        try:
            if hasattr(psutil, "sensors_battery"):
                bat = psutil.sensors_battery()
                if bat is not None:
                    return (not bat.power_plugged), "measured"
        except Exception:
            return False, "unavailable"
        return False, "inapplicable"

    def sample(
        self,
        *,
        is_executing: bool = False,
        is_power_off: bool = False,
        is_protected: bool = False,
    ) -> HardwareSnapshot:
        now_iso = utcnow().isoformat()
        modeled_cores = int(self.profile.get("cpu_cores", psutil.cpu_count(logical=False) or 4))
        modeled_ram_gb = float(self.profile.get("ram_gb", max(4, round(psutil.virtual_memory().total / (1024**3)))))

        # Protected endpoints stay minimal: no detailed hardware/sensor profiling!
        if is_protected:
            cls_cores = (
                modeled_cores if self.demo_fixture_classification else float(psutil.cpu_count(logical=True) or 2)
            )
            cls_ram = (
                modeled_ram_gb
                if self.demo_fixture_classification
                else round(psutil.virtual_memory().total / (1024**3), 2)
            )
            hw_class = classify_hardware(cls_cores, cls_ram, self.thresholds)
            perf_tier = classify_performance_tier(cls_cores, cls_ram, self.thresholds)
            return HardwareSnapshot(
                modeled_cpu_cores=modeled_cores,
                modeled_ram_gb=modeled_ram_gb,
                enforceable_cpu_cores=0.0,
                enforceable_ram_gb=0.0,
                available_ram_gb=0.0,
                cpu_percent=0.0,
                ram_percent=0.0,
                temperature_c=None,
                on_battery=False,
                verified_gpu_count=0,
                usable_gpus=[],
                modeled_gpu_label=None,
                hardware_class=hw_class,
                telemetry_source="fixture_modeled",
                offered_cpu_cores=0.0,
                offered_ram_gb=0.0,
                scratch_free_gb=0.0,
                thermal_ok=True,
                power_ok=True,
                memory_ok=True,
                veto_reasons=[],
                performance_tier=perf_tier,
                hardware_inventory={
                    "protected_minimal": True,
                    "observed_at_utc": now_iso,
                    "note": "Detailed hardware profiling disabled for protected workstation.",
                },
            )

        cg_cores = _read_cgroup_v2_cpu_quota()
        cg_mem_limit, cg_mem_cur = _read_cgroup_v2_memory_bytes()

        vm = psutil.virtual_memory()
        host_cores = float(psutil.cpu_count(logical=True) or 2)
        host_ram_gb = round(vm.total / (1024**3), 2)

        if cg_cores is not None:
            telemetry_source = "cgroup"
            enforceable_cores = cg_cores
            measured_cpu = self._sample_cgroup_cpu_percent(cg_cores)
            cpu_pct = measured_cpu if measured_cpu is not None else 0.0
            cpu_validity = "measured"
        elif self.demo_fixture_classification:
            telemetry_source = "fixture_modeled"
            onnx_threads = float(self.profile.get("onnx_threads", int(os.getenv("ONNX_INTRA_OP_THREADS", "2"))))
            enforceable_cores = min(float(modeled_cores), max(1.0, onnx_threads))
            cpu_pct = 0.0 if is_power_off else (72.0 if is_executing else 6.0)
            cpu_validity = "modeled"
        else:
            telemetry_source = "host_os"
            enforceable_cores = host_cores
            cpu_pct = round(float(psutil.cpu_percent(interval=None)), 1)
            cpu_validity = "measured"

        if cg_mem_limit is not None and cg_mem_cur is not None and cg_mem_limit > 0:
            enforceable_ram_gb = round(cg_mem_limit / (1024**3), 2)
            available_ram_gb = round(max(0.0, (cg_mem_limit - cg_mem_cur) / (1024**3)), 2)
            ram_pct = round(min(100.0, (cg_mem_cur / cg_mem_limit) * 100.0), 1)
            ram_validity = "measured"
        elif self.demo_fixture_classification:
            enforceable_ram_gb = min(modeled_ram_gb, round(vm.total / (1024**3), 2))
            available_ram_gb = round(max(0.0, min(enforceable_ram_gb * 0.7, vm.available / (1024**3))), 2)
            ram_pct = 10.0 if is_power_off else (44.0 if is_executing else 24.0)
            ram_validity = "modeled"
        else:
            enforceable_ram_gb = host_ram_gb
            available_ram_gb = round(vm.available / (1024**3), 2)
            ram_pct = round(float(vm.percent), 1)
            ram_validity = "measured"

        if self._simulated_overload:
            cpu_pct = 94.0
            cpu_validity = "simulated"

        cls_cores = modeled_cores if self.demo_fixture_classification else host_cores
        cls_ram = modeled_ram_gb if self.demo_fixture_classification else host_ram_gb
        hw_class = classify_hardware(cls_cores, cls_ram, self.thresholds)
        perf_tier = classify_performance_tier(cls_cores, cls_ram, self.thresholds)

        temp_c, temp_validity = self._read_temperature()
        on_battery, battery_validity = self._read_battery_status()

        disk_capacity_gb = 0.0
        disk_validity = "unavailable"
        try:
            disk = shutil.disk_usage(self.scratch_dir if self.scratch_dir.exists() else Path("."))
            disk_capacity_gb = round(disk.total / (1024**3), 2)
            measured_free_gb = round(disk.free / (1024**3), 2)
            disk_validity = "measured"
        except Exception:
            measured_free_gb = 0.0

        if self._simulated_scratch_free_gb is not None:
            scratch_free_gb = self._simulated_scratch_free_gb
            disk_validity = "simulated"
        else:
            scratch_free_gb = measured_free_gb

        net_up, net_speed_mbps, net_iface = _detect_network_link()

        veto_reasons: list[str] = []
        thermal_ok = temp_c is None or temp_c <= MAX_SAFE_TEMP_C
        if not thermal_ok:
            veto_reasons.append("THERMAL_PRESSURE")
        power_ok = not on_battery
        if not power_ok:
            veto_reasons.append("ON_BATTERY_POWER")
        min_ram_needed = MODEL_WORKING_SET_GIB + (0.25 if enforceable_ram_gb <= 2.5 else USER_RAM_RESERVE_GIB)
        memory_ok = available_ram_gb >= min_ram_needed
        if not memory_ok:
            veto_reasons.append("INSUFFICIENT_FREE_RAM")
        if scratch_free_gb < MIN_SCRATCH_FREE_GIB:
            veto_reasons.append("INSUFFICIENT_SCRATCH_DISK")
        if cpu_pct >= 85.0 and not is_executing:
            veto_reasons.append("HOST_CPU_OVERLOADED")

        # Medium machines get proportionally smaller offer budgets than strong machines
        tier_cpu_cap = 1.0 if perf_tier == "medium" else enforceable_cores
        tier_ram_cap = 1.0 if perf_tier == "medium" else max(1.0, enforceable_ram_gb)
        policy_cap = min(self.max_cpu_policy_cores or enforceable_cores, tier_cpu_cap)
        headroom_ratio = max(0.0, (100.0 - cpu_pct) / 100.0)
        headroom_cores = round(enforceable_cores * headroom_ratio, 2)
        offered_cores = 0.0
        offered_ram = 0.0
        if not is_power_off and not veto_reasons:
            offered_cores = round(min(policy_cap, enforceable_cores, max(0.5, headroom_cores)), 2)
            raw_ram_offer = max(0.0, available_ram_gb - (0.25 if enforceable_ram_gb <= 2.5 else USER_RAM_RESERVE_GIB))
            offered_ram = round(min(tier_ram_cap, raw_ram_offer), 2)

        inventory = {
            "cpu": {
                "model": self._cpu_model,
                "modeled_cores": modeled_cores,
                "enforceable_cores": round(enforceable_cores, 2),
                "utilization_percent": round(cpu_pct, 1),
                "units": "cores / percent",
                "source": telemetry_source,
                "observed_at_utc": now_iso,
                "validity": cpu_validity,
            },
            "memory": {
                "modeled_gb": modeled_ram_gb,
                "enforceable_gb": round(enforceable_ram_gb, 2),
                "available_gb": available_ram_gb,
                "utilization_percent": round(ram_pct, 1),
                "units": "GiB / percent",
                "source": telemetry_source,
                "observed_at_utc": now_iso,
                "validity": ram_validity,
            },
            "gpu": {
                "verified_count": len(self._verified_gpus),
                "runtime_providers": list(self._verified_gpus),
                "verified_vram_gb": 0.0,
                "modeled_label": self.profile.get("modeled_gpu_label"),
                "units": "count / GiB",
                "source": "onnxruntime_device_probe",
                "observed_at_utc": now_iso,
                "validity": "measured" if self._verified_gpus else "inapplicable",
            },
            "disk": {
                "type": "ssd_virtual",
                "capacity_gb": disk_capacity_gb,
                "scratch_free_gb": round(scratch_free_gb, 2),
                "units": "GiB",
                "source": "simulated_fault" if disk_validity == "simulated" else "os_statvfs",
                "observed_at_utc": now_iso,
                "validity": disk_validity,
            },
            "network": {
                "interface": net_iface,
                "link_up": net_up,
                "speed_mbps": net_speed_mbps,
                "units": "Mbps",
                "source": "psutil_net_if_stats",
                "observed_at_utc": now_iso,
                "validity": "measured",
            },
            "power": {
                "on_battery": on_battery,
                "temperature_c": temp_c,
                "sleep_supported": True,
                "off_supported": True,
                "physical_power_actions_disabled": True,
                "units": "celsius / boolean",
                "source": "simulated_power_provider",
                "observed_at_utc": now_iso,
                "validity": temp_validity if temp_c is not None else battery_validity,
            },
        }

        return HardwareSnapshot(
            modeled_cpu_cores=modeled_cores,
            modeled_ram_gb=modeled_ram_gb,
            enforceable_cpu_cores=round(enforceable_cores, 2),
            enforceable_ram_gb=round(enforceable_ram_gb, 2),
            available_ram_gb=available_ram_gb,
            cpu_percent=round(cpu_pct, 1),
            ram_percent=round(ram_pct, 1),
            temperature_c=temp_c,
            on_battery=on_battery,
            verified_gpu_count=len(self._verified_gpus),
            usable_gpus=list(self._verified_gpus),
            modeled_gpu_label=self.profile.get("modeled_gpu_label"),
            hardware_class=hw_class,
            telemetry_source=telemetry_source,  # type: ignore[arg-type]
            offered_cpu_cores=offered_cores,
            offered_ram_gb=offered_ram,
            scratch_free_gb=round(scratch_free_gb, 2),
            thermal_ok=thermal_ok,
            power_ok=power_ok,
            memory_ok=memory_ok,
            veto_reasons=veto_reasons,
            performance_tier=perf_tier,
            cpu_model=self._cpu_model,
            disk_type="ssd_virtual",
            disk_capacity_gb=disk_capacity_gb,
            network_link_up=net_up,
            network_speed_mbps=net_speed_mbps,
            hardware_inventory=inventory,
        )
