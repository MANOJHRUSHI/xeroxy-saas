import type { HTMLAttributes, ReactNode } from 'react'

export interface CardProps extends HTMLAttributes<HTMLDivElement> {
  title?: string
  subtitle?: string
  footer?: ReactNode
  children: ReactNode
}

export function Card({ title, subtitle, footer, children, className = '', ...props }: CardProps) {
  return (
    <section
      className={`rounded-card border border-surface-border bg-card p-5 shadow-soft sm:p-6 ${className}`.trim()}
      {...props}
    >
      {(title || subtitle) && (
        <header className="mb-5 space-y-1">
          {title ? <h1 className="text-xl font-bold tracking-tight text-ink sm:text-2xl">{title}</h1> : null}
          {subtitle ? <p className="text-sm text-ink-muted">{subtitle}</p> : null}
        </header>
      )}
      <div>{children}</div>
      {footer ? <footer className="mt-5 border-t border-surface-border pt-4">{footer}</footer> : null}
    </section>
  )
}
