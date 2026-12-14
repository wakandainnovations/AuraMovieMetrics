import {
  Activity,
  CloudRain,
  Crown,
  Flame,
  Frown,
  Ghost,
  Heart,
  Hourglass,
  Smile,
  Sparkles,
  Waves,
  Zap,
  type LucideIcon,
  type LucideProps,
} from 'lucide-react';

import type { EmotionFamilyId } from '@/design/emotions';

/** Secondary encoding: every emotion color is paired with this icon + its label. */
export const EMOTION_ICONS: Record<EmotionFamilyId, LucideIcon> = {
  joy: Smile,
  love: Heart,
  sadness: CloudRain,
  fear: Ghost,
  anger: Flame,
  surprise: Zap,
  disgust: Frown,
  heroism: Crown,
  tension: Activity,
  calm: Waves,
  devotion: Sparkles,
  boredom: Hourglass,
};

export function EmotionIcon({ family, ...props }: { family: EmotionFamilyId } & LucideProps) {
  const Icon = EMOTION_ICONS[family];
  return <Icon aria-hidden {...props} />;
}
