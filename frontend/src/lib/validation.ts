export const MIN_PASSWORD_LENGTH = 8
export const MAX_PASSWORD_BYTES = 72
export const MAX_LOGIN_PASSWORD_LENGTH = 128

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

export function getUtf8ByteLength(value: string): number {
  return new TextEncoder().encode(value).length
}

export function validateEmail(value: string): string | null {
  const trimmed = value.trim()
  if (!trimmed) {
    return 'Email address is required.'
  }
  if (!EMAIL_PATTERN.test(trimmed)) {
    return 'Please enter a valid email address.'
  }
  return null
}

export function validateNewPassword(value: string): string | null {
  if (!value) {
    return 'Password is required.'
  }
  const utf8ByteLength = getUtf8ByteLength(value)
  if (utf8ByteLength < MIN_PASSWORD_LENGTH || value.length < MIN_PASSWORD_LENGTH) {
    return `Password must be at least ${MIN_PASSWORD_LENGTH} characters long.`
  }
  if (utf8ByteLength > MAX_PASSWORD_BYTES) {
    return `Password must be at most ${MAX_PASSWORD_BYTES} bytes in UTF-8 encoding.`
  }
  return null
}

export function validateLoginPassword(value: string): string | null {
  if (!value) {
    return 'Password is required.'
  }
  if (getUtf8ByteLength(value) > MAX_LOGIN_PASSWORD_LENGTH) {
    return `Password must be at most ${MAX_LOGIN_PASSWORD_LENGTH} bytes in UTF-8 encoding.`
  }
  return null
}

export function validateLengthRange(
  value: string,
  fieldLabel: string,
  minLength: number,
  maxLength: number,
): string | null {
  const trimmed = value.trim()
  if (!trimmed) {
    return `${fieldLabel} is required.`
  }
  if (trimmed.length < minLength) {
    return `${fieldLabel} must be at least ${minLength} characters.`
  }
  if (trimmed.length > maxLength) {
    return `${fieldLabel} must be at most ${maxLength} characters.`
  }
  return null
}

export function validateOptionalMobile(value: string): string | null {
  const trimmed = value.trim()
  if (!trimmed) {
    return null
  }
  if (trimmed.length < 8 || trimmed.length > 20) {
    return 'Mobile number must be between 8 and 20 characters.'
  }
  return null
}

export function validateRequiredMobile(value: string): string | null {
  const trimmed = value.trim()
  if (!trimmed) {
    return 'Mobile number is required.'
  }
  if (trimmed.length < 8 || trimmed.length > 20) {
    return 'Mobile number must be between 8 and 20 characters.'
  }
  return null
}
