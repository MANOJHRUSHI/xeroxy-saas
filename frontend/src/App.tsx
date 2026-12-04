import { Suspense, lazy, useEffect } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, Route, Routes, useLocation } from 'react-router-dom'

import { ProtectedRoute } from './components/auth/ProtectedRoute'
import { ErrorBoundary } from './components/ui/ErrorBoundary'
import { Spinner } from './components/ui/Spinner'
import { ToastProvider } from './components/ui/Toast'
import { AuthProvider } from './context/AuthContext'

const LandingPage = lazy(() =>
  import('./pages/LandingPage').then((m) => ({ default: m.LandingPage })),
)
const LoginPage = lazy(() =>
  import('./pages/LoginPage').then((m) => ({ default: m.LoginPage })),
)
const RegisterCustomerPage = lazy(() =>
  import('./pages/RegisterCustomerPage').then((m) => ({ default: m.RegisterCustomerPage })),
)
const RegisterShopOwnerPage = lazy(() =>
  import('./pages/RegisterShopOwnerPage').then((m) => ({ default: m.RegisterShopOwnerPage })),
)
const ForgotPasswordPage = lazy(() =>
  import('./pages/ForgotPasswordPage').then((m) => ({ default: m.ForgotPasswordPage })),
)
const ResetPasswordPage = lazy(() =>
  import('./pages/ResetPasswordPage').then((m) => ({ default: m.ResetPasswordPage })),
)
const VerifyEmailPage = lazy(() =>
  import('./pages/VerifyEmailPage').then((m) => ({ default: m.VerifyEmailPage })),
)
const PublicShopPage = lazy(() =>
  import('./pages/PublicShopPage').then((m) => ({ default: m.PublicShopPage })),
)
const PublicUploadPage = lazy(() =>
  import('./pages/PublicUploadPage').then((m) => ({ default: m.PublicUploadPage })),
)
const NewPrintJobPage = lazy(() =>
  import('./pages/NewPrintJobPage').then((m) => ({ default: m.NewPrintJobPage })),
)
const MyJobsPage = lazy(() =>
  import('./pages/MyJobsPage').then((m) => ({ default: m.MyJobsPage })),
)
const JobDetailPage = lazy(() =>
  import('./pages/JobDetailPage').then((m) => ({ default: m.JobDetailPage })),
)
const OwnerDashboardPage = lazy(() =>
  import('./pages/OwnerDashboardPage').then((m) => ({ default: m.OwnerDashboardPage })),
)
const AdminDashboardPage = lazy(() =>
  import('./pages/AdminDashboardPage').then((m) => ({ default: m.AdminDashboardPage })),
)
const NotFoundPage = lazy(() =>
  import('./pages/NotFoundPage').then((m) => ({ default: m.NotFoundPage })),
)

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: false,
      refetchOnWindowFocus: false,
    },
  },
})

function resolvePageTitle(pathname: string): string {
  if (pathname === '/') return 'Xeroxy — Smart Print Shop Platform'
  if (pathname === '/login') return 'Sign in — Xeroxy'
  if (pathname === '/register') return 'Create customer account — Xeroxy'
  if (pathname === '/register-shop') return 'Register print shop — Xeroxy'
  if (pathname === '/forgot-password') return 'Forgot password — Xeroxy'
  if (pathname === '/reset-password') return 'Reset password — Xeroxy'
  if (pathname === '/verify-email') return 'Verify email — Xeroxy'
  if (pathname.startsWith('/s/')) return 'Quick Print Upload — Xeroxy'
  if (pathname.startsWith('/shop/') && pathname.endsWith('/print')) return 'New print job — Xeroxy'
  if (pathname.startsWith('/shop/')) return 'Print shop — Xeroxy'
  if (pathname === '/customer' || pathname === '/customer/jobs') return 'My jobs — Xeroxy'
  if (pathname.startsWith('/customer/jobs/')) return 'Job details — Xeroxy'
  if (pathname === '/owner') return 'Shop Operations — Xeroxy'
  if (pathname === '/admin') return 'Platform Admin — Xeroxy'
  return 'Page not found — Xeroxy'
}

function PageTitleUpdater() {
  const { pathname } = useLocation()
  useEffect(() => {
    document.title = resolvePageTitle(pathname)
  }, [pathname])
  return null
}

function RouteFallback() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-background">
      <Spinner size="lg" label="Loading page" className="text-primary" />
    </div>
  )
}

export function AppRoutes() {
  return (
    <>
      <PageTitleUpdater />
      <Suspense fallback={<RouteFallback />}>
        <Routes>
          <Route path="/" element={<LandingPage />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="/register" element={<RegisterCustomerPage />} />
          <Route path="/register-shop" element={<RegisterShopOwnerPage />} />
          <Route path="/forgot-password" element={<ForgotPasswordPage />} />
          <Route path="/reset-password" element={<ResetPasswordPage />} />
          <Route path="/verify-email" element={<VerifyEmailPage />} />
          <Route path="/s/:slug" element={<PublicUploadPage />} />
          <Route path="/shop/:shopCode" element={<PublicShopPage />} />

          <Route
            path="/shop/:shopCode/print"
            element={
              <ProtectedRoute allowedRoles={['CUSTOMER']}>
                <NewPrintJobPage />
              </ProtectedRoute>
            }
          />

          <Route
            path="/customer"
            element={
              <ProtectedRoute allowedRoles={['CUSTOMER']}>
                <MyJobsPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/customer/jobs"
            element={
              <ProtectedRoute allowedRoles={['CUSTOMER']}>
                <MyJobsPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/customer/jobs/:jobId"
            element={
              <ProtectedRoute allowedRoles={['CUSTOMER']}>
                <JobDetailPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/owner"
            element={
              <ProtectedRoute allowedRoles={['SHOP_OWNER', 'STAFF']}>
                <OwnerDashboardPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/admin"
            element={
              <ProtectedRoute allowedRoles={['SUPER_ADMIN']}>
                <AdminDashboardPage />
              </ProtectedRoute>
            }
          />

          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </Suspense>
    </>
  )
}

export function App() {
  return (
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
          <AuthProvider>
            <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
              <AppRoutes />
            </BrowserRouter>
          </AuthProvider>
        </ToastProvider>
      </QueryClientProvider>
    </ErrorBoundary>
  )
}

export default App
