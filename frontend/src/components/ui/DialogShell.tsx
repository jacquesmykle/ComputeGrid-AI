import React, { useEffect, useRef } from "react";
import { X } from "lucide-react";

interface DialogShellProps {
  open: boolean;
  onClose: () => void;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  variant?: "modal" | "drawer";
  headerActions?: React.ReactNode;
  id?: string;
  children: React.ReactNode;
}

/**
 * Accessible dialog & RTL slide-over drawer primitive:
 * - role="dialog", aria-modal="true"
 * - Escape key dismissal + backdrop click dismissal
 * - Captures initial focus and restores focus to triggering control on close
 */
export const DialogShell: React.FC<DialogShellProps> = ({
  open,
  onClose,
  title,
  subtitle,
  variant = "modal",
  headerActions,
  id,
  children,
}) => {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    previousFocusRef.current = document.activeElement as HTMLElement | null;

    const timer = window.setTimeout(() => {
      panelRef.current?.focus();
    }, 10);

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);

    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("keydown", handleKeyDown);
      previousFocusRef.current?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  const isDrawer = variant === "drawer";

  return (
    <div
      className={`fixed inset-0 z-50 flex ${
        isDrawer ? "justify-end" : "items-center justify-center p-4 sm:p-6"
      } bg-black/70 backdrop-blur-[2px]`}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        id={id}
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        tabIndex={-1}
        className={
          isDrawer
            ? "animate-cg-drawer flex h-full w-full max-w-[460px] flex-col border-s border-[var(--border-default)] bg-surface shadow-dialog outline-none"
            : "animate-cg-fade flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-[12px] border border-[var(--border-default)] bg-surface shadow-dialog outline-none"
        }
      >
        <div className="flex items-start justify-between gap-3 border-b border-[var(--border-subtle)] px-5 py-4">
          <div className="min-w-0">
            <div className="text-[15px] font-semibold leading-snug text-ink-primary">{title}</div>
            {subtitle && <div className="mt-0.5 text-xs text-ink-secondary">{subtitle}</div>}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {headerActions}
            <button
              type="button"
              onClick={onClose}
              aria-label="סגור חלון"
              className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-[7px] text-ink-secondary transition-colors hover:bg-elevated hover:text-ink-primary"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>
        <div className="flex-1 overflow-y-auto">{children}</div>
      </div>
    </div>
  );
};
