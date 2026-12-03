import { useEffect, useRef, useState, type FormEvent } from 'react'

import { Button } from './Button'
import { Input } from './Input'

export interface ConfirmDialogProps {
  open: boolean
  title: string
  description: string
  confirmLabel?: string
  cancelLabel?: string
  confirmVariant?: 'primary' | 'danger'
  loading?: boolean
  showReasonInput?: boolean
  requireReason?: boolean
  minReasonLength?: number
  reasonLabel?: string
  reasonPlaceholder?: string
  onCancel: () => void
  onConfirm: (reason?: string) => void
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = 'Confirm',
  cancelLabel = 'Keep',
  confirmVariant = 'danger',
  loading = false,
  showReasonInput = false,
  requireReason = false,
  minReasonLength = 3,
  reasonLabel = 'Reason (optional)',
  reasonPlaceholder = 'Add a short note...',
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  const [reason, setReason] = useState('')
  const [reasonError, setReasonError] = useState<string | null>(null)
  const reasonInputRef = useRef<HTMLInputElement | null>(null)
  const confirmButtonRef = useRef<HTMLButtonElement | null>(null)

  const wasOpenRef = useRef(false)

  useEffect(() => {
    if (!open) {
      if (wasOpenRef.current) {
        setReason('')
        setReasonError(null)
      }
      wasOpenRef.current = false
      return
    }
    wasOpenRef.current = true
    if (showReasonInput) {
      reasonInputRef.current?.focus()
    } else {
      confirmButtonRef.current?.focus()
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape' && !loading) {
        onCancel()
      }
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [open, loading, onCancel, showReasonInput])

  if (!open) {
    return null
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const cleaned = reason.trim()
    if (showReasonInput && requireReason && cleaned.length < minReasonLength) {
      setReasonError(`Please enter a reason of at least ${minReasonLength} characters.`)
      return
    }
    setReasonError(null)
    onConfirm(showReasonInput ? cleaned || undefined : undefined)
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-ink/40 p-3 sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
    >
      <form
        onSubmit={handleSubmit}
        noValidate
        className="w-full max-w-md space-y-4 rounded-card border border-surface-border bg-card p-5 shadow-soft-lg"
      >
        <div className="space-y-1.5">
          <h2 id="confirm-dialog-title" className="text-lg font-bold text-ink">
            {title}
          </h2>
          <p className="text-sm leading-relaxed text-ink-muted">{description}</p>
        </div>

        {showReasonInput ? (
          <Input
            ref={reasonInputRef}
            label={reasonLabel}
            name="confirmReason"
            value={reason}
            maxLength={500}
            required={requireReason}
            placeholder={reasonPlaceholder}
            error={reasonError}
            onChange={(e) => setReason(e.target.value)}
          />
        ) : null}

        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button variant="secondary" disabled={loading} onClick={onCancel}>
            {cancelLabel}
          </Button>
          <Button
            ref={confirmButtonRef}
            type="submit"
            variant={confirmVariant}
            loading={loading}
          >
            {confirmLabel}
          </Button>
        </div>
      </form>
    </div>
  )
}
