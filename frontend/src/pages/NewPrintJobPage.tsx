import { useEffect, useRef, useState, type DragEvent, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { Input } from '../components/ui/Input'
import { Spinner } from '../components/ui/Spinner'
import { useToast } from '../components/ui/Toast'
import { ApiError, customerApi, shopApi } from '../lib/api'
import {
  MAX_COPIES,
  MAX_NOTES_LENGTH,
  MAX_UPLOAD_MB,
  MIN_COPIES,
  detectUploadFileType,
  estimateStartingAmount,
  formatCurrency,
  formatFileSize,
  validateCopies,
  validateNotes,
  validatePageRange,
  validateUploadFile,
} from '../lib/jobValidation'
import type { ColorMode, DuplexMode, PaperSize } from '../types/customer'

export function NewPrintJobPage() {
  const { shopCode = '' } = useParams<{ shopCode: string }>()
  const normalizedCode = shopCode.trim().toUpperCase()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { showToast } = useToast()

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
  const [notes, setNotes] = useState('')

  const [fileError, setFileError] = useState<string | null>(null)
  const [copiesError, setCopiesError] = useState<string | null>(null)
  const [pageRangeError, setPageRangeError] = useState<string | null>(null)
  const [notesError, setNotesError] = useState<string | null>(null)
  const [serverError, setServerError] = useState<string | null>(null)
  const [uploadProgress, setUploadProgress] = useState<number | null>(null)

  const { data: shop, isLoading: shopLoading, isError: shopError } = useQuery({
    queryKey: ['public-shop', normalizedCode],
    queryFn: () => shopApi.getPublicShop(normalizedCode),
    enabled: Boolean(normalizedCode),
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

  const createJobMutation = useMutation({
    mutationFn: (formData: FormData) => customerApi.createJob(formData, setUploadProgress),
    onSuccess: (createdJob) => {
      setUploadProgress(100)
      queryClient.setQueryData(['customer', 'job', createdJob.id], createdJob)
      queryClient.invalidateQueries({ queryKey: ['customer', 'jobs'] })
      showToast('Print job created. Complete payment to send it to the shop.', 'success')
      navigate(`/customer/jobs/${createdJob.id}`, { replace: true })
    },
    onError: (err) => {
      setUploadProgress(null)
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Could not upload your file right now. Please try again.'
      setServerError(msg)
      showToast(msg, 'error')
    },
  })

  const selectedFileType = detectUploadFileType(selectedFile)

  function handleFilePicked(file: File | null) {
    setServerError(null)
    if (!file) {
      return
    }
    const err = validateUploadFile(file)
    setSelectedFile(file)
    setFileError(err)
    const detected = detectUploadFileType(file)
    if (detected !== 'pdf') {
      setPageRange('')
      setPageRangeError(null)
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setIsDragging(false)
    const dropped = event.dataTransfer.files?.[0] || null
    handleFilePicked(dropped)
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setServerError(null)

    const nextFileError = validateUploadFile(selectedFile)
    const parsedCopies = Number(copies)
    const nextCopiesError = validateCopies(parsedCopies)
    const nextPageRangeError =
      selectedFileType === 'pdf' ? validatePageRange(pageRange, selectedFileType) : null
    const nextNotesError = validateNotes(notes)

    setFileError(nextFileError)
    setCopiesError(nextCopiesError)
    setPageRangeError(nextPageRangeError)
    setNotesError(nextNotesError)

    if (nextFileError || nextCopiesError || nextPageRangeError || nextNotesError || !selectedFile) {
      return
    }

    const formData = new FormData()
    formData.append('shop_code', shop?.shop_code || normalizedCode)
    formData.append('file', selectedFile)
    formData.append('copies', String(parsedCopies))
    formData.append('color_mode', colorMode)
    formData.append('duplex_mode', duplexMode)
    formData.append('paper_size', paperSize)
    if (selectedFileType === 'pdf' && pageRange.trim()) {
      formData.append('page_range', pageRange.trim())
    }
    if (notes.trim()) {
      formData.append('notes', notes.trim())
    }

    createJobMutation.mutate(formData)
  }

  if (shopLoading) {
    return (
      <PageLayout maxWidthClass="max-w-lg">
        <Card>
          <div className="animate-pulse space-y-4">
            <div className="h-7 w-1/2 rounded-control bg-surface-muted" />
            <div className="h-32 w-full rounded-control bg-surface-muted" />
            <div className="h-11 w-full rounded-control bg-surface-muted" />
          </div>
        </Card>
      </PageLayout>
    )
  }

  if (shopError || !shop || !shop.is_active) {
    return (
      <PageLayout maxWidthClass="max-w-lg">
        <Card title="Shop unavailable" subtitle="This print shop is currently unavailable.">
          <div className="space-y-4">
            <Alert variant="warning">
              Shop {normalizedCode} is inactive, expired, or does not exist.
            </Alert>
            <Link
              to="/customer"
              className="inline-flex min-h-[44px] w-full items-center justify-center rounded-control bg-primary px-4 py-2.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
            >
              Back to My jobs
            </Link>
          </div>
        </Card>
      </PageLayout>
    )
  }

  const parsedCopiesNum = Number(copies)
  const roughEstimate = estimateStartingAmount(shop.pricing, {
    colorMode,
    duplexMode,
    paperSize,
    copies: Number.isInteger(parsedCopiesNum) && parsedCopiesNum >= 1 ? parsedCopiesNum : 1,
  })

  return (
    <PageLayout maxWidthClass="max-w-lg">
      <Card
        title={`Print at ${shop.name}`}
        subtitle={`Shop code: ${shop.shop_code} • Max ${MAX_UPLOAD_MB} MB (PDF, DOC, DOCX, JPG, PNG)`}
      >
        <form onSubmit={handleSubmit} noValidate className="space-y-4">
          {serverError ? <Alert variant="error">{serverError}</Alert> : null}

          <div className="space-y-2">
            <label className="block text-sm font-medium text-ink">
              Document or photo
              <span aria-hidden="true" className="ml-0.5 text-error">
                *
              </span>
            </label>

            <div
              onDragOver={(e) => {
                e.preventDefault()
                setIsDragging(true)
              }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={handleDrop}
              className={[
                'rounded-card border-2 border-dashed p-4 text-center transition-colors',
                isDragging
                  ? 'border-primary bg-primary-soft'
                  : fileError
                    ? 'border-error bg-error-soft'
                    : 'border-surface-border bg-background',
              ].join(' ')}
            >
              <input
                ref={fileInputRef}
                data-testid="job-file-input"
                type="file"
                accept=".pdf,.doc,.docx,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
                className="sr-only"
                onChange={(e) => handleFilePicked(e.target.files?.[0] || null)}
              />
              <input
                ref={cameraInputRef}
                data-testid="job-camera-input"
                type="file"
                accept="image/*"
                capture="environment"
                className="sr-only"
                onChange={(e) => handleFilePicked(e.target.files?.[0] || null)}
              />

              <p className="text-sm font-medium text-ink">
                Drag and drop your file here, or choose from your device
              </p>
              <p className="mt-1 text-xs text-ink-muted">
                PDF, DOC, DOCX, JPG, PNG up to {MAX_UPLOAD_MB} MB
              </p>

              <div className="mt-3 flex flex-col justify-center gap-2 sm:flex-row">
                <Button
                  variant="secondary"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={createJobMutation.isPending}
                >
                  Choose file
                </Button>
                <Button
                  variant="ghost"
                  onClick={() => cameraInputRef.current?.click()}
                  disabled={createJobMutation.isPending}
                >
                  Use camera
                </Button>
              </div>
            </div>

            {selectedFile ? (
              <div className="flex items-center justify-between gap-3 rounded-control border border-surface-border bg-background p-3">
                <div className="flex min-w-0 items-center gap-3">
                  {previewUrl ? (
                    <img
                      src={previewUrl}
                      alt="Selected image preview"
                      className="h-10 w-10 shrink-0 rounded-control border border-surface-border object-cover"
                    />
                  ) : null}
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-ink">{selectedFile.name}</p>
                    <p className="text-xs text-ink-muted">{formatFileSize(selectedFile.size)}</p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedFile(null)
                    setFileError(null)
                    setPageRange('')
                    setPageRangeError(null)
                    if (fileInputRef.current) fileInputRef.current.value = ''
                    if (cameraInputRef.current) cameraInputRef.current.value = ''
                  }}
                  className="shrink-0 rounded-control px-2 py-1 text-xs font-semibold text-error hover:bg-error-soft"
                >
                  Remove
                </button>
              </div>
            ) : null}

            {fileError ? (
              <p role="alert" className="text-xs font-medium text-error">
                {fileError}
              </p>
            ) : null}
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Input
              label="Copies"
              name="copies"
              type="number"
              min={MIN_COPIES}
              max={MAX_COPIES}
              value={copies}
              onChange={(e) => setCopies(e.target.value)}
              error={copiesError}
              required
            />

            <div className="space-y-1.5">
              <label htmlFor="color-mode" className="block text-sm font-medium text-ink">
                Color mode
              </label>
              <select
                id="color-mode"
                name="color_mode"
                value={colorMode}
                onChange={(e) => setColorMode(e.target.value as ColorMode)}
                className="block min-h-[44px] w-full rounded-control border border-surface-border bg-card px-3.5 py-2.5 text-sm text-ink shadow-soft focus-visible:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
              >
                <option value="BW">Black &amp; white</option>
                {shop.supports_color ? <option value="COLOR">Color</option> : null}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label htmlFor="duplex-mode" className="block text-sm font-medium text-ink">
                Sides
              </label>
              <select
                id="duplex-mode"
                name="duplex_mode"
                value={duplexMode}
                onChange={(e) => setDuplexMode(e.target.value as DuplexMode)}
                className="block min-h-[44px] w-full rounded-control border border-surface-border bg-card px-3.5 py-2.5 text-sm text-ink shadow-soft focus-visible:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
              >
                <option value="SINGLE">Single-sided</option>
                {shop.supports_duplex ? <option value="DOUBLE">Double-sided</option> : null}
              </select>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="paper-size" className="block text-sm font-medium text-ink">
                Paper size
              </label>
              <select
                id="paper-size"
                name="paper_size"
                value={paperSize}
                onChange={(e) => setPaperSize(e.target.value as PaperSize)}
                className="block min-h-[44px] w-full rounded-control border border-surface-border bg-card px-3.5 py-2.5 text-sm text-ink shadow-soft focus-visible:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
              >
                <option value="A4">A4</option>
                {shop.supports_a3 ? <option value="A3">A3</option> : null}
              </select>
            </div>
          </div>

          {selectedFileType === 'pdf' ? (
            <Input
              label="Page range (optional)"
              name="page_range"
              type="text"
              placeholder="ALL or e.g. 1-5, 8"
              hint="Leave blank for all pages, or use digits, commas, and dashes like 1-3, 5."
              value={pageRange}
              onChange={(e) => setPageRange(e.target.value)}
              error={pageRangeError}
            />
          ) : (
            <div className="rounded-control border border-surface-border bg-background px-3.5 py-2.5 text-xs text-ink-muted">
              Page range selection is available for PDF files only.
              {selectedFile ? ' The entire file will be printed.' : ''}
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="job-notes" className="block text-sm font-medium text-ink">
              Notes for shop (optional)
            </label>
            <textarea
              id="job-notes"
              name="notes"
              rows={2}
              maxLength={MAX_NOTES_LENGTH}
              placeholder="Spiral bind or staple top left..."
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              aria-invalid={Boolean(notesError) || undefined}
              className={[
                'block w-full rounded-control border bg-card px-3.5 py-2.5 text-sm text-ink shadow-soft transition-colors',
                'placeholder:text-ink-subtle focus-visible:outline-none focus-visible:ring-2',
                notesError
                  ? 'border-error focus-visible:border-error focus-visible:ring-error/30'
                  : 'border-surface-border focus-visible:border-primary focus-visible:ring-primary/30',
              ].join(' ')}
            />
            {notesError ? (
              <p role="alert" className="text-xs font-medium text-error">
                {notesError}
              </p>
            ) : null}
          </div>

          <div className="rounded-control border border-primary-border bg-primary-soft px-3.5 py-2.5 text-xs text-ink">
            <span className="font-semibold">Estimate only:</span> Starts from{' '}
            {formatCurrency(roughEstimate, shop.pricing.currency)}. The final price is calculated by
            the server after verifying your document page count.
          </div>

          {createJobMutation.isPending ? (
            uploadProgress !== null ? (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs font-medium text-ink-muted">
                  <span>Uploading file...</span>
                  <span>{uploadProgress}%</span>
                </div>
                <div
                  role="progressbar"
                  aria-label="Upload progress"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={uploadProgress}
                  className="h-2.5 w-full overflow-hidden rounded-full bg-surface-muted"
                >
                  <div
                    className="h-full rounded-full bg-primary transition-all duration-150"
                    style={{ width: `${uploadProgress}%` }}
                  />
                </div>
              </div>
            ) : (
              <div className="flex items-center gap-2 rounded-control border border-surface-border bg-background px-3.5 py-2.5 text-xs font-medium text-ink-muted">
                <Spinner size="sm" label="Uploading file" className="text-primary" />
                <span>Uploading document and calculating price...</span>
              </div>
            )
          ) : null}

          <div className="flex flex-col gap-2.5 sm:flex-row">
            <Link
              to={`/shop/${shop.shop_code}`}
              className="inline-flex min-h-[44px] items-center justify-center rounded-control border border-surface-border bg-card px-4 py-2.5 text-sm font-semibold text-ink shadow-soft hover:bg-surface-muted"
            >
              Back
            </Link>
            <Button type="submit" fullWidth loading={createJobMutation.isPending}>
              Upload &amp; continue
            </Button>
          </div>
        </form>
      </Card>
    </PageLayout>
  )
}
