import type { PricingUpdateRequest } from '../types/owner'

export interface PricingFormValues {
  bw_per_page: string
  color_per_page: string
  single_sided_fee: string
  double_sided_fee: string
  a4_surcharge_per_page: string
  a3_surcharge_per_page: string
  copy_handling_fee: string
  minimum_order_amount: string
}

export interface PricingRule {
  field: keyof PricingFormValues
  label: string
  min: number
  max: number
}

export const PRICING_RULES: PricingRule[] = [
  { field: 'bw_per_page', label: 'B/W per page', min: 0.1, max: 500 },
  { field: 'color_per_page', label: 'Color per page', min: 0.1, max: 1000 },
  { field: 'single_sided_fee', label: 'Single-sided fee', min: 0, max: 200 },
  { field: 'double_sided_fee', label: 'Double-sided fee', min: 0, max: 200 },
  { field: 'a4_surcharge_per_page', label: 'A4 surcharge per page', min: 0, max: 200 },
  { field: 'a3_surcharge_per_page', label: 'A3 surcharge per page', min: 0, max: 500 },
  { field: 'copy_handling_fee', label: 'Copy handling fee', min: 0, max: 200 },
  { field: 'minimum_order_amount', label: 'Minimum order amount', min: 0, max: 500 },
]

export type PricingFieldErrors = Partial<Record<keyof PricingFormValues, string>>

export function validatePricingValues(values: PricingFormValues): {
  errors: PricingFieldErrors
  payload: PricingUpdateRequest | null
} {
  const errors: PricingFieldErrors = {}
  const payload: PricingUpdateRequest = {}

  for (const rule of PRICING_RULES) {
    const raw = values[rule.field].trim()
    if (!raw) {
      errors[rule.field] = `${rule.label} is required.`
      continue
    }
    const parsed = Number(raw)
    if (!Number.isFinite(parsed)) {
      errors[rule.field] = `${rule.label} must be a valid number.`
      continue
    }
    if (parsed < 0) {
      errors[rule.field] = `${rule.label} cannot be negative.`
      continue
    }
    if (parsed < rule.min || parsed > rule.max) {
      errors[rule.field] = `${rule.label} must be between ${rule.min.toFixed(2)} and ${rule.max.toFixed(2)}.`
      continue
    }
    payload[rule.field] = Number(parsed.toFixed(2))
  }

  return {
    errors,
    payload: Object.keys(errors).length === 0 ? payload : null,
  }
}
