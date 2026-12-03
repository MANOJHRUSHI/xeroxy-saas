import type { ReactNode } from 'react'
import { Navigate, useLocation } from 'react-router-dom'

import { getRoleHomePath, useAuth } from '../../context/AuthContext'
import type { UserRole } from '../../types/auth'
import { PageLayout } from '../layout/PageLayout'
import { Card } from '../ui/Card'
import { Spinner } from '../ui/Spinner'

export interface ProtectedRouteProps {
  allowedRoles?: UserRole[]
  children: ReactNode
}

export function ProtectedRoute({ allowedRoles, children }: ProtectedRouteProps) {
  const { user, isInitializing } = useAuth()
  const location = useLocation()

  if (isInitializing) {
    return (
      <PageLayout>
        <Card>
          <div className="flex flex-col items-center justify-center gap-3 py-8 text-center">
            <Spinner size="lg" label="Restoring your session" className="text-primary" />
            <p className="text-sm text-ink-muted">Checking your session...</p>
          </div>
        </Card>
      </PageLayout>
    )
  }

  if (!user) {
    return <Navigate to="/login" state={{ from: location }} replace />
  }

  if (allowedRoles && !allowedRoles.includes(user.role)) {
    return <Navigate to={getRoleHomePath(user.role)} replace />
  }

  return <>{children}</>
}
