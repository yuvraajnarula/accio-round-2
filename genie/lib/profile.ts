// Mirrors profile_context() in evals/run.py so Genie and the eval harness give the model the same
// saved-profile summary. It is prepended to the first user message (not the system prompt) so the
// canonical system prompt + tool schemas stay byte-identical across requests and Groq's automatic
// prompt cache keeps covering them.
import type { Profile } from './types';

export const PROFILE_CONTEXT_PREFIX = 'Saved profile (server-enforced; do not ask the user to repeat it): ';

export function profileContext(profile: Profile): string {
  const allergens = (profile.allergens ?? []).map(String).filter(Boolean);
  const parts = [
    `diet=${profile.diet || 'unknown'}`,
    `allergens=${allergens.length > 0 ? allergens.join(', ') : 'none'}`,
    `city=${profile.city || 'unknown'}`,
  ];
  if (profile.budget !== undefined && profile.budget !== null) {
    parts.push(`default item-total budget=₹${profile.budget}`);
  }
  if (profile.address) parts.push(`deliver to: ${profile.address}`);
  return `${PROFILE_CONTEXT_PREFIX}${parts.join('; ')}.`;
}
