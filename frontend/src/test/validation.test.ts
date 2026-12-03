import { describe, expect, it } from 'vitest'

import {
  getUtf8ByteLength,
  validateEmail,
  validateLoginPassword,
  validateNewPassword,
} from '../lib/validation'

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

  it('checks login password presence', () => {
    expect(validateLoginPassword('')).toBe('Password is required.')
    expect(validateLoginPassword('anything')).toBeNull()
  })
})
