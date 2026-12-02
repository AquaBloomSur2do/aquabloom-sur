import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/useAuth';

export function NotFound() {
  const { user } = useAuth();
  const navigate = useNavigate();
  // React Router marca con `key === 'default'` la primera página cargada: si no lo
  // es, se llegó aquí navegando dentro de la app y hay una página anterior.
  const { key } = useLocation();
  const canGoBack = Boolean(user) && key !== 'default';

  return (
    <main className="access-error-page">
      <section className="access-error-card">
        <span className="access-error-icon" aria-hidden="true">?</span>
        <p className="access-error-code">404</p>
        <h1>Página no encontrada</h1>
        <p>
          La página que buscas no existe o fue movida.
          {user ? ' Tu sesión sigue abierta.' : ''}
        </p>
        <div className="access-error-actions">
          {canGoBack && (
            <button
              type="button"
              className="access-error-action"
              onClick={() => navigate(-1)}
            >
              Volver a la página anterior
            </button>
          )}
          <Link
            className={canGoBack ? 'access-error-action access-error-action--ghost' : 'access-error-action'}
            to={user ? '/dashboard' : '/'}
          >
            {user ? 'Ir al dashboard' : 'Volver al inicio'}
          </Link>
        </div>
      </section>
    </main>
  );
}
