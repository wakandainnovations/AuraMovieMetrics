import {
  CircleAlert,
  CircleCheck,
  CircleDashed,
  Clock,
  LoaderCircle,
  type LucideIcon,
} from 'lucide-react';

import type { BadgeProps } from '@/components/ui';
import type { MovieStatus } from '@/lib/api';

export const STATUS_META: Record<
  MovieStatus,
  { label: string; icon: LucideIcon; tone: NonNullable<BadgeProps['tone']> }
> = {
  new: { label: 'Not analyzed', icon: CircleDashed, tone: 'neutral' },
  queued: { label: 'Queued', icon: Clock, tone: 'info' },
  analyzing: { label: 'Analyzing', icon: LoaderCircle, tone: 'accent' },
  analyzed: { label: 'Analyzed', icon: CircleCheck, tone: 'ok' },
  failed: { label: 'Failed', icon: CircleAlert, tone: 'bad' },
};
