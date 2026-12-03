import type { ColorMode, DuplexMode, PaperSize, PublicPricingResponse } from '../types/customer'

const configuredUploadMb = Number(import.meta.env.VITE_MAX_UPLOAD_MB)
export const MAX_UPLOAD_MB =
  Number.isFinite(configuredUploadMb) && configuredUploadMb > 0 ? configuredUploadMb : 20
export const MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
export const MIN_COPIES = 1
export const MAX_COPIES = 100
export const MAX_NOTES_LENGTH = 500

export type SupportedUploadType = 'pdf' | 'doc' | 'docx' | 'jpg' | 'png'

const EXT_TO_TYPE: Record<string, SupportedUploadType> = {
  '.pdf': 'pdf',
  '.doc': 'doc',
  '.docx': 'docx',
  '.jpg': 'jpg',
  '.jpeg': 'jpg',
  '.png': 'png',
}

const ALLOWED_RANGE_CHARS_RE = /^[0-9,\-\s]+$/
const PAGE_TOKEN_RE = /^\d+(-\d+)?$/

export function detectUploadFileType(file: File | null): SupportedUploadType | null {
  if (!file) {
    return null
  }
  const lower = file.name.trim().toLowerCase()
  const dotIndex = lower.lastIndexOf('.')
  if (dotIndex === -1) {
    return null
  }
  const ext = lower.slice(dotIndex)
  return EXT_TO_TYPE[ext] ?? null
}

export function validateUploadFile(file: File | null): string | null {
  if (!file) {
    return 'Please choose a file to upload.'
  }
  const fileType = detectUploadFileType(file)
  if (!fileType) {
    return 'Unsupported file type. Only PDF, DOC, DOCX, JPG, and PNG files are allowed.'
  }
  if (file.size <= 0) {
    return 'Uploaded file is empty.'
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    return `File exceeds the maximum allowed size of ${MAX_UPLOAD_MB} MB.`
  }
  return null
}

export function validatePageRange(spec: string, fileType: SupportedUploadType | null): string | null {
  const cleaned = spec.trim()
  if (!cleaned || cleaned.toUpperCase() === 'ALL') {
    return null
  }

  if (fileType && fileType !== 'pdf') {
    return 'Page range selection is only supported for PDF files.'
  }

  if (!ALLOWED_RANGE_CHARS_RE.test(cleaned)) {
    return 'Invalid page range. Only digits, commas, and dashes are allowed (for example: 1-5, 8).'
  }

  const parts = cleaned.split(',')
  for (const rawPart of parts) {
    const part = rawPart.trim()
    if (!part || !PAGE_TOKEN_RE.test(part)) {
      return 'Invalid page range format. Use numbers or ranges like 1-5, 8, 10-12.'
    }
    if (part.includes('-')) {
      const [startStr, endStr] = part.split('-', 2)
      const start = Number(startStr)
      const end = Number(endStr)
      if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end < 1 || start > end) {
        return `Invalid range "${part}". Start page must be 1 or higher and not greater than end page.`
      }
    } else {
      const page = Number(part)
      if (!Number.isInteger(page) || page < 1) {
        return 'Page numbers must be 1 or greater.'
      }
    }
  }

  return null
}

export function validateCopies(value: number): string | null {
  if (!Number.isInteger(value) || value < MIN_COPIES || value > MAX_COPIES) {
    return `Copies must be between ${MIN_COPIES} and ${MAX_COPIES}.`
  }
  return null
}

export function validateNotes(notes: string): string | null {
  if (notes.trim().length > MAX_NOTES_LENGTH) {
    return `Notes must be at most ${MAX_NOTES_LENGTH} characters.`
  }
  return null
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`
  }
  const kb = bytes / 1024
  if (kb < 1024) {
    return `${kb.toFixed(1)} KB`
  }
  const mb = kb / 1024
  return `${mb.toFixed(2)} MB`
}

export function formatCurrency(amount: string | number, currency = 'INR'): string {
  const num = typeof amount === 'number' ? amount : Number(amount)
  const safe = Number.isFinite(num) ? num : 0
  if (currency.toUpperCase() === 'INR') {
    return `₹${safe.toFixed(2)}`
  }
  return `${currency.toUpperCase()} ${safe.toFixed(2)}`
}

export function estimateStartingAmount(
  pricing: PublicPricingResponse,
  options: {
    colorMode: ColorMode
    duplexMode: DuplexMode
    paperSize: PaperSize
    copies: number
  },
): number {
  const perPage =
    Number(options.colorMode === 'COLOR' ? pricing.color_per_page : pricing.bw_per_page) +
    Number(options.paperSize === 'A3' ? pricing.a3_surcharge_per_page : pricing.a4_surcharge_per_page)
  const sideFee = Number(
    options.duplexMode === 'DOUBLE' ? pricing.double_sided_fee : pricing.single_sided_fee,
  )
  const handling = Number(pricing.copy_handling_fee) * Math.max(1, options.copies)
  const onePageApprox = perPage * Math.max(1, options.copies) + sideFee + handling
  return Math.max(onePageApprox, Number(pricing.minimum_order_amount))
}
