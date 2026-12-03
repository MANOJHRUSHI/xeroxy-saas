import type { AdminPlanUpdateRequest } from '../types/admin'

export function validateAdminReason(reason: string): string | null {
  const cleaned = reason.trim()
  if (cleaned.length < 3) {
    return 'Reason must be at least 3 characters.'
  }
  if (cleaned.length > 500) {
    return 'Reason must be 500 characters or fewer.'
  }
  return null
}

export function validateExtendDays(rawDays: string): { error: string | null; days: number | null } {
  const parsed = Number(rawDays.trim())
  if (!rawDays.trim() || !Number.isInteger(parsed) || parsed < 1 || parsed > 3650) {
    return { error: 'Days must be a whole number between 1 and 3650.', days: null }
  }
  return { error: null, days: parsed }
}

export interface AdminPlanFormValues {
  name: string
  priceInr: string
  billingPeriodDays: string
  maxDevices: string
  maxJobsPerMonth: string
  isActive: boolean
}

export type AdminPlanFieldErrors = Partial<Record<keyof AdminPlanFormValues, string>>

export function validateAdminPlanForm(values: AdminPlanFormValues): {
  errors: AdminPlanFieldErrors
  payload: AdminPlanUpdateRequest | null
} {
  const errors: AdminPlanFieldErrors = {}

  const cleanName = values.name.trim()
  if (cleanName.length < 2 || cleanName.length > 64) {
    errors.name = 'Plan name must be between 2 and 64 characters.'
  }

  const priceNum = Number(values.priceInr.trim())
  if (!values.priceInr.trim() || !Number.isFinite(priceNum) || priceNum < 0) {
    errors.priceInr = 'Price must be 0 or higher.'
  }

  const daysNum = Number(values.billingPeriodDays.trim())
  if (
    !values.billingPeriodDays.trim() ||
    !Number.isInteger(daysNum) ||
    daysNum < 1 ||
    daysNum > 3650
  ) {
    errors.billingPeriodDays = 'Billing days must be a whole number between 1 and 3650.'
  }

  const devicesNum = Number(values.maxDevices.trim())
  if (!values.maxDevices.trim() || !Number.isInteger(devicesNum) || devicesNum < 1 || devicesNum > 1000) {
    errors.maxDevices = 'Max devices must be a whole number between 1 and 1000.'
  }

  let maxJobs: number | null = null
  if (values.maxJobsPerMonth.trim()) {
    const jobsNum = Number(values.maxJobsPerMonth.trim())
    if (!Number.isInteger(jobsNum) || jobsNum < 1) {
      errors.maxJobsPerMonth = 'Max monthly jobs must be a positive whole number or blank for unlimited.'
    } else {
      maxJobs = jobsNum
    }
  }

  if (Object.keys(errors).length > 0) {
    return { errors, payload: null }
  }

  return {
    errors: {},
    payload: {
      name: cleanName,
      price_paise: Math.round(priceNum * 100),
      billing_period_days: daysNum,
      max_devices: devicesNum,
      max_jobs_per_month: maxJobs,
      is_active: values.isActive,
    },
  }
}
