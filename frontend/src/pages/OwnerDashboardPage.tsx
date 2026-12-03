import { useCallback, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'

import { OwnerDevicesTab } from '../components/owner/OwnerDevicesTab'
import { OwnerJobsTab } from '../components/owner/OwnerJobsTab'
import { OwnerPaymentsTab } from '../components/owner/OwnerPaymentsTab'
import { OwnerPricingTab } from '../components/owner/OwnerPricingTab'
import { OwnerShopTab } from '../components/owner/OwnerShopTab'
import { OwnerSubscriptionTab } from '../components/owner/OwnerSubscriptionTab'
import {
  BlockedShopScreen,
  isShopAccessBlocked,
  SubscriptionBanners,
} from '../components/owner/SubscriptionBanners'
import { Button } from '../components/ui/Button'
import { useAuth } from '../context/AuthContext'
import { ownerApi } from '../lib/api'

export type OwnerSectionTab =
  | 'jobs'
  | 'payments'
  | 'pricing'
  | 'devices'
  | 'subscription'
  | 'shop'

const OWNER_TABS: Array<{ id: OwnerSectionTab; label: string; shortLabel: string }> = [
  { id: 'jobs', label: 'Jobs', shortLabel: 'Jobs' },
  { id: 'payments', label: 'Payments', shortLabel: 'Pay' },
  { id: 'pricing', label: 'Pricing', shortLabel: 'Price' },
  { id: 'devices', label: 'Devices', shortLabel: 'PCs' },
  { id: 'subscription', label: 'Subscription', shortLabel: 'Plan' },
  { id: 'shop', label: 'Shop', shortLabel: 'Shop' },
]

export function OwnerDashboardPage() {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const isOwner = user?.role === 'SHOP_OWNER'

  const [activeTab, setActiveTab] = useState<OwnerSectionTab>('jobs')
  const [forbiddenBlocked, setForbiddenBlocked] = useState(false)

  const { data: shop } = useQuery({
    queryKey: ['owner', 'shop'],
    queryFn: ownerApi.getShop,
  })

  const {
    data: subscription,
    isLoading: subLoading,
    isError: subError,
    error: subErrorObj,
  } = useQuery({
    queryKey: ['owner', 'subscription'],
    queryFn: ownerApi.getSubscription,
  })

  const handleGoToSubscription = useCallback(() => {
    setActiveTab('subscription')
  }, [])

  const handleForbiddenBlocked = useCallback(() => {
    setForbiddenBlocked(true)
  }, [])

  async function handleLogout() {
    await logout()
    navigate('/login', { replace: true })
  }

  const isBlocked = isShopAccessBlocked(subscription, shop) || forbiddenBlocked
  const isSuspended = subscription?.status === 'SUSPENDED'
  const showBlockedFullScreen =
    isBlocked && (isSuspended || !isOwner || activeTab !== 'subscription')

  return (
    <div className="flex min-h-screen flex-col bg-background text-ink pb-16 md:pb-0">
      <header className="border-b border-surface-border bg-card">
        <div className="mx-auto flex w-full max-w-6xl items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-2.5">
            <span
              aria-hidden="true"
              className="flex h-9 w-9 items-center justify-center rounded-control bg-primary text-sm font-bold text-card shadow-soft"
            >
              X
            </span>
            <div>
              <h1 className="text-base font-bold tracking-tight text-ink">
                Shop Operations Portal
              </h1>
              <p className="text-xs text-ink-muted">
                {shop ? `${shop.name} (${shop.shop_code})` : user?.full_name} • {user?.role}
              </p>
            </div>
          </div>

          <Button
            variant="secondary"
            onClick={handleLogout}
            className="min-h-[40px] px-3 py-1.5"
          >
            Log out
          </Button>
        </div>
      </header>

      <div className="mx-auto flex w-full max-w-6xl flex-1 gap-6 px-4 py-6 sm:px-6">
        <aside
          aria-label="Shop navigation sidebar"
          className="hidden w-52 shrink-0 flex-col gap-1.5 md:flex"
        >
          {OWNER_TABS.map((tab) => {
            const active = tab.id === activeTab
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={[
                  'flex min-h-[44px] w-full items-center rounded-control border px-3.5 py-2 text-left text-sm font-semibold transition-colors',
                  active
                    ? 'border-primary bg-primary text-card shadow-soft'
                    : 'border-transparent bg-transparent text-ink-muted hover:bg-card hover:text-ink',
                ].join(' ')}
              >
                {tab.label}
              </button>
            )
          })}
        </aside>

        <main className="min-w-0 flex-1 space-y-4">
          <SubscriptionBanners
            subscription={subscription}
            isOwner={isOwner}
            onGoToSubscription={handleGoToSubscription}
          />

          {showBlockedFullScreen ? (
            <BlockedShopScreen
              subscription={subscription}
              isOwner={isOwner}
              onGoToSubscription={handleGoToSubscription}
            />
          ) : activeTab === 'jobs' ? (
            <OwnerJobsTab
              isOwner={isOwner}
              shop={shop}
              onForbiddenBlocked={handleForbiddenBlocked}
            />
          ) : activeTab === 'payments' ? (
            <OwnerPaymentsTab
              isOwner={isOwner}
              onForbiddenBlocked={handleForbiddenBlocked}
            />
          ) : activeTab === 'pricing' ? (
            <OwnerPricingTab
              isOwner={isOwner}
              shop={shop}
              onForbiddenBlocked={handleForbiddenBlocked}
            />
          ) : activeTab === 'devices' ? (
            <OwnerDevicesTab
              isOwner={isOwner}
              subscription={subscription}
              onForbiddenBlocked={handleForbiddenBlocked}
            />
          ) : activeTab === 'subscription' ? (
            <OwnerSubscriptionTab
              isOwner={isOwner}
              subscription={subscription}
              isLoading={subLoading}
              isError={subError}
              error={subErrorObj}
            />
          ) : (
            <OwnerShopTab
              isOwner={isOwner}
              shop={shop}
              onForbiddenBlocked={handleForbiddenBlocked}
            />
          )}
        </main>
      </div>

      <nav
        aria-label="Mobile bottom tab bar"
        className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-6 border-t border-surface-border bg-card shadow-soft-lg md:hidden"
      >
        {OWNER_TABS.map((tab) => {
          const active = tab.id === activeTab
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={[
                'flex min-h-[54px] flex-col items-center justify-center px-1 py-1.5 text-[11px] font-semibold transition-colors',
                active ? 'bg-primary-soft text-primary' : 'text-ink-muted hover:text-ink',
              ].join(' ')}
            >
              <span>{tab.shortLabel}</span>
            </button>
          )
        })}
      </nav>
    </div>
  )
}
