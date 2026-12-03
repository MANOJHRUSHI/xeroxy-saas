import { useEffect, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { ConfirmDialog } from '../components/ui/ConfirmDialog'
import { Input } from '../components/ui/Input'
import { useToast } from '../components/ui/Toast'
import { useAuth } from '../context/AuthContext'
import {
  validateAdminPlanForm,
  validateAdminReason,
  validateExtendDays,
  type AdminPlanFieldErrors,
  type AdminPlanFormValues,
} from '../lib/adminValidation'
import { ApiError, adminApi, plansApi } from '../lib/api'
import { formatCurrency } from '../lib/jobValidation'
import { formatPlanName } from '../lib/planNames'
import type { AdminPlanUpdateRequest, AdminShopResponse } from '../types/admin'
import type { PublicPlanResponse, SubscriptionStatus } from '../types/owner'

type AdminTab = 'shops' | 'subscriptions' | 'plans'

const STATUS_FILTER_OPTIONS: Array<'ALL' | SubscriptionStatus> = [
  'ALL',
  'TRIAL',
  'ACTIVE',
  'GRACE',
  'PAST_DUE',
  'EXPIRED',
  'SUSPENDED',
  'CANCELLED',
]

export function AdminDashboardPage() {
  const { user, logout } = useAuth()
  const { showToast } = useToast()
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  const [activeTab, setActiveTab] = useState<AdminTab>('shops')
  const [searchTerm, setSearchTerm] = useState('')
  const [statusFilter, setStatusFilter] = useState<'ALL' | SubscriptionStatus>('ALL')
  const [selectedShopId, setSelectedShopId] = useState<string | null>(null)

  const [shopAction, setShopAction] = useState<{
    shop: AdminShopResponse
    action: 'suspend' | 'unsuspend'
  } | null>(null)

  const [extendTarget, setExtendTarget] = useState<{
    shopId: string
    shopName: string
    shopCode: string
  } | null>(null)
  const [extendDays, setExtendDays] = useState('30')
  const [extendReason, setExtendReason] = useState('')
  const [extendError, setExtendError] = useState<string | null>(null)

  const [editingPlan, setEditingPlan] = useState<PublicPlanResponse | null>(null)
  const [planForm, setPlanForm] = useState<AdminPlanFormValues>({
    name: '',
    priceInr: '',
    billingPeriodDays: '',
    maxDevices: '',
    maxJobsPerMonth: '',
    isActive: true,
  })
  const [planErrors, setPlanErrors] = useState<AdminPlanFieldErrors>({})
  const [pendingPriceConfirm, setPendingPriceConfirm] = useState<{
    plan: PublicPlanResponse
    payload: AdminPlanUpdateRequest
  } | null>(null)

  const {
    data: shops,
    isLoading: shopsLoading,
    isError: shopsError,
    error: shopsErrorObj,
    refetch: refetchShops,
  } = useQuery({
    queryKey: ['admin', 'shops'],
    queryFn: adminApi.listShops,
  })

  const {
    data: subscriptions,
    isLoading: subsLoading,
    isError: subsError,
    error: subsErrorObj,
    refetch: refetchSubs,
  } = useQuery({
    queryKey: ['admin', 'subscriptions'],
    queryFn: adminApi.listSubscriptions,
  })

  const {
    data: plans,
    isLoading: plansLoading,
    isError: plansError,
    error: plansErrorObj,
    refetch: refetchPlans,
  } = useQuery({
    queryKey: ['public-plans'],
    queryFn: plansApi.listPlans,
  })

  const graceShopIds = new Set(
    (subscriptions || []).filter((sub) => sub.in_grace).map((sub) => sub.shop_id),
  )

  const filteredShops = (shops || []).filter((shop) => {
    const matchesStatus =
      statusFilter === 'ALL'
        ? true
        : statusFilter === 'GRACE'
          ? shop.subscription_status === 'GRACE' || graceShopIds.has(shop.id)
          : shop.subscription_status === statusFilter
    const q = searchTerm.trim().toLowerCase()
    const matchesSearch =
      !q ||
      shop.name.toLowerCase().includes(q) ||
      shop.shop_code.toLowerCase().includes(q) ||
      shop.email.toLowerCase().includes(q) ||
      shop.mobile.toLowerCase().includes(q)
    return matchesStatus && matchesSearch
  })

  useEffect(() => {
    if (filteredShops.length === 0) {
      if (selectedShopId !== null) {
        setSelectedShopId(null)
      }
      return
    }
    if (!selectedShopId || !filteredShops.some((s) => s.id === selectedShopId)) {
      setSelectedShopId(filteredShops[0].id)
    }
  }, [filteredShops, selectedShopId])

  const suspendMutation = useMutation({
    mutationFn: ({ shopId, reason }: { shopId: string; reason: string }) =>
      adminApi.suspendShop(shopId, reason),
    onSuccess: (updated) => {
      setShopAction(null)
      void queryClient.invalidateQueries({ queryKey: ['admin', 'shops'] })
      void queryClient.invalidateQueries({ queryKey: ['admin', 'subscriptions'] })
      showToast(updated.message || `Shop ${updated.shop_code} suspended.`, 'warning')
    },
    onError: (err) => {
      showToast(err instanceof ApiError ? err.message : 'Unable to suspend shop.', 'error')
    },
  })

  const unsuspendMutation = useMutation({
    mutationFn: ({ shopId, reason }: { shopId: string; reason: string }) =>
      adminApi.unsuspendShop(shopId, reason),
    onSuccess: (updated) => {
      setShopAction(null)
      void queryClient.invalidateQueries({ queryKey: ['admin', 'shops'] })
      void queryClient.invalidateQueries({ queryKey: ['admin', 'subscriptions'] })
      showToast(updated.message || `Shop ${updated.shop_code} unsuspended.`, 'success')
    },
    onError: (err) => {
      showToast(err instanceof ApiError ? err.message : 'Unable to unsuspend shop.', 'error')
    },
  })

  const extendMutation = useMutation({
    mutationFn: ({ shopId, days, reason }: { shopId: string; days: number; reason: string }) =>
      adminApi.extendSubscription(shopId, days, reason),
    onSuccess: (updated) => {
      setExtendTarget(null)
      setExtendDays('30')
      setExtendReason('')
      setExtendError(null)
      void queryClient.invalidateQueries({ queryKey: ['admin', 'shops'] })
      void queryClient.invalidateQueries({ queryKey: ['admin', 'subscriptions'] })
      showToast(
        `Extended subscription for ${updated.shop_code} (${updated.days_left} days left).`,
        'success',
      )
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : 'Unable to extend subscription.'
      setExtendError(msg)
      showToast(msg, 'error')
    },
  })

  const updatePlanMutation = useMutation({
    mutationFn: ({ code, payload }: { code: string; payload: AdminPlanUpdateRequest }) =>
      adminApi.updatePlan(code, payload),
    onSuccess: (updated) => {
      setEditingPlan(null)
      setPendingPriceConfirm(null)
      void queryClient.invalidateQueries({ queryKey: ['public-plans'] })
      showToast(`Plan ${formatPlanName(updated.code, updated.name)} updated.`, 'success')
    },
    onError: (err) => {
      setPendingPriceConfirm(null)
      showToast(err instanceof ApiError ? err.message : 'Unable to update plan.', 'error')
    },
  })

  const extendPending = extendMutation.isPending

  useEffect(() => {
    if (!extendTarget) {
      return
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape' && !extendPending) {
        setExtendTarget(null)
      }
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [extendTarget, extendPending])

  function handleExtendSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!extendTarget) return
    setExtendError(null)

    const { error: daysErr, days } = validateExtendDays(extendDays)
    if (daysErr || days === null) {
      setExtendError(daysErr)
      return
    }
    const reasonErr = validateAdminReason(extendReason)
    if (reasonErr) {
      setExtendError(reasonErr)
      return
    }
    extendMutation.mutate({
      shopId: extendTarget.shopId,
      days,
      reason: extendReason.trim(),
    })
  }

  function startEditingPlan(plan: PublicPlanResponse) {
    setEditingPlan(plan)
    setPlanErrors({})
    setPlanForm({
      name: plan.name,
      priceInr: (plan.price_paise / 100).toFixed(2),
      billingPeriodDays: String(plan.billing_period_days),
      maxDevices: String(plan.max_devices),
      maxJobsPerMonth: plan.max_jobs_per_month === null ? '' : String(plan.max_jobs_per_month),
      isActive: plan.is_active,
    })
  }

  function handlePlanSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!editingPlan) return
    const { errors, payload } = validateAdminPlanForm(planForm)
    setPlanErrors(errors)
    if (!payload) return

    if (payload.price_paise !== undefined && payload.price_paise !== editingPlan.price_paise) {
      setPendingPriceConfirm({ plan: editingPlan, payload })
      return
    }
    updatePlanMutation.mutate({ code: editingPlan.code, payload })
  }

  async function handleLogout() {
    await logout()
    navigate('/login', { replace: true })
  }

  const selectedShop = filteredShops.find((s) => s.id === selectedShopId) || null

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
                Platform Admin Portal
              </h1>
              <p className="text-xs text-ink-muted">
                {user?.full_name} • {user?.role}
              </p>
            </div>
          </div>

          <Button
            variant="secondary"
            onClick={() => void handleLogout()}
            className="min-h-[40px] px-3 py-1.5"
          >
            Log out
          </Button>
        </div>
      </header>

      <div className="mx-auto flex w-full max-w-6xl flex-1 gap-6 px-4 py-6 sm:px-6">
        <aside
          aria-label="Admin navigation sidebar"
          className="hidden w-52 shrink-0 flex-col gap-1.5 md:flex"
        >
          {(['shops', 'subscriptions', 'plans'] as AdminTab[]).map((tab) => {
            const label =
              tab === 'shops' ? 'Shops' : tab === 'subscriptions' ? 'Subscriptions' : 'Plans'
            const active = activeTab === tab
            return (
              <button
                key={tab}
                type="button"
                onClick={() => setActiveTab(tab)}
                className={[
                  'flex min-h-[44px] w-full items-center rounded-control border px-3.5 py-2 text-left text-sm font-semibold transition-colors',
                  active
                    ? 'border-primary bg-primary text-card shadow-soft'
                    : 'border-transparent bg-transparent text-ink-muted hover:bg-card hover:text-ink',
                ].join(' ')}
              >
                {label}
              </button>
            )
          })}
        </aside>

        <main className="min-w-0 flex-1 space-y-4">
          {activeTab === 'shops' ? (
            <div className="space-y-4">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
                <div className="flex-1">
                  <Input
                    label="Search shops"
                    name="adminShopSearch"
                    placeholder="Search name, code, email, mobile..."
                    value={searchTerm}
                    onChange={(e) => setSearchTerm(e.target.value)}
                  />
                </div>
                <div className="space-y-1.5 sm:w-48">
                  <label
                    htmlFor="admin-status-filter"
                    className="block text-sm font-medium text-ink"
                  >
                    Status
                  </label>
                  <select
                    id="admin-status-filter"
                    value={statusFilter}
                    onChange={(e) => setStatusFilter(e.target.value as 'ALL' | SubscriptionStatus)}
                    className="block min-h-[44px] w-full rounded-control border border-surface-border bg-card px-3.5 py-2.5 text-sm text-ink shadow-soft focus-visible:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
                  >
                    {STATUS_FILTER_OPTIONS.map((opt) => (
                      <option key={opt} value={opt}>
                        {opt === 'ALL' ? 'All statuses' : opt}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {shopsLoading ? (
                <div className="space-y-3">
                  {[1, 2].map((n) => (
                    <div
                      key={n}
                      className="h-24 animate-pulse rounded-card border border-surface-border bg-card p-4 shadow-soft"
                    />
                  ))}
                </div>
              ) : shopsError ? (
                <Card>
                  <div className="space-y-3">
                    <Alert variant="error">
                      {shopsErrorObj instanceof ApiError
                        ? shopsErrorObj.message
                        : 'Unable to load shops.'}
                    </Alert>
                    <Button variant="secondary" onClick={() => void refetchShops()}>
                      Retry
                    </Button>
                  </div>
                </Card>
              ) : filteredShops.length === 0 ? (
                <Card
                  title="No matching shops"
                  subtitle="Try clearing your search or choosing another status filter."
                >
                  <p className="text-sm text-ink-muted">No shops found.</p>
                </Card>
              ) : (
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
                  <div className="space-y-2.5 lg:col-span-5">
                    {filteredShops.map((shop) => {
                      const isSelected = shop.id === selectedShop?.id
                      return (
                        <button
                          key={shop.id}
                          type="button"
                          onClick={() => setSelectedShopId(shop.id)}
                          className={[
                            'w-full space-y-1.5 rounded-card border p-3.5 text-left shadow-soft transition-colors',
                            isSelected
                              ? 'border-primary bg-primary-soft'
                              : 'border-surface-border bg-card hover:bg-surface-muted/50',
                          ].join(' ')}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-sm font-bold text-ink">{shop.name}</span>
                            <span className="rounded-full border border-surface-border bg-background px-2 py-0.5 text-[11px] font-semibold text-ink">
                              {shop.subscription_status}
                            </span>
                          </div>
                          <p className="text-xs text-ink-muted">
                            {shop.shop_code} • {formatPlanName(shop.plan_code)}
                          </p>
                        </button>
                      )
                    })}
                  </div>

                  <div className="lg:col-span-7">
                    {selectedShop ? (
                      <Card>
                        <div className="space-y-4">
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div>
                              <p className="text-xs font-semibold uppercase tracking-wide text-primary">
                                {selectedShop.shop_code}
                              </p>
                              <h2 className="text-lg font-bold text-ink">{selectedShop.name}</h2>
                            </div>
                            <span
                              className={[
                                'rounded-full border px-2.5 py-1 text-xs font-semibold',
                                selectedShop.subscription_status === 'SUSPENDED'
                                  ? 'border-error-border bg-error-soft text-error-ink'
                                  : 'border-primary-border bg-primary-soft text-primary',
                              ].join(' ')}
                            >
                              {selectedShop.subscription_status}
                            </span>
                          </div>

                          <dl className="grid grid-cols-1 gap-2 rounded-control border border-surface-border bg-background p-3.5 text-xs sm:grid-cols-2">
                            <div>
                              <dt className="text-ink-muted">Email</dt>
                              <dd className="font-semibold text-ink">{selectedShop.email}</dd>
                            </div>
                            <div>
                              <dt className="text-ink-muted">Mobile</dt>
                              <dd className="font-semibold text-ink">{selectedShop.mobile}</dd>
                            </div>
                            <div>
                              <dt className="text-ink-muted">Plan</dt>
                              <dd className="font-semibold text-ink">
                                {formatPlanName(selectedShop.plan_code)}
                              </dd>
                            </div>
                            <div>
                              <dt className="text-ink-muted">Active status / Devices</dt>
                              <dd className="font-semibold text-ink">
                                {selectedShop.is_active ? 'Active' : 'Inactive'} •{' '}
                                {selectedShop.device_count} device(s)
                              </dd>
                            </div>
                          </dl>

                          {selectedShop.suspended_reason ? (
                            <Alert variant="error" title="Suspension reason">
                              {selectedShop.suspended_reason}
                            </Alert>
                          ) : null}

                          <div className="flex flex-wrap gap-2 border-t border-surface-border pt-3">
                            {selectedShop.subscription_status === 'SUSPENDED' ? (
                              <Button
                                variant="primary"
                                onClick={() =>
                                  setShopAction({ shop: selectedShop, action: 'unsuspend' })
                                }
                              >
                                Unsuspend shop
                              </Button>
                            ) : (
                              <>
                                <Button
                                  variant="danger"
                                  onClick={() =>
                                    setShopAction({ shop: selectedShop, action: 'suspend' })
                                  }
                                >
                                  Suspend shop
                                </Button>
                                <Button
                                  variant="secondary"
                                  onClick={() => {
                                    setExtendError(null)
                                    setExtendDays('30')
                                    setExtendReason('')
                                    setExtendTarget({
                                      shopId: selectedShop.id,
                                      shopName: selectedShop.name,
                                      shopCode: selectedShop.shop_code,
                                    })
                                  }}
                                >
                                  Extend subscription
                                </Button>
                              </>
                            )}
                          </div>
                        </div>
                      </Card>
                    ) : null}
                  </div>
                </div>
              )}
            </div>
          ) : activeTab === 'subscriptions' ? (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-lg font-bold text-ink">All Subscriptions</h2>
                <Button
                  variant="secondary"
                  onClick={() => void refetchSubs()}
                  className="min-h-[40px] px-3 py-1.5"
                >
                  Refresh
                </Button>
              </div>

              {subsLoading ? (
                <div className="space-y-2.5">
                  {[1, 2].map((n) => (
                    <div
                      key={n}
                      className="h-24 animate-pulse rounded-card border border-surface-border bg-card p-4 shadow-soft"
                    />
                  ))}
                </div>
              ) : subsError ? (
                <Card>
                  <Alert variant="error">
                    {subsErrorObj instanceof ApiError
                      ? subsErrorObj.message
                      : 'Unable to load subscriptions.'}
                  </Alert>
                </Card>
              ) : !subscriptions || subscriptions.length === 0 ? (
                <Card title="No subscriptions" subtitle="Shop subscriptions will appear here.">
                  <p className="text-sm text-ink-muted">Nothing to display.</p>
                </Card>
              ) : (
                <div className="space-y-3">
                  {subscriptions.map((sub) => (
                    <article
                      key={sub.id}
                      className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-surface-border bg-card p-4 shadow-soft"
                    >
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="text-sm font-bold text-ink">
                            {sub.shop_name} ({sub.shop_code})
                          </p>
                          <span className="rounded-full border border-primary-border bg-primary-soft px-2.5 py-0.5 text-[11px] font-semibold text-primary">
                            {formatPlanName(sub.plan_code)}
                          </span>
                          <span className="rounded-full border border-surface-border bg-background px-2.5 py-0.5 text-[11px] font-semibold text-ink">
                            {sub.status}
                          </span>
                          {sub.needs_refund ? (
                            <span className="rounded-full border border-error-border bg-error-soft px-2.5 py-0.5 text-[11px] font-semibold text-error-ink">
                              Needs refund
                            </span>
                          ) : null}
                        </div>
                        <p className="text-xs text-ink-muted">
                          {sub.days_left} day(s) left
                          {sub.in_grace ? ' • In grace period' : ''}
                          {sub.next_plan_code
                            ? ` • Next: ${formatPlanName(sub.next_plan_code)}`
                            : ''}
                        </p>
                      </div>

                      {sub.status !== 'SUSPENDED' ? (
                        <Button
                          variant="secondary"
                          onClick={() => {
                            setExtendError(null)
                            setExtendDays('30')
                            setExtendReason('')
                            setExtendTarget({
                              shopId: sub.shop_id,
                              shopName: sub.shop_name,
                              shopCode: sub.shop_code,
                            })
                          }}
                          className="min-h-[38px] px-3 py-1 text-xs"
                        >
                          Extend
                        </Button>
                      ) : null}
                    </article>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-lg font-bold text-ink">Subscription Plans</h2>
                <Button
                  variant="secondary"
                  onClick={() => void refetchPlans()}
                  className="min-h-[40px] px-3 py-1.5"
                >
                  Refresh
                </Button>
              </div>

              {plansLoading ? (
                <div className="space-y-2.5">
                  {[1, 2, 3].map((n) => (
                    <div
                      key={n}
                      className="h-24 animate-pulse rounded-card border border-surface-border bg-card p-4 shadow-soft"
                    />
                  ))}
                </div>
              ) : plansError || !plans ? (
                <Alert variant="error">
                  {plansErrorObj instanceof ApiError
                    ? plansErrorObj.message
                    : 'Unable to load plans.'}
                </Alert>
              ) : (
                <div className="space-y-3">
                  {plans.map((plan) => (
                    <Card key={plan.id}>
                      {editingPlan?.id === plan.id ? (
                        <form onSubmit={handlePlanSubmit} noValidate className="space-y-4">
                          <div className="flex items-center justify-between">
                            <h3 className="text-base font-bold text-ink">
                              Editing {formatPlanName(plan.code, plan.name)} ({plan.code})
                            </h3>
                          </div>
                          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                            <Input
                              label="Plan name"
                              name="planName"
                              value={planForm.name}
                              onChange={(e) =>
                                setPlanForm((prev) => ({ ...prev, name: e.target.value }))
                              }
                              error={planErrors.name}
                            />
                            <Input
                              label="Price (INR)"
                              name="planPriceInr"
                              type="number"
                              step="0.01"
                              min={0}
                              value={planForm.priceInr}
                              onChange={(e) =>
                                setPlanForm((prev) => ({ ...prev, priceInr: e.target.value }))
                              }
                              error={planErrors.priceInr}
                            />
                            <Input
                              label="Billing period (days)"
                              name="planDays"
                              type="number"
                              min={1}
                              max={3650}
                              value={planForm.billingPeriodDays}
                              onChange={(e) =>
                                setPlanForm((prev) => ({
                                  ...prev,
                                  billingPeriodDays: e.target.value,
                                }))
                              }
                              error={planErrors.billingPeriodDays}
                            />
                            <Input
                              label="Max devices"
                              name="planDevices"
                              type="number"
                              min={1}
                              max={1000}
                              value={planForm.maxDevices}
                              onChange={(e) =>
                                setPlanForm((prev) => ({ ...prev, maxDevices: e.target.value }))
                              }
                              error={planErrors.maxDevices}
                            />
                            <Input
                              label="Max jobs per month (blank = unlimited)"
                              name="planMaxJobs"
                              type="number"
                              min={1}
                              value={planForm.maxJobsPerMonth}
                              onChange={(e) =>
                                setPlanForm((prev) => ({
                                  ...prev,
                                  maxJobsPerMonth: e.target.value,
                                }))
                              }
                              error={planErrors.maxJobsPerMonth}
                            />
                          </div>

                          <label className="flex min-h-[40px] items-center gap-2 text-sm text-ink">
                            <input
                              type="checkbox"
                              checked={planForm.isActive}
                              onChange={(e) =>
                                setPlanForm((prev) => ({ ...prev, isActive: e.target.checked }))
                              }
                              className="h-4 w-4 accent-primary"
                            />
                            <span>Plan active</span>
                          </label>

                          <div className="flex flex-wrap gap-2">
                            <Button type="submit" loading={updatePlanMutation.isPending}>
                              Save plan
                            </Button>
                            <Button
                              variant="secondary"
                              onClick={() => setEditingPlan(null)}
                              disabled={updatePlanMutation.isPending}
                            >
                              Cancel
                            </Button>
                          </div>
                        </form>
                      ) : (
                        <div className="flex flex-wrap items-center justify-between gap-3">
                          <div className="space-y-1">
                            <div className="flex items-center gap-2">
                              <h3 className="text-base font-bold text-ink">
                                {formatPlanName(plan.code, plan.name)}
                              </h3>
                              <span className="rounded-full border border-primary-border bg-primary-soft px-2 py-0.5 text-[11px] font-semibold text-primary">
                                {plan.code}
                              </span>
                            </div>
                            <p className="text-sm font-semibold text-ink">
                              {formatCurrency(plan.price_inr, 'INR')} / {plan.billing_period_days}{' '}
                              days
                            </p>
                            <p className="text-xs text-ink-muted">
                              {plan.max_devices} device(s) •{' '}
                              {plan.max_jobs_per_month
                                ? `${plan.max_jobs_per_month} jobs/month`
                                : 'Unlimited jobs'}
                            </p>
                          </div>

                          <Button variant="secondary" onClick={() => startEditingPlan(plan)}>
                            Edit plan
                          </Button>
                        </div>
                      )}
                    </Card>
                  ))}
                </div>
              )}
            </div>
          )}
        </main>
      </div>

      <nav
        aria-label="Admin mobile bottom bar"
        className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-3 border-t border-surface-border bg-card shadow-soft-lg md:hidden"
      >
        {(['shops', 'subscriptions', 'plans'] as AdminTab[]).map((tab) => {
          const label =
            tab === 'shops' ? 'Shops' : tab === 'subscriptions' ? 'Subscriptions' : 'Plans'
          const active = activeTab === tab
          return (
            <button
              key={tab}
              type="button"
              onClick={() => setActiveTab(tab)}
              className={[
                'flex min-h-[54px] items-center justify-center px-2 py-2 text-xs font-semibold',
                active ? 'bg-primary-soft text-primary' : 'text-ink-muted hover:text-ink',
              ].join(' ')}
            >
              {label}
            </button>
          )
        })}
      </nav>

      <ConfirmDialog
        open={Boolean(shopAction)}
        title={
          shopAction?.action === 'suspend'
            ? `Suspend ${shopAction.shop.name}?`
            : `Unsuspend ${shopAction?.shop.name}?`
        }
        description={
          shopAction?.action === 'suspend'
            ? 'Suspending blocks all customer jobs, agent printing, and plan payments until an admin unsuspends it.'
            : 'Restores the shop previous active status and unblocks subscription state.'
        }
        confirmLabel={shopAction?.action === 'suspend' ? 'Suspend shop' : 'Unsuspend shop'}
        confirmVariant={shopAction?.action === 'suspend' ? 'danger' : 'primary'}
        showReasonInput
        requireReason
        minReasonLength={3}
        reasonLabel="Reason (required)"
        reasonPlaceholder="Enter audit reason (at least 3 characters)..."
        loading={suspendMutation.isPending || unsuspendMutation.isPending}
        onCancel={() => setShopAction(null)}
        onConfirm={(reason) => {
          if (!shopAction || !reason) return
          if (shopAction.action === 'suspend') {
            suspendMutation.mutate({ shopId: shopAction.shop.id, reason })
          } else {
            unsuspendMutation.mutate({ shopId: shopAction.shop.id, reason })
          }
        }}
      />

      {extendTarget ? (
        <div
          className="fixed inset-0 z-50 flex items-end justify-center bg-ink/40 p-3 sm:items-center sm:p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="extend-dialog-title"
        >
          <form
            onSubmit={handleExtendSubmit}
            noValidate
            className="w-full max-w-md space-y-4 rounded-card border border-surface-border bg-card p-5 shadow-soft-lg"
          >
            <div className="space-y-1">
              <h2 id="extend-dialog-title" className="text-lg font-bold text-ink">
                Extend subscription for {extendTarget.shopName}
              </h2>
              <p className="text-sm text-ink-muted">
                Add bonus days to {extendTarget.shopCode}. Both days and reason are required.
              </p>
            </div>
            {extendError ? <Alert variant="error">{extendError}</Alert> : null}
            <Input
              label="Extra days"
              name="extendDays"
              type="number"
              min={1}
              max={3650}
              value={extendDays}
              onChange={(e) => setExtendDays(e.target.value)}
              required
            />
            <Input
              label="Reason (required)"
              name="extendReason"
              placeholder="e.g. Onboarding courtesy extension"
              value={extendReason}
              onChange={(e) => setExtendReason(e.target.value)}
              required
            />
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <Button
                variant="secondary"
                disabled={extendMutation.isPending}
                onClick={() => setExtendTarget(null)}
              >
                Cancel
              </Button>
              <Button type="submit" variant="primary" loading={extendMutation.isPending}>
                Confirm extension
              </Button>
            </div>
          </form>
        </div>
      ) : null}

      <ConfirmDialog
        open={Boolean(pendingPriceConfirm)}
        title="Confirm plan price change"
        description={
          pendingPriceConfirm
            ? `Change ${formatPlanName(pendingPriceConfirm.plan.code)} price from ${formatCurrency(pendingPriceConfirm.plan.price_inr, 'INR')} to ${formatCurrency((pendingPriceConfirm.payload.price_paise || 0) / 100, 'INR')}? Unpaid checkout orders will use the new price.`
            : ''
        }
        confirmLabel="Confirm price change"
        confirmVariant="primary"
        loading={updatePlanMutation.isPending}
        onCancel={() => setPendingPriceConfirm(null)}
        onConfirm={() => {
          if (!pendingPriceConfirm) return
          updatePlanMutation.mutate({
            code: pendingPriceConfirm.plan.code,
            payload: pendingPriceConfirm.payload,
          })
        }}
      />
    </div>
  )
}
