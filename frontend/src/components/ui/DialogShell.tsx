import React, { useEffect, useId, useRef } from "react";
import { X } from "lucide-react";

interface DialogShellProps {
  open: boolean;
  onClose: () => void;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  variant?: "modal" | "drawer";
  size?: "md" | "lg";
  headerActions?: React.ReactNode;
  id?: string;
  children: React.ReactNode;
}

/**
 * Accessible reference-styled modal & RTL drawer shell:
 * - Default modal matches ComputeGrid-Reference.html (max-width: 570px, 17px radius, sticky header)
 * - Escape key dismissal, backdrop click dismissal, focus capture and restoration
 */
export const DialogShell: React.FC<DialogShellProps> = ({
  open,
  onClose,
  title,
  subtitle,
  variant = "modal",
  size = "md",
  headerActions,
  id,
  children,
}) => {
  const titleId = useId();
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
  const widthClass = size === "lg" ? "max-w-[860px]" : "max-w-[570px]";
  const drawerWidthClass = size === "lg" ? "max-w-[600px]" : "max-w-[500px]";

  return (
    <div
      className={`fixed inset-0 z-50 flex ${
        isDrawer ? "justify-end" : "items-center justify-center p-4"
      }`}
      style={{ backgroundColor: "rgba(8, 23, 46, 0.35)" }}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        id={id}
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={
          isDrawer
            ? `animate-cg-fade flex h-full w-full ${drawerWidthClass} flex-col border-s border-[var(--line)] bg-[var(--paper)] text-[var(--ink)] shadow-dialog outline-none`
            : `animate-cg-fade flex max-h-[88dvh] w-full ${widthClass} flex-col overflow-hidden rounded-[17px] border border-[var(--line)] bg-[var(--paper)] text-[var(--ink)] shadow-dialog outline-none`
        }
      >
        <div className="sticky top-0 z-10 flex items-center justify-between gap-4 border-b border-[var(--line)] bg-[var(--paper)] px-[23px] py-[18px]">
          <div className="min-w-0">
            <h2 id={titleId} className="cg-h2 truncate">
              {title}
            </h2>
            {subtitle && <div className="mt-0.5 text-[13px] text-[var(--muted)]">{subtitle}</div>}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {headerActions}
            <button type="button" onClick={onClose} aria-label="סגירה" className="cg-round">
              <X className="h-[18px] w-[18px]" aria-hidden="true" />
            </button>
          </div>
        </div>
        <div className="flex-1 overflow-y-auto">{children}</div>
      </div>
    </div>
  );
};
