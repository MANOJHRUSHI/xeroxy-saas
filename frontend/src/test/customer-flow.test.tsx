import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRoutes } from '../App'
import { ToastProvider } from '../components/ui/Toast'
import { AuthProvider } from '../context/AuthContext'
import { setTokens } from '../lib/api'
import { MAX_UPLOAD_BYTES } from '../lib/jobValidation'
import type { UserResponse } from '../types/auth'
import type { JobStatus, PrintJobResponse, PublicShopResponse } from '../types/customer'

const CUSTOMER_USER: UserResponse = {
  id: 'cust-1',
  email: 'customer@example.com',
  mobile: '9876543210',
  full_name: 'Aarav Customer',
  role: 'CUSTOMER',
  is_active: true,
  email_verified: true,
  shop_id: null,
  shop_code: null,
  created_at: '2026-12-01T00:00:00Z',
}

const SAMPLE_SHOP: PublicShopResponse = {
  shop_code: 'SHOP1001',
  name: 'Campus Print Hub',
  is_active: true,
  supports_a3: true,
  supports_color: true,
  supports_duplex: true,
  pricing: {
    bw_per_page: '2.00',
    color_per_page: '8.00',
    copy_handling_fee: '1.00',
    single_sided_fee: '0.00',
    double_sided_fee: '1.00',
    a4_surcharge_per_page: '0.00',
    a3_surcharge_per_page: '3.00',
    minimum_order_amount: '5.00',
    currency: 'INR',
  },
}

function makeJob(status: JobStatus, overrides: Partial<PrintJobResponse> = {}): PrintJobResponse {
  return {
    id: `job-${status.toLowerCase()}`,
    job_code: `JOB-${status.slice(0, 4)}`,
    shop_id: 'shop-1',
    shop_code: 'SHOP1001',
    customer_id: 'cust-1',
    status,
    total_amount: '24.00',
    currency: 'INR',
    notes: null,
    owner_note: null,
    page_count_estimated: false,
    file_deleted: false,
    retry_count: 0,
    failure_reason: null,
    claimed_by_device_id: null,
    locked_at: null,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
    items: [
      {
        id: 'item-1',
        original_filename: 'assignment.pdf',
        file_size_bytes: 2048,
        total_pages: 4,
        selected_pages: 3,
        pages_status: 'known',
        page_range_spec: '1-3',
        color_mode: 'COLOR',
        duplex_mode: 'DOUBLE',
        paper_size: 'A4',
        copies: 2,
        calculated_price: '24.00',
      },
    ],
    ...overrides,
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderCustomerApp(initialEntries: string[]) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  })

  return render(
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <AuthProvider>
          <MemoryRouter
            initialEntries={initialEntries}
            future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          >
            <AppRoutes />
          </MemoryRouter>
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>,
  )
}

describe('Customer flow', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows public shop pricing, unavailable shop fallback, and Print here login return flow', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/shops/SHOP1001')) return jsonResponse(SAMPLE_SHOP)
      if (url.endsWith('/shops/UNKNOWN9')) return jsonResponse({ detail: 'Shop not found.' }, 404)
      if (url.endsWith('/auth/login')) {
        return jsonResponse({
          access_token: 'acc-1',
          refresh_token: 'ref-1',
          token_type: 'bearer',
          user: CUSTOMER_USER,
        })
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderCustomerApp(['/shop/UNKNOWN9'])
    expect(await screen.findByRole('heading', { name: 'Shop unavailable' })).toBeInTheDocument()

    renderCustomerApp(['/shop/SHOP1001'])
    expect(await screen.findByRole('heading', { name: 'Campus Print Hub' })).toBeInTheDocument()
    expect(screen.getByText('₹2.00')).toBeInTheDocument()
    expect(screen.getByText('₹8.00')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /print here/i }))
    expect(await screen.findByRole('heading', { name: 'Welcome back' })).toBeInTheDocument()

    await user.type(screen.getByLabelText(/email address/i), 'customer@example.com')
    await user.type(screen.getByLabelText(/password/i), 'SecretPass123')
    await user.click(screen.getByRole('button', { name: /sign in/i }))

    expect(await screen.findByRole('heading', { name: 'Campus Print Hub' })).toBeInTheDocument()
  })

  it('validates upload file type/size, hides page range for non-PDF, revokes image preview URLs, and submits multipart FormData', async () => {
    const user = userEvent.setup()
    setTokens('acc-cust', 'ref-cust')

    const createObjectUrlMock = vi.fn(() => 'blob:mock-preview-1')
    const revokeObjectUrlMock = vi.fn()
    vi.stubGlobal('URL', Object.assign(Object.create(URL), {
      createObjectURL: createObjectUrlMock,
      revokeObjectURL: revokeObjectUrlMock,
    }))
    // Ensure standard URL constructor still works for anything else if needed
    URL.createObjectURL = createObjectUrlMock
    URL.revokeObjectURL = revokeObjectUrlMock

    let capturedFormData: FormData | null = null
    const createdJob = makeJob('PENDING', { id: 'new-job-id', total_amount: '24.00' })

    class MockXMLHttpRequest {
      upload: { onprogress?: (event: { lengthComputable: boolean; loaded: number; total: number }) => void } = {}
      onload: (() => void) | null = null
      onerror: (() => void) | null = null
      status = 201
      responseText = JSON.stringify(createdJob)
      headers: Record<string, string> = {}

      open() {}
      setRequestHeader(key: string, value: string) {
        this.headers[key] = value
      }
      send(body: FormData) {
        capturedFormData = body
        this.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 })
        this.onload?.()
      }
    }
    vi.stubGlobal('XMLHttpRequest', MockXMLHttpRequest)

    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(CUSTOMER_USER)
      if (url.endsWith('/shops/SHOP1001')) return jsonResponse(SAMPLE_SHOP)
      if (url.endsWith('/customer/jobs/new-job-id')) return jsonResponse(createdJob)
      if (url.endsWith('/customer/jobs')) return jsonResponse([createdJob])
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderCustomerApp(['/shop/SHOP1001/print'])
    expect(await screen.findByRole('heading', { name: 'Print at Campus Print Hub' })).toBeInTheDocument()

    const fileInput = screen.getByTestId('job-file-input') as HTMLInputElement

    // 1. Bad file type rejected before upload
    const badFile = new File(['bad'], 'malware.exe', { type: 'application/octet-stream' })
    fireEvent.change(fileInput, { target: { files: [badFile] } })
    expect(screen.getByText(/unsupported file type/i)).toBeInTheDocument()

    // 2. Too-big file rejected before upload
    const bigPdf = new File(['%PDF-'], 'giant.pdf', { type: 'application/pdf' })
    Object.defineProperty(bigPdf, 'size', { value: MAX_UPLOAD_BYTES + 10 })
    fireEvent.change(fileInput, { target: { files: [bigPdf] } })
    expect(screen.getByText(/exceeds the maximum allowed size/i)).toBeInTheDocument()

    // 3. Non-PDF hides page range field and explains why; JPG creates + revokes preview URL on replacement
    const jpgFile = new File(['img'], 'photo.jpg', { type: 'image/jpeg' })
    fireEvent.change(fileInput, { target: { files: [jpgFile] } })
    expect(screen.queryByLabelText(/page range/i)).not.toBeInTheDocument()
    expect(screen.getByText(/available for pdf files only/i)).toBeInTheDocument()
    expect(createObjectUrlMock).toHaveBeenCalledTimes(1)

    // 4. Valid PDF shows page range field, revokes previous JPG preview URL, and submits FormData
    const validPdf = new File(['%PDF-1.4\n'], 'report.pdf', { type: 'application/pdf' })
    fireEvent.change(fileInput, { target: { files: [validPdf] } })
    expect(revokeObjectUrlMock).toHaveBeenCalledWith('blob:mock-preview-1')

    const copiesInput = screen.getByLabelText(/copies/i)
    await user.clear(copiesInput)
    await user.type(copiesInput, '2')
    await user.selectOptions(screen.getByLabelText(/color mode/i), 'COLOR')
    await user.selectOptions(screen.getByLabelText(/sides/i), 'DOUBLE')
    await user.selectOptions(screen.getByLabelText(/paper size/i), 'A3')
    await user.type(screen.getByLabelText(/page range/i), '1-3')
    await user.type(screen.getByLabelText(/notes for shop/i), 'Staple please')

    await user.click(screen.getByRole('button', { name: /upload & continue/i }))

    expect(await screen.findByRole('heading', { name: createdJob.job_code })).toBeInTheDocument()
    expect(screen.getAllByText('₹24.00').length).toBeGreaterThanOrEqual(1)

    const submitted = capturedFormData as FormData | null
    expect(submitted).toBeInstanceOf(FormData)
    expect(submitted?.get('shop_code')).toBe('SHOP1001')
    expect((submitted?.get('file') as File)?.name).toBe('report.pdf')
    expect(submitted?.get('copies')).toBe('2')
    expect(submitted?.get('color_mode')).toBe('COLOR')
    expect(submitted?.get('duplex_mode')).toBe('DOUBLE')
    expect(submitted?.get('paper_size')).toBe('A3')
    expect(submitted?.get('page_range')).toBe('1-3')
    expect(submitted?.get('notes')).toBe('Staple please')
  })

  it('runs demo payment flow with Confirm and Fail actions and visible no-real-money badge', async () => {
    const user = userEvent.setup()
    setTokens('acc-cust', 'ref-cust')

    let currentJob = makeJob('PENDING', { id: 'job-pay-1', job_code: 'JOB-PAY1' })
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(CUSTOMER_USER)
      if (url.endsWith('/customer/jobs/job-pay-1')) return jsonResponse(currentJob)
      if (url.endsWith('/customer/jobs/job-pay-1/pay') && init?.method === 'POST') {
        return jsonResponse({
          payment_id: 'pay-1',
          order_id: 'ord-1',
          order_code: 'ORD-DEMO1',
          job_id: 'job-pay-1',
          job_code: 'JOB-PAY1',
          provider: 'demo',
          provider_order_id: 'demo_ord_1',
          amount: '24.00',
          amount_paise: 2400,
          currency: 'INR',
          payment_status: 'PENDING',
          job_status: 'PENDING',
        })
      }
      if (url.endsWith('/customer/payments/demo-fail') && init?.method === 'POST') {
        return jsonResponse({
          payment_id: 'pay-1',
          order_id: 'ord-1',
          order_code: 'ORD-DEMO1',
          job_id: 'job-pay-1',
          job_code: 'JOB-PAY1',
          provider: 'demo',
          provider_order_id: 'demo_ord_1',
          amount: '24.00',
          amount_paise: 2400,
          currency: 'INR',
          payment_status: 'FAILED',
          job_status: 'PENDING',
        })
      }
      if (url.endsWith('/customer/payments/demo-confirm') && init?.method === 'POST') {
        currentJob = makeJob('PAID', { id: 'job-pay-1', job_code: 'JOB-PAY1' })
        return jsonResponse({
          payment_id: 'pay-1',
          order_id: 'ord-1',
          order_code: 'ORD-DEMO1',
          job_id: 'job-pay-1',
          job_code: 'JOB-PAY1',
          provider: 'demo',
          provider_order_id: 'demo_ord_1',
          amount: '24.00',
          amount_paise: 2400,
          currency: 'INR',
          payment_status: 'SUCCESS',
          job_status: 'PAID',
        })
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderCustomerApp(['/customer/jobs/job-pay-1'])

    const payBtn = await screen.findByRole('button', { name: /pay ₹24\.00/i })
    await user.click(payBtn)

    expect(await screen.findByText(/demo payment — no real money used/i)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /fail payment/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/marked as failed/i)

    await user.click(screen.getByRole('button', { name: /confirm payment/i }))
    await waitFor(() => {
      expect(screen.getByText('PAID')).toBeInTheDocument()
    })
  })

  it('renders status chips, READY message, expired/refund notes, and Cancel button only for PENDING', async () => {
    const user = userEvent.setup()
    setTokens('acc-cust', 'ref-cust')

    const statuses: JobStatus[] = [
      'PENDING',
      'PAID',
      'ACCEPTED',
      'PRINTING',
      'READY',
      'COMPLETED',
      'REJECTED',
      'EXPIRED',
      'CANCELLED',
      'FAILED',
    ]
    let jobsList = statuses.map((s) => makeJob(s))

    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(CUSTOMER_USER)
      if (url.endsWith('/customer/jobs/job-pending/cancel') && init?.method === 'POST') {
        const cancelled = makeJob('CANCELLED', { id: 'job-pending', job_code: 'JOB-PEND' })
        jobsList = jobsList.map((j) => (j.id === 'job-pending' ? cancelled : j))
        return jsonResponse(cancelled)
      }
      if (url.endsWith('/customer/jobs')) return jsonResponse(jobsList)
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderCustomerApp(['/customer'])

    for (const st of statuses) {
      expect(await screen.findByText(st)).toBeInTheDocument()
    }
    expect(screen.getByText(/collect from the shop/i)).toBeInTheDocument()
    expect(screen.getByText(/unpaid job expired/i)).toBeInTheDocument()
    expect(screen.getByText(/refunded automatically/i)).toBeInTheDocument()

    // Only one Cancel button (for the single PENDING job)
    const cancelButtons = screen.getAllByRole('button', { name: /^cancel$/i })
    expect(cancelButtons).toHaveLength(1)

    await user.click(cancelButtons[0])
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: /^cancel$/i })).not.toBeInTheDocument()
    })
  })

  it('polls every 15s while tab is visible and stops polling when tab is hidden', async () => {
    vi.useFakeTimers()
    setTokens('acc-cust', 'ref-cust')

    let listCallCount = 0
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(CUSTOMER_USER)
      if (url.endsWith('/customer/jobs')) {
        listCallCount += 1
        return jsonResponse([makeJob('PAID')])
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => currentVisibility,
    })
    let currentVisibility: DocumentVisibilityState = 'visible'

    renderCustomerApp(['/customer'])

    // Initial load settles
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(listCallCount).toBe(1)

    // After 15s while visible -> polls once more
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000)
    })
    expect(listCallCount).toBe(2)

    // Hide tab (flush React effect first), then advance 30s -> must NOT poll
    act(() => {
      currentVisibility = 'hidden'
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })
    expect(listCallCount).toBe(2)

    // Make tab visible again (flush React effect first), then advance 15s -> resumes polling
    act(() => {
      currentVisibility = 'visible'
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000)
    })
    expect(listCallCount).toBeGreaterThanOrEqual(3)
  })
})
