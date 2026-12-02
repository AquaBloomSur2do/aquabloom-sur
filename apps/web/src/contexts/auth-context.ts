import { createContext } from 'react';

export interface UserOrganization {
  id: string;
  name: string;
  status: string;
}

export interface UserMembership {
  id: string;
  role: string;
  status: string;
  organization: UserOrganization;
}

/** Usuario autenticado por la API (POST /auth/login + GET /auth/me). */
export interface User {
  id: string;
  email: string | null;
  /** Rol global asignado por el servidor; el cliente no puede modificarlo. */
  app_metadata: { role?: string; auth_provider?: string };
  memberships: UserMembership[];
}

export interface LoginCredentials {
  email: string;
  password: string;
  secondFactor?: string;
}

export interface RegisterData {
  fullName: string;
  email: string;
  password: string;
}

export interface AuthContextType {
  user: User | null;
  token: string | null;
  isLoading: boolean;
  login: (credentials: LoginCredentials) => Promise<void>;
  register: (data: RegisterData) => Promise<void>;
  logout: () => Promise<void>;
}

export const AuthContext = createContext<AuthContextType | undefined>(undefined);
