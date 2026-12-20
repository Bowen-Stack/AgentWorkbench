import { useQueryClient } from '@tanstack/react-query'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { api, clearAuthToken, getAuthToken, setAuthModeEnabled, setAuthToken } from './api'
import type { AuthConfig, UserPublic } from './types'

interface AuthContextValue {
  enabled: boolean
  loading: boolean
  user: UserPublic | null
  registrationOpen: boolean
  login: (identifier: string, password: string) => Promise<void>
  register: (username: string, password: string, email?: string) => Promise<void>
  logout: () => Promise<void>
  refresh: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

const DISABLED_CONFIG: AuthConfig = { auth_enabled: false, registration_open: false }

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [config, setConfig] = useState<AuthConfig | null>(null)
  const [user, setUser] = useState<UserPublic | null>(null)
  const [checking, setChecking] = useState(false)

  const loadUser = useCallback(async (): Promise<UserPublic | null> => {
    if (!getAuthToken()) {
      setUser(null)
      return null
    }
    try {
      const current = await api.me()
      setUser(current)
      return current
    } catch {
      clearAuthToken()
      setUser(null)
      return null
    }
  }, [])

  useEffect(() => {
    let active = true
    async function boot(): Promise<void> {
      try {
        const next = await api.getAuthConfig()
        setAuthModeEnabled(next.auth_enabled)
        if (!active) return
        setConfig(next)
        if (next.auth_enabled && getAuthToken()) {
          setChecking(true)
          await loadUser()
          if (active) setChecking(false)
        }
      } catch {
        // Unreachable/legacy backend: treat as auth disabled (protected API
        // calls still enforce auth server-side).
        if (active) setConfig(DISABLED_CONFIG)
      }
    }
    void boot()
    return () => {
      active = false
    }
  }, [loadUser])

  useEffect(() => {
    const onExpired = (): void => {
      setUser(null)
    }
    window.addEventListener('aw-auth-expired', onExpired)
    return () => window.removeEventListener('aw-auth-expired', onExpired)
  }, [])

  const login = useCallback(
    async (identifier: string, password: string): Promise<void> => {
      const response = await api.login(identifier, password)
      setAuthToken(response.token)
      queryClient.clear()
      setUser(response.user)
    },
    [queryClient],
  )

  const register = useCallback(
    async (username: string, password: string, email?: string): Promise<void> => {
      const response = await api.register(username, password, email)
      setAuthToken(response.token)
      queryClient.clear()
      setUser(response.user)
    },
    [queryClient],
  )

  const logout = useCallback(async (): Promise<void> => {
    try {
      await api.logout()
    } catch {
      // Token may already be expired/revoked — still clear local state.
    }
    clearAuthToken()
    queryClient.clear()
    setUser(null)
  }, [queryClient])

  const refresh = useCallback(async (): Promise<void> => {
    await loadUser()
  }, [loadUser])

  const value = useMemo<AuthContextValue>(
    () => ({
      enabled: config?.auth_enabled ?? false,
      loading: config === null || checking,
      user,
      registrationOpen: config?.registration_open ?? false,
      login,
      register,
      logout,
      refresh,
    }),
    [config, checking, user, login, register, logout, refresh],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext)
  if (context === null) {
    throw new Error('useAuth must be used within AuthProvider')
  }
  return context
}
