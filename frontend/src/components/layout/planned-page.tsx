import { Construction } from 'lucide-react';
import type { ReactNode } from 'react';

import { Badge, Card, Skeleton } from '@/components/ui';

import { Page, PageHeader } from './page-header';

export type SkeletonLayout =
  | 'screening'
  | 'report'
  | 'table'
  | 'cards'
  | 'monitor'
  | 'compare'
  | 'studio'
  | 'validation'
  | 'settings';

/**
 * Route skeleton for a page that a later prompt builds. Shows the intended layout as skeleton
 * blocks so navigation, breadcrumbs and the shell can be exercised end to end.
 */
export function PlannedPage({
  title,
  description,
  prompt,
  layout,
  eyebrow,
  children,
}: {
  title: ReactNode;
  description: ReactNode;
  prompt: string;
  layout: SkeletonLayout;
  eyebrow?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <Page wide={layout === 'screening'}>
      <PageHeader
        eyebrow={eyebrow}
        title={title}
        description={description}
        actions={
          <Badge tone="outline">
            <Construction aria-hidden /> Arrives in {prompt}
          </Badge>
        }
      />
      {children}
      <div
        className="mt-8"
        aria-label={`${typeof title === 'string' ? title : 'Page'} layout preview`}
        role="presentation"
      >
        <LayoutSkeleton layout={layout} />
      </div>
    </Page>
  );
}

function LayoutSkeleton({ layout }: { layout: SkeletonLayout }) {
  switch (layout) {
    case 'screening':
      return (
        <div className="grid grid-cols-[1fr_340px] gap-4">
          <Skeleton className="aspect-video w-full rounded-2xl" />
          <div className="space-y-3">
            <Skeleton className="h-40" />
            <Skeleton className="h-48" />
            <Skeleton className="h-24" />
          </div>
          <Card className="col-span-2 space-y-2 p-4">
            {[0, 1, 2, 3, 4, 5].map((i) => (
              <div key={i} className="flex items-center gap-3">
                <Skeleton className="h-4 w-24" />
                <Skeleton className="h-6 flex-1" style={{ opacity: 1 - i * 0.1 }} />
              </div>
            ))}
          </Card>
        </div>
      );
    case 'report':
      return (
        <div className="space-y-4">
          <div className="flex gap-6">
            <Skeleton className="h-72 w-48 rounded-2xl" />
            <div className="flex-1 space-y-3">
              <Skeleton className="h-8 w-1/2" />
              <Skeleton className="h-4 w-1/3" />
              <Skeleton className="mt-6 h-40" />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-4">
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-36" />
            ))}
          </div>
        </div>
      );
    case 'table':
      return (
        <Card className="space-y-3 p-4">
          <Skeleton className="h-8 w-1/3" />
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="h-10" />
          ))}
        </Card>
      );
    case 'cards':
      return (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-4">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="h-56 rounded-2xl" />
          ))}
        </div>
      );
    case 'monitor':
      return (
        <div className="grid grid-cols-[1fr_360px] gap-4">
          <Card className="p-6">
            <div className="flex flex-wrap items-center gap-3">
              {Array.from({ length: 8 }, (_, i) => (
                <Skeleton key={i} className="h-16 w-36" />
              ))}
            </div>
          </Card>
          <Skeleton className="h-80" />
        </div>
      );
    case 'compare':
      return (
        <div className="space-y-4">
          <div className="flex gap-3">
            <Skeleton className="h-10 w-56" />
            <Skeleton className="h-10 w-56" />
          </div>
          <Skeleton className="h-72" />
          <Skeleton className="h-48" />
        </div>
      );
    case 'studio':
      return (
        <div className="grid grid-cols-2 gap-4">
          <Skeleton className="h-64 rounded-2xl" />
          <Skeleton className="h-64 rounded-2xl" />
          <Skeleton className="col-span-2 h-40" />
        </div>
      );
    case 'validation':
      return (
        <div className="grid grid-cols-[2fr_1fr] gap-4">
          <Skeleton className="h-80" />
          <div className="space-y-3">
            <Skeleton className="h-24" />
            <Skeleton className="h-24" />
            <Skeleton className="h-24" />
          </div>
        </div>
      );
    case 'settings':
      return (
        <div className="max-w-2xl space-y-3">
          {Array.from({ length: 5 }, (_, i) => (
            <Skeleton key={i} className="h-16" />
          ))}
        </div>
      );
  }
}
