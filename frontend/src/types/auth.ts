export type UserRole = 'CUSTOMER' | 'SHOP_OWNER' | 'STAFF' | 'SUPER_ADMIN'

export interface UserResponse {
  id: string
  email: string
  mobile: string | null
  full_name: string
  role: UserRole
  is_active: boolean
  email_verified: boolean
  shop_id: string | null
  shop_code: string | null
  created_at: string
}

export interface TokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
  user: UserResponse
}

export interface ShopRegistrationResponse extends TokenResponse {
  shop_id: string
  shop_code: string
  shop_name: string
  qr_target_url: string
}

export interface MessageResponse {
  message: string
}

export interface LoginRequest {
  email: string
  password: string
}

export interface CustomerRegisterRequest {
  full_name: string
  email: string
  mobile?: string
  password: string
}

export interface ShopRegisterRequest {
  shop_name: string
  owner_name: string
  mobile: string
  email: string
  address: string
  password: string
  supports_a3: boolean
  supports_color: boolean
  supports_duplex: boolean
}

export interface ForgotPasswordRequest {
  email: string
}

export interface ResetPasswordRequest {
  token: string
  new_password: string
}

export interface VerifyEmailRequest {
  token: string
}

export interface ResendVerificationRequest {
  email: string
}
