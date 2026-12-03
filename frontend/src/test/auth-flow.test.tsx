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
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(
      jsonResponse({
        access_token: 'access-123',
        refresh_token: 'refresh-123',
        token_type: 'bearer',
        user: makeUser(role),
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/login'])

    await user.type(screen.getByLabelText(/email address/i), `${role.toLowerCase()}@example.com`)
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

    await user.type(screen.getByLabelText(/email address/i), 'bad@example.com')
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
    vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockReturnValueOnce(pendingFetch))

    renderApp(['/login'])

    await user.type(screen.getByLabelText(/email address/i), 'customer@example.com')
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
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(jsonResponse(makeUser('CUSTOMER')))
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/admin'])
    expect(await screen.findByRole('heading', { name: 'Customer Portal' })).toBeInTheDocument()
  })

  it('validates login and registration inputs on the client before calling the backend', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn<typeof fetch>()
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/login'])

    await user.type(screen.getByLabelText(/email address/i), 'invalid-email')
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

  it('verifies email token via POST /auth/verify-email and handles missing route 404', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ message: 'Email verified successfully.' }))
    vi.stubGlobal('fetch', fetchMock)

    renderApp(['/verify-email?token=verify-tok-123'])
    expect(await screen.findByText('Email verified successfully.')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/auth/verify-email',
      expect.objectContaining({ method: 'POST' }),
    )

    renderApp(['/nonexistent-page'])
    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeInTheDocument()
  })
})
