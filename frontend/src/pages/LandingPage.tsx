import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { Input } from '../components/ui/Input'
import { getRoleHomePath, useAuth } from '../context/AuthContext'

export function LandingPage() {
  const { user, isAuthenticated, logout } = useAuth()
  const navigate = useNavigate()
  const [shopCode, setShopCode] = useState('')

  function handleOpenShop(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const cleaned = shopCode.trim().toUpperCase()
    if (!cleaned) {
      return
    }
    navigate(`/shop/${encodeURIComponent(cleaned)}`)
  }

  return (
    <div className="flex min-h-screen flex-col bg-background text-ink">
      <header className="border-b border-surface-border bg-card">
        <div className="mx-auto flex w-full max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <Link
            to="/"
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

          <nav aria-label="Landing navigation" className="flex flex-wrap items-center gap-2">
            {isAuthenticated && user ? (
              <>
                <Link
                  to={getRoleHomePath(user.role)}
                  className="inline-flex min-h-[40px] items-center justify-center rounded-control bg-primary px-3.5 py-2 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
                >
                  Open dashboard
                </Link>
                <Button variant="secondary" onClick={() => void logout()} className="min-h-[40px] px-3 py-1.5">
                  Log out
                </Button>
              </>
            ) : (
              <>
                <Link
                  to="/login"
                  className="rounded-control px-3 py-2 text-sm font-semibold text-ink hover:bg-surface-muted"
                >
                  Log in
                </Link>
                <Link
                  to="/register"
                  className="inline-flex min-h-[40px] items-center justify-center rounded-control bg-primary px-3.5 py-2 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
                >
                  Sign up
                </Link>
              </>
            )}
          </nav>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col justify-center gap-8 px-4 py-10 sm:px-6 sm:py-14">
        <section className="mx-auto max-w-2xl space-y-4 text-center">
          <span className="inline-flex items-center rounded-full border border-primary-border bg-primary-soft px-3 py-1 text-xs font-semibold text-primary">
            Smart Print Shop Platform
          </span>
          <h1 className="text-3xl font-bold tracking-tight text-ink sm:text-4xl">
            Print documents at local shops without USB drives
          </h1>
          <p className="text-base text-ink-muted">
            Scan a print shop&apos;s QR code, upload PDFs, Docs, or photos from your phone, pay in
            seconds, and collect your prints when they are ready.
          </p>
        </section>

        <section className="grid grid-cols-1 gap-5 md:grid-cols-2">
          <Card
            title="For Customers"
            subtitle="Scan the shop QR code at the counter or enter a shop code below."
          >
            <div className="space-y-4">
              <form onSubmit={handleOpenShop} className="space-y-2.5">
                <Input
                  label="Shop code"
                  name="landingShopCode"
                  placeholder="e.g. SHOP1001"
                  value={shopCode}
                  onChange={(e) => setShopCode(e.target.value)}
                />
                <Button type="submit" fullWidth disabled={!shopCode.trim()}>
                  Open shop &amp; print
                </Button>
              </form>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-surface-border pt-3 text-sm">
                <Link to="/register" className="font-semibold text-primary hover:underline">
                  Create customer account
                </Link>
                <Link to="/login" className="font-medium text-ink-muted hover:text-ink hover:underline">
                  Customer login
                </Link>
              </div>
            </div>
          </Card>

          <Card
            title="For Print Shop Owners"
            subtitle="Manage print queues, desktop printer agents, pricing, and staff in one place."
          >
            <div className="space-y-4">
              <ul className="space-y-2 text-sm text-ink-muted">
                <li>• Custom shop QR poster and live per-page pricing.</li>
                <li>• Automatic Windows desktop printing with no manual USB transfers.</li>
                <li>• Counter cash tracking, online payments, and instant refunds.</li>
              </ul>

              <div className="space-y-2.5 border-t border-surface-border pt-3">
                <Link
                  to="/register-shop"
                  className="inline-flex min-h-[44px] w-full items-center justify-center rounded-control bg-primary px-4 py-2.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
                >
                  Register your print shop
                </Link>
                <p className="text-center text-xs text-ink-muted">
                  Already own a shop?{' '}
                  <Link to="/login" className="font-semibold text-primary hover:underline">
                    Sign in to Shop Portal
                  </Link>
                </p>
              </div>
            </div>
          </Card>
        </section>
      </main>

      <footer className="border-t border-surface-border bg-card py-4 text-center text-xs text-ink-subtle">
        Xeroxy Print Shop Platform
      </footer>
    </div>
  )
}
