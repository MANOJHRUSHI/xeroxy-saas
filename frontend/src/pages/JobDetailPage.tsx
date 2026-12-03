import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { JobPaymentPanel } from '../components/customer/JobPaymentPanel'
import { JobStatusChip } from '../components/customer/JobStatusChip'
import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { useToast } from '../components/ui/Toast'
import { useDocumentVisibility } from '../hooks/useDocumentVisibility'
import { ApiError, customerApi } from '../lib/api'
import { formatCurrency, formatFileSize } from '../lib/jobValidation'
import { JOBS_POLL_INTERVAL_MS } from './MyJobsPage'

function JobDetailSkeleton() {
  return (
    <Card>
      <div className="animate-pulse space-y-4">
        <div className="h-7 w-1/2 rounded-control bg-surface-muted" />
        <div className="h-20 w-full rounded-control bg-surface-muted" />
        <div className="h-24 w-full rounded-control bg-surface-muted" />
      </div>
    </Card>
  )
}

export function JobDetailPage() {
  const { jobId = '' } = useParams<{ jobId: string }>()
  const queryClient = useQueryClient()
  const { showToast } = useToast()
  const isTabVisible = useDocumentVisibility()

  const { data: job, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['customer', 'job', jobId],
    queryFn: () => customerApi.getJob(jobId),
    enabled: Boolean(jobId),
    refetchInterval: isTabVisible ? JOBS_POLL_INTERVAL_MS : false,
    refetchIntervalInBackground: false,
  })

  const cancelMutation = useMutation({
    mutationFn: () => customerApi.cancelJob(jobId),
    onSuccess: (updatedJob) => {
      queryClient.setQueryData(['customer', 'job', updatedJob.id], updatedJob)
      queryClient.invalidateQueries({ queryKey: ['customer', 'jobs'] })
      showToast('Print job cancelled.', 'info')
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Could not cancel this job right now. Please try again.'
      showToast(msg, 'error')
    },
  })

  if (isLoading) {
    return (
      <PageLayout maxWidthClass="max-w-lg">
        <JobDetailSkeleton />
      </PageLayout>
    )
  }

  if (isError || !job) {
    return (
      <PageLayout maxWidthClass="max-w-lg">
        <Card title="Job unavailable" subtitle="We could not load this print job.">
          <div className="space-y-4">
            <Alert variant="error">
              {error instanceof ApiError
                ? error.message
                : 'This print job could not be found or you do not have access to it.'}
            </Alert>
            <div className="flex flex-col gap-2.5 sm:flex-row">
              <Button variant="secondary" onClick={() => refetch()}>
                Retry
              </Button>
              <Link
                to="/customer"
                className="inline-flex min-h-[44px] flex-1 items-center justify-center rounded-control bg-primary px-4 py-2.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
              >
                Back to My jobs
              </Link>
            </div>
          </div>
        </Card>
      </PageLayout>
    )
  }

  return (
    <PageLayout maxWidthClass="max-w-lg">
      <Card>
        <div className="space-y-5">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wide text-primary">
                Shop {job.shop_code}
              </p>
              <h1 className="text-xl font-bold tracking-tight text-ink sm:text-2xl">
                {job.job_code}
              </h1>
            </div>
            <JobStatusChip status={job.status} />
          </div>

          {job.status === 'READY' ? (
            <Alert variant="success" title="Collect from the shop">
              Your prints are finished and ready for pickup at {job.shop_code}. Show job code{' '}
              {job.job_code} at the counter.
            </Alert>
          ) : null}

          {job.status === 'EXPIRED' ? (
            <Alert variant="warning" title="Job expired">
              This unpaid print job expired automatically. No payment was taken.
            </Alert>
          ) : null}

          {job.status === 'REJECTED' ? (
            <Alert variant="error" title="Job rejected">
              The shop could not accept this job. If you paid online, a refund is automatically
              processed to your payment method.
            </Alert>
          ) : null}

          {job.status === 'FAILED' ? (
            <Alert variant="error" title="Printing failed">
              {job.failure_reason ||
                'Printing did not complete. Please check with the shop for a reprint or refund.'}
            </Alert>
          ) : null}

          {job.status === 'CANCELLED' ? (
            <Alert variant="info" title="Job cancelled">
              This print job was cancelled before payment.
            </Alert>
          ) : null}

          {job.page_count_estimated ? (
            <Alert variant="info">
              Page count is estimated ({job.owner_note || 'subject to shop verification'}).
            </Alert>
          ) : null}

          <section aria-label="Files in job" className="space-y-2.5">
            <h2 className="text-sm font-semibold text-ink">Documents</h2>
            <div className="space-y-2">
              {job.items.map((item) => (
                <div
                  key={item.id}
                  className="space-y-1.5 rounded-control border border-surface-border bg-background p-3.5 text-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <p className="min-w-0 truncate text-sm font-semibold text-ink">
                      {item.original_filename}
                    </p>
                    <span className="shrink-0 font-semibold text-ink">
                      {Number(item.calculated_price) > 0
                        ? formatCurrency(item.calculated_price, job.currency)
                        : 'Pending'}
                    </span>
                  </div>
                  <p className="text-ink-muted">
                    Size: {formatFileSize(item.file_size_bytes)} • Pages:{' '}
                    {item.selected_pages ?? item.total_pages ?? 'Unknown'} • Range:{' '}
                    {item.page_range_spec}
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
          </section>

          {job.notes ? (
            <div className="rounded-control border border-surface-border bg-background px-3.5 py-2.5 text-xs">
              <p className="font-semibold text-ink">Your note</p>
              <p className="mt-0.5 text-ink-muted">{job.notes}</p>
            </div>
          ) : null}

          {job.file_deleted ? (
            <p className="text-xs text-ink-subtle">
              Uploaded files for this job have been deleted from storage.
            </p>
          ) : null}

          <JobPaymentPanel
            job={job}
            onPaymentSettled={() => {
              void queryClient.invalidateQueries({ queryKey: ['customer', 'job', job.id] })
              void queryClient.invalidateQueries({ queryKey: ['customer', 'jobs'] })
              void refetch()
            }}
          />

          <div className="flex flex-col gap-2.5 border-t border-surface-border pt-4 sm:flex-row">
            <Link
              to="/customer"
              className="inline-flex min-h-[44px] flex-1 items-center justify-center rounded-control border border-surface-border bg-card px-4 py-2.5 text-sm font-semibold text-ink shadow-soft hover:bg-surface-muted"
            >
              Back to My jobs
            </Link>
            {job.status === 'PENDING' ? (
              <Button
                variant="danger"
                loading={cancelMutation.isPending}
                onClick={() => cancelMutation.mutate()}
              >
                Cancel job
              </Button>
            ) : null}
          </div>
        </div>
      </Card>
    </PageLayout>
  )
}
