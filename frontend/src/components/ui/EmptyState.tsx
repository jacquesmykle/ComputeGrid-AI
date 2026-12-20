import React from "react";

interface EmptyStateProps {
  icon: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}

export const EmptyState: React.FC<EmptyStateProps> = ({ icon, title, description, action }) => (
  <div className="flex flex-col items-center justify-center rounded-[10px] border border-dashed border-[var(--border-default)] bg-surface/50 px-6 py-10 text-center">
    <div className="flex h-10 w-10 items-center justify-center rounded-[8px] border border-[var(--border-subtle)] bg-elevated text-ink-muted">
      {icon}
    </div>
    <h3 className="mt-3 text-sm font-semibold text-ink-primary">{title}</h3>
    <p className="mt-1 max-w-md text-xs leading-relaxed text-ink-secondary">{description}</p>
    {action && <div className="mt-4">{action}</div>}
  </div>
);
