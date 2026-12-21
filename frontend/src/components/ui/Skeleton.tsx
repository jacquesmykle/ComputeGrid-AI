import React from "react";

export const SkeletonBar: React.FC<{ className?: string }> = ({ className = "" }) => (
  <div
    className={`animate-pulse rounded-[6px] bg-[var(--track)] ${className}`}
    aria-hidden="true"
  />
);

export const DashboardSkeleton: React.FC = () => (
  <div aria-label="טוען נתוני אשכול" className="cg-page">
    <div className="cg-page-scroll">
      <div className="cg-wrap space-y-4">
        <div className="cg-panel flex items-center justify-between gap-4 px-5 py-3">
          <SkeletonBar className="h-4 w-72" />
          <SkeletonBar className="h-4 w-64" />
        </div>

        <div className="cg-topo-stage">
          {/* Left: Main Server Skeleton */}
          <div className="cg-topo-col min-h-[460px]">
            <div className="cg-topo-col-head">
              <SkeletonBar className="h-5 w-32" />
              <SkeletonBar className="h-5 w-16 rounded-full" />
            </div>
            <div className="cg-topo-col-body justify-between">
              <div className="space-y-3">
                <SkeletonBar className="h-16 w-full rounded-[10px]" />
                <SkeletonBar className="h-16 w-full rounded-[10px]" />
                <SkeletonBar className="h-20 w-full rounded-[10px]" />
              </div>
              <SkeletonBar className="h-10 w-full rounded-[8px]" />
            </div>
          </div>

          {/* Middle: Two Sites Skeleton */}
          <div className="cg-topo-sites-outer min-h-[460px]">
            <div className="cg-topo-sites-legend">
              <div className="flex flex-wrap gap-2">
                {[0, 1, 2, 3, 4, 5].map((i) => (
                  <SkeletonBar key={i} className="h-6 w-24 rounded-full" />
                ))}
              </div>
            </div>
            <div className="cg-topo-sites-grid">
              {[0, 1].map((sIdx) => (
                <div key={sIdx} className="cg-topo-site">
                  <div className="cg-topo-site-head">
                    <SkeletonBar className="h-5 w-28" />
                    <SkeletonBar className="h-5 w-20 rounded-full" />
                  </div>
                  <div className="cg-topo-machines">
                    {Array.from({ length: 10 }).map((_, mIdx) => (
                      <SkeletonBar key={mIdx} className="h-[68px] w-full rounded-[10px]" />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Right: DC Servers Skeleton */}
          <div className="cg-topo-col min-h-[460px]">
            <div className="cg-topo-col-head">
              <SkeletonBar className="h-5 w-28" />
              <SkeletonBar className="h-5 w-14 rounded-full" />
            </div>
            <div className="cg-topo-col-body">
              <SkeletonBar className="h-16 w-full rounded-[10px]" />
              {[0, 1, 2, 3, 4, 5].map((i) => (
                <SkeletonBar key={i} className="h-14 w-full rounded-[10px]" />
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
);
