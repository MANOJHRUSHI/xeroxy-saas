import { Component, type ErrorInfo, type ReactNode } from 'react'

import { Alert } from './Alert'
import { Button } from './Button'
import { Card } from './Card'

interface ErrorBoundaryProps {
  children: ReactNode
}

interface ErrorBoundaryState {
  hasError: boolean
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false }

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true }
  }

  componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Keep UI free of raw stack traces or sensitive error details.
  }

  handleReset = (): void => {
    this.setState({ hasError: false })
  }

  render(): ReactNode {
    if (this.state.hasError) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-background px-4 py-8 text-ink">
          <div className="w-full max-w-md">
            <Card
              title="Something went wrong"
              subtitle="An unexpected display error occurred. Your account and print data are safe."
            >
              <div className="space-y-4">
                <Alert variant="error">
                  Please try refreshing this view or return to the home page.
                </Alert>
                <div className="flex flex-col gap-2 sm:flex-row">
                  <Button variant="primary" fullWidth onClick={this.handleReset}>
                    Try again
                  </Button>
                  <a
                    href="/"
                    className="inline-flex min-h-[44px] flex-1 items-center justify-center rounded-control border border-surface-border bg-card px-4 py-2.5 text-sm font-semibold text-ink shadow-soft hover:bg-surface-muted"
                  >
                    Home
                  </a>
                </div>
              </div>
            </Card>
          </div>
        </div>
      )
    }

    return this.props.children
  }
}
