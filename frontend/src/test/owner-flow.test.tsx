import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRoutes } from '../App'
import { ToastProvider } from '../components/ui/Toast'
import { AuthProvider } from '../context/AuthContext'
import { setTokens } from '../lib/api'
import type { UserResponse, UserRole } from '../types/auth'
import type { JobStatus, PrintJobResponse } from '../types/customer'
import type {
  DeviceListItemResponse,
  OwnerPaymentResponse,
  OwnerPricingResponse,
  PublicPlanResponse,
  ShopDetailResponse,
  SubscriptionDetailResponse,
} from '../types/owner'

function makeStaffOrOwner(role: Extract<UserRole, 'SHOP_OWNER' | 'STAFF'>): UserResponse {
  return {
    id: `user-${role.toLowerCase()}`,
    email: `${role.toLowerCase()}@shop.com`,
    mobile: '9876543210',
    full_name: role === 'SHOP_OWNER' ? 'Ravi Owner' : 'Priya Staff',
    role,
    is_active: true,
    email_verified: true,
    shop_id: 'shop-1',
    shop_code: 'SHOP1001',
    created_at: '2026-12-01T00:00:00Z',
  }
}

const DEFAULT_PRICING: OwnerPricingResponse = {
  bw_per_page: '2.00',
  color_per_page: '8.00',
  single_sided_fee: '0.00',
  double_sided_fee: '1.00',
  a4_surcharge_per_page: '0.00',
  a3_surcharge_per_page: '3.00',
  copy_handling_fee: '1.00',
  minimum_order_amount: '5.00',
  currency: 'INR',
}

const DEFAULT_SHOP: ShopDetailResponse = {
  id: 'shop-1',
  shop_code: 'SHOP1001',
  name: 'Campus Print Hub',
  mobile: '9876543210',
  email: 'owner@shop.com',
  address: '12 Main Road, College Gate',
  is_active: true,
  supports_a3: true,
  supports_color: true,
  supports_duplex: true,
  allow_cash: true,
  qr_target_url: 'http://localhost:5173/shop/SHOP1001',
  pricing: DEFAULT_PRICING,
  created_at: '2026-12-01T00:00:00Z',
}

function makeSub(overrides: Partial<SubscriptionDetailResponse> = {}): SubscriptionDetailResponse {
  return {
    id: 'sub-1',
    shop_id: 'shop-1',
    plan_code: 'STANDARD',
    next_plan_code: null,
    plan_name: 'STANDARD',
    plan: null,
    status: 'ACTIVE',
    starts_at: '2026-12-01T00:00:00Z',
    ends_at: '2026-12-31T00:00:00Z',
    cancel_at_period_end: false,
    days_left: 28,
    in_grace: false,
    grace_days_left: 0,
    warning: null,
    devices_used: 1,
    max_devices: 2,
    devices_over_limit: false,
    jobs_used_this_month: 12,
    max_jobs_per_month: 1500,
    usage_period: 'Asia/Kolkata',
    ...overrides,
  }
}

function makeOwnerJob(status: JobStatus, overrides: Partial<PrintJobResponse> = {}): PrintJobResponse {
  return {
    id: `job-${status.toLowerCase()}`,
    job_code: `JOB-${status.slice(0, 4)}`,
    shop_id: 'shop-1',
    shop_code: 'SHOP1001',
    customer_id: 'cust-1',
    status,
    total_amount: '20.00',
    currency: 'INR',
    notes: 'Spiral bind please',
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
        original_filename: 'thesis.pdf',
        file_size_bytes: 4096,
        total_pages: 5,
        selected_pages: 5,
        pages_status: 'known',
        page_range_spec: 'ALL',
        color_mode: 'BW',
        duplex_mode: 'SINGLE',
        paper_size: 'A4',
        copies: 2,
        calculated_price: '20.00',
      },
    ],
    ...overrides,
  }
}

const SEEDED_PLANS: PublicPlanResponse[] = [
  {
    id: 'plan-1',
    code: 'BASIC',
    name: 'Basic',
    price_paise: 29900,
    price_inr: '299.00',
    billing_period_days: 30,
    max_devices: 1,
    max_jobs_per_month: 300,
    is_active: true,
  },
  {
    id: 'plan-2',
    code: 'STANDARD',
    name: 'Standard',
    price_paise: 59900,
    price_inr: '599.00',
    billing_period_days: 30,
    max_devices: 2,
    max_jobs_per_month: 1500,
    is_active: true,
  },
  {
    id: 'plan-3',
    code: 'PRO',
    name: 'Pro',
    price_paise: 99900,
    price_inr: '999.00',
    billing_period_days: 30,
    max_devices: 5,
    max_jobs_per_month: null,
    is_active: true,
  },
]

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderOwnerApp() {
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
            initialEntries={['/owner']}
            future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
          >
            <AppRoutes />
          </MemoryRouter>
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>,
  )
}

describe('Owner & Staff dashboard', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('hides owner-only actions from STAFF while allowing shared actions, and shows them to SHOP_OWNER', async () => {
    const user = userEvent.setup()
    setTokens('acc-staff', 'ref-staff')

    const pendingEstimated = makeOwnerJob('PENDING', {
      id: 'job-est',
      job_code: 'JOB-EST1',
      total_amount: '0.00',
      page_count_estimated: true,
      owner_note: 'pages not detected, check before accepting',
      items: [
        {
          id: 'item-est',
          original_filename: 'legacy.doc',
          file_size_bytes: 3000,
          total_pages: null,
          selected_pages: null,
          pages_status: 'estimated',
          page_range_spec: 'ALL',
          color_mode: 'BW',
          duplex_mode: 'SINGLE',
          paper_size: 'A4',
          copies: 1,
          calculated_price: '0.00',
        },
      ],
    })

    const samplePayments: OwnerPaymentResponse[] = [
      {
        payment_id: 'pay-1',
        order_id: 'ord-1',
        print_job_id: 'job-1',
        amount: '25.00',
        amount_paise: 2500,
        currency: 'INR',
        payment_status: 'REFUND_PENDING',
        payment_method: 'CASH',
        provider: 'cash',
        provider_order_id: null,
        refund_id: 'ref-1',
        refund_status: 'CASH_REFUND_DUE',
        refund_error_message: null,
        created_at: '2026-12-01T10:00:00Z',
      },
    ]

    let currentRole: 'STAFF' | 'SHOP_OWNER' = 'STAFF'
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(makeStaffOrOwner(currentRole))
      if (url.endsWith('/owner/shop')) return jsonResponse(DEFAULT_SHOP)
      if (url.endsWith('/owner/subscription')) return jsonResponse(makeSub())
      if (url.endsWith('/owner/jobs')) return jsonResponse([pendingEstimated])
      if (url.endsWith('/owner/payments')) return jsonResponse(samplePayments)
      if (url.endsWith('/owner/pricing')) return jsonResponse(DEFAULT_PRICING)
      if (url.endsWith('/owner/devices')) return jsonResponse([])
      if (url.endsWith('/owner/staff')) return jsonResponse([])
      if (url.endsWith('/owner/qr')) {
        return jsonResponse({
          id: 'qr-1',
          shop_id: 'shop-1',
          target_url: 'http://localhost:5173/shop/SHOP1001',
          image_path: 'qr.png',
        })
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    // Render as STAFF
    const { unmount } = renderOwnerApp()
    expect(await screen.findByText('JOB-EST1')).toBeInTheDocument()
    expect(screen.getByText(/pages not detected, check before accepting/i)).toBeInTheDocument()

    expect(screen.queryByRole('button', { name: /mark cash paid/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /save quote/i })).not.toBeInTheDocument()

    // Staff on Payments should not see Mark cash returned
    const sidebar = screen.getByLabelText('Shop navigation sidebar')
    await user.click(within(sidebar).getByRole('button', { name: 'Payments' }))
    expect(await screen.findByText('CASH_REFUND_DUE')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /mark cash returned/i })).not.toBeInTheDocument()

    // Staff on Pricing should not see Save pricing
    await user.click(within(sidebar).getByRole('button', { name: 'Pricing' }))
    expect(await screen.findByText(/read-only view for staff/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /save pricing/i })).not.toBeInTheDocument()

    unmount()

    // Render as SHOP_OWNER
    currentRole = 'SHOP_OWNER'
    setTokens('acc-owner', 'ref-owner')
    renderOwnerApp()
    expect(await screen.findByText('JOB-EST1')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /mark cash paid/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /save quote/i })).toBeInTheDocument()

    const ownerSidebar = screen.getByLabelText('Shop navigation sidebar')
    await user.click(within(ownerSidebar).getByRole('button', { name: 'Payments' }))
    expect(await screen.findByRole('button', { name: /mark cash returned/i })).toBeInTheDocument()
  })

  it('disables Accept when unpaid, asks confirm on Reject, avoids invalid transitions, and handles 410 download', async () => {
    const user = userEvent.setup()
    setTokens('acc-owner', 'ref-owner')

    let jobsState: PrintJobResponse[] = [
      makeOwnerJob('PENDING', { id: 'j-pend', job_code: 'JOB-PEND' }),
      makeOwnerJob('PAID', { id: 'j-paid', job_code: 'JOB-PAID' }),
      makeOwnerJob('ACCEPTED', { id: 'j-acc', job_code: 'JOB-ACPT' }),
      makeOwnerJob('READY', { id: 'j-ready', job_code: 'JOB-RDY1' }),
    ]

    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(makeStaffOrOwner('SHOP_OWNER'))
      if (url.endsWith('/owner/shop')) return jsonResponse(DEFAULT_SHOP)
      if (url.endsWith('/owner/subscription')) return jsonResponse(makeSub())
      if (url.endsWith('/owner/jobs')) return jsonResponse(jobsState)
      if (url.endsWith('/owner/jobs/j-pend/file')) {
        return jsonResponse({ detail: 'Job file has been deleted.' }, 410)
      }
      if (url.endsWith('/owner/jobs/j-paid/status') && init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body)) as { status: JobStatus }
        const updated = makeOwnerJob(body.status, { id: 'j-paid', job_code: 'JOB-PAID' })
        jobsState = jobsState.map((j) => (j.id === 'j-paid' ? updated : j))
        return jsonResponse(updated)
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderOwnerApp()

    // Select PENDING job -> Accept is disabled; invalid transitions (Mark Ready/Completed) absent
    expect(await screen.findByRole('heading', { name: 'JOB-PEND' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^accept$/i })).toBeDisabled()
    expect(screen.queryByRole('button', { name: /mark ready/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /mark completed/i })).not.toBeInTheDocument()

    // Download deleted file -> 410 shows "File already deleted."
    await user.click(screen.getByRole('button', { name: /download file/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/file already deleted/i)

    // Switch to PAID job -> Reject opens ConfirmDialog mentioning refund
    await user.click(screen.getByRole('button', { name: /JOB-PAID/i }))
    expect(await screen.findByRole('heading', { name: 'JOB-PAID' })).toBeInTheDocument()
    const acceptBtn = screen.getByRole('button', { name: /^accept$/i })
    expect(acceptBtn).toBeEnabled()

    await user.click(screen.getByRole('button', { name: /^reject$/i }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/triggers a refund/i)).toBeInTheDocument()
    await user.type(within(dialog).getByLabelText(/reason/i), 'Out of paper')
    await user.click(within(dialog).getByRole('button', { name: /reject job/i }))

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    })

    // Accepted tab -> only Mark Ready and Mark Failed offered (never Accept / Reject / Mark Completed)
    await user.click(screen.getByRole('tab', { name: /accepted/i }))
    expect(await screen.findByRole('heading', { name: 'JOB-ACPT' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /mark ready/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /mark failed/i })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^accept$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /mark completed/i })).not.toBeInTheDocument()

    // Ready tab -> only Mark Completed offered
    await user.click(screen.getByRole('tab', { name: /ready/i }))
    expect(await screen.findByRole('heading', { name: 'JOB-RDY1' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /mark completed/i })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /mark ready/i })).not.toBeInTheDocument()
  })

  it('shows blocked screens for expired trial and suspended shop without raw 403 text', async () => {
    setTokens('acc-owner', 'ref-owner')
    let subStatus: 'EXPIRED' | 'SUSPENDED' = 'EXPIRED'

    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(makeStaffOrOwner('SHOP_OWNER'))
      if (url.endsWith('/owner/shop')) {
        return jsonResponse({ ...DEFAULT_SHOP, is_active: subStatus !== 'SUSPENDED' })
      }
      if (url.endsWith('/owner/subscription')) return jsonResponse(makeSub({ status: subStatus }))
      if (url.endsWith('/plans')) return jsonResponse(SEEDED_PLANS)
      return jsonResponse({ detail: 'Forbidden' }, 403)
    })
    vi.stubGlobal('fetch', fetchMock)

    const { unmount } = renderOwnerApp()
    expect(await screen.findByRole('heading', { name: 'Subscription or trial ended' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /go to subscription/i })).toBeInTheDocument()
    expect(screen.queryByText(/403/)).not.toBeInTheDocument()
    unmount()

    subStatus = 'SUSPENDED'
    renderOwnerApp()
    expect(await screen.findByRole('heading', { name: 'Shop suspended' })).toBeInTheDocument()
    expect(screen.getByText(/contact support/i)).toBeInTheDocument()
    expect(screen.queryByText(/403/)).not.toBeInTheDocument()
  })

  it('shows devices_over_limit banner, live pairing code countdown, and never touches localStorage', async () => {
    const user = userEvent.setup()
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const baseNow = new Date('2026-12-03T12:00:00.000Z')
    vi.setSystemTime(baseNow)
    setTokens('acc-owner', 'ref-owner')

    const existingDevices: DeviceListItemResponse[] = [
      {
        id: 'dev-1',
        device_code: 'DEV-01',
        name: 'Counter PC',
        status: 'ONLINE',
        is_active: true,
        last_seen_at: new Date(baseNow.getTime() - 30_000).toISOString(),
        selected_printer: 'HP LaserJet',
        printers: ['HP LaserJet'],
        created_at: baseNow.toISOString(),
      },
      {
        id: 'dev-2',
        device_code: 'DEV-02',
        name: 'Backup PC',
        status: 'OFFLINE',
        is_active: true,
        last_seen_at: new Date(baseNow.getTime() - 300_000).toISOString(),
        selected_printer: null,
        printers: [],
        created_at: baseNow.toISOString(),
      },
    ]

    let overLimit = true
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(makeStaffOrOwner('SHOP_OWNER'))
      if (url.endsWith('/owner/shop')) return jsonResponse(DEFAULT_SHOP)
      if (url.endsWith('/owner/subscription')) {
        return jsonResponse(
          makeSub({
            devices_used: overLimit ? 3 : 2,
            max_devices: overLimit ? 2 : 5,
            devices_over_limit: overLimit,
          }),
        )
      }
      if (url.endsWith('/owner/jobs')) return jsonResponse([])
      if (url.endsWith('/owner/devices') && init?.method === 'POST') {
        return jsonResponse(
          {
            id: 'dev-3',
            device_code: 'DEV-03',
            name: 'New Desk PC',
            status: 'OFFLINE',
            is_active: true,
            last_seen_at: null,
            pairing_code: 'PAIR-7788-CODE',
            pairing_expires_at: new Date(Date.now() + 600_000).toISOString(),
            created_at: new Date(Date.now()).toISOString(),
          },
          201,
        )
      }
      if (url.endsWith('/owner/devices')) return jsonResponse(existingDevices)
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    const { unmount } = renderOwnerApp()

    expect(await screen.findByText(/devices over plan limit/i)).toBeInTheDocument()
    const sidebar = screen.getByLabelText('Shop navigation sidebar')
    await user.click(within(sidebar).getByRole('button', { name: 'Devices' }))

    expect(await screen.findByText('Online')).toBeInTheDocument()
    expect(screen.getByText('Offline')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /add device/i })).toBeDisabled()
    unmount()

    // Now render within limit so Add device creates a pairing code and ticks countdown
    overLimit = false
    renderOwnerApp()
    const sidebar2 = await screen.findByLabelText('Shop navigation sidebar')
    await user.click(within(sidebar2).getByRole('button', { name: 'Devices' }))

    await user.type(await screen.findByLabelText(/shop pc name/i), 'New Desk PC')
    await user.click(screen.getByRole('button', { name: /add device/i }))

    expect(await screen.findByText('PAIR-7788-CODE')).toBeInTheDocument()
    expect(screen.getByText(/python -m xeroxy_agent pair/i)).toBeInTheDocument()
    expect(screen.getByText(/expires in 10:00/i)).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })
    expect(screen.getByText(/expires in 09:55/i)).toBeInTheDocument()
    expect(window.sessionStorage.getItem('xeroxy_refresh_token')).toBe('ref-owner')
    expect(JSON.stringify(window.sessionStorage)).not.toContain('PAIR-7788-CODE')
  })

  it('validates pricing inputs before PUT and displays subscription plans + demo checkout', async () => {
    const user = userEvent.setup()
    setTokens('acc-owner', 'ref-owner')

    let currentSub = makeSub()
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(makeStaffOrOwner('SHOP_OWNER'))
      if (url.endsWith('/owner/shop')) return jsonResponse(DEFAULT_SHOP)
      if (url.endsWith('/owner/subscription')) return jsonResponse(currentSub)
      if (url.endsWith('/owner/jobs')) return jsonResponse([])
      if (url.endsWith('/owner/pricing') && init?.method === 'PUT') {
        return jsonResponse(DEFAULT_PRICING)
      }
      if (url.endsWith('/owner/pricing')) return jsonResponse(DEFAULT_PRICING)
      if (url.endsWith('/plans')) return jsonResponse(SEEDED_PLANS)
      if (url.endsWith('/owner/subscription/checkout') && init?.method === 'POST') {
        return jsonResponse({
          payment_id: 'subpay-1',
          shop_id: 'shop-1',
          plan_code: 'PRO',
          next_plan_code: null,
          plan_name: 'Pro',
          amount_paise: 99900,
          currency: 'INR',
          provider: 'demo',
          provider_order_id: 'demo_sub_1',
          status: 'CREATED',
          billing_period_days: 30,
        })
      }
      if (url.endsWith('/owner/subscription/demo-confirm') && init?.method === 'POST') {
        currentSub = makeSub({ plan_code: 'PRO', plan_name: 'PRO', max_devices: 5, max_jobs_per_month: null })
        return jsonResponse({
          payment_id: 'subpay-1',
          payment_status: 'PAID',
          plan_code: 'PRO',
          next_plan_code: null,
          subscription_status: 'ACTIVE',
          starts_at: '2026-12-03T00:00:00Z',
          ends_at: '2027-01-02T00:00:00Z',
          days_left: 30,
        })
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderOwnerApp()
    const sidebar = await screen.findByLabelText('Shop navigation sidebar')

    // Pricing validation
    await user.click(within(sidebar).getByRole('button', { name: 'Pricing' }))
    const bwInput = await screen.findByLabelText(/b\/w per page/i)
    await user.clear(bwInput)
    await user.type(bwInput, '-5')
    await user.click(screen.getByRole('button', { name: /save pricing/i }))

    expect(screen.getByText(/cannot be negative/i)).toBeInTheDocument()
    expect(fetchMock.mock.calls.filter(([, i]) => i?.method === 'PUT')).toHaveLength(0)

    // Subscription plan list + demo checkout
    await user.click(within(sidebar).getByRole('button', { name: 'Subscription' }))
    expect(await screen.findByRole('heading', { name: 'Pro' })).toBeInTheDocument()
    expect(screen.getByText('₹999.00')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /choose pro/i }))
    expect(await screen.findByText(/demo payment — no real money used/i)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /confirm demo payment/i }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /renew plan/i })).toBeInTheDocument()
    })
  })
})
