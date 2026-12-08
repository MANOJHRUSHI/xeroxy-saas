import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRoutes } from '../App'
import { ToastProvider } from '../components/ui/Toast'
import { AuthProvider } from '../context/AuthContext'
import { clearTokens } from '../lib/api'
import type { PublicUploadShopResponse } from '../types/customer'

const PUBLIC_SHOP: PublicUploadShopResponse = {
  slug: 'SHOP1001',
  name: 'Campus Xerox',
  is_active: true,
  supports_a3: true,
  supports_color: true,
  supports_duplex: true,
  allow_cash: true,
  max_upload_mb: 20,
  allowed_file_types: ['docx', 'jpg', 'pdf', 'png'],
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

function renderPublicRoute(initialEntry = '/s/SHOP1001') {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <AuthProvider>
          <MemoryRouter
            initialEntries={[initialEntry]}
            future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          >
            <AppRoutes />
          </MemoryRouter>
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>,
  )
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

class MockXHR {
  static nextStatus = 201
  static nextBody: unknown = {}
  static lastFormData: FormData | null = null
  static lastUrl = ''

  status = 0
  responseText = ''
  upload = { onprogress: null as ((ev: ProgressEvent) => void) | null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null

  open(_method: string, url: string) {
    MockXHR.lastUrl = url
  }
  setRequestHeader() {}
  send(body: Document | XMLHttpRequestBodyInit | null) {
    MockXHR.lastFormData = body instanceof FormData ? body : null
    this.status = MockXHR.nextStatus
    this.responseText = JSON.stringify(MockXHR.nextBody)
    this.onload?.()
  }
}

describe('Public QR upload flow (/s/:slug)', () => {
  beforeEach(() => {
    clearTokens()
    vi.restoreAllMocks()
    vi.stubGlobal('XMLHttpRequest', MockXHR)
    URL.createObjectURL = vi.fn(() => 'blob:mock-preview')
    URL.revokeObjectURL = vi.fn()
  })

  it('loads public shop without login, validates file errors, submits upload, shows #job_number and polls status', async () => {
    const user = userEvent.setup({ applyAccept: false })
    let statusCalls = 0
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/public/shops/SHOP1001')) {
        return jsonResponse(PUBLIC_SHOP)
      }
      if (url.includes('/public/shops/SHOP1001/jobs/47/status')) {
        expect(url).not.toContain('token=')
        const hdrs = new Headers(init?.headers)
        expect(hdrs.get('X-Status-Token')).toBe('unguessable-status-token-123456')
        statusCalls += 1
        return jsonResponse({
          job_number: 47,
          job_code: 'JOB-QR47',
          shop_slug: 'SHOP1001',
          shop_name: 'Campus Xerox',
          status: statusCalls > 1 ? 'READY' : 'PENDING',
          total_amount: '15.00',
          currency: 'INR',
          page_count_estimated: false,
          file_deleted: false,
          failure_reason: null,
          original_filename: 'notes.pdf',
          copies: 2,
          color_mode: 'COLOR',
          duplex_mode: 'SINGLE',
          paper_size: 'A4',
          page_range: 'ALL',
          total_pages: 2,
          selected_pages: 2,
          created_at: '2026-12-04T10:00:00Z',
          updated_at: '2026-12-04T10:01:00Z',
        })
      }
      return jsonResponse({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    MockXHR.nextStatus = 201
    MockXHR.nextBody = {
      job_number: 47,
      job_code: 'JOB-QR47',
      shop_slug: 'SHOP1001',
      shop_name: 'Campus Xerox',
      status: 'PENDING',
      status_token: 'unguessable-status-token-123456',
      total_amount: '15.00',
      currency: 'INR',
      page_count_estimated: false,
      original_filename: 'notes.pdf',
      copies: 2,
      color_mode: 'COLOR',
      duplex_mode: 'SINGLE',
      paper_size: 'A4',
      page_range: 'ALL',
      total_pages: 2,
      selected_pages: 2,
      created_at: '2026-12-04T10:00:00Z',
    }

    renderPublicRoute('/s/SHOP1001')

    expect(await screen.findByRole('heading', { name: 'Campus Xerox' })).toBeInTheDocument()
    expect(screen.getByText(/no login needed/i)).toBeInTheDocument()

    // Reject .doc on public upload
    const fileInput = screen.getByLabelText(/choose file to upload/i)
    const badFile = new File(['abc'], 'legacy.doc', { type: 'application/msword' })
    await user.upload(fileInput, badFile)
    expect(await screen.findByText(/only pdf, docx, jpg, png files are allowed/i)).toBeInTheDocument()

    // Upload valid PDF with options and optional phone
    const pdfFile = new File(['%PDF-1.4\n'], 'notes.pdf', { type: 'application/pdf' })
    await user.upload(fileInput, pdfFile)
    await user.clear(screen.getByLabelText(/copies/i))
    await user.type(screen.getByLabelText(/copies/i), '2')
    await user.selectOptions(screen.getByLabelText(/^color$/i), 'COLOR')
    await user.type(screen.getByLabelText(/phone number/i), '9876543210')

    await user.click(screen.getByRole('button', { name: /upload & get job number/i }))

    expect(await screen.findByTestId('public-job-number')).toHaveTextContent('#47')
    expect(screen.getByText(/^tell the shop this number$/i)).toBeInTheDocument()
    expect(MockXHR.lastUrl).toContain('/public/shops/SHOP1001/jobs')
    expect(MockXHR.lastFormData?.get('customer_phone')).toBe('9876543210')

    // Refresh status -> transitions to READY
    await user.click(screen.getByRole('button', { name: /refresh status/i }))
    await waitFor(() => {
      expect(screen.getByText(/prints are ready/i)).toBeInTheDocument()
    })
  })

  it('shows shop offline message when public shop returns 404', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof fetch>(async () => jsonResponse({ detail: 'Shop not found.' }, 404)),
    )

    renderPublicRoute('/s/OFFLINE1')
    expect(
      await screen.findByRole('heading', { name: /shop offline or unavailable/i }),
    ).toBeInTheDocument()
  })
})
