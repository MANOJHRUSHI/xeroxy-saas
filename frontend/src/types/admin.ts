import type { SubscriptionStatus } from './owner'

export interface AdminShopResponse {
  id: string
  shop_code: string
  name: string
  email: string
  mobile: string
  is_active: boolean
  suspended_reason: string | null
  message: string | null
  owner_id: string
  device_count: number
  plan_code: string
  subscription_status: SubscriptionStatus
  subscription_ends_at: string | null
  created_at: string
}

export interface AdminSubscriptionResponse {
  id: string
  shop_id: string
  shop_code: string
  shop_name: string
  plan_code: string
  next_plan_code: string | null
  status: SubscriptionStatus
  starts_at: string
  ends_at: string | null
  cancel_at_period_end: boolean
  days_left: number
  in_grace: boolean
  needs_refund: boolean
}

export interface AdminShopActionRequest {
  reason: string
}

export interface AdminExtendSubscriptionRequest {
  days: number
  reason: string
}

export interface AdminPlanUpdateRequest {
  name?: string
  price_paise?: number
  billing_period_days?: number
  max_devices?: number
  max_jobs_per_month?: number | null
  is_active?: boolean
}
