import type { Config } from 'tailwindcss'

const config: Config = {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        // Ink Blue design system tokens (defined once; never hardcode hex values in components)
        primary: {
          DEFAULT: '#2563EB',
          hover: '#1D4ED8',
          soft: '#EFF6FF',
          border: '#BFDBFE',
        },
        ink: {
          DEFAULT: '#0F172A',
          muted: '#475569',
          subtle: '#64748B',
        },
        background: '#F8FAFC',
        card: '#FFFFFF',
        surface: {
          muted: '#F1F5F9',
          border: '#E2E8F0',
        },
        accent: {
          DEFAULT: '#F59E0B',
          soft: '#FFFBEB',
          border: '#FDE68A',
          ink: '#92400E',
        },
        success: {
          DEFAULT: '#16A34A',
          soft: '#F0FDF4',
          border: '#BBF7D0',
          ink: '#166534',
        },
        error: {
          DEFAULT: '#DC2626',
          soft: '#FEF2F2',
          border: '#FECACA',
          ink: '#991B1B',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'BlinkMacSystemFont', 'Segoe UI', 'sans-serif'],
      },
      borderRadius: {
        card: '12px',
        control: '12px',
      },
      boxShadow: {
        soft: '0 4px 20px -2px rgba(15, 23, 42, 0.06), 0 2px 6px -1px rgba(15, 23, 42, 0.04)',
        'soft-lg': '0 10px 30px -5px rgba(15, 23, 42, 0.08), 0 4px 10px -2px rgba(15, 23, 42, 0.04)',
      },
    },
  },
  plugins: [],
}

export default config
