import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'

import { ProtectedRoute } from './components/auth/ProtectedRoute'
import { Spinner } from './components/ui/Spinner'
import { ToastProvider } from './components/ui/Toast'
import { AuthProvider, getRoleHomePath, useAuth } from './context/AuthContext'
import { JobDetailPage } from './pages/JobDetailPage'
import { ForgotPasswordPage } from './pages/ForgotPasswordPage'
import { LoginPage } from './pages/LoginPage'
import { MyJobsPage } from './pages/MyJobsPage'
import { NewPrintJobPage } from './pages/NewPrintJobPage'
import { NotFoundPage } from './pages/NotFoundPage'
import { OwnerDashboardPage } from './pages/OwnerDashboardPage'
import { PublicShopPage } from './pages/PublicShopPage'
import { RegisterCustomerPage } from './pages/RegisterCustomerPage'
import { RegisterShopOwnerPage } from './pages/RegisterShopOwnerPage'
import { ResetPasswordPage } from './pages/ResetPasswordPage'
import { RoleDashboardPage } from './pages/RoleDashboardPage'
import { VerifyEmailPage } from './pages/VerifyEmailPage'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: false,
      refetchOnWindowFocus: false,
    },
  },
})

function HomeRedirect() {
  const { user, isInitializing } = useAuth()

  if (isInitializing) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <Spinner size="lg" label="Loading application" className="text-primary" />
      </div>
    )
  }

  if (user) {
    return <Navigate to={getRoleHomePath(user.role)} replace />
  }

  return <Navigate to="/login" replace />
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<HomeRedirect />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterCustomerPage />} />
      <Route path="/register-shop" element={<RegisterShopOwnerPage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route path="/verify-email" element={<VerifyEmailPage />} />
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
            <RoleDashboardPage area="admin" />
          </ProtectedRoute>
        }
      />

      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <AuthProvider>
          <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
            <AppRoutes />
          </BrowserRouter>
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>
  )
}

export default App
