import React from "react";

export const SkeletonBar: React.FC<{ className?: string }> = ({ className = "" }) => (
  <div className={`animate-pulse rounded bg-subtle ${className}`} aria-hidden="true" />
);

export const DashboardSkeleton: React.FC = () => (
  <div className="space-y-5" aria-label="טוען נתוני מערכת">
    {/* Metric Strip Skeleton */}
    <div className="panel grid grid-cols-1 divide-y divide-[var(--border-subtle)] sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x lg:divide-x-reverse">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="space-y-3 p-4">
          <SkeletonBar className="h-3 w-28" />
          <SkeletonBar className="h-7 w-24" />
          <SkeletonBar className="h-3 w-40" />
        </div>
      ))}
    </div>

    {/* Goal Composer Skeleton */}
    <div className="panel space-y-3 p-5">
      <div className="flex justify-between">
        <SkeletonBar className="h-4 w-48" />
        <SkeletonBar className="h-7 w-36" />
      </div>
      <SkeletonBar className="h-16 w-full" />
      <div className="flex justify-between">
        <SkeletonBar className="h-7 w-40" />
        <SkeletonBar className="h-9 w-36" />
      </div>
    </div>

    {/* Split Panel Skeleton */}
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      <div className="panel grid grid-cols-2 gap-2.5 p-4 sm:grid-cols-5 lg:col-span-7">
        {Array.from({ length: 10 }).map((_, i) => (
          <SkeletonBar key={i} className="h-20 w-full rounded-[8px]" />
        ))}
      </div>
      <div className="panel space-y-2.5 p-4 lg:col-span-5">
        {Array.from({ length: 4 }).map((_, i) => (
          <SkeletonBar key={i} className="h-14 w-full rounded-[8px]" />
        ))}
      </div>
    </div>
  </div>
);
