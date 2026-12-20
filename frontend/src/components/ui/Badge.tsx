import React from "react";
import { STATUS_META, type NodeStatus } from "../../types";

type Tone = "neutral" | "info" | "success" | "warning" | "danger" | "muted";

const TONE_STYLES: Record<Tone, string> = {
  neutral: "bg-subtle text-ink-secondary border-[var(--border-default)]",
  info: "bg-[var(--status-processing-bg)] text-[#93C5FD] border-[var(--status-processing-border)]",
  success: "bg-[var(--status-available-bg)] text-[#6EE7B7] border-[var(--status-available-border)]",
  warning: "bg-[var(--status-user-bg)] text-[#FCD34D] border-[var(--status-user-border)]",
  danger: "bg-[var(--status-offline-bg)] text-[#FCA5A5] border-[var(--status-offline-border)]",
  muted: "bg-[var(--status-sleep-bg)] text-[#CBD5E1] border-[var(--status-sleep-border)]",
};

interface BadgeProps {
  tone?: Tone;
  dotColor?: string;
  pulse?: boolean;
  className?: string;
  children: React.ReactNode;
}

export const Badge: React.FC<BadgeProps> = ({
  tone = "neutral",
  dotColor,
  pulse = false,
  className = "",
  children,
}) => (
  <span
    className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[6px] border px-2 py-0.5 text-[11px] font-medium leading-4 ${TONE_STYLES[tone]} ${className}`.trim()}
  >
    {dotColor && (
      <span
        className={`h-1.5 w-1.5 shrink-0 rounded-full ${pulse ? "animate-pulse" : ""}`}
        style={{ backgroundColor: dotColor }}
        aria-hidden="true"
      />
    )}
    <span className="min-w-0 truncate">{children}</span>
  </span>
);

interface StatusBadgeProps {
  status: NodeStatus;
  simulatedSleep?: boolean;
  compact?: boolean;
}

const STATUS_TO_TONE: Record<NodeStatus, Tone> = {
  processing: "info",
  available: "success",
  user_active: "warning",
  sleep: "muted",
  offline: "danger",
  error: "danger",
};

export const StatusBadge: React.FC<StatusBadgeProps> = ({
  status,
  simulatedSleep = true,
  compact = false,
}) => {
  const meta = STATUS_META[status] || STATUS_META.available;
  const label =
    status === "sleep"
      ? compact
        ? "שינה [סימולציה]"
        : simulatedSleep
        ? "מצב שינה [סימולציה]"
        : "מצב שינה"
      : meta.labelHe;

  return (
    <Badge
      tone={STATUS_TO_TONE[status] || "neutral"}
      dotColor={meta.hex}
      pulse={status === "processing"}
    >
      {label}
    </Badge>
  );
};
