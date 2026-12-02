import { useEffect, useState } from 'react';
import { apiClient } from '../services/apiClient';

interface ProfileSummary {
  id: string;
  email?: string | null;
  name?: string | null;
}

/** Perfiles de la plataforma (GET /api/v1/dashboard/profiles), para Administración. */
export function RegisteredProfiles() {
  const [profiles, setProfiles] = useState<ProfileSummary[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let isMounted = true;
    apiClient
      .get<ProfileSummary[]>('dashboard/profiles')
      .then((data) => {
        if (isMounted) setProfiles(Array.isArray(data) ? data : []);
      })
      .catch((err: unknown) => {
        if (isMounted) {
          setError(
            err instanceof Error ? err.message : 'Error al cargar perfiles',
          );
        }
      })
      .finally(() => {
        if (isMounted) setIsLoading(false);
      });
    return () => {
      isMounted = false;
    };
  }, []);

  return (
    <section className="card" aria-label="Perfiles registrados">
      <div className="card-head">
        <div>
          <h2>Perfiles registrados</h2>
          <p className="card-note">Usuarios con cuenta en la plataforma.</p>
        </div>
        {!isLoading && !error && (
          <span className="badge restricted">
            <span aria-hidden="true">👥</span> {profiles.length}{' '}
            {profiles.length === 1 ? 'usuario' : 'usuarios'}
          </span>
        )}
      </div>

      {isLoading ? (
        <div className="card-body">
          <div className="skeleton-loader" style={{ maxWidth: '100%', height: 64 }}>
            <span className="visually-hidden">Cargando tabla de perfiles...</span>
          </div>
        </div>
      ) : error ? (
        <div className="card-body">
          <div className="status-banner danger" role="alert">
            <span>
              <span aria-hidden="true">⚠️</span> {error}
            </span>
          </div>
        </div>
      ) : profiles.length === 0 ? (
        <div className="card-body">
          <p className="subtitle">No hay perfiles registrados en la plataforma.</p>
        </div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Usuario</th>
                <th>Correo electrónico</th>
                <th>ID</th>
              </tr>
            </thead>
            <tbody>
              {profiles.map((profile) => (
                <tr key={profile.id}>
                  <td className="cell-title">
                    {profile.name || <span className="cell-sub">Sin nombre</span>}
                  </td>
                  <td>
                    {profile.email || <span className="cell-sub">Sin correo</span>}
                  </td>
                  <td>
                    <span className="code-pill" title={profile.id}>
                      {profile.id.substring(0, 8)}…
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
