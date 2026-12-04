import { useEffect, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { useDocumentVisibility } from '../../hooks/useDocumentVisibility'
import { ApiError, ownerApi } from '../../lib/api'
import { formatCurrency, formatFileSize } from '../../lib/jobValidation'
import type { JobStatus, PrintJobResponse } from '../../types/customer'
import type { ShopDetailResponse } from '../../types/owner'
import { JobStatusChip } from '../customer/JobStatusChip'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { Input } from '../ui/Input'
import { useToast } from '../ui/Toast'

export type JobQueueTab = 'new' | 'accepted' | 'printing' | 'ready' | 'done'

const QUEUE_TABS: Array<{ id: JobQueueTab; label: string; statuses: JobStatus[] }> = [
  { id: 'new', label: 'New', statuses: ['PENDING', 'PAYMENT_PENDING', 'PAID'] },
  { id: 'accepted', label: 'Accepted', statuses: ['ACCEPTED', 'QUEUED'] },
  { id: 'printing', label: 'Printing', statuses: ['PRINTING', 'PROCESSING', 'SUBMITTED_TO_SPOOLER'] },
  { id: 'ready', label: 'Ready', statuses: ['READY'] },
  {
    id: 'done',
    label: 'Done',
    statuses: ['COMPLETED', 'REJECTED', 'CANCELLED', 'EXPIRED', 'FAILED', 'NEEDS_MANUAL_CHECK'],
  },
]

export interface OwnerJobsTabProps {
  isOwner: boolean
  shop: ShopDetailResponse | undefined
  onForbiddenBlocked?: () => void
}

export function OwnerJobsTab({ isOwner, shop, onForbiddenBlocked }: OwnerJobsTabProps) {
  const { showToast } = useToast()
  const queryClient = useQueryClient()
  const isTabVisible = useDocumentVisibility()

  const [activeQueueTab, setActiveQueueTab] = useState<JobQueueTab>('new')
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null)
  const [confirmAction, setConfirmAction] = useState<{
    job: PrintJobResponse
    targetStatus: 'REJECTED' | 'FAILED'
  } | null>(null)
  const [quotePages, setQuotePages] = useState('')
  const [quoteAmount, setQuoteAmount] = useState('')
  const [quoteError, setQuoteError] = useState<string | null>(null)
  const [downloadError, setDownloadError] = useState<string | null>(null)
  const [isDownloading, setIsDownloading] = useState(false)

  const { data: jobs, isLoading, isFetching, isError, error, refetch } = useQuery({
    queryKey: ['owner', 'jobs'],
    queryFn: () => ownerApi.listJobs(),
    refetchInterval: isTabVisible ? 15_000 : false,
    refetchIntervalInBackground: false,
  })

  useEffect(() => {
    if (error instanceof ApiError && error.status === 403) {
      onForbiddenBlocked?.()
    }
  }, [error, onForbiddenBlocked])

  const currentTabMeta = QUEUE_TABS.find((t) => t.id === activeQueueTab) || QUEUE_TABS[0]
  const filteredJobs = (jobs || []).filter((job) => currentTabMeta.statuses.includes(job.status))

  useEffect(() => {
    if (filteredJobs.length === 0) {
      if (selectedJobId !== null) {
        setSelectedJobId(null)
      }
      return
    }
    if (!selectedJobId || !filteredJobs.some((j) => j.id === selectedJobId)) {
      setSelectedJobId(filteredJobs[0].id)
    }
  }, [filteredJobs, selectedJobId])

  useEffect(() => {
    setDownloadError(null)
    setQuoteError(null)
    setQuotePages('')
    setQuoteAmount('')
  }, [selectedJobId])

  const statusMutation = useMutation({
    mutationFn: ({
      jobId,
      status,
      message,
    }: {
      jobId: string
      status: JobStatus
      message?: string
    }) => ownerApi.updateJobStatus(jobId, { status, message }),
    onSuccess: (updated) => {
      setConfirmAction(null)
      queryClient.setQueryData<PrintJobResponse[]>(['owner', 'jobs'], (old) =>
        old ? old.map((j) => (j.id === updated.id ? updated : j)) : [updated],
      )
      void queryClient.invalidateQueries({ queryKey: ['owner', 'jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['owner', 'payments'] })
      showToast(`Job ${updated.job_code} updated to ${updated.status}.`, 'success')
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError ? err.message : 'Unable to update job status right now.'
      showToast(msg, 'error')
    },
  })

  const cashPaidMutation = useMutation({
    mutationFn: (jobId: string) => ownerApi.markJobCashPaid(jobId),
    onSuccess: (updated) => {
      queryClient.setQueryData<PrintJobResponse[]>(['owner', 'jobs'], (old) =>
        old ? old.map((j) => (j.id === updated.id ? updated : j)) : [updated],
      )
      void queryClient.invalidateQueries({ queryKey: ['owner', 'jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['owner', 'payments'] })
      showToast(`Marked ${updated.job_code} as paid in cash.`, 'success')
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError ? err.message : 'Could not mark job as cash paid.'
      showToast(msg, 'error')
    },
  })

  const quoteMutation = useMutation({
    mutationFn: ({
      jobId,
      total_pages,
      total_amount,
    }: {
      jobId: string
      total_pages?: number
      total_amount?: number
    }) => ownerApi.quoteJob(jobId, { total_pages, total_amount }),
    onSuccess: (updated) => {
      setQuotePages('')
      setQuoteAmount('')
      setQuoteError(null)
      queryClient.setQueryData<PrintJobResponse[]>(['owner', 'jobs'], (old) =>
        old ? old.map((j) => (j.id === updated.id ? updated : j)) : [updated],
      )
      void queryClient.invalidateQueries({ queryKey: ['owner', 'jobs'] })
      showToast(`Quote saved for ${updated.job_code}.`, 'success')
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError ? err.message : 'Unable to save quote right now.'
      setQuoteError(msg)
      showToast(msg, 'error')
    },
  })

  async function handleDownloadFile(job: PrintJobResponse) {
    setDownloadError(null)
    setIsDownloading(true)
    try {
      const { blob, filename } = await ownerApi.downloadJobFile(job.id)
      const url = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = filename || job.items[0]?.original_filename || `${job.job_code}.pdf`
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
      URL.revokeObjectURL(url)
    } catch (err) {
      if (err instanceof ApiError && err.status === 410) {
        const msg = 'File already deleted.'
        setDownloadError(msg)
        showToast(msg, 'warning')
      } else {
        const msg =
          err instanceof ApiError ? err.message : 'Unable to download file right now.'
        setDownloadError(msg)
        showToast(msg, 'error')
      }
    } finally {
      setIsDownloading(false)
    }
  }

  function handleQuoteSubmit(event: FormEvent<HTMLFormElement>, job: PrintJobResponse) {
    event.preventDefault()
    setQuoteError(null)

    const parsedPages = quotePages.trim() ? Number(quotePages.trim()) : undefined
    const parsedAmount = quoteAmount.trim() ? Number(quoteAmount.trim()) : undefined

    if (parsedPages === undefined && parsedAmount === undefined) {
      setQuoteError('Enter page count or a custom total price.')
      return
    }
    if (
      parsedPages !== undefined &&
      (!Number.isInteger(parsedPages) || parsedPages < 1 || parsedPages > 500)
    ) {
      setQuoteError('Pages must be a whole number between 1 and 500.')
      return
    }
    if (parsedAmount !== undefined && (!Number.isFinite(parsedAmount) || parsedAmount <= 0)) {
      setQuoteError('Price must be greater than zero.')
      return
    }

    quoteMutation.mutate({
      jobId: job.id,
      total_pages: parsedPages,
      total_amount: parsedAmount,
    })
  }

  const selectedJob = filteredJobs.find((j) => j.id === selectedJobId) || null
  const isBusy = statusMutation.isPending || cashPaidMutation.isPending || quoteMutation.isPending

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-bold text-ink">Jobs Queue</h2>
          <p className="text-xs text-ink-muted">
            {isTabVisible ? 'Auto-refreshing every 15s' : 'Polling paused while tab is hidden'}
          </p>
        </div>
        <Button
          variant="secondary"
          loading={isFetching && !isLoading}
          onClick={() => refetch()}
          className="min-h-[40px] px-3 py-1.5"
        >
          Refresh
        </Button>
      </div>

      <div
        role="tablist"
        aria-label="Job queue status tabs"
        className="flex flex-wrap gap-1.5"
      >
        {QUEUE_TABS.map((tab) => {
          const count = (jobs || []).filter((j) => tab.statuses.includes(j.status)).length
          const isActive = tab.id === activeQueueTab
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={(e) => {
                setActiveQueueTab(tab.id)
                e.currentTarget.scrollIntoView?.({ block: 'nearest', inline: 'center' })
              }}
              className={[
                'inline-flex min-h-[40px] shrink-0 items-center gap-1.5 rounded-control border px-3 py-1.5 text-xs font-semibold transition-colors',
                isActive
                  ? 'border-primary bg-primary text-card shadow-soft'
                  : 'border-surface-border bg-card text-ink-muted hover:bg-surface-muted hover:text-ink',
              ].join(' ')}
            >
              <span>{tab.label}</span>
              <span
                className={[
                  'rounded-full px-1.5 py-0.5 text-[11px]',
                  isActive ? 'bg-card/20 text-card' : 'bg-surface-muted text-ink',
                ].join(' ')}
              >
                {count}
              </span>
            </button>
          )
        })}
      </div>

      {isLoading ? (
        <div className="space-y-3">
          {[1, 2].map((n) => (
            <div
              key={n}
              className="animate-pulse space-y-2 rounded-card border border-surface-border bg-card p-4 shadow-soft"
            >
              <div className="h-5 w-32 rounded-control bg-surface-muted" />
              <div className="h-4 w-48 rounded-control bg-surface-muted" />
            </div>
          ))}
        </div>
      ) : isError ? (
        <Card>
          <div className="space-y-3">
            <Alert variant="error">
              {error instanceof ApiError ? error.message : 'Unable to load shop jobs right now.'}
            </Alert>
            <Button variant="secondary" onClick={() => refetch()}>
              Retry
            </Button>
          </div>
        </Card>
      ) : filteredJobs.length === 0 ? (
        <Card
          title={`No jobs in ${currentTabMeta.label}`}
          subtitle="New customer orders matching this filter will appear here automatically."
        >
          <p className="text-sm text-ink-muted">Nothing waiting in this stage right now.</p>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="space-y-2.5 lg:col-span-5">
            {filteredJobs.map((job) => {
              const selected = job.id === selectedJob?.id
              const firstItem = job.items[0]
              return (
                <button
                  key={job.id}
                  type="button"
                  onClick={() => setSelectedJobId(job.id)}
                  className={[
                    'w-full space-y-2 rounded-card border p-3.5 text-left transition-colors shadow-soft',
                    selected
                      ? 'border-primary bg-primary-soft'
                      : 'border-surface-border bg-card hover:bg-surface-muted/50',
                  ].join(' ')}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-bold text-ink">
                      {job.job_number != null ? `#${job.job_number} • ` : ''}
                      {job.job_code}
                    </span>
                    <JobStatusChip status={job.status} />
                  </div>
                  {firstItem ? (
                    <p className="truncate text-xs font-medium text-ink">
                      {firstItem.original_filename}
                    </p>
                  ) : null}
                  <div className="flex items-center justify-between gap-2 text-xs text-ink-muted">
                    <span>
                      {Number(job.total_amount) > 0
                        ? formatCurrency(job.total_amount, job.currency)
                        : 'Quote needed'}
                    </span>
                    <span>{new Date(job.created_at).toLocaleString()}</span>
                  </div>
                </button>
              )
            })}
          </div>

          <div className="lg:col-span-7">
            {selectedJob ? (
              <JobDetailSection
                job={selectedJob}
                isOwner={isOwner}
                shop={shop}
                isBusy={isBusy}
                isDownloading={isDownloading}
                downloadError={downloadError}
                quotePages={quotePages}
                quoteAmount={quoteAmount}
                quoteError={quoteError}
                onQuotePagesChange={setQuotePages}
                onQuoteAmountChange={setQuoteAmount}
                onQuoteSubmit={(e) => handleQuoteSubmit(e, selectedJob)}
                onDownload={() => handleDownloadFile(selectedJob)}
                onAccept={() =>
                  statusMutation.mutate({ jobId: selectedJob.id, status: 'ACCEPTED' })
                }
                onMarkReady={() =>
                  statusMutation.mutate({ jobId: selectedJob.id, status: 'READY' })
                }
                onMarkCompleted={() =>
                  statusMutation.mutate({ jobId: selectedJob.id, status: 'COMPLETED' })
                }
                onOpenReject={() =>
                  setConfirmAction({ job: selectedJob, targetStatus: 'REJECTED' })
                }
                onOpenFailed={() =>
                  setConfirmAction({ job: selectedJob, targetStatus: 'FAILED' })
                }
                onMarkCashPaid={() => cashPaidMutation.mutate(selectedJob.id)}
              />
            ) : null}
          </div>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(confirmAction)}
        title={
          confirmAction?.targetStatus === 'REJECTED'
            ? `Reject ${confirmAction.job.job_code}?`
            : `Mark ${confirmAction?.job.job_code} as failed?`
        }
        description={
          confirmAction?.targetStatus === 'REJECTED'
            ? confirmAction.job.status === 'PAID'
              ? 'This job is already paid. Rejecting it deletes the customer file and triggers a refund automatically.'
              : 'Rejecting this job will cancel it and delete the uploaded file.'
            : 'Mark this print job as failed and record a reason for the customer.'
        }
        confirmLabel={confirmAction?.targetStatus === 'REJECTED' ? 'Reject job' : 'Mark failed'}
        showReasonInput
        reasonLabel="Reason"
        reasonPlaceholder="Explain why (shown in job log)..."
        loading={statusMutation.isPending}
        onCancel={() => setConfirmAction(null)}
        onConfirm={(reason) => {
          if (!confirmAction) return
          statusMutation.mutate({
            jobId: confirmAction.job.id,
            status: confirmAction.targetStatus,
            message: reason,
          })
        }}
      />
    </div>
  )
}

interface JobDetailSectionProps {
  job: PrintJobResponse
  isOwner: boolean
  shop: ShopDetailResponse | undefined
  isBusy: boolean
  isDownloading: boolean
  downloadError: string | null
  quotePages: string
  quoteAmount: string
  quoteError: string | null
  onQuotePagesChange: (v: string) => void
  onQuoteAmountChange: (v: string) => void
  onQuoteSubmit: (e: FormEvent<HTMLFormElement>) => void
  onDownload: () => void
  onAccept: () => void
  onMarkReady: () => void
  onMarkCompleted: () => void
  onOpenReject: () => void
  onOpenFailed: () => void
  onMarkCashPaid: () => void
}

function JobDetailSection({
  job,
  isOwner,
  shop,
  isBusy,
  isDownloading,
  downloadError,
  quotePages,
  quoteAmount,
  quoteError,
  onQuotePagesChange,
  onQuoteAmountChange,
  onQuoteSubmit,
  onDownload,
  onAccept,
  onMarkReady,
  onMarkCompleted,
  onOpenReject,
  onOpenFailed,
  onMarkCashPaid,
}: JobDetailSectionProps) {
  const hasUnknownPages =
    job.items.some((i) => i.total_pages === null) || Number(job.total_amount) <= 0
  const isUnpaid = job.status === 'PENDING'
  const isPaid = job.status === 'PAID'
  const isAcceptedOrPrinting = job.status === 'ACCEPTED' || job.status === 'PRINTING'
  const isReady = job.status === 'READY'

  return (
    <Card>
      <div className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-primary">Job detail</p>
            <h3 className="text-lg font-bold text-ink">
              {job.job_number != null ? `#${job.job_number} • ` : ''}
              {job.job_code}
            </h3>
            <p className="text-xs text-ink-muted">
              Uploaded: {new Date(job.created_at).toLocaleString()}
            </p>
          </div>
          <JobStatusChip status={job.status} />
        </div>

        {job.page_count_estimated ? (
          <Alert variant="warning" title="Estimated or unknown page count">
            {job.owner_note || 'pages not detected, check before accepting'}
          </Alert>
        ) : null}

        {downloadError ? <Alert variant="error">{downloadError}</Alert> : null}

        <div className="grid grid-cols-2 gap-2.5 rounded-control border border-surface-border bg-background p-3 text-xs">
          <div>
            <p className="text-ink-muted">Total price</p>
            <p className="font-bold text-ink">
              {Number(job.total_amount) > 0
                ? formatCurrency(job.total_amount, job.currency)
                : 'Not priced yet'}
            </p>
          </div>
          <div>
            <p className="text-ink-muted">Payment status</p>
            <p className="font-bold text-ink">
              {job.status === 'PENDING' ? 'Unpaid (PENDING)' : 'Paid'}
            </p>
          </div>
        </div>

        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Files</h4>
            <Button
              variant="secondary"
              loading={isDownloading}
              onClick={onDownload}
              className="min-h-[36px] px-3 py-1 text-xs"
            >
              Download file
            </Button>
          </div>
          {job.items.map((item) => (
            <div
              key={item.id}
              className="space-y-1 rounded-control border border-surface-border bg-background p-3 text-xs"
            >
              <p className="truncate font-semibold text-ink">{item.original_filename}</p>
              <p className="text-ink-muted">
                {formatFileSize(item.file_size_bytes)} • Pages:{' '}
                {item.selected_pages ?? item.total_pages ?? 'Unknown'} ({item.pages_status}) •
                Range: {item.page_range_spec}
              </p>
              <p className="text-ink-muted">
                {item.copies} {item.copies === 1 ? 'copy' : 'copies'} •{' '}
                {item.color_mode === 'COLOR' ? 'Color' : 'B/W'} •{' '}
                {item.duplex_mode === 'DOUBLE' ? 'Double-sided' : 'Single-sided'} •{' '}
                {item.paper_size}
              </p>
            </div>
          ))}
        </div>

        {job.customer_phone ? (
          <div className="rounded-control border border-surface-border bg-background p-3 text-xs">
            <p className="font-semibold text-ink">Customer phone</p>
            <p className="mt-0.5 text-ink-muted">{job.customer_phone}</p>
          </div>
        ) : null}

        {job.notes ? (
          <div className="rounded-control border border-surface-border bg-background p-3 text-xs">
            <p className="font-semibold text-ink">Customer note</p>
            <p className="mt-0.5 text-ink-muted">{job.notes}</p>
          </div>
        ) : null}

        {isOwner && isUnpaid && (hasUnknownPages || job.page_count_estimated) ? (
          <form
            onSubmit={onQuoteSubmit}
            className="space-y-3 rounded-control border border-primary-border bg-primary-soft p-3"
          >
            <p className="text-xs font-semibold text-ink">
              Set pages or price (Owner only)
            </p>
            {quoteError ? <Alert variant="error">{quoteError}</Alert> : null}
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              <Input
                label="Total pages"
                name="quotePages"
                type="number"
                min={1}
                max={500}
                placeholder="e.g. 12"
                value={quotePages}
                onChange={(e) => onQuotePagesChange(e.target.value)}
              />
              <Input
                label="Or total price"
                name="quoteAmount"
                type="number"
                min={0.01}
                step="0.01"
                placeholder="e.g. 30.00"
                value={quoteAmount}
                onChange={(e) => onQuoteAmountChange(e.target.value)}
              />
            </div>
            <Button type="submit" variant="primary" loading={isBusy} className="min-h-[38px]">
              Save quote
            </Button>
          </form>
        ) : null}

        <div className="space-y-2 border-t border-surface-border pt-3">
          <p className="text-xs text-ink-muted">
            Transition rule: Paid → Accepted → Ready → Completed (desktop agent updates Accepted →
            Printing automatically).
          </p>

          <div className="flex flex-wrap gap-2">
            {isUnpaid ? (
              <>
                <Button variant="primary" disabled title="Requires payment before accepting">
                  Accept
                </Button>
                <Button variant="danger" disabled={isBusy} onClick={onOpenReject}>
                  Reject
                </Button>
                {isOwner ? (
                  <Button
                    variant="secondary"
                    disabled={isBusy || (!shop?.allow_cash && job.customer_id !== null) || hasUnknownPages}
                    onClick={onMarkCashPaid}
                    title={
                      !shop?.allow_cash && job.customer_id !== null
                        ? 'Enable cash payments in Shop or Pricing settings first'
                        : hasUnknownPages
                          ? 'Set pages or price first'
                          : undefined
                    }
                  >
                    Mark cash paid
                  </Button>
                ) : null}
              </>
            ) : null}

            {isPaid ? (
              <>
                <Button
                  variant="primary"
                  disabled={isBusy || hasUnknownPages}
                  onClick={onAccept}
                >
                  Accept
                </Button>
                <Button variant="danger" disabled={isBusy} onClick={onOpenReject}>
                  Reject
                </Button>
              </>
            ) : null}

            {isAcceptedOrPrinting ? (
              <>
                <Button variant="primary" disabled={isBusy} onClick={onMarkReady}>
                  Mark Ready
                </Button>
                <Button variant="danger" disabled={isBusy} onClick={onOpenFailed}>
                  Mark Failed
                </Button>
              </>
            ) : null}

            {isReady ? (
              <Button variant="primary" disabled={isBusy} onClick={onMarkCompleted}>
                Mark Completed
              </Button>
            ) : null}
          </div>
        </div>
      </div>
    </Card>
  )
}
