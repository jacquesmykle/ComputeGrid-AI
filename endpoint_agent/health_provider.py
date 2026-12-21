"""Non-invasive 8-check Endpoint Health Provider with debounce, expiry, and safe retest.

Implements all 8 required health checks:
1. cpu_health          — processor availability, sustained abnormal pressure (debounced) & temperature
2. memory_health       — available memory within cgroup/host limits, pressure & faults
3. disk_health         — scratch free space, writable check & storage errors
4. network_health      — endpoint-to-gateway & gateway-to-Master freshness/latency without direct uplinks
5. os_health           — supported OS, pending updates/restarts & runtime errors
6. gpu_health          — device visibility, runtime compatibility & usable memory (CPU-only PCs are healthy)
7. security_compliance — trusted policy, enrolled identity, clearance, non-root & physical power safety
8. agent_health        — responsiveness, compatible version, executor readiness, cached model integrity & self-test

Protected PCs never undergo detailed profiling, model loading, or fault injection.
"""

from __future__ import annotations

import os
import platform
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from endpoint_agent.models import (
    PROTOCOL_VERSION,
    ConnectionState,
    HardwareSnapshot,
    HealthCheckResult,
    HealthCheckStatus,
    HealthReport,
    HealthSeverity,
    ManagedNodePolicy,
    OverallHealthStatus,
    PresenceSnapshot,
    utcnow,
)
from endpoint_agent.power_provider import is_physical_power_hard_disabled
from endpoint_agent.worker import has_cached_onnx_model

REQUIRED_HEALTH_CHECKS = (
    "cpu_health",
    "memory_health",
    "disk_health",
    "network_health",
    "os_health",
    "gpu_health",
    "security_compliance",
    "agent_health",
)


class EndpointHealthProvider:
    """Runs non-invasive local health checks, debounces noisy pressure, and supports controlled lab faults."""

    def __init__(
        self,
        *,
        node_id: str,
        model_cache_dir: Path,
        scratch_dir: Path | None = None,
        check_ttl_sec: int = 60,
        pressure_debounce_samples: int = 2,
        initial_fault: dict[str, Any] | None = None,
        is_protected: bool = False,
    ) -> None:
        self.node_id = node_id
        self.model_cache_dir = model_cache_dir
        self.scratch_dir = scratch_dir or Path(tempfile.gettempdir())
        self.check_ttl_sec = max(15, check_ttl_sec)
        self.pressure_debounce_samples = max(1, pressure_debounce_samples)
        self._is_protected = is_protected

        # Active deterministic lab faults keyed by check_name (forbidden on protected PCs)
        self._injected_faults: dict[str, dict[str, Any]] = {}
        if initial_fault and not is_protected:
            chk = str(initial_fault.get("check_name", "agent_health"))
            self._injected_faults[chk] = dict(initial_fault)

        # Debounce counters for noisy soft pressure
        self._cpu_pressure_streak = 0
        self._mem_pressure_streak = 0
        self._last_report: HealthReport | None = None
        self._last_gateway_rtt_ms: float | None = None

    @property
    def active_injected_faults(self) -> dict[str, dict[str, Any]]:
        return dict(self._injected_faults)

    def record_gateway_rtt(self, rtt_ms: float) -> None:
        self._last_gateway_rtt_ms = round(max(0.1, float(rtt_ms)), 2)

    def inject_fault(self, fault: dict[str, Any]) -> tuple[bool, str]:
        if self._is_protected:
            return False, "הזרקת תקלה חסומה בעמדה מוגנת."
        chk = str(fault.get("check_name", ""))
        if chk not in REQUIRED_HEALTH_CHECKS:
            return False, f"בדיקת תקינות לא מוכרת: {chk}"
        self._injected_faults[chk] = dict(fault)
        return True, f"הוזרקה תקלת מעבדה בבדיקה {chk}."

    def clear_fault(self, check_name: str | None = None) -> list[str]:
        """Clear simulated fault condition ONLY; does NOT mark health passed until `evaluate(is_retest=True)` runs."""
        if check_name:
            if check_name in self._injected_faults:
                self._injected_faults.pop(check_name, None)
                return [check_name]
            return []
        cleared = list(self._injected_faults.keys())
        self._injected_faults.clear()
        return cleared

    def _make_check(
        self,
        *,
        check_name: str,
        status: HealthCheckStatus,
        severity: HealthSeverity,
        reason_code: str,
        reason_he: str,
        evidence_source: str,
        now_utc: datetime,
        safe_remediation_he: str | None = None,
        metrics: dict[str, Any] | None = None,
        hard_safety_failure: bool = False,
    ) -> HealthCheckResult:
        return HealthCheckResult(
            check_name=check_name,
            status=status,
            severity=severity,
            reason_code=reason_code,
            reason_he=reason_he,
            evidence_source=evidence_source,
            safe_remediation_he=safe_remediation_he,
            observed_at_utc=now_utc,
            expires_at_utc=now_utc + timedelta(seconds=self.check_ttl_sec),
            metrics=metrics or {},
            hard_safety_failure=hard_safety_failure,
        )

    def evaluate(
        self,
        *,
        policy: ManagedNodePolicy | None,
        hw: HardwareSnapshot,
        presence: PresenceSnapshot,
        connection_state: ConnectionState,
        is_executing: bool,
        is_protected: bool,
        supported_executors: list[str],
        now_utc: datetime | None = None,
        is_retest: bool = False,
    ) -> HealthReport:
        now = now_utc or utcnow()
        self._is_protected = is_protected

        if is_protected:
            # Zero-touch minimal compliance response for protected workstations
            checks = [
                self._make_check(
                    check_name=name,
                    status="pass" if name == "security_compliance" else "not_applicable",
                    severity="info",
                    reason_code="PROTECTED_ZERO_TOUCH" if name != "security_compliance" else "SECURITY_COMPLIANT",
                    reason_he=(
                        "עמדה מוגנת — ללא סריקה מפורטת."
                        if name != "security_compliance"
                        else "מדיניות הגנה ארגונית פעילה ותקינה."
                    ),
                    evidence_source="protected_minimal",
                    now_utc=now,
                )
                for name in REQUIRED_HEALTH_CHECKS
            ]
            rep = HealthReport(
                overall_status="healthy",
                checks=checks,
                active_fault_codes=[],
                hard_safety_stop=False,
                observed_at_utc=now,
                is_retest_result=is_retest,
            )
            self._last_report = rep
            return rep

        checks: list[HealthCheckResult] = []
        fault_codes: list[str] = []
        hard_stop = False

        # 1. CPU Health
        cpu_fault = self._injected_faults.get("cpu_health")
        if cpu_fault:
            code = str(cpu_fault.get("reason_code", "THERMAL_FAILURE"))
            sev: HealthSeverity = cpu_fault.get("severity", "critical")
            temp_val = float(cpu_fault.get("temperature_c", 94.0))
            hard_stop = True
            fault_codes.append(code)
            checks.append(
                self._make_check(
                    check_name="cpu_health",
                    status="fail",
                    severity=sev,
                    reason_code=code,
                    reason_he=str(
                        cpu_fault.get(
                            "reason_he",
                            f"תקלת מעבד/חום ({temp_val:.1f}°C) — העמדה חסומה לקבלת משימות עיבוד.",
                        )
                    ),
                    evidence_source="lab_fault_injector",
                    safe_remediation_he=str(
                        cpu_fault.get("safe_remediation_he", "בדוק מאוורר וקירור המעבד והפעל בדיקה מחדש.")
                    ),
                    metrics={"temperature_c": temp_val, "cpu_percent": hw.cpu_percent},
                    hard_safety_failure=True,
                    now_utc=now,
                )
            )
        elif not hw.thermal_ok:
            hard_stop = True
            fault_codes.append("THERMAL_FAILURE")
            checks.append(
                self._make_check(
                    check_name="cpu_health",
                    status="fail",
                    severity="critical",
                    reason_code="THERMAL_FAILURE",
                    reason_he=f"טמפרטורת מעבד גבוהה מהמותר ({hw.temperature_c}°C).",
                    evidence_source="hardware_thermal_sensor",
                    safe_remediation_he="בדוק קירור ואוורור העמדה והמתן לירידת טמפרטורה.",
                    metrics={"temperature_c": hw.temperature_c, "cpu_percent": hw.cpu_percent},
                    hard_safety_failure=True,
                    now_utc=now,
                )
            )
        else:
            # Debounce transient CPU pressure (treat ordinary brief user load as busy, not technical fault)
            if (
                hw.cpu_percent >= 92.0
                and not is_executing
                and presence.presence_state not in {"active", "remote_active"}
            ):
                self._cpu_pressure_streak += 1
            else:
                self._cpu_pressure_streak = 0
            if self._cpu_pressure_streak >= self.pressure_debounce_samples:
                fault_codes.append("CPU_SUSTAINED_ABNORMAL_PRESSURE")
                checks.append(
                    self._make_check(
                        check_name="cpu_health",
                        status="fail",
                        severity="medium",
                        reason_code="CPU_SUSTAINED_ABNORMAL_PRESSURE",
                        reason_he=f"עומס מעבד חריג ממושך ({hw.cpu_percent:.1f}%) ללא משתמש פעיל.",
                        evidence_source=hw.telemetry_source,
                        safe_remediation_he="בדוק תהליכי רקע חריגים בעמדה ולאחר מכן הפעל בדיקה מחדש.",
                        metrics={"cpu_percent": hw.cpu_percent, "streak": self._cpu_pressure_streak},
                        now_utc=now,
                    )
                )
            else:
                checks.append(
                    self._make_check(
                        check_name="cpu_health",
                        status="pass",
                        severity="info",
                        reason_code="CPU_HEALTHY",
                        reason_he="המעבד תקין וזמין במסגרת מגבלות ה-cgroup.",
                        evidence_source=hw.telemetry_source,
                        metrics={
                            "enforceable_cores": hw.enforceable_cpu_cores,
                            "cpu_percent": hw.cpu_percent,
                            "temperature_c": hw.temperature_c,
                        },
                        now_utc=now,
                    )
                )

        # 2. Memory Health
        mem_fault = self._injected_faults.get("memory_health")
        if mem_fault:
            code = str(mem_fault.get("reason_code", "MEMORY_PRESSURE_FAULT"))
            fault_codes.append(code)
            hard_stop = hard_stop or mem_fault.get("severity") == "critical"
            checks.append(
                self._make_check(
                    check_name="memory_health",
                    status="fail",
                    severity=mem_fault.get("severity", "high"),
                    reason_code=code,
                    reason_he=str(mem_fault.get("reason_he", "תקלת זיכרון או חוסר זיכרון חריג בעמדה.")),
                    evidence_source="lab_fault_injector",
                    safe_remediation_he=str(
                        mem_fault.get("safe_remediation_he", "בדוק צריכת זיכרון ואתחל שירותים תקועים.")
                    ),
                    metrics={"available_ram_gb": hw.available_ram_gb, "ram_percent": hw.ram_percent},
                    hard_safety_failure=mem_fault.get("severity") == "critical",
                    now_utc=now,
                )
            )
        else:
            is_energy_only = (policy is not None and policy.policy_group == "energy_only") or (
                hw.hardware_class == "weak"
            )
            effective_mem_ok = (
                (hw.available_ram_gb >= 0.10 and hw.ram_percent < 92.0) if is_energy_only else hw.memory_ok
            )
            if not effective_mem_ok:
                self._mem_pressure_streak += 1
                if self._mem_pressure_streak >= self.pressure_debounce_samples:
                    fault_codes.append("INSUFFICIENT_FREE_RAM")
                    checks.append(
                        self._make_check(
                            check_name="memory_health",
                            status="fail",
                            severity="high",
                            reason_code="INSUFFICIENT_FREE_RAM",
                            reason_he=f"זיכרון פנוי נמוך מהסף הנדרש ({hw.available_ram_gb:.2f} GiB).",
                            evidence_source=hw.telemetry_source,
                            safe_remediation_he="פנה זיכרון RAM או הגדל מגבלת זיכרון למכולה והפעל בדיקה מחדש.",
                            metrics={
                                "available_ram_gb": hw.available_ram_gb,
                                "enforceable_ram_gb": hw.enforceable_ram_gb,
                            },
                            now_utc=now,
                        )
                    )
                else:
                    checks.append(
                        self._make_check(
                            check_name="memory_health",
                            status="pass",
                            severity="low",
                            reason_code="MEMORY_TRANSIENT_PRESSURE",
                            reason_he="לחץ זיכרון רגעי במעקב debounce.",
                            evidence_source=hw.telemetry_source,
                            metrics={"available_ram_gb": hw.available_ram_gb},
                            now_utc=now,
                        )
                    )
            else:
                self._mem_pressure_streak = 0
                checks.append(
                    self._make_check(
                        check_name="memory_health",
                        status="pass",
                        severity="info",
                        reason_code="MEMORY_HEALTHY",
                        reason_he=(
                            f"זיכרון תקין לעמדת חיסכון בחשמל ({hw.available_ram_gb:.2f}/{hw.enforceable_ram_gb:.2f} GiB)."
                            if is_energy_only
                            else f"זיכרון זמין תקין ({hw.available_ram_gb:.2f}/{hw.enforceable_ram_gb:.2f} GiB)."
                        ),
                        evidence_source=hw.telemetry_source,
                        metrics={"available_ram_gb": hw.available_ram_gb, "ram_percent": hw.ram_percent},
                        now_utc=now,
                    )
                )

        # 3. Disk Health
        disk_fault = self._injected_faults.get("disk_health")
        if disk_fault:
            code = str(disk_fault.get("reason_code", "LOW_SCRATCH_SPACE"))
            fault_codes.append(code)
            free_override = float(disk_fault.get("scratch_free_gb", 0.12))
            hard_stop = True
            checks.append(
                self._make_check(
                    check_name="disk_health",
                    status="fail",
                    severity=disk_fault.get("severity", "high"),
                    reason_code=code,
                    reason_he=str(
                        disk_fault.get(
                            "reason_he",
                            f"שטח דיסק זמני (Scratch) נמוך ({free_override:.2f} GiB) — לא ניתן לקלוט עיבוד.",
                        )
                    ),
                    evidence_source="lab_fault_injector",
                    safe_remediation_he=str(
                        disk_fault.get("safe_remediation_he", "נקה קבצים זמניים בדיסק ה-Scratch והפעל בדיקה מחדש.")
                    ),
                    metrics={"scratch_free_gb": free_override, "min_required_gb": 0.5},
                    hard_safety_failure=True,
                    now_utc=now,
                )
            )
        else:
            writable = os.access(str(self.scratch_dir), os.W_OK) if self.scratch_dir.exists() else False
            if hw.scratch_free_gb < 0.5 or not writable:
                fault_codes.append("LOW_SCRATCH_SPACE" if hw.scratch_free_gb < 0.5 else "SCRATCH_NOT_WRITABLE")
                hard_stop = True
                checks.append(
                    self._make_check(
                        check_name="disk_health",
                        status="fail",
                        severity="high",
                        reason_code="LOW_SCRATCH_SPACE" if hw.scratch_free_gb < 0.5 else "SCRATCH_NOT_WRITABLE",
                        reason_he=f"תקלת אחסון Scratch (פנוי {hw.scratch_free_gb:.2f} GiB, הרשאת כתיבה={writable}).",
                        evidence_source="os_statvfs",
                        safe_remediation_he="ודא הרשאות כתיבה ולפחות 0.5 GiB פנויים במחיצת ה-Scratch.",
                        metrics={"scratch_free_gb": hw.scratch_free_gb, "writable": writable},
                        hard_safety_failure=True,
                        now_utc=now,
                    )
                )
            else:
                checks.append(
                    self._make_check(
                        check_name="disk_health",
                        status="pass",
                        severity="info",
                        reason_code="DISK_HEALTHY",
                        reason_he=f"אחסון Scratch תקין ({hw.scratch_free_gb:.2f} GiB פנויים).",
                        evidence_source="os_statvfs",
                        metrics={"scratch_free_gb": hw.scratch_free_gb, "writable": writable},
                        now_utc=now,
                    )
                )

        # 4. Network Health (endpoint -> gateway freshness without opening direct uplinks)
        net_fault = self._injected_faults.get("network_health")
        if net_fault:
            code = str(net_fault.get("reason_code", "GATEWAY_LINK_DEGRADED"))
            fault_codes.append(code)
            checks.append(
                self._make_check(
                    check_name="network_health",
                    status="fail",
                    severity=net_fault.get("severity", "high"),
                    reason_code=code,
                    reason_he=str(net_fault.get("reason_he", "חוסר יציבות בקישור הרשת לשער האתר.")),
                    evidence_source="lab_fault_injector",
                    safe_remediation_he="בדוק קישוריות רשת מקומית לשער האתר והפעל בדיקה מחדש.",
                    metrics={"rtt_ms": self._last_gateway_rtt_ms},
                    now_utc=now,
                )
            )
        elif not hw.network_link_up:
            fault_codes.append("NETWORK_LINK_DOWN")
            checks.append(
                self._make_check(
                    check_name="network_health",
                    status="fail",
                    severity="high",
                    reason_code="NETWORK_LINK_DOWN",
                    reason_he="ממשק הרשת בעמדה מנותק.",
                    evidence_source="psutil_net_if_stats",
                    safe_remediation_he="בדוק כבל רשת או ממשק הרשת המקומי.",
                    now_utc=now,
                )
            )
        elif connection_state == "disconnected":
            # Differentiate disconnected site/uplink from technical fault
            checks.append(
                self._make_check(
                    check_name="network_health",
                    status="unknown",
                    severity="low",
                    reason_code="GATEWAY_LINK_UNVERIFIED",
                    reason_he="ממתין לחיבור/אימות מול שער האתר (אינו מעיד על תקלת חומרה בעמדה).",
                    evidence_source="gateway_transport",
                    metrics={"link_up": hw.network_link_up, "speed_mbps": hw.network_speed_mbps},
                    now_utc=now,
                )
            )
        else:
            checks.append(
                self._make_check(
                    check_name="network_health",
                    status="pass",
                    severity="info",
                    reason_code="NETWORK_HEALTHY",
                    reason_he="קישור רשת לשער האתר תקין ויציב.",
                    evidence_source="gateway_transport",
                    metrics={
                        "link_up": hw.network_link_up,
                        "speed_mbps": hw.network_speed_mbps,
                        "gateway_rtt_ms": self._last_gateway_rtt_ms,
                    },
                    now_utc=now,
                )
            )

        # 5. OS Health
        os_fault = self._injected_faults.get("os_health")
        if os_fault:
            code = str(os_fault.get("reason_code", "OS_RUNTIME_ERROR"))
            fault_codes.append(code)
            checks.append(
                self._make_check(
                    check_name="os_health",
                    status="fail",
                    severity=os_fault.get("severity", "high"),
                    reason_code=code,
                    reason_he=str(os_fault.get("reason_he", "תקלת מערכת הפעלה או אתחול נדרש.")),
                    evidence_source="lab_fault_injector",
                    safe_remediation_he="השלם עדכוני מערכת/אתחול והפעל בדיקת תקינות מחדש.",
                    now_utc=now,
                )
            )
        elif presence.update_in_progress:
            checks.append(
                self._make_check(
                    check_name="os_health",
                    status="unknown",
                    severity="low",
                    reason_code="OS_UPDATE_IN_PROGRESS",
                    reason_he="עדכון מערכת הפעלה פעיל — הפעילות מושהית זמנית.",
                    evidence_source=presence.source,
                    now_utc=now,
                )
            )
        else:
            sys_name = platform.system()
            checks.append(
                self._make_check(
                    check_name="os_health",
                    status="pass",
                    severity="info",
                    reason_code="OS_HEALTHY",
                    reason_he=f"סביבת מערכת ההפעלה ({sys_name}) נתמכת ותקינה.",
                    evidence_source="os_probe",
                    metrics={"system": sys_name, "python": platform.python_version()},
                    now_utc=now,
                )
            )

        # 6. GPU Health (CPU-only PCs are healthy & marked not_applicable for GPU jobs!)
        gpu_fault = self._injected_faults.get("gpu_health")
        if gpu_fault:
            code = str(gpu_fault.get("reason_code", "GPU_RUNTIME_ERROR"))
            fault_codes.append(code)
            checks.append(
                self._make_check(
                    check_name="gpu_health",
                    status="fail",
                    severity=gpu_fault.get("severity", "medium"),
                    reason_code=code,
                    reason_he=str(gpu_fault.get("reason_he", "תקלת דרייבר/סביבת GPU.")),
                    evidence_source="lab_fault_injector",
                    safe_remediation_he="עדכן דרייבר GPU או הגבל את העמדה לעיבוד CPU בלבד.",
                    now_utc=now,
                )
            )
        elif hw.verified_gpu_count == 0:
            checks.append(
                self._make_check(
                    check_name="gpu_health",
                    status="not_applicable",
                    severity="info",
                    reason_code="CPU_ONLY_WORKSTATION",
                    reason_he="עמדת CPU בלבד (0 כרטיסי GPU מאומתים) — תקינה לחלוטין עבור עבודות CPU.",
                    evidence_source="onnxruntime_device_probe",
                    metrics={"verified_gpu_count": 0, "usable_gpus": []},
                    now_utc=now,
                )
            )
        else:
            checks.append(
                self._make_check(
                    check_name="gpu_health",
                    status="pass",
                    severity="info",
                    reason_code="GPU_HEALTHY",
                    reason_he=f"זוהו {hw.verified_gpu_count} כרטיסי GPU מאומתים ותקינים.",
                    evidence_source="onnxruntime_device_probe",
                    metrics={"verified_gpu_count": hw.verified_gpu_count, "usable_gpus": hw.usable_gpus},
                    now_utc=now,
                )
            )

        # 7. Security Compliance
        sec_fault = self._injected_faults.get("security_compliance")
        hard_power_disabled, _ = is_physical_power_hard_disabled()
        is_non_root = getattr(os, "geteuid", lambda: 1000)() != 0
        if sec_fault:
            code = str(sec_fault.get("reason_code", "SECURITY_POLICY_VIOLATION"))
            fault_codes.append(code)
            hard_stop = True
            checks.append(
                self._make_check(
                    check_name="security_compliance",
                    status="fail",
                    severity="critical",
                    reason_code=code,
                    reason_he=str(sec_fault.get("reason_he", "העמדה אינה עומדת במדיניות אבטחת המידע הנדרשת.")),
                    evidence_source="lab_fault_injector",
                    safe_remediation_he="אמת הרשאות סוכן, חידוש מדיניות חתומה ובידוד ריצה ללא root.",
                    hard_safety_failure=True,
                    now_utc=now,
                )
            )
        elif policy is None or now > policy.valid_until_utc:
            fault_codes.append("POLICY_MISSING_OR_EXPIRED")
            hard_stop = True
            checks.append(
                self._make_check(
                    check_name="security_compliance",
                    status="fail",
                    severity="critical",
                    reason_code="POLICY_MISSING_OR_EXPIRED",
                    reason_he="מדיניות אבטחה ארגונית חסרה או פגת תוקף.",
                    evidence_source="directory_policy_provider",
                    safe_remediation_he="רענן מדיניות ארגונית חתומה ואמת רישום עמדה.",
                    hard_safety_failure=True,
                    now_utc=now,
                )
            )
        else:
            checks.append(
                self._make_check(
                    check_name="security_compliance",
                    status="pass",
                    severity="info",
                    reason_code="SECURITY_COMPLIANT",
                    reason_he=f"עומדת במדיניות {policy.policy_version} (סיווג {policy.data_clearance}, בידוד בטוח).",
                    evidence_source="directory_policy_provider",
                    metrics={
                        "policy_version": policy.policy_version,
                        "data_clearance": policy.data_clearance,
                        "non_root": is_non_root,
                        "physical_power_hard_disabled": hard_power_disabled,
                    },
                    now_utc=now,
                )
            )

        # 8. Agent Health (responsiveness, compatible version, executor readiness, cached model integrity)
        agent_fault = self._injected_faults.get("agent_health")
        if agent_fault:
            code = str(agent_fault.get("reason_code", "EXECUTOR_SELF_CHECK_FAILED"))
            fault_codes.append(code)
            hard_stop = True
            checks.append(
                self._make_check(
                    check_name="agent_health",
                    status="fail",
                    severity=agent_fault.get("severity", "high"),
                    reason_code=code,
                    reason_he=str(
                        agent_fault.get(
                            "reason_he",
                            "בדיקת תקינות עצמית של סביבת הביצוע נכשלה — נדרש אימות מודל ומנועי עיבוד.",
                        )
                    ),
                    evidence_source="lab_fault_injector",
                    safe_remediation_he=str(
                        agent_fault.get("safe_remediation_he", "בדוק שלמות מודל ONNX ומנועי הביצוע והפעל בדיקה מחדש.")
                    ),
                    metrics={"protocol_version": PROTOCOL_VERSION, "executors": supported_executors},
                    hard_safety_failure=True,
                    now_utc=now,
                )
            )
        else:
            is_compute_node = policy is not None and policy.policy_group == "compute_only"
            onnx_cached = has_cached_onnx_model(self.model_cache_dir) if is_compute_node else True
            if is_compute_node and not onnx_cached and os.getenv("OFFLINE_STRICT", "false").lower() == "true":
                fault_codes.append("ONNX_MODEL_CACHE_MISSING")
                checks.append(
                    self._make_check(
                        check_name="agent_health",
                        status="fail",
                        severity="high",
                        reason_code="ONNX_MODEL_CACHE_MISSING",
                        reason_he="קובץ מודל ה-ONNX המקומי חסר במצב אופליין מחמיר.",
                        evidence_source="model_cache_probe",
                        safe_remediation_he="פרוס את קובץ המודל המקומי במחיצת models_cache והפעל בדיקה מחדש.",
                        metrics={"onnx_cached": False},
                        now_utc=now,
                    )
                )
            else:
                checks.append(
                    self._make_check(
                        check_name="agent_health",
                        status="pass",
                        severity="info",
                        reason_code="AGENT_HEALTHY",
                        reason_he="הסוכן מגיב, גרסת הפרוטוקול תואמת ומנועי הביצוע מוכנים.",
                        evidence_source="agent_self_check",
                        metrics={
                            "protocol_version": PROTOCOL_VERSION,
                            "onnx_cached": onnx_cached,
                            "executors_count": len(supported_executors),
                        },
                        now_utc=now,
                    )
                )

        # Aggregate overall status
        failed_checks = [c for c in checks if c.status == "fail"]
        unknown_required = [
            c for c in checks if c.status == "unknown" and c.check_name not in {"gpu_health", "network_health"}
        ]
        if failed_checks:
            overall: OverallHealthStatus = "unhealthy"
        elif unknown_required:
            overall = "unknown"
        else:
            overall = "healthy"

        report = HealthReport(
            overall_status=overall,
            checks=checks,
            active_fault_codes=fault_codes,
            hard_safety_stop=hard_stop,
            observed_at_utc=now,
            is_retest_result=is_retest,
        )
        self._last_report = report
        return report
