import React from "react";
import { Loader2 } from "lucide-react";

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "subtle";
type ButtonSize = "xs" | "sm" | "md";

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  icon?: React.ReactNode;
}

const VARIANT_STYLES: Record<ButtonVariant, string> = {
  primary:
    "bg-[#3B82F6] text-white border border-transparent hover:bg-[#2563EB] active:bg-[#1D4ED8] shadow-[0_1px_0_rgba(255,255,255,0.12)_inset]",
  secondary:
    "bg-elevated text-ink-primary border border-[var(--border-default)] hover:bg-subtle hover:border-[var(--border-strong)] active:bg-surface",
  subtle:
    "bg-surface text-ink-secondary border border-[var(--border-subtle)] hover:text-ink-primary hover:bg-elevated hover:border-[var(--border-default)]",
  ghost:
    "bg-transparent text-ink-secondary border border-transparent hover:text-ink-primary hover:bg-elevated",
  danger:
    "bg-[rgba(239,68,68,0.12)] text-[#FCA5A5] border border-[rgba(239,68,68,0.34)] hover:bg-[#DC2626] hover:text-white hover:border-[#DC2626]",
};

const SIZE_STYLES: Record<ButtonSize, string> = {
  xs: "h-7 px-2.5 text-xs gap-1.5 rounded-[6px]",
  sm: "h-8 px-3 text-xs gap-1.5 rounded-[7px]",
  md: "h-9 px-4 text-[13px] gap-2 rounded-[8px]",
};

export const Button: React.FC<ButtonProps> = ({
  variant = "secondary",
  size = "sm",
  loading = false,
  icon,
  disabled,
  className = "",
  children,
  type = "button",
  ...rest
}) => {
  return (
    <button
      type={type}
      disabled={disabled || loading}
      className={`inline-flex shrink-0 cursor-pointer items-center justify-center whitespace-nowrap font-medium transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-45 ${VARIANT_STYLES[variant]} ${SIZE_STYLES[size]} ${className}`.trim()}
      {...rest}
    >
      {loading ? (
        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden="true" />
      ) : icon ? (
        <span className="shrink-0" aria-hidden="true">
          {icon}
        </span>
      ) : null}
      {children}
    </button>
  );
};
