import type { JobStatus } from '../../types/customer'

interface StatusMeta {
  label: string
  classes: string
}

const STATUS_META: Record<JobStatus, StatusMeta> = {
  PENDING: {
    label: 'PENDING',
    classes: 'border-accent-border bg-accent-soft text-accent-ink',
  },
  PAYMENT_PENDING: {
    label: 'PAYMENT PENDING',
    classes: 'border-accent-border bg-accent-soft text-accent-ink',
  },
  PAID: {
    label: 'PAID',
    classes: 'border-primary-border bg-primary-soft text-primary',
  },
  ACCEPTED: {
    label: 'ACCEPTED',
    classes: 'border-primary-border bg-primary-soft text-primary',
  },
  QUEUED: {
    label: 'QUEUED',
    classes: 'border-primary-border bg-primary-soft text-primary',
  },
  PROCESSING: {
    label: 'PROCESSING',
    classes: 'border-primary-border bg-primary-soft text-primary',
  },
  SUBMITTED_TO_SPOOLER: {
    label: 'PRINTING',
    classes: 'border-primary-border bg-primary-soft text-primary',
  },
  PRINTING: {
    label: 'PRINTING',
    classes: 'border-primary-border bg-primary-soft text-primary',
  },
  READY: {
    label: 'READY',
    classes: 'border-success-border bg-success-soft text-success-ink',
  },
  COMPLETED: {
    label: 'COMPLETED',
    classes: 'border-success-border bg-success-soft text-success-ink',
  },
  REJECTED: {
    label: 'REJECTED',
    classes: 'border-error-border bg-error-soft text-error-ink',
  },
  FAILED: {
    label: 'FAILED',
    classes: 'border-error-border bg-error-soft text-error-ink',
  },
  NEEDS_MANUAL_CHECK: {
    label: 'NEEDS CHECK',
    classes: 'border-accent-border bg-accent-soft text-accent-ink',
  },
  EXPIRED: {
    label: 'EXPIRED',
    classes: 'border-surface-border bg-surface-muted text-ink-muted',
  },
  CANCELLED: {
    label: 'CANCELLED',
    classes: 'border-surface-border bg-surface-muted text-ink-muted',
  },
}

export function JobStatusChip({ status }: { status: JobStatus }) {
  const meta = STATUS_META[status] ?? {
    label: status,
    classes: 'border-surface-border bg-surface-muted text-ink-muted',
  }

  return (
    <span
      data-status={status}
      className={`inline-flex items-center rounded-full border px-2.5 py-1 text-xs font-semibold tracking-wide ${meta.classes}`}
    >
      {meta.label}
    </span>
  )
}
