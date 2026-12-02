import { useEffect, useState, type ReactNode } from 'react';
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigate,
} from 'react-router-dom';
import { useAuth } from '../contexts/useAuth';

type NavSection = 'Plataforma' | 'Colaboración' | 'Gestión';

interface MenuItem {
  path: string;
  label: string;
  section: NavSection;
  icon: ReactNode;
  allowedRoles: string[];
}

const icon = (paths: ReactNode) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    {paths}
  </svg>
);

const ALL_ROLES = [
  'admin',
  'administrador',
  'supervisor',
  'investigador',
  'auditor',
];

const MENU_ITEMS: MenuItem[] = [
  {
    path: '/dashboard',
    label: 'Dashboard',
    section: 'Plataforma',
    icon: icon(
      <>
        <rect x="3" y="3" width="7" height="7" rx="1.5" />
        <rect x="14" y="3" width="7" height="7" rx="1.5" />
        <rect x="3" y="14" width="7" height="7" rx="1.5" />
        <rect x="14" y="14" width="7" height="7" rx="1.5" />
      </>,
    ),
    allowedRoles: ['administrador', 'investigador'],
  },
  {
    path: '/lakes',
    label: 'Catálogo de Lagos',
    section: 'Plataforma',
    icon: icon(
      <>
        <path d="M2 15c2.5-2.5 4.5 2.5 7.5 0s5 2.5 7.5 0 3.5-1 5-1" />
        <path d="M2 19c2.5-2.5 4.5 2.5 7.5 0s5 2.5 7.5 0 3.5-1 5-1" />
        <path d="M12 3c-2 3-4 5.2-4 7.5a4 4 0 0 0 8 0C16 8.2 14 6 12 3Z" />
      </>,
    ),
    allowedRoles: ['administrador', 'investigador'],
  },
  {
    path: '/stations',
    label: 'Estaciones',
    section: 'Plataforma',
    icon: icon(
      <>
        <path d="M12 21s-6-5.4-6-10a6 6 0 0 1 12 0c0 4.6-6 10-6 10Z" />
        <circle cx="12" cy="11" r="2.2" />
      </>,
    ),
    allowedRoles: ['administrador', 'investigador'],
  },
  {
    path: '/library',
    label: 'Biblioteca',
    section: 'Colaboración',
    icon: icon(
      <>
        <path d="M4 4.5A1.5 1.5 0 0 1 5.5 3H11v18H5.5A1.5 1.5 0 0 1 4 19.5Z" />
        <path d="M13 3h5.5A1.5 1.5 0 0 1 20 4.5v15a1.5 1.5 0 0 1-1.5 1.5H13Z" />
      </>,
    ),
    allowedRoles: [...ALL_ROLES, 'author', 'org_admin', 'reviewer'],
  },
  {
    path: '/datasets/review',
    label: 'Revisión de datasets',
    section: 'Colaboración',
    icon: icon(
      <>
        <path d="M9 11l2.5 2.5L16 9" />
        <path d="M20 12v6.5a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18.5v-13A1.5 1.5 0 0 1 5.5 4H14" />
      </>,
    ),
    allowedRoles: ALL_ROLES,
  },
  {
    path: '/organizations',
    label: 'Administración',
    section: 'Gestión',
    icon: icon(
      <>
        <path d="M12 3l7.5 3v5.5c0 4.6-3.2 8.2-7.5 9.5-4.3-1.3-7.5-4.9-7.5-9.5V6Z" />
        <path d="M9 12l2 2 4-4" />
      </>,
    ),
    allowedRoles: ['administrador'],
  },
];

const PROFILE_ITEM: Omit<MenuItem, 'allowedRoles'> = {
  path: '/profile',
  label: 'Mi perfil',
  section: 'Gestión',
  icon: icon(
    <>
      <circle cx="12" cy="8" r="4" />
      <path d="M4 21a8 8 0 0 1 16 0" />
    </>,
  ),
};

const SECTIONS: NavSection[] = ['Plataforma', 'Colaboración', 'Gestión'];

// Título de la barra superior según la ruta activa (la más específica gana).
const PAGE_TITLES: Array<[RegExp, string, string]> = [
  [/^\/dashboard/, 'Dashboard', 'Resumen operativo'],
  [/^\/lakes\/new/, 'Registrar lago', 'Catálogo de lagos'],
  [/^\/lakes\/[^/]+\/stations/, 'Estación', 'Catálogo de lagos'],
  [/^\/lakes\/[^/]+\/edit/, 'Editar lago', 'Catálogo de lagos'],
  [/^\/lakes\/[^/]+/, 'Detalle del lago', 'Catálogo de lagos'],
  [/^\/lakes/, 'Catálogo de Lagos', 'Lagos monitoreados'],
  [/^\/stations/, 'Estaciones', 'Red de monitoreo'],
  [/^\/datasets\/review/, 'Revisión de datasets', 'Curación del dataset oficial'],
  [/^\/library/, 'Biblioteca científica', 'Conocimiento compartido'],
  [/^\/(scientific\/jobs|estimations)/, 'Ejecución científica', 'Motor científico'],
  [/^\/(organizations|admin)/, 'Administración', 'Organizaciones y usuarios'],
  [/^\/profile/, 'Mi perfil', 'Cuenta'],
];

const getInitials = (email: string | null | undefined): string => {
  const local = (email ?? '').split('@')[0] ?? '';
  const parts = local.split(/[._-]+/).filter(Boolean);
  const initials =
    parts.length >= 2 ? parts[0][0] + parts[1][0] : local.slice(0, 2);
  return (initials || 'AB').toUpperCase();
};

export const PrivateLayout = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const { user, isLoading, logout } = useAuth();
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  // Rol global emitido por el servidor (no editable por el usuario).
  const role = user?.app_metadata?.role;
  const userRole = typeof role === 'string' ? role : null;
  const roleLabel =
    userRole === 'sin_asignar' ? 'No asignado' : userRole || 'No asignado';

  // Cierra el menú móvil al cambiar de página.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setIsSidebarOpen(false);
  }, [location.pathname]);

  const handleLogout = async () => {
    await logout();
    navigate('/login', { replace: true });
  };

  // Si userRole es 'sin_asignar', visibleMenuItems quedará vacío de forma segura
  const visibleMenuItems = MENU_ITEMS.filter(
    (item) => userRole && item.allowedRoles.includes(userRole),
  );
  const navItems = [...visibleMenuItems, PROFILE_ITEM];

  const [, pageTitle, pageContext] = PAGE_TITLES.find(([pattern]) =>
    pattern.test(location.pathname),
  ) ?? [null, 'AquaBloom Sur', 'Ciencia colaborativa de lagos'];

  if (isLoading) {
    return (
      <div className="app-loading" role="status" aria-live="polite">
        <span className="app-loading-spinner" aria-hidden="true" />
        <span>Cargando sesión...</span>
      </div>
    );
  }

  return (
    <div className={`app-shell${isSidebarOpen ? ' is-sidebar-open' : ''}`}>
      <aside className="app-sidebar" id="app-sidebar">
        <Link
          className="app-brand"
          to="/dashboard"
          aria-label="AquaBloom Sur, inicio"
        >
          <span className="app-brand-mark" aria-hidden="true">
            <svg viewBox="0 0 32 32" fill="none">
              <path d="M16 3C12 9 7 14.2 7 20a9 9 0 0 0 18 0c0-5.8-5-11-9-17Z" />
              <path d="M11 20a5 5 0 0 0 5 5" />
            </svg>
          </span>
          <span className="app-brand-copy">
            <strong>AquaBloom Sur</strong>
            <small>Ciencia colaborativa de lagos</small>
          </span>
        </Link>

        <nav className="app-nav" aria-label="Navegación principal">
          {SECTIONS.map((section) => {
            const items = navItems.filter((item) => item.section === section);
            if (items.length === 0) return null;
            return (
              <div className="app-nav-group" key={section}>
                <p className="app-nav-section">{section}</p>
                {items.map((item) => (
                  <NavLink
                    key={item.path}
                    to={item.path}
                    className={({ isActive }) =>
                      `app-nav-link${isActive ? ' is-active' : ''}`
                    }
                  >
                    <span className="app-nav-icon">{item.icon}</span>
                    <span>{item.label}</span>
                  </NavLink>
                ))}
              </div>
            );
          })}
          {visibleMenuItems.length === 0 && (
            <p className="app-nav-help">
              Contacte a soporte para solicitar permisos.
            </p>
          )}
        </nav>

        <div className="app-sidebar-note">
          <strong>Datos protegidos</strong>
          <p>
            Los recursos mantienen permisos, versiones, licencias, checksum e
            historial de revisión.
          </p>
        </div>

        <div className="app-account">
          <span className="app-avatar" aria-hidden="true">
            {getInitials(user?.email)}
          </span>
          <div className="app-account-copy">
            <strong title={user?.email ?? undefined}>
              {user?.email ?? 'Usuario'}
            </strong>
            <span className="app-role-badge">Rol: {roleLabel}</span>
          </div>
          <button
            className="app-logout"
            onClick={handleLogout}
            title="Cerrar sesión"
          >
            Cerrar Sesión
          </button>
        </div>
      </aside>

      <button
        type="button"
        className="app-sidebar-backdrop"
        aria-label="Cerrar menú"
        tabIndex={-1}
        onClick={() => setIsSidebarOpen(false)}
      />

      <div className="app-main">
        <header className="app-topbar">
          <button
            type="button"
            className="app-menu-toggle"
            aria-controls="app-sidebar"
            aria-expanded={isSidebarOpen}
            aria-label="Abrir menú de navegación"
            onClick={() => setIsSidebarOpen((open) => !open)}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M4 7h16M4 12h16M4 17h16" />
            </svg>
          </button>
          <div className="app-topbar-title">
            <strong>{pageTitle}</strong>
            <small>{pageContext}</small>
          </div>
          <span className="app-topbar-role">{roleLabel}</span>
        </header>

        <main className="app-content">
          <Outlet />
        </main>
      </div>
    </div>
  );
};
