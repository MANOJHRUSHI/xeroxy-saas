import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { useQueryClient } from '@tanstack/react-query'

import {
  authApi,
  clearTokens,
  getAccessToken,
  getRefreshToken,
  setTokens,
  setUnauthorizedHandler,
} from '../lib/api'
import type { TokenResponse, UserResponse, UserRole } from '../types/auth'

export function getRoleHomePath(role: UserRole): string {
  switch (role) {
    case 'CUSTOMER':
      return '/customer'
    case 'SHOP_OWNER':
    case 'STAFF':
      return '/owner'
    case 'SUPER_ADMIN':
      return '/admin'
  }
}

interface AuthContextValue {
  user: UserResponse | null
  isInitializing: boolean
  isAuthenticated: boolean
  sessionExpiredMessage: string | null
  clearSessionExpiredMessage: () => void
  applyAuthSession: (data: TokenResponse) => UserResponse
  refreshUser: () => Promise<UserResponse | null>
  logout: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [user, setUser] = useState<UserResponse | null>(null)
  const [sessionExpiredMessage, setSessionExpiredMessage] = useState<string | null>(null)
  const [isInitializing, setIsInitializing] = useState<boolean>(() =>
    Boolean(getAccessToken() || getRefreshToken()),
  )

  const clearSessionExpiredMessage = useCallback(() => {
    setSessionExpiredMessage(null)
  }, [])

  const resetLocalAuth = useCallback(() => {
    clearTokens()
    setUser(null)
    queryClient.clear()
  }, [queryClient])

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setUser(null)
      setSessionExpiredMessage('Your session has expired. Please sign in again.')
      queryClient.clear()
    })
    return () => {
      setUnauthorizedHandler(null)
    }
  }, [queryClient])

  useEffect(() => {
    let active = true

    async function bootstrapSession() {
      if (!getAccessToken() && !getRefreshToken()) {
        if (active) setIsInitializing(false)
        return
      }

      try {
        const me = await authApi.me()
        if (active) {
          setUser(me)
        }
      } catch {
        if (active) {
          resetLocalAuth()
        }
      } finally {
        if (active) {
          setIsInitializing(false)
        }
      }
    }

    bootstrapSession()
    return () => {
      active = false
    }
  }, [resetLocalAuth])

  const applyAuthSession = useCallback((data: TokenResponse): UserResponse => {
    setTokens(data.access_token, data.refresh_token)
    setUser(data.user)
    setSessionExpiredMessage(null)
    setIsInitializing(false)
    return data.user
  }, [])

  const refreshUser = useCallback(async (): Promise<UserResponse | null> => {
    try {
      const me = await authApi.me()
      setUser(me)
      return me
    } catch {
      resetLocalAuth()
      return null
    }
  }, [resetLocalAuth])

  const logout = useCallback(async () => {
    const refreshToken = getRefreshToken()
    try {
      if (getAccessToken() || refreshToken) {
        await authApi.logout(refreshToken)
      }
    } catch {
      // Clear local state regardless of remote logout outcome.
    } finally {
      resetLocalAuth()
    }
  }, [resetLocalAuth])

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isInitializing,
      isAuthenticated: Boolean(user),
      sessionExpiredMessage,
      clearSessionExpiredMessage,
      applyAuthSession,
      refreshUser,
      logout,
    }),
    [
      user,
      isInitializing,
      sessionExpiredMessage,
      clearSessionExpiredMessage,
      applyAuthSession,
      refreshUser,
      logout,
    ],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider')
  }
  return ctx
}
