import { Link } from 'react-router-dom'

import { PageLayout } from '../components/layout/PageLayout'
import { Card } from '../components/ui/Card'
import { getRoleHomePath, useAuth } from '../context/AuthContext'

export function NotFoundPage() {
  const { user, isAuthenticated } = useAuth()
  const homePath = isAuthenticated && user ? getRoleHomePath(user.role) : '/login'

  return (
    <PageLayout>
      <Card
        title="Page not found"
        subtitle="The page you requested does not exist or may have moved."
      >
        <div className="space-y-4">
          <p className="text-sm text-ink-muted">
            Double-check the web address or head back to your main screen.
          </p>
          <Link
            to={homePath}
            className="inline-flex min-h-[44px] w-full items-center justify-center rounded-control bg-primary px-4 py-2.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
          >
            {isAuthenticated ? 'Go to dashboard' : 'Go to sign in'}
          </Link>
        </div>
      </Card>
    </PageLayout>
  )
}
