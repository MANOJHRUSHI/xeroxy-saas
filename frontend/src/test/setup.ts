import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

import { clearTokens, setUnauthorizedHandler } from '../lib/api'

afterEach(() => {
  cleanup()
  clearTokens()
  setUnauthorizedHandler(null)
  window.sessionStorage.clear()
})
