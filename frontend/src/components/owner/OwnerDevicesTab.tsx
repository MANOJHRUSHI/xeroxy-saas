import { useEffect, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ApiError, ownerApi } from '../../lib/api'
import type {
  DeviceCreateResponse,
  DeviceListItemResponse,
  SubscriptionDetailResponse,
} from '../../types/owner'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { Input } from '../ui/Input'
import { useToast } from '../ui/Toast'

const ONLINE_THRESHOLD_MS = 120_000

function isDeviceOnline(device: DeviceListItemResponse, nowMs: number): boolean {
  if (!device.is_active || !device.last_seen_at) {
    return false
  }
  const seenMs = Date.parse(device.last_seen_at)
  if (!Number.isFinite(seenMs)) {
    return false
  }
  return nowMs - seenMs < ONLINE_THRESHOLD_MS
}

function formatCountdown(secondsRemaining: number): string {
  if (secondsRemaining <= 0) {
    return '00:00'
  }
  const mins = Math.floor(secondsRemaining / 60)
  const secs = secondsRemaining % 60
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

function getSafeAgentDownloadUrl(): string {
  const raw = (import.meta.env.VITE_AGENT_DOWNLOAD_URL || '').trim()
  if (!raw) {
    return ''
  }
  try {
    const parsed = new URL(raw)
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
      return parsed.toString()
    }
    return ''
  } catch {
    return ''
  }
}

export interface OwnerDevicesTabProps {
  isOwner: boolean
  subscription: SubscriptionDetailResponse | undefined
  onForbiddenBlocked?: () => void
}

export function OwnerDevicesTab({
  isOwner,
  subscription,
  onForbiddenBlocked,
}: OwnerDevicesTabProps) {
  const { showToast } = useToast()
  const queryClient = useQueryClient()

  const [deviceName, setDeviceName] = useState('')
  const [nameError, setNameError] = useState<string | null>(null)
  // Keep one-time pairing code strictly in React component state (never in localStorage/sessionStorage).
  const [createdPairing, setCreatedPairing] = useState<DeviceCreateResponse | null>(null)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [revokeTarget, setRevokeTarget] = useState<DeviceListItemResponse | null>(null)

  const { data: devices, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['owner', 'devices'],
    queryFn: ownerApi.listDevices,
  })

  useEffect(() => {
    if (error instanceof ApiError && error.status === 403) {
      onForbiddenBlocked?.()
    }
  }, [error, onForbiddenBlocked])

  useEffect(() => {
    if (!createdPairing) {
      return
    }
    setNowMs(Date.now())
    const interval = window.setInterval(() => {
      setNowMs(Date.now())
    }, 1000)
    return () => {
      window.clearInterval(interval)
    }
  }, [createdPairing])

  const addDeviceMutation = useMutation({
    mutationFn: (name: string) => ownerApi.createDevice(name),
    onSuccess: (created) => {
      setDeviceName('')
      setNameError(null)
      setCreatedPairing(created)
      void queryClient.invalidateQueries({ queryKey: ['owner', 'devices'] })
      void queryClient.invalidateQueries({ queryKey: ['owner', 'subscription'] })
      showToast('Device created. Pair it before the 10-minute code expires.', 'success')
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : 'Unable to add device right now.'
      setNameError(msg)
      showToast(msg, 'error')
    },
  })

  const revokeMutation = useMutation({
    mutationFn: (deviceId: string) => ownerApi.revokeDevice(deviceId),
    onSuccess: (updated) => {
      setRevokeTarget(null)
      void queryClient.invalidateQueries({ queryKey: ['owner', 'devices'] })
      void queryClient.invalidateQueries({ queryKey: ['owner', 'subscription'] })
      showToast(`Device "${updated.name}" revoked.`, 'info')
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : 'Unable to revoke device.'
      showToast(msg, 'error')
    },
  })

  function handleAddSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const cleaned = deviceName.trim()
    if (!cleaned) {
      setNameError('Device name is required.')
      return
    }
    if (cleaned.length > 120) {
      setNameError('Device name must be 120 characters or less.')
      return
    }
    setNameError(null)
    addDeviceMutation.mutate(cleaned)
  }

  async function handleCopyCode(code: string) {
    try {
      await navigator.clipboard?.writeText(code)
      showToast('Pairing code copied.', 'success')
    } catch {
      showToast('Copy failed. Please copy the code manually.', 'warning')
    }
  }

  const secondsLeft = createdPairing
    ? Math.max(0, Math.floor((Date.parse(createdPairing.pairing_expires_at) - nowMs) / 1000))
    : 0
  const agentDownloadUrl = getSafeAgentDownloadUrl()

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-bold text-ink">Print Agent Devices</h2>
          <p className="text-xs text-ink-muted">
            {subscription
              ? `Devices used: ${subscription.devices_used} / ${subscription.max_devices}`
              : 'Connect shop PCs running the Xeroxy desktop agent.'}
          </p>
        </div>
        <Button
          variant="secondary"
          onClick={() => refetch()}
          className="min-h-[40px] px-3 py-1.5"
        >
          Refresh
        </Button>
      </div>

      <Card
        title="Windows Print Agent Setup"
        subtitle="Install the desktop app on your shop Windows PC to print accepted jobs automatically."
      >
        <div className="space-y-3">
          {agentDownloadUrl ? (
            <div>
              <a
                href={agentDownloadUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex min-h-[44px] items-center justify-center rounded-control bg-primary px-4 py-2 text-sm font-semibold text-white shadow-soft transition-colors hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-offset-2"
              >
                Download Xeroxy Print Agent for Windows
              </a>
            </div>
          ) : (
            <Alert variant="info">
              The Windows Print Agent download link is not available right now. Contact your
              administrator if you need the installer file.
            </Alert>
          )}

          <ol className="list-inside list-decimal space-y-1 text-xs text-ink-muted">
            <li>Download and install the Xeroxy Print Agent on your shop Windows PC.</li>
            <li>Click Add device here and copy the code.</li>
            <li>Paste the code in the app and pick your default printer.</li>
          </ol>
        </div>
      </Card>

      {isOwner ? (
        <Card title="Add device" subtitle="Create a one-time 10-minute pairing code for a shop PC.">
          <form onSubmit={handleAddSubmit} noValidate className="space-y-3">
            <div className="flex flex-col gap-2.5 sm:flex-row sm:items-end">
              <div className="flex-1">
                <Input
                  label="Shop PC name"
                  name="deviceName"
                  placeholder="Front Desk PC"
                  maxLength={120}
                  value={deviceName}
                  onChange={(e) => setDeviceName(e.target.value)}
                  error={nameError}
                />
              </div>
              <Button
                type="submit"
                loading={addDeviceMutation.isPending}
                disabled={Boolean(subscription?.devices_over_limit)}
              >
                Add device
              </Button>
            </div>
          </form>

          {createdPairing ? (
            <div className="mt-4 space-y-3 rounded-control border border-primary-border bg-primary-soft p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-xs font-semibold uppercase tracking-wide text-primary">
                    One-time pairing code for {createdPairing.name}
                  </p>
                  <p className="mt-1 font-mono text-xl font-bold tracking-wider text-ink">
                    {createdPairing.pairing_code}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span
                    className={[
                      'rounded-full border px-3 py-1 text-xs font-semibold',
                      secondsLeft > 0
                        ? 'border-accent-border bg-accent-soft text-accent-ink'
                        : 'border-error-border bg-error-soft text-error-ink',
                    ].join(' ')}
                  >
                    {secondsLeft > 0
                      ? `Expires in ${formatCountdown(secondsLeft)}`
                      : 'Code expired'}
                  </span>
                  <Button
                    variant="secondary"
                    onClick={() => handleCopyCode(createdPairing.pairing_code)}
                    className="min-h-[36px] px-3 py-1 text-xs"
                  >
                    Copy code
                  </Button>
                </div>
              </div>

              <ol className="list-inside list-decimal space-y-1 text-xs text-ink-muted">
                <li>Download and install the Xeroxy Print Agent if you have not already.</li>
                <li>Open the Xeroxy Print Agent app on your shop Windows PC.</li>
                <li>Paste this pairing code in the app before the timer runs out.</li>
              </ol>
            </div>
          ) : null}
        </Card>
      ) : null}

      {isLoading ? (
        <div className="space-y-2.5">
          {[1, 2].map((n) => (
            <div
              key={n}
              className="animate-pulse space-y-2 rounded-card border border-surface-border bg-card p-4 shadow-soft"
            >
              <div className="h-5 w-32 rounded-control bg-surface-muted" />
              <div className="h-4 w-48 rounded-control bg-surface-muted" />
            </div>
          ))}
        </div>
      ) : isError ? (
        <Card>
          <Alert variant="error">
            {error instanceof ApiError ? error.message : 'Unable to load devices.'}
          </Alert>
        </Card>
      ) : !devices || devices.length === 0 ? (
        <Card title="No devices added yet" subtitle="Add a shop PC above to start automatic printing.">
          <p className="text-sm text-ink-muted">No paired or pending devices found.</p>
        </Card>
      ) : (
        <div className="space-y-3">
          {devices.map((device) => {
            const online = isDeviceOnline(device, nowMs)
            const statusLabel = !device.is_active ? 'Revoked' : online ? 'Online' : 'Offline'
            const statusClasses = !device.is_active
              ? 'border-error-border bg-error-soft text-error-ink'
              : online
                ? 'border-success-border bg-success-soft text-success-ink'
                : 'border-surface-border bg-surface-muted text-ink-muted'

            return (
              <article
                key={device.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-surface-border bg-card p-4 shadow-soft"
              >
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-bold text-ink">{device.name}</p>
                    <span
                      className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${statusClasses}`}
                    >
                      {statusLabel}
                    </span>
                  </div>
                  <p className="text-xs text-ink-muted">
                    Code: {device.device_code} •{' '}
                    {device.last_seen_at
                      ? `Last seen: ${new Date(device.last_seen_at).toLocaleString()}`
                      : 'Never connected'}
                  </p>
                  {device.selected_printer ? (
                    <p className="text-xs text-ink-muted">Printer: {device.selected_printer}</p>
                  ) : null}
                </div>

                {isOwner && device.is_active ? (
                  <Button
                    variant="danger"
                    onClick={() => setRevokeTarget(device)}
                    className="min-h-[38px] px-3 py-1 text-xs"
                  >
                    Revoke
                  </Button>
                ) : null}
              </article>
            )
          })}
        </div>
      )}

      <ConfirmDialog
        open={Boolean(revokeTarget)}
        title={`Revoke "${revokeTarget?.name}"?`}
        description="This immediately blocks the desktop agent from polling or printing jobs. You can pair a new device later."
        confirmLabel="Revoke device"
        loading={revokeMutation.isPending}
        onCancel={() => setRevokeTarget(null)}
        onConfirm={() => {
          if (revokeTarget) revokeMutation.mutate(revokeTarget.id)
        }}
      />
    </div>
  )
}
