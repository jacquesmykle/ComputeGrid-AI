import React from "react";

export const SkeletonBar: React.FC<{ className?: string }> = ({ className = "" }) => (
  <div
    className={`animate-pulse rounded-[6px] bg-[var(--track)] ${className}`}
    aria-hidden="true"
  />
);

export const DashboardSkeleton: React.FC = () => (
  <div aria-label="טוען נתוני אשכול" className="pb-10">
    {/* Page Heading Skeleton */}
    <div className="cg-title-row">
      <div className="space-y-2.5">
        <SkeletonBar className="h-9 w-52" />
        <SkeletonBar className="h-4 w-44" />
      </div>
      <SkeletonBar className="h-10 w-36 rounded-[8px]" />
    </div>

    {/* Top Asymmetric Split Skeleton */}
    <div className="cg-split">
      <div className="cg-panel cg-figure-panel min-h-[348px] justify-between">
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <SkeletonBar className="h-5 w-32" />
            <SkeletonBar className="h-4 w-44" />
          </div>
          <SkeletonBar className="h-11 w-40" />
        </div>
        <SkeletonBar className="mt-6 h-[196px] w-full rounded-[10px]" />
      </div>

      <div className="cg-panel cg-capacity min-h-[348px] justify-between">
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <SkeletonBar className="h-5 w-28" />
            <SkeletonBar className="h-4 w-24" />
          </div>
          <SkeletonBar className="h-10 w-32" />
          <div className="grid grid-cols-10 gap-[5px]">
            {Array.from({ length: 10 }).map((_, i) => (
              <SkeletonBar key={i} className="h-[13px] w-full rounded-[3px]" />
            ))}
          </div>
          <div className="space-y-3 pt-2">
            <SkeletonBar className="h-5 w-full" />
            <SkeletonBar className="h-5 w-full" />
            <SkeletonBar className="h-5 w-full" />
          </div>
        </div>
        <div className="flex justify-between border-t border-[var(--rule)] pt-4">
          <SkeletonBar className="h-5 w-28" />
          <SkeletonBar className="h-5 w-24" />
        </div>
      </div>
    </div>

    {/* Bottom Asymmetric Split Skeleton */}
    <div className="cg-split cg-gap-top">
      <div className="cg-panel overflow-hidden">
        <div className="cg-panel-head">
          <SkeletonBar className="h-5 w-32" />
          <SkeletonBar className="h-4 w-24" />
        </div>
        <div className="space-y-2 border-t border-[var(--rule)] p-5">
          {[0, 1, 2, 3].map((i) => (
            <SkeletonBar key={i} className="h-10 w-full" />
          ))}
        </div>
      </div>
      <div className="cg-panel">
        <div className="cg-panel-head">
          <SkeletonBar className="h-5 w-32" />
          <SkeletonBar className="h-4 w-24" />
        </div>
        <div className="space-y-4 px-[26px] pb-5">
          {[0, 1, 2].map((i) => (
            <SkeletonBar key={i} className="h-14 w-full" />
          ))}
        </div>
      </div>
    </div>
  </div>
);
