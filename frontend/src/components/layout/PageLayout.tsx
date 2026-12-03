import type { ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { getRoleHomePath, useAuth } from '../../context/AuthContext'
import { Button } from '../ui/Button'

export interface PageLayoutProps {
  children: ReactNode
  maxWidthClass?: string
}

export function PageLayout({ children, maxWidthClass = 'max-w-md' }: PageLayoutProps) {
  const { user, isAuthenticated, logout } = useAuth()
  const navigate = useNavigate()

  async function handleLogout() {
    await logout()
    navigate('/login', { replace: true })
  }

  return (
    <div className="flex min-h-screen flex-col bg-background text-ink">
      <header className="border-b border-surface-border bg-card">
        <div className="mx-auto flex w-full max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <Link
            to={isAuthenticated && user ? getRoleHomePath(user.role) : '/login'}
            className="inline-flex items-center gap-2.5 rounded-control text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
          >
            <span
              aria-hidden="true"
              className="flex h-9 w-9 items-center justify-center rounded-control bg-primary text-sm font-bold text-card shadow-soft"
            >
              X
            </span>
            <span className="text-base font-bold tracking-tight">Xeroxy</span>
          </Link>

          <nav aria-label="Main navigation" className="flex flex-wrap items-center gap-2">
            {isAuthenticated && user ? (
              <>
                {user.role === 'CUSTOMER' ? (
                  <Link
                    to="/customer"
                    className="rounded-control px-3 py-2 text-sm font-medium text-ink-muted transition-colors hover:bg-surface-muted hover:text-ink"
                  >
                    My jobs
                  </Link>
                ) : null}
                <span className="hidden text-xs font-medium text-ink-muted sm:inline">
                  {user.full_name} ({user.role})
                </span>
                <Button variant="secondary" onClick={handleLogout} className="min-h-[40px] px-3 py-1.5">
                  Log out
                </Button>
              </>
            ) : (
              <>
                <Link
                  to="/login"
                  className="rounded-control px-3 py-2 text-sm font-medium text-ink-muted transition-colors hover:bg-surface-muted hover:text-ink"
                >
                  Log in
                </Link>
                <Link
                  to="/register"
                  className="rounded-control bg-primary px-3 py-2 text-sm font-semibold text-card shadow-soft transition-colors hover:bg-primary-hover"
                >
                  Sign up
                </Link>
              </>
            )}
          </nav>
        </div>
      </header>

      <main className="mx-auto flex w-full flex-1 flex-col justify-center px-4 py-8 sm:px-6 sm:py-12">
        <div className={`mx-auto w-full ${maxWidthClass}`}>{children}</div>
      </main>

      <footer className="border-t border-surface-border bg-card py-4 text-center text-xs text-ink-subtle">
        Xeroxy Print Shop Platform
      </footer>
    </div>
  )
}
