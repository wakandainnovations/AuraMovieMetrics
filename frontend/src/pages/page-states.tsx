import { Link, useRouter, type ErrorComponentProps } from '@tanstack/react-router';
import { TriangleAlert } from 'lucide-react';

import { Page } from '@/components/layout/page-header';
import { Button, EmptyState, Skeleton } from '@/components/ui';

/** A page that broke while drawing. The shell stays, so the rest of the app is one click away. */
export function PageError({ error, reset }: ErrorComponentProps) {
  const router = useRouter();
  const message = error instanceof Error ? error.message : String(error);
  // A page chunk that no longer exists: the app was updated while this tab was open.
  const stale = /dynamically imported module|Importing a module script|Loading chunk/i.test(
    message,
  );
  return (
    <Page>
      <EmptyState
        className="mt-8"
        icon={<TriangleAlert />}
        title={stale ? 'The app was updated' : 'This page could not be shown'}
        description={
          stale ? 'Reload to get the new version.' : `Nothing was lost. Details: ${message}`
        }
        action={
          <div className="flex flex-wrap justify-center gap-3">
            <Button
              variant="primary"
              onClick={() => {
                if (stale) window.location.reload();
                else {
                  reset();
                  void router.invalidate();
                }
              }}
            >
              {stale ? 'Reload' : 'Try again'}
            </Button>
            <Button asChild>
              <Link to="/library">Go to the Library</Link>
            </Button>
          </div>
        }
      />
    </Page>
  );
}

export function PagePending() {
  return (
    <Page>
      <div role="status" aria-label="Loading page" className="space-y-4">
        <Skeleton className="h-9 w-64" />
        <Skeleton className="h-5 w-96 max-w-full" />
        <Skeleton className="mt-8 h-72" />
      </div>
    </Page>
  );
}
