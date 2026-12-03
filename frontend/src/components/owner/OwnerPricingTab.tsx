import { useEffect, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ApiError, ownerApi } from '../../lib/api'
import {
  PRICING_RULES,
  validatePricingValues,
  type PricingFieldErrors,
  type PricingFormValues,
} from '../../lib/ownerValidation'
import type { PricingUpdateRequest, ShopDetailResponse } from '../../types/owner'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Input } from '../ui/Input'
import { useToast } from '../ui/Toast'

export interface OwnerPricingTabProps {
  isOwner: boolean
  shop: ShopDetailResponse | undefined
  onForbiddenBlocked?: () => void
}

const EMPTY_PRICING: PricingFormValues = {
  bw_per_page: '',
  color_per_page: '',
  single_sided_fee: '',
  double_sided_fee: '',
  a4_surcharge_per_page: '',
  a3_surcharge_per_page: '',
  copy_handling_fee: '',
  minimum_order_amount: '',
}

export function OwnerPricingTab({ isOwner, shop, onForbiddenBlocked }: OwnerPricingTabProps) {
  const { showToast } = useToast()
  const queryClient = useQueryClient()

  const { data: pricing, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['owner', 'pricing'],
    queryFn: ownerApi.getPricing,
  })

  const [values, setValues] = useState<PricingFormValues>(EMPTY_PRICING)
  const [allowCash, setAllowCash] = useState<boolean>(Boolean(shop?.allow_cash))
  const [fieldErrors, setFieldErrors] = useState<PricingFieldErrors>({})
  const [serverError, setServerError] = useState<string | null>(null)

  useEffect(() => {
    if (error instanceof ApiError && error.status === 403) {
      onForbiddenBlocked?.()
    }
  }, [error, onForbiddenBlocked])

  useEffect(() => {
    if (pricing) {
      setValues({
        bw_per_page: String(pricing.bw_per_page),
        color_per_page: String(pricing.color_per_page),
        single_sided_fee: String(pricing.single_sided_fee),
        double_sided_fee: String(pricing.double_sided_fee),
        a4_surcharge_per_page: String(pricing.a4_surcharge_per_page),
        a3_surcharge_per_page: String(pricing.a3_surcharge_per_page),
        copy_handling_fee: String(pricing.copy_handling_fee),
        minimum_order_amount: String(pricing.minimum_order_amount),
      })
    }
  }, [pricing])

  useEffect(() => {
    if (shop) {
      setAllowCash(shop.allow_cash)
    }
  }, [shop])

  const saveMutation = useMutation({
    mutationFn: async (payload: { pricing: PricingUpdateRequest; updateAllowCash?: boolean }) => {
      const updatedPricing = await ownerApi.updatePricing(payload.pricing)
      if (payload.updateAllowCash !== undefined) {
        await ownerApi.updateShop({ allow_cash: payload.updateAllowCash })
      }
      return updatedPricing
    },
    onSuccess: () => {
      setServerError(null)
      void queryClient.invalidateQueries({ queryKey: ['owner', 'pricing'] })
      void queryClient.invalidateQueries({ queryKey: ['owner', 'shop'] })
      showToast('Pricing settings saved.', 'success')
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : 'Unable to save pricing right now.'
      setServerError(msg)
      showToast(msg, 'error')
    },
  })

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setServerError(null)
    const { errors, payload } = validatePricingValues(values)
    setFieldErrors(errors)
    if (!payload) {
      return
    }
    const allowCashChanged = shop ? allowCash !== shop.allow_cash : false
    saveMutation.mutate({
      pricing: payload,
      updateAllowCash: allowCashChanged ? allowCash : undefined,
    })
  }

  if (isLoading) {
    return (
      <Card>
        <div className="animate-pulse space-y-3">
          <div className="h-6 w-40 rounded-control bg-surface-muted" />
          <div className="h-10 w-full rounded-control bg-surface-muted" />
          <div className="h-10 w-full rounded-control bg-surface-muted" />
        </div>
      </Card>
    )
  }

  if (isError || !pricing) {
    return (
      <Card title="Pricing unavailable">
        <div className="space-y-3">
          <Alert variant="error">
            {error instanceof ApiError ? error.message : 'Unable to load pricing settings.'}
          </Alert>
          <Button variant="secondary" onClick={() => refetch()}>
            Retry
          </Button>
        </div>
      </Card>
    )
  }

  return (
    <Card
      title="Pricing & Cash Settings"
      subtitle={`All amounts in ${pricing.currency}. ${isOwner ? 'Update rates below.' : 'Read-only view for staff.'}`}
    >
      <form onSubmit={handleSubmit} noValidate className="space-y-4">
        {serverError ? <Alert variant="error">{serverError}</Alert> : null}

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          {PRICING_RULES.map((rule) => (
            <Input
              key={rule.field}
              label={`${rule.label} (${pricing.currency})`}
              name={rule.field}
              type="number"
              step="0.01"
              min={rule.min}
              max={rule.max}
              disabled={!isOwner}
              value={values[rule.field]}
              onChange={(e) => setValues((prev) => ({ ...prev, [rule.field]: e.target.value }))}
              error={fieldErrors[rule.field]}
              hint={`Allowed: ${rule.min.toFixed(2)} – ${rule.max.toFixed(2)}`}
            />
          ))}
        </div>

        <label className="flex min-h-[44px] items-center justify-between gap-3 rounded-control border border-surface-border bg-background px-3.5 py-2.5 text-sm">
          <div>
            <p className="font-semibold text-ink">Allow cash payments at counter</p>
            <p className="text-xs text-ink-muted">
              Lets the shop owner mark pending orders as cash paid.
            </p>
          </div>
          <input
            type="checkbox"
            name="allow_cash"
            disabled={!isOwner}
            checked={allowCash}
            onChange={(e) => setAllowCash(e.target.checked)}
            className="h-5 w-5 shrink-0 accent-primary"
          />
        </label>

        {isOwner ? (
          <Button type="submit" loading={saveMutation.isPending}>
            Save pricing
          </Button>
        ) : null}
      </form>
    </Card>
  )
}
