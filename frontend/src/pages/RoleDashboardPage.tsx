import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Card } from '../components/ui/Card'
import { useAuth } from '../context/AuthContext'

export interface RoleDashboardPageProps {
  area: 'customer' | 'owner' | 'admin'
}

const PORTAL_COPY: Record<
  RoleDashboardPageProps['area'],
  { title: string; subtitle: string; badge: string; description: string }
> = {
  customer: {
    title: 'Customer Portal',
    subtitle: 'Your print uploads, payments, and pickup codes will live here.',
    badge: 'Customer',
    description:
      'Foundation ready: authentication, session refresh, and customer access controls are active.',
  },
  owner: {
    title: 'Shop Operations Portal',
    subtitle: 'Manage incoming print queues, desktop agents, pricing, and subscriptions.',
    badge: 'Shop Team',
    description:
      'Foundation ready: shop owner and staff access controls are active.',
  },
  admin: {
    title: 'Platform Admin Portal',
    subtitle: 'Monitor shops, subscriptions, plan limits, and system health.',
    badge: 'Super Admin',
    description:
      'Foundation ready: platform administrator access controls are active.',
  },
}

export function RoleDashboardPage({ area }: RoleDashboardPageProps) {
  const { user } = useAuth()
  const copy = PORTAL_COPY[area]

  return (
    <PageLayout maxWidthClass="max-w-2xl">
      <Card title={copy.title} subtitle={copy.subtitle}>
        <div className="space-y-4">
          {user && !user.email_verified ? (
            <Alert variant="warning" title="Email not verified">
              Check your inbox for your verification link to unlock all notifications and recovery options.
            </Alert>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-control border border-surface-border bg-background p-4">
            <div className="space-y-1">
              <p className="text-sm font-semibold text-ink">
                Signed in as {user?.full_name}
              </p>
              <p className="text-xs text-ink-muted">{user?.email}</p>
              {user?.shop_code ? (
                <p className="text-xs font-medium text-primary">Shop code: {user.shop_code}</p>
              ) : null}
            </div>
            <span className="rounded-full border border-primary-border bg-primary-soft px-3 py-1 text-xs font-semibold text-primary">
              {copy.badge}
            </span>
          </div>

          <p className="text-sm text-ink-muted">{copy.description}</p>
        </div>
      </Card>
    </PageLayout>
  )
}
