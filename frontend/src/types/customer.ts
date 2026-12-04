export type ColorMode = 'BW' | 'COLOR'
export type DuplexMode = 'SINGLE' | 'DOUBLE'
export type PaperSize = 'A4' | 'A3'

export type JobStatus =
  | 'PENDING'
  | 'ACCEPTED'
  | 'REJECTED'
  | 'PRINTING'
  | 'READY'
  | 'PAYMENT_PENDING'
  | 'PAID'
  | 'QUEUED'
  | 'PROCESSING'
  | 'SUBMITTED_TO_SPOOLER'
  | 'COMPLETED'
  | 'FAILED'
  | 'CANCELLED'
  | 'EXPIRED'
  | 'NEEDS_MANUAL_CHECK'

export type PaymentStatus =
  | 'PENDING'
  | 'SUCCESS'
  | 'FAILED'
  | 'CANCELLED'
  | 'REFUND_PENDING'

export type RefundStatus =
  | 'REQUESTED'
  | 'CASH_REFUND_DUE'
  | 'CASH_RETURNED'
  | 'DEMO_REFUNDED'
  | 'REFUNDED'
  | 'FAILED'

export interface PublicPricingResponse {
  bw_per_page: string | number
  color_per_page: string | number
  copy_handling_fee: string | number
  single_sided_fee: string | number
  double_sided_fee: string | number
  a4_surcharge_per_page: string | number
  a3_surcharge_per_page: string | number
  minimum_order_amount: string | number
  currency: string
}

export interface PublicShopResponse {
  shop_code: string
  name: string
  is_active: boolean
  supports_a3: boolean
  supports_color: boolean
  supports_duplex: boolean
  pricing: PublicPricingResponse
}

export interface PrintJobItemResponse {
  id: string
  original_filename: string
  file_size_bytes: number
  total_pages: number | null
  selected_pages: number | null
  pages_status: string
  page_range_spec: string
  color_mode: ColorMode
  duplex_mode: DuplexMode
  paper_size: PaperSize
  copies: number
  calculated_price: string | number
}

export interface PrintJobResponse {
  id: string
  job_code: string
  job_number?: number | null
  shop_id: string
  shop_code: string
  customer_id: string | null
  customer_phone?: string | null
  status: JobStatus
  total_amount: string | number
  currency: string
  notes: string | null
  owner_note: string | null
  page_count_estimated: boolean
  file_deleted: boolean
  retry_count: number
  failure_reason: string | null
  claimed_by_device_id: string | null
  locked_at: string | null
  created_at: string
  updated_at: string
  items: PrintJobItemResponse[]
}

export interface PayJobResponse {
  payment_id: string
  order_id: string
  order_code: string
  job_id: string
  job_code: string
  provider: string
  provider_order_id: string | null
  amount: string | number
  amount_paise: number
  currency: string
  payment_status: PaymentStatus
  job_status: JobStatus
}

export interface DemoPaymentConfirmRequest {
  provider_order_id?: string | null
  job_id?: string | null
  payment_id?: string | null
}

export interface DemoPaymentFailRequest {
  provider_order_id?: string | null
  job_id?: string | null
  payment_id?: string | null
  reason?: string | null
}

export interface PaymentVerifyRequest {
  provider_order_id?: string | null
  job_id?: string | null
  payment_id?: string | null
  provider_payment_id?: string | null
  signature?: string | null
}

export interface PublicUploadShopResponse {
  slug: string
  name: string
  is_active: boolean
  supports_a3: boolean
  supports_color: boolean
  supports_duplex: boolean
  allow_cash: boolean
  max_upload_mb: number
  allowed_file_types: string[]
  pricing: PublicPricingResponse
}

export interface PublicJobCreateResponse {
  job_number: number
  job_code: string
  shop_slug: string
  shop_name: string
  status: JobStatus
  status_token: string
  total_amount: string | number
  currency: string
  page_count_estimated: boolean
  original_filename: string
  copies: number
  color_mode: ColorMode
  duplex_mode: DuplexMode
  paper_size: PaperSize
  page_range: string
  total_pages: number | null
  selected_pages: number | null
  created_at: string
}

export interface PublicJobStatusResponse {
  job_number: number
  job_code: string
  shop_slug: string
  shop_name: string
  status: JobStatus
  total_amount: string | number
  currency: string
  page_count_estimated: boolean
  file_deleted: boolean
  failure_reason: string | null
  original_filename: string
  copies: number
  color_mode: ColorMode
  duplex_mode: DuplexMode
  paper_size: PaperSize
  page_range: string
  total_pages: number | null
  selected_pages: number | null
  created_at: string
  updated_at: string
}
