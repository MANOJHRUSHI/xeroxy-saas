const FRIENDLY_PLAN_NAMES: Record<string, string> = {
  FREE_TRIAL: 'Free trial',
  BASIC: 'Basic',
  STANDARD: 'Standard',
  PRO: 'Pro',
}

export function formatPlanName(planCode?: string | null, fallbackName?: string | null): string {
  if (!planCode) {
    return fallbackName || 'Unknown plan'
  }
  const normalized = planCode.trim().toUpperCase()
  if (FRIENDLY_PLAN_NAMES[normalized]) {
    return FRIENDLY_PLAN_NAMES[normalized]
  }
  if (fallbackName && fallbackName.trim()) {
    return fallbackName.trim()
  }
  return normalized.charAt(0) + normalized.slice(1).toLowerCase().replace(/_/g, ' ')
}
