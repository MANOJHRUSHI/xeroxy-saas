import { useEffect, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import QRCode from 'qrcode'

import { ApiError, ownerApi } from '../../lib/api'
import {
  validateEmail,
  validateLengthRange,
  validateNewPassword,
  validateRequiredMobile,
} from '../../lib/validation'
import type { ShopDetailResponse, ShopUpdateRequest, StaffResponse } from '../../types/owner'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Input } from '../ui/Input'
import { useToast } from '../ui/Toast'

export interface OwnerShopTabProps {
  isOwner: boolean
  shop: ShopDetailResponse | undefined
  onForbiddenBlocked?: () => void
}

export function OwnerShopTab({ isOwner, shop, onForbiddenBlocked }: OwnerShopTabProps) {
  const { showToast } = useToast()
  const queryClient = useQueryClient()

  const [name, setName] = useState(shop?.name || '')
  const [mobile, setMobile] = useState(shop?.mobile || '')
  const [address, setAddress] = useState(shop?.address || '')
  const [supportsColor, setSupportsColor] = useState(Boolean(shop?.supports_color))
  const [supportsDuplex, setSupportsDuplex] = useState(Boolean(shop?.supports_duplex))
  const [supportsA3, setSupportsA3] = useState(Boolean(shop?.supports_a3))
  const [allowCash, setAllowCash] = useState(Boolean(shop?.allow_cash))
  const [shopFormError, setShopFormError] = useState<string | null>(null)

  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null)

  const [staffName, setStaffName] = useState('')
  const [staffEmail, setStaffEmail] = useState('')
  const [staffMobile, setStaffMobile] = useState('')
  const [staffPassword, setStaffPassword] = useState('')
  const [staffError, setStaffError] = useState<string | null>(null)

  useEffect(() => {
    if (shop) {
      setName(shop.name)
      setMobile(shop.mobile)
      setAddress(shop.address)
      setSupportsColor(shop.supports_color)
      setSupportsDuplex(shop.supports_duplex)
      setSupportsA3(shop.supports_a3)
      setAllowCash(shop.allow_cash)
    }
  }, [shop])

  const { data: qr, error: qrError } = useQuery({
    queryKey: ['owner', 'qr'],
    queryFn: ownerApi.getQr,
  })

  useEffect(() => {
    if (qrError instanceof ApiError && qrError.status === 403) {
      onForbiddenBlocked?.()
    }
  }, [qrError, onForbiddenBlocked])

  const rawOrigin = (() => {
    const raw = qr?.target_url || shop?.qr_target_url
    if (raw) {
      try {
        return new URL(raw).origin
      } catch {
        // Fallback to production frontend origin below
      }
    }
    return 'https://xeroxy-saas.vercel.app'
  })()
  const publicUrl = shop?.shop_code ? `${rawOrigin}/s/${shop.shop_code}` : ''

  useEffect(() => {
    let active = true
    if (!publicUrl) {
      return
    }
    QRCode.toDataURL(publicUrl, {
      width: 220,
      margin: 2,
      color: { dark: '#0F172A', light: '#FFFFFF' },
    })
      .then((url) => {
        if (active) setQrDataUrl(url)
      })
      .catch(() => {
        if (active) setQrDataUrl(null)
      })
    return () => {
      active = false
    }
  }, [publicUrl])

  const { data: staffList } = useQuery({
    queryKey: ['owner', 'staff'],
    queryFn: ownerApi.listStaff,
    enabled: isOwner,
  })

  const updateShopMutation = useMutation({
    mutationFn: (payload: ShopUpdateRequest) => ownerApi.updateShop(payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(['owner', 'shop'], updated)
      showToast('Shop details updated.', 'success')
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : 'Could not update shop details.'
      setShopFormError(msg)
      showToast(msg, 'error')
    },
  })

  const createStaffMutation = useMutation({
    mutationFn: ownerApi.createStaff,
    onSuccess: () => {
      setStaffName('')
      setStaffEmail('')
      setStaffMobile('')
      setStaffPassword('')
      setStaffError(null)
      void queryClient.invalidateQueries({ queryKey: ['owner', 'staff'] })
      showToast('Staff account created.', 'success')
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : 'Unable to add staff member.'
      setStaffError(msg)
      showToast(msg, 'error')
    },
  })

  const toggleStaffMutation = useMutation({
    mutationFn: (staffId: string) => ownerApi.toggleStaff(staffId),
    onSuccess: (updated) => {
      void queryClient.invalidateQueries({ queryKey: ['owner', 'staff'] })
      showToast(
        `${updated.full_name} is now ${updated.is_active ? 'active' : 'inactive'}.`,
        'info',
      )
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : 'Unable to update staff status.'
      showToast(msg, 'error')
    },
  })

  function handleSaveShop(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setShopFormError(null)
    const err =
      validateLengthRange(name, 'Shop name', 2, 160) ||
      validateRequiredMobile(mobile) ||
      validateLengthRange(address, 'Shop address', 5, 500)
    if (err) {
      setShopFormError(err)
      return
    }
    updateShopMutation.mutate({
      name: name.trim(),
      mobile: mobile.trim(),
      address: address.trim(),
      supports_color: supportsColor,
      supports_duplex: supportsDuplex,
      supports_a3: supportsA3,
      allow_cash: allowCash,
    })
  }

  function handleAddStaff(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setStaffError(null)
    const err =
      validateLengthRange(staffName, 'Full name', 2, 120) ||
      validateEmail(staffEmail) ||
      validateRequiredMobile(staffMobile) ||
      validateNewPassword(staffPassword)
    if (err) {
      setStaffError(err)
      return
    }
    createStaffMutation.mutate({
      full_name: staffName.trim(),
      email: staffEmail.trim(),
      mobile: staffMobile.trim(),
      password: staffPassword,
    })
  }

  async function handleCopyLink(link: string) {
    try {
      await navigator.clipboard?.writeText(link)
      showToast('Public shop link copied.', 'success')
    } catch {
      showToast('Copy failed. Please copy the link manually.', 'warning')
    }
  }

  return (
    <div className="space-y-4">
      <Card
        title="Shop Profile & Capabilities"
        subtitle={`Shop code: ${shop?.shop_code || ''} ${isOwner ? '' : '• Read-only for staff'}`}
      >
        <form onSubmit={handleSaveShop} noValidate className="space-y-4">
          {shopFormError ? <Alert variant="error">{shopFormError}</Alert> : null}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Input
              label="Shop name"
              name="shopName"
              disabled={!isOwner}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <Input
              label="Shop mobile"
              name="shopMobile"
              disabled={!isOwner}
              value={mobile}
              onChange={(e) => setMobile(e.target.value)}
            />
          </div>

          <Input
            label="Shop address"
            name="shopAddress"
            disabled={!isOwner}
            value={address}
            onChange={(e) => setAddress(e.target.value)}
          />

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label className="flex min-h-[40px] items-center gap-2 rounded-control border border-surface-border bg-background px-3 text-sm">
              <input
                type="checkbox"
                disabled={!isOwner}
                checked={supportsColor}
                onChange={(e) => setSupportsColor(e.target.checked)}
                className="h-4 w-4 accent-primary"
              />
              <span>Supports color</span>
            </label>
            <label className="flex min-h-[40px] items-center gap-2 rounded-control border border-surface-border bg-background px-3 text-sm">
              <input
                type="checkbox"
                disabled={!isOwner}
                checked={supportsDuplex}
                onChange={(e) => setSupportsDuplex(e.target.checked)}
                className="h-4 w-4 accent-primary"
              />
              <span>Supports double-sided</span>
            </label>
            <label className="flex min-h-[40px] items-center gap-2 rounded-control border border-surface-border bg-background px-3 text-sm">
              <input
                type="checkbox"
                disabled={!isOwner}
                checked={supportsA3}
                onChange={(e) => setSupportsA3(e.target.checked)}
                className="h-4 w-4 accent-primary"
              />
              <span>Supports A3 paper</span>
            </label>
            <label className="flex min-h-[40px] items-center gap-2 rounded-control border border-surface-border bg-background px-3 text-sm">
              <input
                type="checkbox"
                disabled={!isOwner}
                checked={allowCash}
                onChange={(e) => setAllowCash(e.target.checked)}
                className="h-4 w-4 accent-primary"
              />
              <span>Allow counter cash</span>
            </label>
          </div>

          {isOwner ? (
            <Button type="submit" loading={updateShopMutation.isPending}>
              Save shop details
            </Button>
          ) : null}
        </form>
      </Card>

      <Card
        title="Customer QR Poster & Public Link"
        subtitle="Customers scan this QR code or open the link to upload files without logging in."
      >
        <div className="flex flex-col items-center gap-4 sm:flex-row sm:items-start">
          {qrDataUrl ? (
            <img
              src={qrDataUrl}
              alt={`QR code for ${shop?.shop_code || 'shop'}`}
              className="h-44 w-44 rounded-card border border-surface-border bg-card p-2 shadow-soft"
            />
          ) : (
            <div className="flex h-44 w-44 items-center justify-center rounded-card border border-surface-border bg-surface-muted text-xs text-ink-muted">
              QR preview
            </div>
          )}

          <div className="w-full flex-1 space-y-3">
            {publicUrl ? (
              <div className="space-y-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
                  Public shop link
                </p>
                <p className="break-all rounded-control border border-surface-border bg-background px-3 py-2 text-xs font-medium text-ink">
                  {publicUrl}
                </p>
              </div>
            ) : null}

            <div className="flex flex-wrap gap-2">
              {publicUrl ? (
                <Button variant="secondary" onClick={() => handleCopyLink(publicUrl)}>
                  Copy link
                </Button>
              ) : null}
              {qrDataUrl ? (
                <a
                  href={qrDataUrl}
                  download={`xeroxy-qr-${shop?.shop_code || 'shop'}.png`}
                  className="inline-flex min-h-[44px] items-center justify-center rounded-control bg-primary px-4 py-2.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
                >
                  Download QR
                </a>
              ) : null}
              <Button variant="secondary" onClick={() => window.print?.()}>
                Print QR
              </Button>
            </div>
          </div>
        </div>
      </Card>

      {isOwner ? (
        <Card
          title="Staff Members"
          subtitle="Create staff logins for counter employees (restricted from billing & pricing)."
        >
          <div className="space-y-4">
            <form onSubmit={handleAddStaff} noValidate className="space-y-3 border-b border-surface-border pb-4">
              {staffError ? <Alert variant="error">{staffError}</Alert> : null}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Input
                  label="Staff full name"
                  name="staffName"
                  placeholder="Priya Nair"
                  value={staffName}
                  onChange={(e) => setStaffName(e.target.value)}
                />
                <Input
                  label="Staff email"
                  name="staffEmail"
                  type="email"
                  placeholder="staff@shop.com"
                  value={staffEmail}
                  onChange={(e) => setStaffEmail(e.target.value)}
                />
                <Input
                  label="Staff mobile"
                  name="staffMobile"
                  placeholder="9876543211"
                  value={staffMobile}
                  onChange={(e) => setStaffMobile(e.target.value)}
                />
                <Input
                  label="Temporary password"
                  name="staffPassword"
                  type="password"
                  placeholder="At least 8 chars"
                  value={staffPassword}
                  onChange={(e) => setStaffPassword(e.target.value)}
                />
              </div>
              <Button type="submit" loading={createStaffMutation.isPending}>
                Add staff member
              </Button>
            </form>

            {!staffList || staffList.length === 0 ? (
              <p className="text-sm text-ink-muted">No staff accounts created yet.</p>
            ) : (
              <div className="space-y-2">
                {staffList.map((member: StaffResponse) => (
                  <div
                    key={member.staff_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-surface-border bg-background p-3"
                  >
                    <div>
                      <p className="text-sm font-semibold text-ink">{member.full_name}</p>
                      <p className="text-xs text-ink-muted">
                        {member.email} • {member.mobile || 'No mobile'}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <span
                        className={[
                          'rounded-full border px-2.5 py-0.5 text-[11px] font-semibold',
                          member.is_active
                            ? 'border-success-border bg-success-soft text-success-ink'
                            : 'border-surface-border bg-surface-muted text-ink-muted',
                        ].join(' ')}
                      >
                        {member.is_active ? 'Active' : 'Disabled'}
                      </span>
                      <Button
                        variant="secondary"
                        disabled={toggleStaffMutation.isPending}
                        onClick={() => toggleStaffMutation.mutate(member.staff_id)}
                        className="min-h-[36px] px-3 py-1 text-xs"
                      >
                        {member.is_active ? 'Disable' : 'Enable'}
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </Card>
      ) : null}
    </div>
  )
}
