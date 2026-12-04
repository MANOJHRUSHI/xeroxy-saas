import { useEffect, useRef, useState, type DragEvent, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'

import { JobStatusChip } from '../components/customer/JobStatusChip'
import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { Input } from '../components/ui/Input'
import { useToast } from '../components/ui/Toast'
import { useDocumentVisibility } from '../hooks/useDocumentVisibility'
import { ApiError, publicUploadApi } from '../lib/api'
import {
  MAX_COPIES,
  MAX_NOTES_LENGTH,
  MIN_COPIES,
  PUBLIC_ALLOWED_UPLOAD_TYPES,
  detectUploadFileType,
  estimateStartingAmount,
  formatCurrency,
  formatFileSize,
  validateCopies,
  validateNotes,
  validateOptionalPhone,
  validatePageRange,
  validateUploadFile,
} from '../lib/jobValidation'
import type {
  ColorMode,
  DuplexMode,
  JobStatus,
  PaperSize,
  PublicJobCreateResponse,
  PublicJobStatusResponse,
} from '../types/customer'

const TERMINAL_STATUSES: JobStatus[] = ['COMPLETED', 'REJECTED', 'CANCELLED', 'EXPIRED', 'FAILED']

function PublicShopLoadingSkeleton() {
  return (
    <Card>
      <div className="animate-pulse space-y-4">
        <div className="h-7 w-2/3 rounded-control bg-surface-muted" />
        <div className="h-4 w-1/3 rounded-control bg-surface-muted" />
        <div className="h-28 w-full rounded-card bg-surface-muted" />
        <div className="grid grid-cols-2 gap-3">
          <div className="h-11 rounded-control bg-surface-muted" />
          <div className="h-11 rounded-control bg-surface-muted" />
        </div>
        <div className="h-12 w-full rounded-control bg-surface-muted" />
      </div>
    </Card>
  )
}

export function PublicUploadPage() {
  const { slug = '' } = useParams<{ slug: string }>()
  const normalizedSlug = slug.trim().toUpperCase()
  const { showToast } = useToast()
  const isTabVisible = useDocumentVisibility()

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const cameraInputRef = useRef<HTMLInputElement | null>(null)

  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [isDragging, setIsDragging] = useState(false)
  const [copies, setCopies] = useState('1')
  const [colorMode, setColorMode] = useState<ColorMode>('BW')
  const [duplexMode, setDuplexMode] = useState<DuplexMode>('SINGLE')
  const [paperSize, setPaperSize] = useState<PaperSize>('A4')
  const [pageRange, setPageRange] = useState('')
  const [customerPhone, setCustomerPhone] = useState('')
  const [notes, setNotes] = useState('')

  const [fileError, setFileError] = useState<string | null>(null)
  const [copiesError, setCopiesError] = useState<string | null>(null)
  const [pageRangeError, setPageRangeError] = useState<string | null>(null)
  const [phoneError, setPhoneError] = useState<string | null>(null)
  const [notesError, setNotesError] = useState<string | null>(null)
  const [serverError, setServerError] = useState<string | null>(null)
  const [uploadProgress, setUploadProgress] = useState<number | null>(null)

  const [submittedJob, setSubmittedJob] = useState<PublicJobCreateResponse | null>(null)

  const {
    data: shop,
    isLoading: shopLoading,
    isError: shopIsError,
    error: shopError,
    refetch: refetchShop,
  } = useQuery({
    queryKey: ['public-upload-shop', normalizedSlug],
    queryFn: () => publicUploadApi.getShop(normalizedSlug),
    enabled: Boolean(normalizedSlug),
    retry: false,
  })

  useEffect(() => {
    if (!selectedFile) {
      setPreviewUrl(null)
      return
    }
    const type = detectUploadFileType(selectedFile)
    if (type !== 'jpg' && type !== 'png') {
      setPreviewUrl(null)
      return
    }
    const objectUrl = URL.createObjectURL(selectedFile)
    setPreviewUrl(objectUrl)
    return () => {
      URL.revokeObjectURL(objectUrl)
    }
  }, [selectedFile])

  const statusQuery = useQuery<PublicJobStatusResponse>({
    queryKey: [
      'public-job-status',
      normalizedSlug,
      submittedJob?.job_number,
      submittedJob?.status_token,
    ],
    queryFn: () =>
      publicUploadApi.getJobStatus(
        normalizedSlug,
        submittedJob!.job_number,
        submittedJob!.status_token,
      ),
    enabled: Boolean(submittedJob),
    retry: false,
    refetchInterval: (query) => {
      if (!submittedJob || !isTabVisible) {
        return false
      }
      const currentStatus = query.state.data?.status ?? submittedJob.status
      return TERMINAL_STATUSES.includes(currentStatus) ? false : 10_000
    },
  })

  const createMutation = useMutation({
    mutationFn: (formData: FormData) =>
      publicUploadApi.createJob(normalizedSlug, formData, setUploadProgress),
    onSuccess: (created) => {
      setUploadProgress(100)
      setSubmittedJob(created)
      setServerError(null)
      showToast(`Job #${created.job_number} uploaded. Tell the shop this number.`, 'success')
    },
    onError: (err) => {
      setUploadProgress(null)
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Could not upload your file right now. Please check your connection and try again.'
      setServerError(msg)
      showToast(msg, 'error')
    },
  })

  const maxUploadMb = shop?.max_upload_mb || 20
  const selectedFileType = detectUploadFileType(selectedFile)

  function handleFilePicked(file: File | null) {
    setServerError(null)
    if (!file) {
      return
    }
    const err = validateUploadFile(file, {
      allowedTypes: PUBLIC_ALLOWED_UPLOAD_TYPES,
      maxUploadMb,
    })
    setSelectedFile(file)
    setFileError(err)
    if (detectUploadFileType(file) !== 'pdf') {
      setPageRange('')
      setPageRangeError(null)
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setIsDragging(false)
    handleFilePicked(event.dataTransfer.files?.[0] || null)
  }

  function handleResetForAnother() {
    setSubmittedJob(null)
    setSelectedFile(null)
    setFileError(null)
    setCopies('1')
    setPageRange('')
    setPageRangeError(null)
    setNotes('')
    setNotesError(null)
    setServerError(null)
    setUploadProgress(null)
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setServerError(null)

    const nextFileError = validateUploadFile(selectedFile, {
      allowedTypes: PUBLIC_ALLOWED_UPLOAD_TYPES,
      maxUploadMb,
    })
    const parsedCopies = Number(copies)
    const nextCopiesError = validateCopies(parsedCopies)
    const nextPageRangeError =
      selectedFileType === 'pdf' ? validatePageRange(pageRange, selectedFileType) : null
    const nextPhoneError = validateOptionalPhone(customerPhone)
    const nextNotesError = validateNotes(notes)

    setFileError(nextFileError)
    setCopiesError(nextCopiesError)
    setPageRangeError(nextPageRangeError)
    setPhoneError(nextPhoneError)
    setNotesError(nextNotesError)

    if (
      nextFileError ||
      nextCopiesError ||
      nextPageRangeError ||
      nextPhoneError ||
      nextNotesError ||
      !selectedFile
    ) {
      return
    }

    const formData = new FormData()
    formData.append('file', selectedFile)
    formData.append('copies', String(parsedCopies))
    formData.append('color_mode', colorMode)
    formData.append('duplex_mode', duplexMode)
    formData.append('paper_size', paperSize)
    formData.append('page_range', pageRange.trim() || 'ALL')
    if (customerPhone.trim()) {
      formData.append('customer_phone', customerPhone.trim())
    }
    if (notes.trim()) {
      formData.append('notes', notes.trim())
    }

    setUploadProgress(0)
    createMutation.mutate(formData)
  }

  if (shopLoading) {
    return (
      <PageLayout maxWidthClass="max-w-lg">
        <PublicShopLoadingSkeleton />
      </PageLayout>
    )
  }

  if (shopIsError || !shop || !shop.is_active) {
    const offlineMessage =
      shopError instanceof ApiError && shopError.status !== 404
        ? shopError.message
        : `Print shop "${normalizedSlug || 'UNKNOWN'}" is offline or could not be found.`
    return (
      <PageLayout maxWidthClass="max-w-lg">
        <Card
          title="Shop offline or unavailable"
          subtitle="This shop cannot accept new uploads right now."
        >
          <div className="space-y-4">
            <Alert variant="warning">{offlineMessage}</Alert>
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => refetchShop()}>
                Try again
              </Button>
              <Link
                to="/"
                className="inline-flex min-h-[44px] items-center justify-center rounded-control border border-surface-border bg-card px-4 py-2 text-sm font-semibold text-ink hover:bg-surface-muted"
              >
                Go home
              </Link>
            </div>
          </div>
        </Card>
      </PageLayout>
    )
  }

  if (submittedJob) {
    const liveStatus = statusQuery.data?.status ?? submittedJob.status
    const liveFailureReason = statusQuery.data?.failure_reason ?? null
    const liveTotal = statusQuery.data?.total_amount ?? submittedJob.total_amount

    return (
      <PageLayout maxWidthClass="max-w-lg">
        <Card>
          <div className="space-y-5 text-center">
            <p className="text-xs font-semibold uppercase tracking-wide text-primary">
              {submittedJob.shop_name}
            </p>
            <div className="rounded-card border-2 border-primary-border bg-primary-soft px-4 py-6">
              <p className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
                Your job number
              </p>
              <p
                data-testid="public-job-number"
                className="mt-1 text-5xl font-extrabold tracking-tight text-primary"
              >
                #{submittedJob.job_number}
              </p>
              <p className="mt-2 text-base font-bold text-ink">Tell the shop this number</p>
              <p className="mt-1 text-xs text-ink-muted">Reference: {submittedJob.job_code}</p>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-surface-border bg-background px-4 py-3 text-left">
              <div>
                <p className="text-xs font-semibold text-ink-muted">Current status</p>
                <div className="mt-1">
                  <JobStatusChip status={liveStatus} />
                </div>
              </div>
              <Button
                variant="secondary"
                loading={statusQuery.isFetching}
                onClick={() => statusQuery.refetch()}
                className="min-h-[38px] px-3 py-1.5 text-xs"
              >
                Refresh status
              </Button>
            </div>

            {liveStatus === 'READY' ? (
              <Alert variant="success">Your prints are ready! Collect them at the counter.</Alert>
            ) : liveFailureReason ? (
              <Alert variant="error">{liveFailureReason}</Alert>
            ) : null}

            <dl className="divide-y divide-surface-border rounded-control border border-surface-border bg-background text-left text-xs">
              <div className="flex items-center justify-between gap-3 px-3.5 py-2.5">
                <dt className="text-ink-muted">File</dt>
                <dd className="max-w-[65%] truncate font-semibold text-ink">
                  {submittedJob.original_filename}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3 px-3.5 py-2.5">
                <dt className="text-ink-muted">Options</dt>
                <dd className="font-semibold text-ink">
                  {submittedJob.copies} {submittedJob.copies === 1 ? 'copy' : 'copies'} •{' '}
                  {submittedJob.color_mode === 'COLOR' ? 'Color' : 'B/W'} •{' '}
                  {submittedJob.duplex_mode === 'DOUBLE' ? 'Double-sided' : 'Single-sided'} •{' '}
                  {submittedJob.paper_size}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-3 px-3.5 py-2.5">
                <dt className="text-ink-muted">Estimated total</dt>
                <dd className="font-bold text-ink">
                  {formatCurrency(liveTotal, submittedJob.currency)}
                </dd>
              </div>
            </dl>

            <Button fullWidth variant="secondary" onClick={handleResetForAnother}>
              Upload another file
            </Button>
          </div>
        </Card>
      </PageLayout>
    )
  }

  const parsedCopies = Number(copies)
  const validCopies = Number.isInteger(parsedCopies) && parsedCopies >= 1 ? parsedCopies : 1
  const estAmount = estimateStartingAmount(shop.pricing, {
    colorMode,
    duplexMode,
    paperSize,
    copies: validCopies,
  })

  return (
    <PageLayout maxWidthClass="max-w-lg">
      <Card>
        <form onSubmit={handleSubmit} noValidate className="space-y-5">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wide text-primary">
                Quick Print Upload
              </p>
              <h1 className="text-2xl font-bold tracking-tight text-ink">{shop.name}</h1>
              <p className="mt-1 text-xs text-ink-muted">
                No login needed. Upload your file and tell the counter your job number.
              </p>
            </div>
            <span className="rounded-full border border-primary-border bg-primary-soft px-3 py-1 text-xs font-semibold text-primary">
              {shop.slug}
            </span>
          </div>

          {serverError ? <Alert variant="error">{serverError}</Alert> : null}

          <div
            onDragOver={(e) => {
              e.preventDefault()
              setIsDragging(true)
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={handleDrop}
            className={[
              'rounded-card border-2 border-dashed p-5 text-center transition-colors',
              isDragging
                ? 'border-primary bg-primary-soft'
                : 'border-surface-border bg-background',
            ].join(' ')}
          >
            <input
              ref={fileInputRef}
              id="public-file-input"
              aria-label="Choose file to upload"
              type="file"
              accept=".pdf,.docx,.jpg,.jpeg,.png"
              className="hidden"
              onChange={(e) => handleFilePicked(e.target.files?.[0] || null)}
            />
            <input
              ref={cameraInputRef}
              aria-label="Take a photo to print"
              type="file"
              accept="image/*"
              capture="environment"
              className="hidden"
              onChange={(e) => handleFilePicked(e.target.files?.[0] || null)}
            />

            <div className="space-y-3">
              <Button
                type="button"
                fullWidth
                variant="primary"
                onClick={() => fileInputRef.current?.click()}
                className="min-h-[52px] text-base"
              >
                {selectedFile ? 'Change file' : 'Choose file to print'}
              </Button>
              <Button
                type="button"
                fullWidth
                variant="secondary"
                onClick={() => cameraInputRef.current?.click()}
              >
                Take a photo
              </Button>
              <p className="text-xs text-ink-muted">
                PDF, DOCX, JPG, or PNG • Max {maxUploadMb} MB
              </p>
            </div>

            {selectedFile ? (
              <div className="mt-4 flex items-center gap-3 rounded-control border border-surface-border bg-card p-3 text-left">
                {previewUrl ? (
                  <img
                    src={previewUrl}
                    alt="Selected preview"
                    className="h-12 w-12 rounded-control object-cover"
                  />
                ) : null}
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-semibold text-ink">{selectedFile.name}</p>
                  <p className="text-xs text-ink-muted">{formatFileSize(selectedFile.size)}</p>
                </div>
              </div>
            ) : null}
          </div>
          {fileError ? <Alert variant="error">{fileError}</Alert> : null}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Input
              label="Copies"
              name="copies"
              type="number"
              min={MIN_COPIES}
              max={MAX_COPIES}
              value={copies}
              onChange={(e) => setCopies(e.target.value)}
              error={copiesError}
            />

            <div className="space-y-1.5">
              <label htmlFor="public-color-mode" className="block text-xs font-semibold text-ink">
                Color
              </label>
              <select
                id="public-color-mode"
                value={colorMode}
                onChange={(e) => setColorMode(e.target.value as ColorMode)}
                className="min-h-[44px] w-full rounded-control border border-surface-border bg-card px-3 text-sm text-ink focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
              >
                <option value="BW">
                  Black &amp; White ({formatCurrency(shop.pricing.bw_per_page, shop.pricing.currency)}/pg)
                </option>
                {shop.supports_color ? (
                  <option value="COLOR">
                    Color ({formatCurrency(shop.pricing.color_per_page, shop.pricing.currency)}/pg)
                  </option>
                ) : null}
              </select>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="public-duplex-mode" className="block text-xs font-semibold text-ink">
                Sides
              </label>
              <select
                id="public-duplex-mode"
                value={duplexMode}
                onChange={(e) => setDuplexMode(e.target.value as DuplexMode)}
                className="min-h-[44px] w-full rounded-control border border-surface-border bg-card px-3 text-sm text-ink focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
              >
                <option value="SINGLE">Single-sided</option>
                {shop.supports_duplex ? <option value="DOUBLE">Double-sided</option> : null}
              </select>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="public-paper-size" className="block text-xs font-semibold text-ink">
                Paper size
              </label>
              <select
                id="public-paper-size"
                value={paperSize}
                onChange={(e) => setPaperSize(e.target.value as PaperSize)}
                className="min-h-[44px] w-full rounded-control border border-surface-border bg-card px-3 text-sm text-ink focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
              >
                <option value="A4">A4</option>
                {shop.supports_a3 ? <option value="A3">A3</option> : null}
              </select>
            </div>
          </div>

          {selectedFileType === 'pdf' ? (
            <Input
              label="Page range (optional)"
              name="pageRange"
              placeholder="ALL (or e.g. 1-5, 8)"
              value={pageRange}
              onChange={(e) => setPageRange(e.target.value)}
              error={pageRangeError}
            />
          ) : selectedFile ? (
            <p className="text-xs text-ink-muted">
              All pages/slides in this {selectedFileType?.toUpperCase()} file will be printed.
            </p>
          ) : null}

          <Input
            label="Phone number (optional)"
            name="customerPhone"
            type="tel"
            placeholder="Optional — so the shop can call when ready"
            value={customerPhone}
            onChange={(e) => setCustomerPhone(e.target.value)}
            error={phoneError}
          />

          <Input
            label="Note for shop (optional)"
            name="notes"
            maxLength={MAX_NOTES_LENGTH}
            placeholder="e.g. Spiral binding or staple corner"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            error={notesError}
          />

          {uploadProgress !== null && createMutation.isPending ? (
            <div className="space-y-1">
              <div className="h-2 w-full overflow-hidden rounded-full bg-surface-muted">
                <div
                  className="h-full bg-primary transition-all"
                  style={{ width: `${uploadProgress}%` }}
                />
              </div>
              <p className="text-xs text-ink-muted">Uploading... {uploadProgress}%</p>
            </div>
          ) : null}

          <div className="flex items-center justify-between rounded-control border border-surface-border bg-background px-3.5 py-2.5 text-xs">
            <span className="text-ink-muted">Starting estimate</span>
            <span className="font-bold text-ink">
              {formatCurrency(estAmount, shop.pricing.currency)}
            </span>
          </div>

          <Button
            type="submit"
            fullWidth
            loading={createMutation.isPending}
            className="min-h-[48px] text-base"
          >
            Upload &amp; get job number
          </Button>
        </form>
      </Card>
    </PageLayout>
  )
}
