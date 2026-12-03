import { describe, expect, it } from 'vitest'

import {
  getUtf8ByteLength,
  validateEmail,
  validateLoginPassword,
  validateNewPassword,
} from '../lib/validation'
import { MAX_UPLOAD_BYTES, validatePageRange, validateUploadFile } from '../lib/jobValidation'

describe('Auth form validation helpers', () => {
  it('validates email addresses cleanly', () => {
    expect(validateEmail('')).toBe('Email address is required.')
    expect(validateEmail('not-an-email')).toBe('Please enter a valid email address.')
    expect(validateEmail('  owner@xeroxy.test  ')).toBeNull()
  })

  it('enforces minimum 8 characters and 72-byte UTF-8 ceiling on new passwords', () => {
    expect(validateNewPassword('')).toBe('Password is required.')
    expect(validateNewPassword('short7')).toBe('Password must be at least 8 characters long.')
    expect(validateNewPassword('a'.repeat(72))).toBeNull()
    expect(validateNewPassword('a'.repeat(73))).toBe(
      'Password must be at most 72 bytes in UTF-8 encoding.',
    )

    // 19 4-byte emojis = 19 chars (< 72 chars) but 76 UTF-8 bytes (> 72 bytes)
    const multiByte = '🔑'.repeat(19)
    expect(multiByte.length).toBeLessThan(72)
    expect(getUtf8ByteLength(multiByte)).toBe(76)
    expect(validateNewPassword(multiByte)).toBe(
      'Password must be at most 72 bytes in UTF-8 encoding.',
    )
  })

  it('checks login password presence and UTF-8 byte ceiling', () => {
    expect(validateLoginPassword('')).toBe('Password is required.')
    expect(validateLoginPassword('anything')).toBeNull()
    expect(validateLoginPassword('🔑'.repeat(33))).toBe(
      'Password must be at most 128 bytes in UTF-8 encoding.',
    )
  })
})

describe('Customer upload and page range validation', () => {
  it('accepts valid file types within size limit and rejects bad types or oversized files', () => {
    const validPdf = new File(['%PDF-1.4'], 'notes.pdf', { type: 'application/pdf' })
    expect(validateUploadFile(validPdf)).toBeNull()

    const badExt = new File(['hello'], 'script.exe', { type: 'application/octet-stream' })
    expect(validateUploadFile(badExt)).toContain('Unsupported file type')

    const tooLarge = new File(['x'], 'huge.pdf', { type: 'application/pdf' })
    Object.defineProperty(tooLarge, 'size', { value: MAX_UPLOAD_BYTES + 1 })
    expect(validateUploadFile(tooLarge)).toContain('maximum allowed size')
  })

  it('validates strict page ranges for PDFs and rejects ranges on non-PDFs', () => {
    expect(validatePageRange('1-3, 5, 8-10', 'pdf')).toBeNull()
    expect(validatePageRange('ALL', 'pdf')).toBeNull()
    expect(validatePageRange('5-2', 'pdf')).toContain('Invalid range')
    expect(validatePageRange('1,abc', 'pdf')).toContain('Only digits, commas, and dashes')
    expect(validatePageRange('1-2', 'docx')).toContain('only supported for PDF')
  })
})
