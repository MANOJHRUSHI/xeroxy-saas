import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRoutes } from '../App'
import { ToastProvider } from '../components/ui/Toast'
import { AuthProvider } from '../context/AuthContext'
import { setTokens } from '../lib/api'
import type { UserResponse, UserRole } from '../types/auth'

function makeUser(role: UserRole, overrides: Partial<UserResponse> = {}): UserResponse {
  return {
    id: `user-${role.toLowerCase()}`,
    email: `${role.toLowerCase()}@example.com`,
    mobile: '9876543210',
    full_name: `Test ${role}`,
    role,
    is_active: true,
    email_verified: true,
    shop_id: role === 'SHOP_OWNER' || role === 'STAFF' ? 'shop-1' : null,
    shop_code: role === 'SHOP_OWNER' || role === 'STAFF' ? 'SHOP1001' : null,
    created_at: '2026-12-01T00:00:00Z',
    ...overrides,
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderApp(initialEntries: string[]) {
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

describe('Authentication routes, validation, and role redirects', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it.each<[UserRole, string]>([
    ['CUSTOMER', 'Customer Portal'],
    ['SHOP_OWNER', 'Shop Operations Portal'],
    ['STAFF', 'Shop Operations Portal'],
    ['SUPER_ADMIN', 'Platform Admin Portal'],
  ])('logs in %s and redirects to %s', async (role, expectedHeading) => {
    const user = userEvent.setup()
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/auth/login')) {
        return jsonResponse({
          access_token: 'access-123',
          refresh_token: 'refresh-123',
          token_type: 'bearer',
          user: makeUser(role),
        })
      }
      if (url.endsWith('/customer/jobs')) {
        return jsonResponse([])
      }
      if (url.endsWith('/admin/shops') || url.endsWith('/admin/subscriptions') || url.endsWith('/plans')) {
        return jsonResponse([])
      }
      if (url.endsWith('/owner/jobs')) {
        return jsonResponse([])
      }
      if (url.endsWith('/owner/shop')) {
        return jsonResponse({
          id: 'shop-1',
          shop_code: 'SHOP1001',
          name: 'Demo Shop',
          mobile: '9876543210',
          email: 'shop@example.com',
          address: '12 Main Road',
          is_active: true,
          supports_a3: false,
          supports_color: true,
          supports_duplex: true,
          allow_cash: false,
          qr_target_url: 'http://localhost:5173/shop/SHOP1001',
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

    renderApp(['/login'])

    await user.type(await screen.findByLabelText(/email address/i), `${role.toLowerCase()}@example.com`)
    await user.type(screen.getByLabelText(/password/i), 'SecretPass123')
    await user.click(screen.getByRole('button', { name: /sign in/i }))

    expect(await screen.findByRole('heading', { name: expectedHeading })).toBeInTheDocument()
    expect(window.sessionStorage.getItem('xeroxy_refresh_token')).toBe('refresh-123')
  })

  it('shows plain backend error message on failed login and keeps submit enabled afterward', async () => {
    const user = userEvent.setup()
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ detail: 'Invalid email or password.' }, 401))
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/login'])

    await user.type(await screen.findByLabelText(/email address/i), 'bad@example.com')
    await user.type(screen.getByLabelText(/password/i), 'WrongPassword')
    const submitBtn = screen.getByRole('button', { name: /sign in/i })
    await user.click(submitBtn)

    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid email or password.')
    expect(submitBtn).toBeEnabled()
  })

  it('disables submit button while login request is pending', async () => {
    const user = userEvent.setup()
    let resolveFetch!: (value: Response) => void
    const pendingFetch = new Promise<Response>((resolve) => {
      resolveFetch = resolve
    })
    const fetchMock = vi.fn<typeof fetch>((input) => {
      if (String(input).endsWith('/customer/jobs')) {
        return Promise.resolve(jsonResponse([]))
      }
      return pendingFetch
    })
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/login'])

    await user.type(await screen.findByLabelText(/email address/i), 'customer@example.com')
    await user.type(screen.getByLabelText(/password/i), 'SecretPass123')
    const submitBtn = screen.getByRole('button', { name: /sign in/i })
    await user.click(submitBtn)

    await waitFor(() => {
      expect(submitBtn).toBeDisabled()
    })

    resolveFetch(
      jsonResponse({
        access_token: 'a1',
        refresh_token: 'r1',
        token_type: 'bearer',
        user: makeUser('CUSTOMER'),
      }),
    )

    expect(await screen.findByRole('heading', { name: 'Customer Portal' })).toBeInTheDocument()
  })

  it('redirects unauthenticated users from protected routes to /login', async () => {
    renderApp(['/owner'])
    expect(await screen.findByRole('heading', { name: 'Welcome back' })).toBeInTheDocument()
  })

  it('redirects authenticated users away from disallowed role routes to their own portal', async () => {
    setTokens('valid-access', 'valid-refresh')
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/auth/me')) return jsonResponse(makeUser('CUSTOMER'))
      if (url.endsWith('/customer/jobs')) return jsonResponse([])
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/admin'])
    expect(await screen.findByRole('heading', { name: 'Customer Portal' })).toBeInTheDocument()
  })

  it('validates login and registration inputs on the client before calling the backend', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn<typeof fetch>()
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/login'])

    await user.type(await screen.findByLabelText(/email address/i), 'invalid-email')
    await user.click(screen.getByRole('button', { name: /sign in/i }))

    expect(screen.getByText('Please enter a valid email address.')).toBeInTheDocument()
    expect(screen.getByText('Password is required.')).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()

    await user.click(screen.getByRole('link', { name: /create a customer account/i }))
    expect(await screen.findByRole('heading', { name: 'Create customer account' })).toBeInTheDocument()

    await user.type(screen.getByLabelText(/full name/i), 'Aarav')
    await user.type(screen.getByLabelText(/email address/i), 'aarav@example.com')
    await user.type(screen.getByLabelText(/password/i), '🔑'.repeat(19))
    await user.click(screen.getByRole('button', { name: /create account/i }))

    expect(
      screen.getByText('Password must be at most 72 bytes in UTF-8 encoding.'),
    ).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('submits customer registration to /auth/register and redirects to /customer', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/auth/register')) {
        return jsonResponse(
          {
            access_token: 'cust-acc',
            refresh_token: 'cust-ref',
            token_type: 'bearer',
            user: makeUser('CUSTOMER', { email: 'newcust@example.com', full_name: 'Neha Verma' }),
          },
          201,
        )
      }
      if (url.endsWith('/customer/jobs')) return jsonResponse([])
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/register'])

    await user.type(await screen.findByLabelText(/full name/i), 'Neha Verma')
    await user.type(screen.getByLabelText(/email address/i), 'newcust@example.com')
    await user.type(screen.getByLabelText(/mobile number/i), '9876543210')
    await user.type(screen.getByLabelText(/password/i), 'StrongPass123')
    await user.click(screen.getByRole('button', { name: /create account/i }))

    expect(await screen.findByRole('heading', { name: 'Customer Portal' })).toBeInTheDocument()
    const regCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith('/auth/register'))
    expect(JSON.parse(String(regCall?.[1]?.body))).toEqual({
      full_name: 'Neha Verma',
      email: 'newcust@example.com',
      mobile: '9876543210',
      password: 'StrongPass123',
    })
  })

  it('submits shop owner registration to /auth/register-shop and redirects to /owner', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input)
      if (url.endsWith('/auth/register-shop')) {
        return jsonResponse(
          {
            access_token: 'owner-acc',
            refresh_token: 'owner-ref',
            token_type: 'bearer',
            user: makeUser('SHOP_OWNER', { email: 'shop@example.com', full_name: 'Ravi Kumar' }),
            shop_id: 'shop-99',
            shop_code: 'SHOP1099',
            shop_name: 'Campus Prints',
            qr_target_url: 'http://localhost:5173/shop/SHOP1099',
          },
          201,
        )
      }
      if (url.endsWith('/owner/jobs')) return jsonResponse([])
      if (url.endsWith('/owner/shop')) {
        return jsonResponse({
          id: 'shop-99',
          shop_code: 'SHOP1099',
          name: 'Campus Prints',
          mobile: '9876543210',
          email: 'shop@example.com',
          address: '12 College Road',
          is_active: true,
          supports_a3: true,
          supports_color: true,
          supports_duplex: true,
          allow_cash: false,
          qr_target_url: 'http://localhost:5173/shop/SHOP1099',
          pricing: null,
          created_at: '2026-12-01T00:00:00Z',
        })
      }
      if (url.endsWith('/owner/subscription')) {
        return jsonResponse({
          id: 'sub-99',
          shop_id: 'shop-99',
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

    renderApp(['/register-shop'])

    await user.type(await screen.findByLabelText(/shop name/i), 'Campus Prints')
    await user.type(screen.getByLabelText(/owner name/i), 'Ravi Kumar')
    await user.type(screen.getByLabelText(/shop mobile/i), '9876543210')
    await user.type(screen.getByLabelText(/business email/i), 'shop@example.com')
    await user.type(screen.getByLabelText(/shop address/i), '12 College Road, Main Gate')
    await user.type(screen.getByLabelText(/password/i), 'OwnerPass123')
    await user.click(screen.getByLabelText(/a3 size/i))
    await user.click(screen.getByRole('button', { name: /register shop/i }))

    expect(await screen.findByRole('heading', { name: 'Shop Operations Portal' })).toBeInTheDocument()
    const regShopCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith('/auth/register-shop'))
    expect(JSON.parse(String(regShopCall?.[1]?.body))).toMatchObject({
      shop_name: 'Campus Prints',
      owner_name: 'Ravi Kumar',
      mobile: '9876543210',
      email: 'shop@example.com',
      supports_a3: true,
      supports_color: true,
      supports_duplex: true,
    })
  })

  it('submits forgot-password and reset-password and scrubs reset token via history.replaceState', async () => {
    const user = userEvent.setup()
    const replaceStateSpy = vi.spyOn(window.history, 'replaceState')
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse({
          message: 'If an account with that email exists, a password reset link has been sent.',
        }),
      )
      .mockResolvedValueOnce(jsonResponse({ message: 'Password reset successfully.' }))
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/forgot-password'])
    await user.type(await screen.findByLabelText(/email address/i), 'user@example.com')
    await user.click(screen.getByRole('button', { name: /send reset link/i }))

    expect(
      await screen.findByText(/if an account with that email exists, a password reset link has been sent/i),
    ).toBeInTheDocument()

    renderApp(['/reset-password?token=secret-reset-tok'])
    await waitFor(() => {
      expect(replaceStateSpy).toHaveBeenCalledWith(null, '', window.location.pathname)
    })

    await user.type(screen.getByLabelText(/^new password/i), 'UpdatedPass123')
    await user.type(screen.getByLabelText(/confirm new password/i), 'UpdatedPass123')
    await user.click(screen.getByRole('button', { name: /reset password/i }))

    expect(await screen.findByText('Password reset successfully.')).toBeInTheDocument()
    const resetCall = fetchMock.mock.calls[1]
    expect(JSON.parse(String(resetCall?.[1]?.body))).toEqual({
      token: 'secret-reset-tok',
      new_password: 'UpdatedPass123',
    })
  })

  it('verifies email token via POST /auth/verify-email, scrubs token from URL, and handles 404', async () => {
    const replaceStateSpy = vi.spyOn(window.history, 'replaceState')
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ message: 'Email verified successfully.' }))
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/verify-email?token=verify-tok-123'])
    await waitFor(() => {
      expect(replaceStateSpy).toHaveBeenCalledWith(null, '', window.location.pathname)
    })
    expect(await screen.findByText('Email verified successfully.')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/auth/verify-email',
      expect.objectContaining({ method: 'POST' }),
    )

    renderApp(['/nonexistent-page'])
    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeInTheDocument()
  })
})
