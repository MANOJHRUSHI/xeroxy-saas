import { formatPlanName } from '../../lib/planNames'
import type { ShopDetailResponse, SubscriptionDetailResponse } from '../../types/owner'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'

export function isShopAccessBlocked(
  subscription: SubscriptionDetailResponse | undefined,
  shop: ShopDetailResponse | undefined,
): boolean {
  if (shop && !shop.is_active) {
    return true
  }
  if (!subscription) {
    return false
  }
  if (
    subscription.status === 'SUSPENDED' ||
    subscription.status === 'EXPIRED' ||
    subscription.status === 'CANCELLED'
  ) {
    return true
  }
  if (subscription.status === 'PAST_DUE' && !subscription.in_grace) {
    return true
  }
  return false
}

export interface SubscriptionBannersProps {
  subscription: SubscriptionDetailResponse | undefined
  isOwner: boolean
  onGoToSubscription: () => void
}

export function SubscriptionBanners({
  subscription,
  isOwner,
  onGoToSubscription,
}: SubscriptionBannersProps) {
  if (!subscription) {
    return null
  }

  return (
    <div className="space-y-2.5">
      {subscription.status === 'TRIAL' ? (
        <Alert variant="info" title={`${formatPlanName(subscription.plan_code)} active`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>
              {subscription.days_left} day{subscription.days_left === 1 ? '' : 's'} left in your
              trial.
            </span>
            {isOwner ? (
              <Button
                variant="secondary"
                onClick={onGoToSubscription}
                className="min-h-[36px] px-3 py-1 text-xs"
              >
                Choose a plan
              </Button>
            ) : null}
          </div>
        </Alert>
      ) : null}

      {subscription.in_grace ? (
        <Alert variant="warning" title="Grace period active">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>
              Your billing period ended. {subscription.grace_days_left} grace day
              {subscription.grace_days_left === 1 ? '' : 's'} left before service pauses.
            </span>
            {isOwner ? (
              <Button
                variant="primary"
                onClick={onGoToSubscription}
                className="min-h-[36px] px-3 py-1 text-xs"
              >
                Renew plan
              </Button>
            ) : null}
          </div>
        </Alert>
      ) : null}

      {subscription.devices_over_limit ? (
        <Alert variant="warning" title="Devices over plan limit">
          {subscription.devices_used} active device(s) exceed your plan limit of{' '}
          {subscription.max_devices}. New device pairings are blocked until you revoke extra
          devices or upgrade.
        </Alert>
      ) : null}
    </div>
  )
}

export interface BlockedShopScreenProps {
  subscription: SubscriptionDetailResponse | undefined
  isOwner: boolean
  onGoToSubscription: () => void
}

export function BlockedShopScreen({
  subscription,
  isOwner,
  onGoToSubscription,
}: BlockedShopScreenProps) {
  const isSuspended = subscription?.status === 'SUSPENDED'

  if (isSuspended) {
    return (
      <Card
        title="Shop suspended"
        subtitle="Access to shop operations is currently paused."
      >
        <div className="space-y-4">
          <Alert variant="error" title="Action required">
            Your shop has been suspended. Please contact support for assistance.
          </Alert>
        </div>
      </Card>
    )
  }

  return (
    <Card
      title="Subscription or trial ended"
      subtitle="Renew a plan to restore printing queues, pricing, and device connections."
    >
      <div className="space-y-4">
        <Alert variant="warning">
          {isOwner
            ? 'Your trial or paid period has ended. Open Subscription to select or renew a plan.'
            : 'Your shop trial or subscription has ended. Ask the shop owner to renew a plan.'}
        </Alert>
        {isOwner ? (
          <Button fullWidth onClick={onGoToSubscription}>
            Go to Subscription
          </Button>
        ) : null}
      </div>
    </Card>
  )
}
