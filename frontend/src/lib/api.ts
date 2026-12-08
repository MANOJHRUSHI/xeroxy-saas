import type {
  AdminPlanUpdateRequest,
  AdminShopResponse,
  AdminSubscriptionResponse,
} from '../types/admin'
import type {
  CustomerRegisterRequest,
  ForgotPasswordRequest,
  LoginRequest,
  MessageResponse,
  ResendVerificationRequest,
  ResetPasswordRequest,
  ShopRegisterRequest,
  ShopRegistrationResponse,
  TokenResponse,
  UserResponse,
  VerifyEmailRequest,
} from '../types/auth'
import type {
  DemoPaymentConfirmRequest,
  DemoPaymentFailRequest,
  JobStatus,
  PayJobResponse,
  PaymentVerifyRequest,
  PrintJobResponse,
  PublicJobCreateResponse,
  PublicJobStatusResponse,
  PublicShopResponse,
  PublicUploadShopResponse,
} from '../types/customer'
import type {
  DeviceCreateResponse,
  DeviceListItemResponse,
  JobQuoteRequest,
  JobStatusUpdateRequest,
  OwnerPaymentResponse,
  OwnerPricingResponse,
  PricingUpdateRequest,
  PublicPlanResponse,
  QRResponse,
  RefundResponse,
  ShopDetailResponse,
  ShopUpdateRequest,
  StaffCreateRequest,
  StaffResponse,
  SubscriptionCheckoutResponse,
  SubscriptionConfirmResponse,
  SubscriptionDetailResponse,
} from '../types/owner'

const DEFAULT_API_URL = 'http://localhost:8000'
const REFRESH_TOKEN_STORAGE_KEY = 'xeroxy_refresh_token'

const rawApiUrl = (import.meta.env.VITE_API_URL || '').trim()
if (!rawApiUrl && import.meta.env.PROD) {
  throw new Error('VITE_API_URL is missing in production build.')
}
export const API_BASE_URL = (rawApiUrl || DEFAULT_API_URL).replace(/\/+$/, '')

/**
 * Security storage choice:
 * - Access token is kept strictly in module memory so XSS scripts cannot read it from
 *   localStorage or sessionStorage.
 * - Refresh token is kept in memory + sessionStorage (not localStorage) so a page
 *   reload in the same tab restores the session seamlessly, while closing the tab/browser
 *   clears it and tokens are never shared across tabs or persisted long-term on disk.
 * - Tokens are never written to console logs or error messages.
 */
let inMemoryAccessToken: string | null = null
let inMemoryRefreshToken: string | null = readSessionRefreshToken()
let unauthorizedHandler: (() => void) | null = null
let refreshInFlight: Promise<boolean> | null = null

function readSessionRefreshToken(): string | null {
  try {
    return window.sessionStorage.getItem(REFRESH_TOKEN_STORAGE_KEY)
  } catch {
    return null
  }
}

export function setTokens(accessToken: string, refreshToken: string): void {
  inMemoryAccessToken = accessToken
  inMemoryRefreshToken = refreshToken
  try {
    window.sessionStorage.setItem(REFRESH_TOKEN_STORAGE_KEY, refreshToken)
  } catch {
    // Ignore storage errors in restricted environments; in-memory refresh remains available.
  }
}

export function clearTokens(): void {
  inMemoryAccessToken = null
  inMemoryRefreshToken = null
  try {
    window.sessionStorage.removeItem(REFRESH_TOKEN_STORAGE_KEY)
  } catch {
    // Ignore storage errors.
  }
}

export function getAccessToken(): string | null {
  return inMemoryAccessToken
}

export function getRefreshToken(): string | null {
  if (!inMemoryRefreshToken) {
    inMemoryRefreshToken = readSessionRefreshToken()
  }
  return inMemoryRefreshToken
}

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler
}

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

interface ValidationDetailItem {
  loc?: Array<string | number>
  msg?: string
}

function formatFieldName(loc?: Array<string | number>): string {
  if (!loc || loc.length === 0) {
    return ''
  }
  const last = String(loc[loc.length - 1])
  if (last === 'body') {
    return ''
  }
  return last.replace(/_/g, ' ')
}

function extractPlainErrorMessage(payload: unknown, status: number): string {
  if (payload && typeof payload === 'object') {
    const record = payload as { detail?: unknown; message?: unknown }
    if (typeof record.detail === 'string' && record.detail.trim()) {
      return record.detail.trim()
    }
    if (Array.isArray(record.detail) && record.detail.length > 0) {
      const first = record.detail[0] as ValidationDetailItem
      const rawMsg = (first?.msg || 'Please check your input and try again.').replace(
        /^Value error,\s*/i,
        '',
      )
      const field = formatFieldName(first?.loc)
      return field ? `${field.charAt(0).toUpperCase() + field.slice(1)}: ${rawMsg}` : rawMsg
    }
    if (typeof record.message === 'string' && record.message.trim()) {
      return record.message.trim()
    }
  }

  if (status === 401) return 'Invalid credentials or expired session. Please log in again.'
  if (status === 403) return 'You do not have permission to perform this action.'
  if (status === 404) return 'The requested resource was not found.'
  if (status === 429) return 'Too many requests. Please wait a moment and try again.'
  if (status >= 500) return 'Something went wrong on the server. Please try again shortly.'
  return 'Request failed. Please verify your information and try again.'
}

async function parseResponseBody(response: Response): Promise<unknown> {
  const contentType = response.headers.get('content-type') || ''
  if (contentType.includes('application/json')) {
    try {
      return await response.json()
    } catch {
      return null
    }
  }
  const text = await response.text()
  return text ? { message: text } : null
}

async function refreshSession(): Promise<boolean> {
  if (refreshInFlight) {
    return refreshInFlight
  }

  const refreshToken = getRefreshToken()
  if (!refreshToken) {
    return false
  }

  refreshInFlight = (async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/auth/refresh`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ refresh_token: refreshToken }),
      })

      if (!response.ok) {
        return false
      }

      const data = (await response.json()) as TokenResponse
      if (!data.access_token || !data.refresh_token) {
        return false
      }
      setTokens(data.access_token, data.refresh_token)
      return true
    } catch {
      return false
    } finally {
      refreshInFlight = null
    }
  })()

  return refreshInFlight
}

export interface ApiRequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
  auth?: boolean
  headers?: Record<string, string>
  _retried?: boolean
}

export async function apiFetch<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const { method = 'GET', body, auth = true, headers = {}, _retried = false } = options
  const normalizedPath = path.startsWith('/') ? path : `/${path}`

  const requestHeaders: Record<string, string> = { ...headers }
  const isFormData = typeof FormData !== 'undefined' && body instanceof FormData
  if (body !== undefined && !isFormData && !requestHeaders['Content-Type']) {
    requestHeaders['Content-Type'] = 'application/json'
  }
  if (auth && inMemoryAccessToken) {
    requestHeaders['Authorization'] = `Bearer ${inMemoryAccessToken}`
  }

  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}${normalizedPath}`, {
      method,
      headers: requestHeaders,
      body: body === undefined ? undefined : isFormData ? (body as FormData) : JSON.stringify(body),
    })
  } catch {
    throw new ApiError('Unable to reach the server. Please check your connection and try again.', 0)
  }

  if (response.status === 401 && auth && !_retried) {
    const refreshed = await refreshSession()
    if (refreshed) {
      return apiFetch<T>(normalizedPath, { ...options, _retried: true })
    }
    clearTokens()
    unauthorizedHandler?.()
    throw new ApiError('Your session has expired. Please log in again.', 401)
  }

  const parsed = await parseResponseBody(response)
  if (!response.ok) {
    throw new ApiError(extractPlainErrorMessage(parsed, response.status), response.status)
  }

  return parsed as T
}

function sendXhrUpload(
  normalizedPath: string,
  formData: FormData,
  onProgress?: (percent: number | null) => void,
  auth = true,
): Promise<{ status: number; body: unknown }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `${API_BASE_URL}${normalizedPath}`)
    if (auth && inMemoryAccessToken) {
      xhr.setRequestHeader('Authorization', `Bearer ${inMemoryAccessToken}`)
    }
    if (xhr.upload) {
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && event.total > 0) {
          onProgress?.(Math.min(100, Math.round((event.loaded / event.total) * 100)))
        } else {
          onProgress?.(null)
        }
      }
    }
    xhr.onload = () => {
      let parsed: unknown = null
      if (xhr.responseText) {
        try {
          parsed = JSON.parse(xhr.responseText)
        } catch {
          parsed = { message: xhr.responseText }
        }
      }
      resolve({ status: xhr.status, body: parsed })
    }
    xhr.onerror = () => {
      reject(
        new ApiError('Unable to reach the server. Please check your connection and try again.', 0),
      )
    }
    xhr.send(formData)
  })
}

async function uploadWithProgress<T>(
  path: string,
  formData: FormData,
  onProgress?: (percent: number | null) => void,
  _retried = false,
  auth = true,
): Promise<T> {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`
  const { status, body } = await sendXhrUpload(normalizedPath, formData, onProgress, auth)

  if (status === 401 && auth && !_retried) {
    const refreshed = await refreshSession()
    if (refreshed) {
      return uploadWithProgress<T>(normalizedPath, formData, onProgress, true, auth)
    }
    clearTokens()
    unauthorizedHandler?.()
    throw new ApiError('Your session has expired. Please log in again.', 401)
  }

  if (status < 200 || status >= 300) {
    throw new ApiError(extractPlainErrorMessage(body, status), status)
  }

  return body as T
}

async function downloadBinary(
  path: string,
  _retried = false,
): Promise<{ blob: Blob; filename: string | null }> {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`
  const headers: Record<string, string> = {}
  if (inMemoryAccessToken) {
    headers['Authorization'] = `Bearer ${inMemoryAccessToken}`
  }

  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}${normalizedPath}`, { method: 'GET', headers })
  } catch {
    throw new ApiError('Unable to reach the server. Please check your connection and try again.', 0)
  }

  if (response.status === 401 && !_retried) {
    const refreshed = await refreshSession()
    if (refreshed) {
      return downloadBinary(normalizedPath, true)
    }
    clearTokens()
    unauthorizedHandler?.()
    throw new ApiError('Your session has expired. Please log in again.', 401)
  }

  if (!response.ok) {
    const parsed = await parseResponseBody(response)
    throw new ApiError(extractPlainErrorMessage(parsed, response.status), response.status)
  }

  const disposition = response.headers.get('content-disposition') || ''
  const match = disposition.match(/filename="?([^"]+)"?/i)
  const blob = await response.blob()
  return { blob, filename: match?.[1] || null }
}

export const authApi = {
  login(payload: LoginRequest): Promise<TokenResponse> {
    return apiFetch<TokenResponse>('/auth/login', {
      method: 'POST',
      body: payload,
      auth: false,
    })
  },

  registerCustomer(payload: CustomerRegisterRequest): Promise<TokenResponse> {
    return apiFetch<TokenResponse>('/auth/register', {
      method: 'POST',
      body: payload,
      auth: false,
    })
  },

  registerShopOwner(payload: ShopRegisterRequest): Promise<ShopRegistrationResponse> {
    return apiFetch<ShopRegistrationResponse>('/auth/register-shop', {
      method: 'POST',
      body: payload,
      auth: false,
    })
  },

  me(): Promise<UserResponse> {
    return apiFetch<UserResponse>('/auth/me', { method: 'GET', auth: true })
  },

  logout(refreshToken: string | null): Promise<MessageResponse> {
    return apiFetch<MessageResponse>('/auth/logout', {
      method: 'POST',
      body: refreshToken ? { refresh_token: refreshToken } : {},
      auth: true,
      _retried: true,
    })
  },

  forgotPassword(payload: ForgotPasswordRequest): Promise<MessageResponse> {
    return apiFetch<MessageResponse>('/auth/forgot-password', {
      method: 'POST',
      body: payload,
      auth: false,
    })
  },

  resetPassword(payload: ResetPasswordRequest): Promise<MessageResponse> {
    return apiFetch<MessageResponse>('/auth/reset-password', {
      method: 'POST',
      body: payload,
      auth: false,
    })
  },

  verifyEmail(payload: VerifyEmailRequest): Promise<MessageResponse> {
    return apiFetch<MessageResponse>('/auth/verify-email', {
      method: 'POST',
      body: payload,
      auth: false,
    })
  },

  resendVerification(payload: ResendVerificationRequest): Promise<MessageResponse> {
    return apiFetch<MessageResponse>('/auth/resend-verification', {
      method: 'POST',
      body: payload,
      auth: false,
    })
  },
}

export const shopApi = {
  getPublicShop(shopCode: string): Promise<PublicShopResponse> {
    return apiFetch<PublicShopResponse>(`/shops/${encodeURIComponent(shopCode.trim().toUpperCase())}`, {
      method: 'GET',
      auth: false,
    })
  },
}

export const publicUploadApi = {
  getShop(slug: string): Promise<PublicUploadShopResponse> {
    return apiFetch<PublicUploadShopResponse>(
      `/public/shops/${encodeURIComponent(slug.trim().toUpperCase())}`,
      {
        method: 'GET',
        auth: false,
      },
    )
  },

  createJob(
    slug: string,
    formData: FormData,
    onProgress?: (percent: number | null) => void,
  ): Promise<PublicJobCreateResponse> {
    return uploadWithProgress<PublicJobCreateResponse>(
      `/public/shops/${encodeURIComponent(slug.trim().toUpperCase())}/jobs`,
      formData,
      onProgress,
      false,
      false,
    )
  },

  getJobStatus(
    slug: string,
    jobNumber: number,
    statusToken: string,
  ): Promise<PublicJobStatusResponse> {
    return apiFetch<PublicJobStatusResponse>(
      `/public/shops/${encodeURIComponent(slug.trim().toUpperCase())}/jobs/${jobNumber}/status`,
      {
        method: 'GET',
        auth: false,
        headers: {
          'X-Status-Token': statusToken,
        },
      },
    )
  },
}

export const customerApi = {
  createJob(formData: FormData, onProgress?: (percent: number | null) => void): Promise<PrintJobResponse> {
    return uploadWithProgress<PrintJobResponse>('/customer/jobs', formData, onProgress)
  },

  listJobs(): Promise<PrintJobResponse[]> {
    return apiFetch<PrintJobResponse[]>('/customer/jobs', {
      method: 'GET',
      auth: true,
    })
  },

  getJob(jobId: string): Promise<PrintJobResponse> {
    return apiFetch<PrintJobResponse>(`/customer/jobs/${encodeURIComponent(jobId)}`, {
      method: 'GET',
      auth: true,
    })
  },

  cancelJob(jobId: string): Promise<PrintJobResponse> {
    return apiFetch<PrintJobResponse>(`/customer/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: 'POST',
      auth: true,
    })
  },

  payJob(jobId: string): Promise<PayJobResponse> {
    return apiFetch<PayJobResponse>(`/customer/jobs/${encodeURIComponent(jobId)}/pay`, {
      method: 'POST',
      auth: true,
    })
  },

  demoConfirmPayment(payload: DemoPaymentConfirmRequest): Promise<PayJobResponse> {
    return apiFetch<PayJobResponse>('/customer/payments/demo-confirm', {
      method: 'POST',
      body: payload,
      auth: true,
    })
  },

  demoFailPayment(payload: DemoPaymentFailRequest): Promise<PayJobResponse> {
    return apiFetch<PayJobResponse>('/customer/payments/demo-fail', {
      method: 'POST',
      body: payload,
      auth: true,
    })
  },

  verifyPayment(payload: PaymentVerifyRequest): Promise<PayJobResponse> {
    return apiFetch<PayJobResponse>('/customer/payments/verify', {
      method: 'POST',
      body: payload,
      auth: true,
    })
  },
}

export const plansApi = {
  listPlans(): Promise<PublicPlanResponse[]> {
    return apiFetch<PublicPlanResponse[]>('/plans', { method: 'GET', auth: false })
  },
}

export const ownerApi = {
  getShop(): Promise<ShopDetailResponse> {
    return apiFetch<ShopDetailResponse>('/owner/shop', { method: 'GET', auth: true })
  },

  updateShop(payload: ShopUpdateRequest): Promise<ShopDetailResponse> {
    return apiFetch<ShopDetailResponse>('/owner/shop', {
      method: 'PUT',
      body: payload,
      auth: true,
    })
  },

  getPricing(): Promise<OwnerPricingResponse> {
    return apiFetch<OwnerPricingResponse>('/owner/pricing', { method: 'GET', auth: true })
  },

  updatePricing(payload: PricingUpdateRequest): Promise<OwnerPricingResponse> {
    return apiFetch<OwnerPricingResponse>('/owner/pricing', {
      method: 'PUT',
      body: payload,
      auth: true,
    })
  },

  getQr(): Promise<QRResponse> {
    return apiFetch<QRResponse>('/owner/qr', { method: 'GET', auth: true })
  },

  getSubscription(): Promise<SubscriptionDetailResponse> {
    return apiFetch<SubscriptionDetailResponse>('/owner/subscription', {
      method: 'GET',
      auth: true,
    })
  },

  checkoutSubscription(planCode: string): Promise<SubscriptionCheckoutResponse> {
    return apiFetch<SubscriptionCheckoutResponse>('/owner/subscription/checkout', {
      method: 'POST',
      body: { plan_code: planCode },
      auth: true,
    })
  },

  demoConfirmSubscription(payload: {
    payment_id?: string | null
    provider_order_id?: string | null
  }): Promise<SubscriptionConfirmResponse> {
    return apiFetch<SubscriptionConfirmResponse>('/owner/subscription/demo-confirm', {
      method: 'POST',
      body: payload,
      auth: true,
    })
  },

  cancelSubscription(): Promise<SubscriptionDetailResponse> {
    return apiFetch<SubscriptionDetailResponse>('/owner/subscription/cancel', {
      method: 'POST',
      auth: true,
    })
  },

  cancelDowngrade(): Promise<SubscriptionDetailResponse> {
    return apiFetch<SubscriptionDetailResponse>('/owner/subscription/cancel-downgrade', {
      method: 'POST',
      auth: true,
    })
  },

  listJobs(status?: JobStatus): Promise<PrintJobResponse[]> {
    const query = status ? `?status=${encodeURIComponent(status)}` : ''
    return apiFetch<PrintJobResponse[]>(`/owner/jobs${query}`, { method: 'GET', auth: true })
  },

  getJob(jobId: string): Promise<PrintJobResponse> {
    return apiFetch<PrintJobResponse>(`/owner/jobs/${encodeURIComponent(jobId)}`, {
      method: 'GET',
      auth: true,
    })
  },

  updateJobStatus(jobId: string, payload: JobStatusUpdateRequest): Promise<PrintJobResponse> {
    return apiFetch<PrintJobResponse>(`/owner/jobs/${encodeURIComponent(jobId)}/status`, {
      method: 'PATCH',
      body: payload,
      auth: true,
    })
  },

  quoteJob(jobId: string, payload: JobQuoteRequest): Promise<PrintJobResponse> {
    return apiFetch<PrintJobResponse>(`/owner/jobs/${encodeURIComponent(jobId)}/quote`, {
      method: 'PATCH',
      body: payload,
      auth: true,
    })
  },

  markJobCashPaid(jobId: string): Promise<PrintJobResponse> {
    return apiFetch<PrintJobResponse>(
      `/owner/jobs/${encodeURIComponent(jobId)}/mark-cash-paid`,
      { method: 'PATCH', auth: true },
    )
  },

  downloadJobFile(jobId: string): Promise<{ blob: Blob; filename: string | null }> {
    return downloadBinary(`/owner/jobs/${encodeURIComponent(jobId)}/file`)
  },

  listPayments(): Promise<OwnerPaymentResponse[]> {
    return apiFetch<OwnerPaymentResponse[]>('/owner/payments', { method: 'GET', auth: true })
  },

  markCashRefundReturned(refundId: string): Promise<RefundResponse> {
    return apiFetch<RefundResponse>(
      `/owner/refunds/${encodeURIComponent(refundId)}/mark-cash-returned`,
      { method: 'PATCH', auth: true },
    )
  },

  listDevices(): Promise<DeviceListItemResponse[]> {
    return apiFetch<DeviceListItemResponse[]>('/owner/devices', { method: 'GET', auth: true })
  },

  createDevice(name: string): Promise<DeviceCreateResponse> {
    return apiFetch<DeviceCreateResponse>('/owner/devices', {
      method: 'POST',
      body: { name },
      auth: true,
    })
  },

  revokeDevice(deviceId: string): Promise<DeviceListItemResponse> {
    return apiFetch<DeviceListItemResponse>(
      `/owner/devices/${encodeURIComponent(deviceId)}/revoke`,
      { method: 'PATCH', auth: true },
    )
  },

  listStaff(): Promise<StaffResponse[]> {
    return apiFetch<StaffResponse[]>('/owner/staff', { method: 'GET', auth: true })
  },

  createStaff(payload: StaffCreateRequest): Promise<StaffResponse> {
    return apiFetch<StaffResponse>('/owner/staff', {
      method: 'POST',
      body: payload,
      auth: true,
    })
  },

  toggleStaff(staffId: string): Promise<StaffResponse> {
    return apiFetch<StaffResponse>(`/owner/staff/${encodeURIComponent(staffId)}/toggle`, {
      method: 'PATCH',
      auth: true,
    })
  },
}

export const adminApi = {
  listShops(): Promise<AdminShopResponse[]> {
    return apiFetch<AdminShopResponse[]>('/admin/shops', { method: 'GET', auth: true })
  },

  suspendShop(shopId: string, reason: string): Promise<AdminShopResponse> {
    return apiFetch<AdminShopResponse>(`/admin/shops/${encodeURIComponent(shopId)}/suspend`, {
      method: 'PATCH',
      body: { reason },
      auth: true,
    })
  },

  unsuspendShop(shopId: string, reason: string): Promise<AdminShopResponse> {
    return apiFetch<AdminShopResponse>(`/admin/shops/${encodeURIComponent(shopId)}/unsuspend`, {
      method: 'PATCH',
      body: { reason },
      auth: true,
    })
  },

  listSubscriptions(): Promise<AdminSubscriptionResponse[]> {
    return apiFetch<AdminSubscriptionResponse[]>('/admin/subscriptions', {
      method: 'GET',
      auth: true,
    })
  },

  extendSubscription(
    shopId: string,
    days: number,
    reason: string,
  ): Promise<AdminSubscriptionResponse> {
    return apiFetch<AdminSubscriptionResponse>(
      `/admin/subscriptions/${encodeURIComponent(shopId)}/extend`,
      {
        method: 'PATCH',
        body: { days, reason },
        auth: true,
      },
    )
  },

  updatePlan(code: string, payload: AdminPlanUpdateRequest): Promise<PublicPlanResponse> {
    return apiFetch<PublicPlanResponse>(`/admin/plans/${encodeURIComponent(code)}`, {
      method: 'PATCH',
      body: payload,
      auth: true,
    })
  },
}
