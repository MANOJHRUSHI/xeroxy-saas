import { useRef, useState, type FormEvent, type TouchEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { JobStatusChip } from '../components/customer/JobStatusChip'
import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { Input } from '../components/ui/Input'
import { useToast } from '../components/ui/Toast'
import { useAuth } from '../context/AuthContext'
import { useDocumentVisibility } from '../hooks/useDocumentVisibility'
import { ApiError, customerApi } from '../lib/api'
import { formatCurrency } from '../lib/jobValidation'
import type { PrintJobResponse } from '../types/customer'

export const JOBS_POLL_INTERVAL_MS = 15_000

function JobsSkeleton() {
  return (
    <div className="space-y-3">
      {[1, 2, 3].map((item) => (
        <div
          key={item}
          className="animate-pulse space-y-3 rounded-card border border-surface-border bg-card p-4 shadow-soft"
        >
          <div className="flex items-center justify-between gap-2">
            <div className="h-5 w-28 rounded-control bg-surface-muted" />
            <div className="h-6 w-20 rounded-full bg-surface-muted" />
          </div>
          <div className="h-4 w-3/4 rounded-control bg-surface-muted" />
          <div className="h-9 w-full rounded-control bg-surface-muted" />
        </div>
      ))}
    </div>
  )
}

function getJobBanner(job: PrintJobResponse): { variant: 'success' | 'warning' | 'error'; text: string } | null {
  if (job.status === 'READY') {
    return { variant: 'success', text: 'Collect from the shop' }
  }
  if (job.status === 'EXPIRED') {
    return { variant: 'warning', text: 'This unpaid job expired. No payment was charged.' }
  }
  if (job.status === 'REJECTED') {
    return {
      variant: 'error',
      text: 'Rejected by the shop. Any online payment is refunded automatically.',
    }
  }
  if (job.status === 'FAILED') {
    return {
      variant: 'error',
      text: job.failure_reason || 'Printing failed. Please contact the shop for support or refund.',
    }
  }
  return null
}

export function MyJobsPage() {
  const { user } = useAuth()
  const { showToast } = useToast()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const isTabVisible = useDocumentVisibility()

  const [shopLookupCode, setShopLookupCode] = useState('')
  const [cancellingJobId, setCancellingJobId] = useState<string | null>(null)
  const pullStartY = useRef<number | null>(null)
  const [pullPrompt, setPullPrompt] = useState(false)

  const {
    data: jobs,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ['customer', 'jobs'],
    queryFn: customerApi.listJobs,
    refetchInterval: isTabVisible ? JOBS_POLL_INTERVAL_MS : false,
    refetchIntervalInBackground: false,
  })

  const cancelMutation = useMutation({
    mutationFn: (jobId: string) => customerApi.cancelJob(jobId),
    onMutate: (jobId) => {
      setCancellingJobId(jobId)
    },
    onSuccess: (updatedJob) => {
      queryClient.setQueryData(['customer', 'job', updatedJob.id], updatedJob)
      queryClient.invalidateQueries({ queryKey: ['customer', 'jobs'] })
      showToast(`Job ${updatedJob.job_code} cancelled.`, 'info')
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Could not cancel this job right now. Please try again.'
      showToast(msg, 'error')
    },
    onSettled: () => {
      setCancellingJobId(null)
    },
  })

  function handleOpenShop(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const cleaned = shopLookupCode.trim().toUpperCase()
    if (!cleaned) {
      return
    }
    navigate(`/shop/${encodeURIComponent(cleaned)}`)
  }

  function handleTouchStart(event: TouchEvent<HTMLDivElement>) {
    if (window.scrollY === 0) {
      pullStartY.current = event.touches[0]?.clientY ?? null
    }
  }

  function handleTouchMove(event: TouchEvent<HTMLDivElement>) {
    if (pullStartY.current === null) return
    const delta = (event.touches[0]?.clientY ?? 0) - pullStartY.current
    if (delta > 60) {
      setPullPrompt(true)
    }
  }

  function handleTouchEnd() {
    if (pullPrompt) {
      setPullPrompt(false)
      void refetch()
    }
    pullStartY.current = null
  }

  return (
    <PageLayout maxWidthClass="max-w-2xl">
      <div
        className="space-y-5"
        onTouchStart={handleTouchStart}
        onTouchMove={handleTouchMove}
        onTouchEnd={handleTouchEnd}
      >
        <Card>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <h1 className="text-xl font-bold tracking-tight text-ink sm:text-2xl">
                Customer Portal
              </h1>
              <p className="text-sm text-ink-muted">
                Welcome back, {user?.full_name}. Track your print jobs or open a shop by code.
              </p>
            </div>
            <Button
              variant="secondary"
              loading={isFetching && !isLoading}
              onClick={() => refetch()}
            >
              Refresh
            </Button>
          </div>

          {pullPrompt ? (
            <p className="mt-3 text-center text-xs font-medium text-primary">
              Release to refresh print jobs...
            </p>
          ) : null}

          <form
            onSubmit={handleOpenShop}
            className="mt-4 flex flex-col gap-2.5 border-t border-surface-border pt-4 sm:flex-row sm:items-end"
          >
            <div className="flex-1">
              <Input
                label="Open a print shop"
                name="shopLookupCode"
                placeholder="Enter shop code (e.g. SHOP1001)"
                value={shopLookupCode}
                onChange={(e) => setShopLookupCode(e.target.value)}
              />
            </div>
            <Button type="submit" variant="primary" disabled={!shopLookupCode.trim()}>
              Open shop
            </Button>
          </form>
        </Card>

        <section aria-label="My print jobs" className="space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-bold text-ink">My jobs</h2>
            <span className="text-xs text-ink-muted">
              {isTabVisible ? 'Auto-updates every 15s' : 'Paused in background'}
            </span>
          </div>

          {isLoading ? (
            <JobsSkeleton />
          ) : isError ? (
            <Card>
              <div className="space-y-3">
                <Alert variant="error">
                  {error instanceof ApiError
                    ? error.message
                    : 'Unable to load your print jobs right now.'}
                </Alert>
                <Button variant="secondary" onClick={() => refetch()}>
                  Try again
                </Button>
              </div>
            </Card>
          ) : !jobs || jobs.length === 0 ? (
            <Card
              title="No print jobs yet"
              subtitle="Scan a shop QR code or enter a shop code above to upload your first file."
            >
              <p className="text-sm text-ink-muted">
                Your uploaded files, payment status, and pickup updates will appear right here.
              </p>
            </Card>
          ) : (
            <div className="space-y-3">
              {jobs.map((job) => {
                const primaryItem = job.items[0]
                const banner = getJobBanner(job)
                const canCancel = job.status === 'PENDING'

                return (
                  <article
                    key={job.id}
                    className="space-y-3 rounded-card border border-surface-border bg-card p-4 shadow-soft"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <p className="text-sm font-bold text-ink">{job.job_code}</p>
                        <p className="text-xs text-ink-muted">Shop: {job.shop_code}</p>
                      </div>
                      <JobStatusChip status={job.status} />
                    </div>

                    {primaryItem ? (
                      <div className="rounded-control border border-surface-border bg-background px-3 py-2 text-xs">
                        <p className="truncate font-semibold text-ink">
                          {primaryItem.original_filename}
                        </p>
                        <p className="mt-0.5 text-ink-muted">
                          {primaryItem.copies} {primaryItem.copies === 1 ? 'copy' : 'copies'} •{' '}
                          {primaryItem.color_mode === 'COLOR' ? 'Color' : 'B/W'} •{' '}
                          {primaryItem.duplex_mode === 'DOUBLE' ? 'Double-sided' : 'Single-sided'} •{' '}
                          {primaryItem.paper_size}
                        </p>
                      </div>
                    ) : null}

                    {banner ? <Alert variant={banner.variant}>{banner.text}</Alert> : null}

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <p className="text-sm font-bold text-ink">
                        {Number(job.total_amount) > 0
                          ? formatCurrency(job.total_amount, job.currency)
                          : 'Price pending check'}
                      </p>

                      <div className="flex flex-wrap items-center gap-2">
                        {canCancel ? (
                          <Button
                            variant="danger"
                            loading={cancellingJobId === job.id && cancelMutation.isPending}
                            onClick={() => cancelMutation.mutate(job.id)}
                            className="min-h-[40px] px-3 py-1.5"
                          >
                            Cancel
                          </Button>
                        ) : null}
                        <Link
                          to={`/customer/jobs/${job.id}`}
                          className="inline-flex min-h-[40px] items-center justify-center rounded-control bg-primary px-3.5 py-1.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
                        >
                          {job.status === 'PENDING' ? 'Pay & details' : 'View details'}
                        </Link>
                      </div>
                    </div>
                  </article>
                )
              })}
            </div>
          )}
        </section>
      </div>
    </PageLayout>
  )
}
