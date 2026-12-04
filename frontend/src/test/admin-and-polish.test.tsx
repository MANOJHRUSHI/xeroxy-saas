import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRoutes } from '../App'
import { ErrorBoundary } from '../components/ui/ErrorBoundary'
import { ToastProvider } from '../components/ui/Toast'
import { AuthProvider } from '../context/AuthContext'
import { setTokens } from '../lib/api'
import type { AdminShopResponse, AdminSubscriptionResponse } from '../types/admin'
import type { UserResponse, UserRole } from '../types/auth'
import type { PublicPlanResponse } from '../types/owner'

function makeUser(role: UserRole): UserResponse {
  return {
    id: `u-${role.toLowerCase()}`,
    email: `${role.toLowerCase()}@xeroxy.test`,
    mobile: '9876543210',
    full_name: `User ${role}`,
    role,
    is_active: true,
    email_verified: true,
    shop_id: role === 'SHOP_OWNER' || role === 'STAFF' ? 'shop-1' : null,
    shop_code: role === 'SHOP_OWNER' || role === 'STAFF' ? 'SHOP1001' : null,
    created_at: '2026-12-01T00:00:00Z',
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderWithRouter(initialEntries: string[]) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <ErrorBoundary>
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
      </QueryClientProvider>
    </ErrorBoundary>,
  )
}

describe('Admin area, Landing page, ErrorBoundary, and session expiry', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it.each<[UserRole, string]>([
    ['CUSTOMER', 'Customer Portal'],
    ['SHOP_OWNER', 'Shop Operations Portal'],
    ['STAFF', 'Shop Operations Portal'],
  ])('redirects non-admin %s away from /admin', async (role, expectedHeading) => {
    setTokens('acc-nonadmin', 'ref-nonadmin')
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(makeUser(role))
      if (url.endsWith('/customer/jobs') || url.endsWith('/owner/jobs')) return jsonResponse([])
      if (url.endsWith('/owner/shop')) {
        return jsonResponse({
          id: 'shop-1',
          shop_code: 'SHOP1001',
          name: 'Shop 1',
          mobile: '9876543210',
          email: 'shop@test.com',
          address: '12 Main Rd',
          is_active: true,
          supports_a3: false,
          supports_color: true,
          supports_duplex: true,
          allow_cash: false,
          qr_target_url: null,
          pricing: null,
          created_at: '2026-12-01T00:00:00Z',
        })
      }
      if (url.endsWith('/owner/subscription')) {
        return jsonResponse({
          id: 'sub-1',
          shop_id: 'shop-1',
          plan_code: 'FREE_TRIAL',
          next_plan_code: null,
          plan_name: 'FREE_TRIAL',
          plan: null,
          status: 'TRIAL',
          starts_at: '2026-12-01T00:00:00Z',
          ends_at: '2026-12-04T00:00:00Z',
          cancel_at_period_end: false,
          days_left: 3,
          in_grace: false,
          grace_days_left: 0,
          warning: null,
          devices_used: 0,
          max_devices: 5,
          devices_over_limit: false,
          jobs_used_this_month: 0,
          max_jobs_per_month: null,
          usage_period: 'Asia/Kolkata',
        })
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWithRouter(['/admin'])
    expect(
      await screen.findByRole('heading', { name: expectedHeading }, { timeout: 4000 }),
    ).toBeInTheDocument()
  })

  it('supports admin search/filter, suspend/unsuspend (reason required), extend, needs_refund flag, and plan edit with price-change confirm', async () => {
    const user = userEvent.setup()
    setTokens('acc-admin', 'ref-admin')

    let shops: AdminShopResponse[] = [
      {
        id: 'shop-a',
        shop_code: 'SHOP1001',
        name: 'Alpha Prints',
        email: 'alpha@shop.com',
        mobile: '9876543210',
        is_active: true,
        suspended_reason: null,
        message: null,
        owner_id: 'owner-a',
        device_count: 1,
        plan_code: 'BASIC',
        subscription_status: 'ACTIVE',
        subscription_ends_at: '2026-12-30T00:00:00Z',
        created_at: '2026-12-01T00:00:00Z',
      },
      {
        id: 'shop-b',
        shop_code: 'SHOP1002',
        name: 'Beta Copy',
        email: 'beta@shop.com',
        mobile: '9876543211',
        is_active: false,
        suspended_reason: 'Chargeback review',
        message: null,
        owner_id: 'owner-b',
        device_count: 0,
        plan_code: 'STANDARD',
        subscription_status: 'SUSPENDED',
        subscription_ends_at: '2026-12-20T00:00:00Z',
        created_at: '2026-12-01T00:00:00Z',
      },
    ]

    let subs: AdminSubscriptionResponse[] = [
      {
        id: 'sub-a',
        shop_id: 'shop-a',
        shop_code: 'SHOP1001',
        shop_name: 'Alpha Prints',
        plan_code: 'BASIC',
        next_plan_code: null,
        status: 'ACTIVE',
        starts_at: '2026-12-01T00:00:00Z',
        ends_at: '2026-12-30T00:00:00Z',
        cancel_at_period_end: false,
        days_left: 27,
        in_grace: true,
        needs_refund: false,
      },
      {
        id: 'sub-b',
        shop_id: 'shop-b',
        shop_code: 'SHOP1002',
        shop_name: 'Beta Copy',
        plan_code: 'STANDARD',
        next_plan_code: null,
        status: 'SUSPENDED',
        starts_at: '2026-12-01T00:00:00Z',
        ends_at: '2026-12-20T00:00:00Z',
        cancel_at_period_end: false,
        days_left: 0,
        in_grace: false,
        needs_refund: true,
      },
    ]

    let plans: PublicPlanResponse[] = [
      {
        id: 'plan-basic',
        code: 'BASIC',
        name: 'Basic',
        price_paise: 29900,
        price_inr: '299.00',
        billing_period_days: 30,
        max_devices: 1,
        max_jobs_per_month: 300,
        is_active: true,
      },
    ]

    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(makeUser('SUPER_ADMIN'))
      if (url.endsWith('/admin/shops')) return jsonResponse(shops)
      if (url.endsWith('/admin/subscriptions')) return jsonResponse(subs)
      if (url.endsWith('/plans')) return jsonResponse(plans)
      if (url.endsWith('/admin/shops/shop-a/suspend') && init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body)) as { reason: string }
        const updated = {
          ...shops[0],
          is_active: false,
          subscription_status: 'SUSPENDED' as const,
          suspended_reason: body.reason,
          message: 'Shop suspended.',
        }
        shops = [updated, shops[1]]
        return jsonResponse(updated)
      }
      if (url.endsWith('/admin/shops/shop-b/unsuspend') && init?.method === 'PATCH') {
        const updated = {
          ...shops[1],
          is_active: true,
          subscription_status: 'ACTIVE' as const,
          suspended_reason: null,
          message: 'Shop unsuspended and active.',
        }
        shops = [shops[0], updated]
        return jsonResponse(updated)
      }
      if (url.endsWith('/admin/subscriptions/shop-a/extend') && init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body)) as { days: number; reason: string }
        const updated = { ...subs[0], days_left: subs[0].days_left + body.days }
        subs = [updated, subs[1]]
        return jsonResponse(updated)
      }
      if (url.endsWith('/admin/plans/BASIC') && init?.method === 'PATCH') {
        const body = JSON.parse(String(init.body)) as { price_paise: number; name: string }
        plans = [{ ...plans[0], price_paise: body.price_paise, price_inr: (body.price_paise / 100).toFixed(2), name: body.name }]
        return jsonResponse(plans[0])
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWithRouter(['/admin'])
    expect(await screen.findByRole('heading', { name: 'Platform Admin Portal' })).toBeInTheDocument()

    // Extend closes on Escape, and requires reason on submit
    await user.click(await screen.findByRole('button', { name: /extend subscription/i }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    })

    // GRACE filter keeps grace shops visible
    await user.selectOptions(screen.getByLabelText(/^status$/i), 'GRACE')
    expect(screen.getByRole('button', { name: /alpha prints/i })).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText(/^status$/i), 'ALL')

    await user.click(screen.getByRole('button', { name: /extend subscription/i }))
    const extendDialog = await screen.findByRole('dialog')
    await user.click(within(extendDialog).getByRole('button', { name: /confirm extension/i }))
    expect(within(extendDialog).getByText(/at least 3 characters/i)).toBeInTheDocument()

    await user.type(within(extendDialog).getByLabelText(/reason/i), 'Courtesy topup')
    await user.click(within(extendDialog).getByRole('button', { name: /confirm extension/i }))
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    })

    // Suspend requires reason
    await user.click(screen.getByRole('button', { name: /^suspend shop$/i }))
    const suspendDialog = await screen.findByRole('dialog')
    await user.click(within(suspendDialog).getByRole('button', { name: /^suspend shop$/i }))
    expect(within(suspendDialog).getByText(/at least 3 characters/i)).toBeInTheDocument()

    await user.type(within(suspendDialog).getByLabelText(/reason/i), 'Abuse report')
    await user.click(within(suspendDialog).getByRole('button', { name: /^suspend shop$/i }))
    expect(await screen.findByText(/abuse report/i)).toBeInTheDocument()

    // Search + filter finds Beta Copy and unsuspends
    await user.type(screen.getByLabelText(/search shops/i), 'Beta')
    await user.click(screen.getByRole('button', { name: /unsuspend shop/i }))
    const unsuspendDialog = await screen.findByRole('dialog')
    await user.type(within(unsuspendDialog).getByLabelText(/reason/i), 'Issue cleared')
    await user.click(within(unsuspendDialog).getByRole('button', { name: /unsuspend shop/i }))
    expect(await screen.findByText(/shop unsuspended and active/i)).toBeInTheDocument()

    // Subscriptions tab shows Needs refund flag
    const sidebar = screen.getByLabelText('Admin navigation sidebar')
    await user.click(within(sidebar).getByRole('button', { name: 'Subscriptions' }))
    expect(await screen.findByText('Needs refund')).toBeInTheDocument()

    // Plans tab validates negative price, and confirms price change before PATCH
    await user.click(within(sidebar).getByRole('button', { name: 'Plans' }))
    await user.click(await screen.findByRole('button', { name: /edit plan/i }))
    const priceInput = screen.getByLabelText(/price \(inr\)/i)
    await user.clear(priceInput)
    await user.type(priceInput, '-10')
    await user.click(screen.getByRole('button', { name: /save plan/i }))
    expect(screen.getByText(/price must be 0 or higher/i)).toBeInTheDocument()
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes('/admin/plans/'))).toHaveLength(0)

    await user.clear(priceInput)
    await user.type(priceInput, '349')
    await user.click(screen.getByRole('button', { name: /save plan/i }))
    const priceDialog = await screen.findByRole('dialog')
    expect(within(priceDialog).getByText(/confirm plan price change/i)).toBeInTheDocument()
    await user.click(within(priceDialog).getByRole('button', { name: /confirm price change/i }))
    expect(await screen.findByText(/₹349\.00/)).toBeInTheDocument()
  })

  it('renders public landing page at / with customer, shop owner, and auth links', async () => {
    const user = userEvent.setup()
    renderWithRouter(['/'])

    expect(
      await screen.findByRole('heading', {
        name: /print documents at local shops without usb drives/i,
      }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /create customer account/i })).toHaveAttribute(
      'href',
      '/register',
    )
    expect(screen.getByRole('link', { name: /register your print shop/i })).toHaveAttribute(
      'href',
      '/register-shop',
    )
    expect(screen.getByRole('link', { name: /^log in$/i })).toHaveAttribute('href', '/login')

    // Quick shop jump
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ detail: 'Shop not found.' }, 404))
    vi.stubGlobal('fetch', fetchMock)

    await user.type(screen.getByLabelText(/shop code/i), 'SHOP1001')
    await user.click(screen.getByRole('button', { name: /open shop & print/i }))
    expect(await screen.findByRole('heading', { name: 'Shop unavailable' })).toBeInTheDocument()
  })

  it('renders friendly ErrorBoundary fallback without leaking raw error stacks', async () => {
    const user = userEvent.setup()
    const consoleErrSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    let shouldThrow = true

    function Bomb() {
      if (shouldThrow) {
        throw new Error('SECRET_INTERNAL_STACK_DETAIL')
      }
      return <p>Recovered UI</p>
    }

    render(
      <ErrorBoundary>
        <Bomb />
      </ErrorBoundary>,
    )

    expect(screen.getByRole('heading', { name: 'Something went wrong' })).toBeInTheDocument()
    expect(screen.queryByText(/SECRET_INTERNAL_STACK_DETAIL/)).not.toBeInTheDocument()

    shouldThrow = false
    await user.click(screen.getByRole('button', { name: /try again/i }))
    expect(screen.getByText('Recovered UI')).toBeInTheDocument()
    consoleErrSpy.mockRestore()
  })
})
