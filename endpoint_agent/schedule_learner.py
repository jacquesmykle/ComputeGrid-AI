"""Local privacy-preserving work-hours learner and decoupled simulated clock.

Privacy & safety invariants:
- Group resolution MUST happen before learning; protected workstations NEVER record or learn schedules.
- Stores ONLY coarse 15-minute buckets and bounded aggregate utilization history under a local
  pseudonymous user key (never keystrokes, mouse coordinates, screenshots, files, raw account names,
  or application/window titles).
- Keeps real observed history (`is_seeded=False`) strictly separated from clearly labeled synthetic
  seeded history (`is_seeded=True`) and persists per-agent state privately across container restarts.
- Uses a rolling 28-day window (configurable), minimum 3 comparable days, 30-minute end buffer,
  robust quantiles, and explicit site timezone (e.g., Asia/Jerusalem) handling DST, weekends,
  holidays, irregular schedules, and shifts crossing midnight.
- Insufficient confidence defaults to observation-only unless an approved schedule is supplied.
- Live presence ALWAYS overrides learned or approved schedules.
- Simulated clock for demo/testing is strictly decoupled from monotonic heartbeat & lease clocks.
"""

from __future__ import annotations

import json
import logging
import os
import statistics
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from endpoint_agent.models import ConfidenceBand, PolicyGroup, PresenceState, ScheduleForecast

logger = logging.getLogger("computegrid.schedule_learner")


class SimulatedClock:
    """Wall-clock provider decoupled from monotonic heartbeat/lease timers."""

    def __init__(self, initial_utc: datetime | None = None) -> None:
        self._fixed_utc: datetime | None = initial_utc
        self._offset: timedelta = timedelta(0)

    def now_utc(self) -> datetime:
        if self._fixed_utc is not None:
            return self._fixed_utc + self._offset
        return datetime.now(UTC) + self._offset

    def set_utc(self, dt: datetime) -> None:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        self._fixed_utc = dt.astimezone(UTC)
        self._offset = timedelta(0)

    def advance(self, *, minutes: float = 0.0, hours: float = 0.0, days: float = 0.0) -> datetime:
        self._offset += timedelta(minutes=minutes, hours=hours, days=days)
        return self.now_utc()

    def reset_realtime(self) -> None:
        self._fixed_utc = None
        self._offset = timedelta(0)


@dataclass
class CoarseDayRecord:
    date_iso: str
    weekday: int  # 0=Mon .. 6=Sun
    user_key: str
    start_hour: float  # quantized to 0.25h (15-min buckets)
    end_hour: float  # may exceed 24.0 for overnight shifts (e.g. 26.0 = 02:00 next day)
    is_seeded: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "date_iso": self.date_iso,
            "weekday": self.weekday,
            "user_key": self.user_key,
            "start_hour": self.start_hour,
            "end_hour": self.end_hour,
            "is_seeded": self.is_seeded,
        }


def quantize_hour_15m(hour_float: float) -> float:
    return round(hour_float * 4.0) / 4.0


def _parse_hhmm(hhmm: str) -> float:
    h, m = hhmm.strip().split(":")
    return int(h) + int(m) / 60.0


def is_in_evening_window(local_hour: float, start_hhmm: str = "18:00", end_hhmm: str = "06:30") -> bool:
    """Check whether local time-of-day falls inside the configured evening/night window (supports midnight wrap)."""
    start_h = _parse_hhmm(start_hhmm)
    end_h = _parse_hhmm(end_hhmm)
    if start_h <= end_h:
        return start_h <= local_hour <= end_h
    return local_hour >= start_h or local_hour <= end_h


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


class LocalScheduleLearner:
    """Per-endpoint local schedule learner using coarse 15-min buckets, separate observed/synthetic stores & quantiles."""

    def __init__(
        self,
        *,
        timezone_name: str = "Asia/Jerusalem",
        history_days: int = 28,
        min_comparable_days: int = 3,
        end_buffer_min: int = 30,
        weekend_weekdays: set[int] | None = None,
        holiday_dates: set[str] | None = None,
        evening_window_start: str = "18:00",
        evening_window_end: str = "06:30",
        state_path: Path | None = None,
    ) -> None:
        self.timezone_name = timezone_name
        self.tz = ZoneInfo(timezone_name)
        self.history_days = max(7, history_days)
        self.min_comparable_days = max(1, min_comparable_days)
        self.end_buffer_min = max(0, end_buffer_min)
        # Israel workweek default: Sun-Thu workdays, Fri (4) & Sat (5) weekend
        self.weekend_weekdays = weekend_weekdays if weekend_weekdays is not None else {4, 5}
        self.holiday_dates = holiday_dates or set()
        self.evening_window_start = evening_window_start
        self.evening_window_end = evening_window_end
        self.state_path = state_path

        # Keep real observed records strictly separated from clearly labeled synthetic seeded records
        self._observed_records: list[CoarseDayRecord] = []
        self._seeded_records: list[CoarseDayRecord] = []
        # Bounded aggregate 15-min utilization buckets (date_iso:slot_0..95 -> avg cpu%)
        self._utilization_buckets: dict[str, dict[str, float]] = {}
        # Live session tracker for recording real transitions via record_day()
        self._active_day_window: dict[str, dict[str, Any]] = {}
        self._last_presence_state: PresenceState | None = None
        self._load_state()

    @property
    def observed_records(self) -> list[CoarseDayRecord]:
        return list(self._observed_records)

    @property
    def seeded_records(self) -> list[CoarseDayRecord]:
        return list(self._seeded_records)

    @property
    def _records(self) -> list[CoarseDayRecord]:
        """Combined view (prefers real observed records over synthetic seeded ones for the same day)."""
        obs_keys = {(r.user_key, r.date_iso) for r in self._observed_records}
        merged = list(self._observed_records)
        for r in self._seeded_records:
            if (r.user_key, r.date_iso) not in obs_keys:
                merged.append(r)
        return merged

    def _load_state(self) -> None:
        if self.state_path and self.state_path.exists():
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    # Legacy flat list format compatibility
                    for r in raw:
                        if not isinstance(r, dict):
                            continue
                        rec = CoarseDayRecord(**r)
                        if rec.is_seeded:
                            self._seeded_records.append(rec)
                        else:
                            self._observed_records.append(rec)
                elif isinstance(raw, dict):
                    self._observed_records = [
                        CoarseDayRecord(**r) for r in raw.get("observed_records", []) if isinstance(r, dict)
                    ]
                    self._seeded_records = [
                        CoarseDayRecord(**r) for r in raw.get("seeded_records", []) if isinstance(r, dict)
                    ]
                    util = raw.get("utilization_buckets")
                    if isinstance(util, dict):
                        self._utilization_buckets = dict(util)
            except Exception:
                self._observed_records = []
                self._seeded_records = []
                self._utilization_buckets = {}

    def _save_state(self) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema_version": "2.1",
                "timezone": self.timezone_name,
                "observed_records": [r.to_dict() for r in self._observed_records],
                "seeded_records": [r.to_dict() for r in self._seeded_records],
                "utilization_buckets": self._utilization_buckets,
            }
            self.state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                os.chmod(self.state_path, 0o600)
            except OSError:
                pass
        except Exception as exc:
            logger.debug("Failed to persist schedule learner state to %s: %s", self.state_path, exc)

    def clear(self, *, include_observed: bool = True) -> None:
        if include_observed:
            self._observed_records.clear()
            self._utilization_buckets.clear()
            self._active_day_window.clear()
        self._seeded_records.clear()
        self._save_state()

    def observe_presence_transition(
        self,
        *,
        policy_group: PolicyGroup,
        user_key: str,
        presence_state: PresenceState,
        cpu_percent: float,
        now_utc: datetime,
        local_consent: bool = True,
    ) -> bool:
        """Connect real permitted session transitions to coarse 15-min observed history & utilization buckets.

        Protected workstations or opted-out users NEVER record history!
        """
        if policy_group == "protected" or not local_consent:
            return False

        local_dt = now_utc.astimezone(self.tz)
        date_iso = local_dt.date().isoformat()
        local_hour = local_dt.hour + local_dt.minute / 60.0
        slot_idx = int((local_dt.hour * 60 + local_dt.minute) // 15)
        bucket_key = f"{date_iso}:{slot_idx:02d}"

        # Bounded aggregate utilization bucket (max 96*14 = 1344 entries)
        cur_b = self._utilization_buckets.get(bucket_key)
        if cur_b is None:
            self._utilization_buckets[bucket_key] = {"cpu_sum": float(cpu_percent), "samples": 1.0}
        else:
            cur_b["cpu_sum"] += float(cpu_percent)
            cur_b["samples"] += 1.0
        if len(self._utilization_buckets) > 1344:
            # Prune oldest keys deterministically
            for old_k in sorted(self._utilization_buckets.keys())[:-1344]:
                self._utilization_buckets.pop(old_k, None)

        is_active_now = presence_state in {"active", "remote_active"}
        was_active = self._last_presence_state in {"active", "remote_active"}
        self._last_presence_state = presence_state

        recorded = False
        win = self._active_day_window.get(user_key)
        if is_active_now:
            if win is None or win["date_iso"] != date_iso:
                # Flush previous day's open window if date rolled over
                if win is not None:
                    self.record_day(
                        policy_group=policy_group,
                        user_key=user_key,
                        date_iso=win["date_iso"],
                        weekday=win["weekday"],
                        start_hour=win["start_hour"],
                        end_hour=win["last_active_hour"],
                        is_seeded=False,
                    )
                    recorded = True
                self._active_day_window[user_key] = {
                    "date_iso": date_iso,
                    "weekday": local_dt.weekday(),
                    "start_hour": local_hour,
                    "last_active_hour": local_hour + 0.25,
                }
            else:
                # Handle overnight shift continuing past midnight smoothly
                eff_h = local_hour if local_hour >= win["start_hour"] else (local_hour + 24.0)
                win["last_active_hour"] = max(win["last_active_hour"], eff_h)
        elif was_active and win is not None:
            # User transitioned from active -> idle/locked/logged_off: persist coarse observed day record!
            eff_end = local_hour if local_hour >= win["start_hour"] else (local_hour + 24.0)
            win["last_active_hour"] = max(win["last_active_hour"], eff_end)
            self.record_day(
                policy_group=policy_group,
                user_key=user_key,
                date_iso=win["date_iso"],
                weekday=win["weekday"],
                start_hour=win["start_hour"],
                end_hour=win["last_active_hour"],
                is_seeded=False,
            )
            recorded = True

        return recorded

    def record_day(
        self,
        *,
        policy_group: PolicyGroup,
        user_key: str,
        date_iso: str,
        weekday: int,
        start_hour: float,
        end_hour: float,
        is_seeded: bool = False,
    ) -> bool:
        """Record a coarse 15-min work window ONLY if endpoint group permits learning."""
        if policy_group == "protected":
            return False
        s_q = quantize_hour_15m(start_hour)
        e_q = quantize_hour_15m(end_hour)
        # Normalize overnight shift (e.g., 22:00 -> 06:00 represented as end_hour=30.0)
        if e_q <= s_q:
            e_q += 24.0

        target_list = self._seeded_records if is_seeded else self._observed_records
        filtered = [r for r in target_list if not (r.user_key == user_key and r.date_iso == date_iso)]
        filtered.append(
            CoarseDayRecord(
                date_iso=date_iso,
                weekday=weekday,
                user_key=user_key,
                start_hour=s_q,
                end_hour=e_q,
                is_seeded=is_seeded,
            )
        )
        if is_seeded:
            self._seeded_records = self._prune_list(filtered, date_iso)
        else:
            self._observed_records = self._prune_list(filtered, date_iso)
        self._save_state()
        return True

    def _prune_list(self, records: list[CoarseDayRecord], ref_date_iso: str) -> list[CoarseDayRecord]:
        try:
            ref = datetime.fromisoformat(ref_date_iso).date()
        except ValueError:
            return records
        cutoff = ref - timedelta(days=self.history_days)
        kept: list[CoarseDayRecord] = []
        for rec in records:
            try:
                d = datetime.fromisoformat(rec.date_iso).date()
                if d >= cutoff:
                    kept.append(rec)
            except ValueError:
                continue
        return kept

    def seed_synthetic_history(
        self,
        *,
        policy_group: PolicyGroup,
        user_key: str,
        workdays: list[int],
        start_hour: float,
        end_hour: float,
        reference_utc: datetime,
        days_back: int = 21,
    ) -> int:
        """Seed clearly labeled synthetic rolling history for competition demonstrations (separate from observed)."""
        if policy_group == "protected":
            return 0
        local_ref = reference_utc.astimezone(self.tz).date()
        count = 0
        for offset in range(1, days_back + 1):
            d = local_ref - timedelta(days=offset)
            if d.weekday() not in workdays or d.isoformat() in self.holiday_dates:
                continue
            jitter = ((offset % 3) - 1) * 0.25
            self.record_day(
                policy_group=policy_group,
                user_key=user_key,
                date_iso=d.isoformat(),
                weekday=d.weekday(),
                start_hour=start_hour + jitter,
                end_hour=end_hour + jitter,
                is_seeded=True,
            )
            count += 1
        return count

    def forecast(
        self,
        *,
        policy_group: PolicyGroup,
        user_key: str,
        now_utc: datetime,
        approved_schedule: dict[str, Any] | None = None,
    ) -> ScheduleForecast:
        """Forecast whether current local time is safely past expected end-of-work + buffer & idle horizon."""
        if policy_group == "protected":
            return ScheduleForecast(
                eligible_for_learning=False,
                confidence_band="insufficient",
                comparable_days=0,
                predicted_start_hour=None,
                predicted_end_hour=None,
                end_buffer_min=self.end_buffer_min,
                after_expected_workday=False,
                inside_evening_window=False,
                is_weekend_or_holiday=False,
                source="disabled_protected",
                reason_code="LEARNING_DISABLED_PROTECTED",
                reason_he="למידת שעות עבודה מושבתת לחלוטין עבור עמדות מוגנות.",
                expected_idle_horizon_hours=None,
                observed_days_count=0,
                synthetic_days_count=0,
            )

        local_dt = now_utc.astimezone(self.tz)
        local_date_iso = local_dt.date().isoformat()
        local_hour = local_dt.hour + local_dt.minute / 60.0
        weekday = local_dt.weekday()
        is_holiday = local_date_iso in self.holiday_dates
        is_weekend = weekday in self.weekend_weekdays
        in_evening = is_in_evening_window(local_hour, self.evening_window_start, self.evening_window_end)

        cutoff_date = local_dt.date() - timedelta(days=self.history_days)
        all_recs = self._records
        obs_cnt = sum(1 for r in self._observed_records if r.user_key == user_key)
        syn_cnt = sum(1 for r in self._seeded_records if r.user_key == user_key)

        comparable = [
            r
            for r in all_recs
            if r.user_key == user_key
            and r.weekday == weekday
            and r.date_iso not in self.holiday_dates
            and datetime.fromisoformat(r.date_iso).date() >= cutoff_date
        ]
        prev_day = local_dt.date() - timedelta(days=1)
        overnight_prev = [
            r
            for r in all_recs
            if r.user_key == user_key
            and r.weekday == prev_day.weekday()
            and r.end_hour > 24.0
            and datetime.fromisoformat(r.date_iso).date() >= cutoff_date
        ]
        if overnight_prev and local_hour < 12.0:
            comparable = overnight_prev
            effective_hour = local_hour + 24.0
        else:
            effective_hour = local_hour

        if len(comparable) < self.min_comparable_days:
            if approved_schedule and "end_hour" in approved_schedule:
                app_start = float(approved_schedule.get("start_hour", 8.5))
                app_end = float(approved_schedule["end_hour"])
                if app_end <= app_start:
                    app_end += 24.0
                after_end = (is_weekend or is_holiday) or (effective_hour >= app_end + (self.end_buffer_min / 60.0))
                horizon = round(max(0.0, (24.0 + app_start) - effective_hour), 2) if after_end else 0.0
                return ScheduleForecast(
                    eligible_for_learning=True,
                    confidence_band="medium",
                    comparable_days=len(comparable),
                    predicted_start_hour=app_start,
                    predicted_end_hour=app_end,
                    end_buffer_min=self.end_buffer_min,
                    after_expected_workday=after_end,
                    inside_evening_window=in_evening or is_weekend or is_holiday,
                    is_weekend_or_holiday=is_weekend or is_holiday,
                    source="approved_schedule",
                    reason_code="APPROVED_SCHEDULE_APPLIED",
                    reason_he="היסטוריה חלקית — מופעל לוח זמנים ארגוני מאושר.",
                    expected_idle_horizon_hours=horizon,
                    observed_days_count=obs_cnt,
                    synthetic_days_count=syn_cnt,
                )
            return ScheduleForecast(
                eligible_for_learning=True,
                confidence_band="insufficient",
                comparable_days=len(comparable),
                predicted_start_hour=None,
                predicted_end_hour=None,
                end_buffer_min=self.end_buffer_min,
                after_expected_workday=False,
                inside_evening_window=in_evening,
                is_weekend_or_holiday=is_weekend or is_holiday,
                source="observation_only",
                reason_code="INSUFFICIENT_SCHEDULE_HISTORY",
                reason_he=f"מצב תצפית בלבד: נצברו {len(comparable)}/{self.min_comparable_days} ימים ברי השוואה.",
                expected_idle_horizon_hours=None,
                observed_days_count=obs_cnt,
                synthetic_days_count=syn_cnt,
            )

        starts = sorted(r.start_hour for r in comparable)
        ends = sorted(r.end_hour for r in comparable)
        p50_start = round(statistics.median(starts), 2)
        p75_end = round(_percentile(ends, 0.75), 2)
        iqr_end = _percentile(ends, 0.75) - _percentile(ends, 0.25)

        confidence: ConfidenceBand
        if iqr_end > 3.5:
            confidence = "insufficient"
        elif iqr_end > 2.0 or len(comparable) < 4:
            confidence = "low"
        elif len(comparable) < 6 or iqr_end > 1.0:
            confidence = "medium"
        else:
            confidence = "high"

        if confidence == "insufficient":
            return ScheduleForecast(
                eligible_for_learning=True,
                confidence_band="insufficient",
                comparable_days=len(comparable),
                predicted_start_hour=p50_start,
                predicted_end_hour=p75_end,
                end_buffer_min=self.end_buffer_min,
                after_expected_workday=False,
                inside_evening_window=in_evening,
                is_weekend_or_holiday=is_weekend or is_holiday,
                source="observation_only",
                reason_code="IRREGULAR_SCHEDULE_VARIANCE",
                reason_he="שונות גבוהה בשעות העבודה (משמרות לא סדירות) — מצב תצפית בלבד ללא פעולה אוטומטית.",
                expected_idle_horizon_hours=None,
                observed_days_count=obs_cnt,
                synthetic_days_count=syn_cnt,
            )

        end_with_buffer = p75_end + (self.end_buffer_min / 60.0)
        if p75_end <= 24.0 and local_hour < max(0.0, p50_start - 1.0):
            after_end = True
            horizon_hrs = round(max(0.5, p50_start - local_hour), 2)
        else:
            after_end = (is_weekend or is_holiday) or (effective_hour >= end_with_buffer)
            if is_weekend or is_holiday:
                horizon_hrs = 24.0
            elif after_end:
                horizon_hrs = round(max(0.5, (24.0 + p50_start) - effective_hour), 2)
            else:
                horizon_hrs = 0.0

        return ScheduleForecast(
            eligible_for_learning=True,
            confidence_band=confidence,
            comparable_days=len(comparable),
            predicted_start_hour=p50_start,
            predicted_end_hour=p75_end,
            end_buffer_min=self.end_buffer_min,
            after_expected_workday=after_end,
            inside_evening_window=in_evening or is_weekend or is_holiday,
            is_weekend_or_holiday=is_weekend or is_holiday,
            source="learned",
            reason_code="AFTER_LEARNED_WORKDAY" if after_end else "WITHIN_LEARNED_WORKDAY",
            reason_he=(
                f"לאחר שעת הסיום הצפויה ({p75_end % 24:04.1f} + {self.end_buffer_min} דק׳ מרווח, רמת ביטחון: {confidence})."
                if after_end
                else f"בתוך חלון העבודה הצפוי (עד {p75_end % 24:04.1f} + {self.end_buffer_min} דק׳ מרווח)."
            ),
            expected_idle_horizon_hours=horizon_hrs,
            observed_days_count=obs_cnt,
            synthetic_days_count=syn_cnt,
        )
