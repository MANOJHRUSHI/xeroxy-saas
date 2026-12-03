import type {
  JobStatus,
  PaymentStatus,
  PrintJobResponse,
  PublicPricingResponse,
  RefundStatus,
} from './customer'

export type DeviceStatus = 'ONLINE' | 'OFFLINE'

export type SubscriptionStatus =
  | 'TRIAL'
  | 'ACTIVE'
  | 'GRACE'
  | 'PAST_DUE'
  | 'EXPIRED'
  | 'SUSPENDED'
  | 'CANCELLED'

export type SubscriptionPaymentStatus = 'CREATED' | 'PAID' | 'FAILED' | 'CANCELLED'

export type OwnerPricingResponse = PublicPricingResponse

export interface PricingUpdateRequest {
  bw_per_page?: number
  color_per_page?: number
  single_sided_fee?: number
  double_sided_fee?: number
  a4_surcharge_per_page?: number
  a3_surcharge_per_page?: number
  copy_handling_fee?: number
  minimum_order_amount?: number
}

export interface ShopDetailResponse {
  id: string
  shop_code: string
  name: string
  mobile: string
  email: string
  address: string
  is_active: boolean
  supports_a3: boolean
  supports_color: boolean
  supports_duplex: boolean
  allow_cash: boolean
  qr_target_url: string | null
  pricing: OwnerPricingResponse | null
  created_at: string
}

export interface ShopUpdateRequest {
  name?: string
  mobile?: string
  address?: string
  supports_a3?: boolean
  supports_color?: boolean
  supports_duplex?: boolean
  allow_cash?: boolean
}

export interface QRResponse {
  id: string
  shop_id: string
  target_url: string
  image_path: string
}

export interface StaffResponse {
  staff_id: string
  user_id: string
  full_name: string
  email: string
  mobile: string | null
  is_active: boolean
  created_at: string
}

export interface StaffCreateRequest {
  full_name: string
  email: string
  mobile: string
  password: string
}

export interface OwnerPaymentResponse {
  payment_id: string
  order_id: string
  print_job_id: string | null
  amount: string | number
  amount_paise: number
  currency: string
  payment_status: PaymentStatus
  payment_method: string
  provider: string
  provider_order_id: string | null
  refund_id: string | null
  refund_status: RefundStatus | null
  refund_error_message: string | null
  created_at: string
}

export interface RefundResponse {
  id: string
  payment_id: string
  print_job_id: string
  shop_id: string
  amount: string | number
  amount_paise: number
  currency: string
  provider: string
  provider_refund_id: string | null
  status: RefundStatus
  reason: string | null
  error_message: string | null
  created_at: string
}

export interface DeviceListItemResponse {
  id: string
  device_code: string
  name: string
  status: DeviceStatus
  is_active: boolean
  last_seen_at: string | null
  selected_printer: string | null
  printers: string[]
  created_at: string
}

export interface DeviceCreateResponse {
  id: string
  device_code: string
  name: string
  status: DeviceStatus
  is_active: boolean
  last_seen_at: string | null
  pairing_code: string
  pairing_expires_at: string
  created_at: string
}

export interface PublicPlanResponse {
  id: string
  code: string
  name: string
  price_paise: number
  price_inr: string | number
  billing_period_days: number
  max_devices: number
  max_jobs_per_month: number | null
  is_active: boolean
}

export interface SubscriptionDetailResponse {
  id: string
  shop_id: string
  plan_code: string
  next_plan_code: string | null
  plan_name: string
  plan: PublicPlanResponse | null
  status: SubscriptionStatus
  starts_at: string
  ends_at: string | null
  cancel_at_period_end: boolean
  days_left: number
  in_grace: boolean
  grace_days_left: number
  warning: string | null
  devices_used: number
  max_devices: number
  devices_over_limit: boolean
  jobs_used_this_month: number
  max_jobs_per_month: number | null
  usage_period: string
}

export interface SubscriptionCheckoutResponse {
  payment_id: string
  shop_id: string
  plan_code: string
  next_plan_code: string | null
  plan_name: string
  amount_paise: number
  currency: string
  provider: string
  provider_order_id: string | null
  status: SubscriptionPaymentStatus
  billing_period_days: number
}

export interface SubscriptionConfirmResponse {
  payment_id: string
  payment_status: SubscriptionPaymentStatus
  plan_code: string
  next_plan_code: string | null
  subscription_status: SubscriptionStatus
  starts_at: string
  ends_at: string | null
  days_left: number
}

export interface JobStatusUpdateRequest {
  status: JobStatus
  message?: string | null
}

export interface JobQuoteRequest {
  total_pages?: number | null
  total_amount?: number | null
}

export type OwnerJob = PrintJobResponse
