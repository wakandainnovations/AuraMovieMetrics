import { CircleHelp, Hourglass, Layers, Minus } from 'lucide-react';

import { Badge } from '@/components/ui';
import type { FreshnessStatus } from '@/lib/api';

/* Status is always an icon and a word, never colour alone. */
const STATUS = {
  overdue: { label: 'Overdue', tone: 'ok', Icon: Hourglass },
  saturated: { label: 'Saturated', tone: 'warn', Icon: Layers },
  neutral: { label: 'Neutral', tone: 'neutral', Icon: Minus },
  unproven: { label: 'Unproven', tone: 'outline', Icon: CircleHelp },
} as const;

export function FreshnessBadge({ status }: { status: FreshnessStatus }) {
  const { label, tone, Icon } = STATUS[status];
  return (
    <Badge size="sm" tone={tone}>
      <Icon aria-hidden /> {label}
    </Badge>
  );
}
