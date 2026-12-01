import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { AuthContext } from './auth-context';
import type { AuthContextType, User, UserMembership } from './auth-context';
import {
  AUTH_BASE_URL,
  AuthRequestError,
  getSession,
  loginWithPassword,
  logoutSession,
  refreshSession,
  registerAccount,
  setSession,
  type AuthSession,
} from '../services/authSession';
import { clearActiveOrganizationId } from '../services/executions';

interface AuthProviderProps {
  children: ReactNode;
}

interface CurrentUserResponse {
  id: string;
  email: string | null;
  memberships: UserMembership[];
}

async function fetchCurrentUser(session: AuthSession): Promise<User> {
  const response = await fetch(`${AUTH_BASE_URL}/auth/me`, {
    headers: { Authorization: `Bearer ${session.access_token}` },
  });
  if (!response.ok) {
    throw new AuthRequestError('No se pudo obtener el perfil de la sesión.', response.status);
  }
  const profile = (await response.json()) as CurrentUserResponse;
  return {
    id: profile.id,
    email: profile.email,
    app_metadata: session.user.app_metadata ?? {},
    memberships: Array.isArray(profile.memberships) ? profile.memberships : [],
  };
}

export const AuthProvider = ({ children }: AuthProviderProps) => {
  const [user, setUser] = useState<User | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    let isMounted = true;

    // Restaura la sesión de la pestaña rotando el refresh token: el access
    // token guardado pudo vencer (dura minutos).
    const restoreSession = async () => {
      try {
        if (!getSession()) return;
        const renewed = await refreshSession();
        if (!renewed) return;
        const profile = await fetchCurrentUser(renewed);
        if (isMounted) {
          setUser(profile);
          setToken(renewed.access_token);
        }
      } catch (error) {
        console.error('No se pudo restaurar la sesión de autenticación.', error);
        setSession(null);
        if (isMounted) {
          setUser(null);
          setToken(null);
        }
      } finally {
        if (isMounted) setIsLoading(false);
      }
    };

    void restoreSession();

    return () => {
      isMounted = false;
    };
  }, []);

  const login: AuthContextType['login'] = async ({ email, password, secondFactor }) => {
    const session = await loginWithPassword(email, password, secondFactor);
    if (session.mfa_required) {
      await logoutSession();
      throw new AuthRequestError(
        'Esta cuenta requiere segundo factor (MFA). Ingresa el código de tu aplicación de autenticación.',
        403
      );
    }
    clearActiveOrganizationId();
    setUser(await fetchCurrentUser(session));
    setToken(session.access_token);
  };

  // El registro devuelve la misma sesión que el login: la cuenta queda dentro.
  const register: AuthContextType['register'] = async (data) => {
    const session = await registerAccount(data);
    clearActiveOrganizationId();
    setUser(await fetchCurrentUser(session));
    setToken(session.access_token);
  };

  const logout: AuthContextType['logout'] = async () => {
    clearActiveOrganizationId();
    setUser(null);
    setToken(null);
    await logoutSession();
  };

  if (isLoading) {
    return <div role="status">Cargando sesión...</div>;
  }

  return (
    <AuthContext.Provider value={{ user, token, isLoading, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
};
