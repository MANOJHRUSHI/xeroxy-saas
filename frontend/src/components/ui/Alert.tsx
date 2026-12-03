import type { HTMLAttributes, ReactNode } from 'react'

export type AlertVariant = 'info' | 'success' | 'warning' | 'error'

export interface AlertProps extends HTMLAttributes<HTMLDivElement> {
  variant?: AlertVariant
  title?: string
  children: ReactNode
}

const VARIANT_CLASSES: Record<AlertVariant, string> = {
  info: 'border-primary-border bg-primary-soft text-ink',
  success: 'border-success-border bg-success-soft text-success-ink',
  warning: 'border-accent-border bg-accent-soft text-accent-ink',
  error: 'border-error-border bg-error-soft text-error-ink',
}

export function Alert({ variant = 'info', title, children, className = '', ...props }: AlertProps) {
  return (
    <div
      role="alert"
      className={`rounded-control border px-3.5 py-3 text-sm ${VARIANT_CLASSES[variant]} ${className}`.trim()}
      {...props}
    >
      {title ? <p className="mb-0.5 font-semibold">{title}</p> : null}
      <div className="leading-relaxed">{children}</div>
    </div>
  )
}
