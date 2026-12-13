import type { SessionUser } from '@/types';

// Navigation consumes the server policy; each API request checks it again.
export function canUseTraining(user?: SessionUser): boolean {
  return user?.training_actions?.includes('view') === true;
}
