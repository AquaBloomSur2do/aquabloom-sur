import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { ListPageState } from '../components/ListPageState';
import { ApiError, apiClient } from '../services/apiClient';

// Contratos de GET /organizations/, GET /organizations/{id}/members,
// GET /organizations/profiles y POST /organizations/{id}/members.
interface OrganizationSummary {
  id: string;
  name: string;
  role: string;
}

interface OrganizationMember {
  user_id: string;
  profile_id: string | null;
  full_name: string | null;
  email: string | null;
  role: string;
  status: string;
  created_at: string;
}

interface ProfileOption {
  id: string;
  email: string | null;
  name: string | null;
}

type MemberRole = 'admin' | 'member';

const ROLE_LABELS: Record<string, string> = {
  admin: 'Administrador',
  administrador: 'Administrador',
  supervisor: 'Supervisor',
  investigador: 'Investigador',
  auditor: 'Auditor',
  member: 'Miembro',
};

const roleLabel = (role: string): string =>
  ROLE_LABELS[role.trim().toLowerCase()] ?? role;

const isForbiddenError = (error: unknown): boolean =>
  error instanceof ApiError && error.status === 403;

const errorMessage = (error: unknown, fallback: string): string =>
  error instanceof Error && error.message ? error.message : fallback;

const formatDate = (value: string): string => {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString('es-CL', { day: '2-digit', month: 'short', year: 'numeric' });
};

function renderStatus(status: string) {
  return status.trim().toLowerCase() === 'active' ? (
    <span className="badge validated">
      <span aria-hidden="true">✓</span> Activa
    </span>
  ) : (
    <span className="badge draft">
      <span aria-hidden="true">○</span> Inactiva
    </span>
  );
}

export function OrganizationMembers() {
  const { organizationId = '' } = useParams<{ organizationId: string }>();
  const [organization, setOrganization] = useState<OrganizationSummary | null>(null);
  const [members, setMembers] = useState<OrganizationMember[]>([]);
  const [profiles, setProfiles] = useState<ProfileOption[]>([]);
  const [profilesError, setProfilesError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isForbidden, setIsForbidden] = useState(false);
  const [profileId, setProfileId] = useState('');
  const [role, setRole] = useState<MemberRole>('member');
  const [isAdding, setIsAdding] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);

  const isOrgAdmin = organization?.role.trim().toLowerCase() === 'admin';

  const fetchMembers = useCallback(async () => {
    try {
      const [organizations, memberList] = await Promise.all([
        apiClient.get<OrganizationSummary[]>('organizations/'),
        apiClient.get<OrganizationMember[]>(`organizations/${organizationId}/members`),
      ]);
      setOrganization(organizations.find((org) => org.id === organizationId) ?? null);
      setMembers(memberList);
      setError(null);
      setIsForbidden(false);
    } catch (fetchError) {
      setIsForbidden(isForbiddenError(fetchError));
      setError(errorMessage(fetchError, 'No se pudieron cargar los miembros.'));
      setMembers([]);
    } finally {
      setIsLoading(false);
    }
  }, [organizationId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void fetchMembers();
  }, [fetchMembers]);

  // El listado de perfiles lo entrega la API solo a administradores globales.
  useEffect(() => {
    if (!isOrgAdmin) return;
    let active = true;
    apiClient
      .get<ProfileOption[]>('organizations/profiles')
      .then((result) => {
        if (!active) return;
        setProfiles(result);
        setProfilesError(null);
      })
      .catch((profilesFetchError: unknown) => {
        if (!active) return;
        setProfiles([]);
        setProfilesError(
          isForbiddenError(profilesFetchError)
            ? 'Solo un administrador de la plataforma puede ver el listado de perfiles para agregar miembros.'
            : errorMessage(profilesFetchError, 'No se pudo cargar el listado de perfiles.'),
        );
      });
    return () => {
      active = false;
    };
  }, [isOrgAdmin]);

  const memberProfileIds = new Set(
    members.map((member) => member.profile_id ?? member.user_id),
  );
  const availableProfiles = profiles.filter((profile) => !memberProfileIds.has(profile.id));

  const addMember = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!profileId) return;
    setIsAdding(true);
    setAddError(null);

    try {
      await apiClient.post(`organizations/${organizationId}/members`, {
        profile_id: profileId,
        role,
      });
      setProfileId('');
      setRole('member');
      toast.success('Miembro agregado.');
      await fetchMembers();
    } catch (submitError) {
      const message = errorMessage(submitError, 'No se pudo agregar el miembro.');
      setAddError(message);
      toast.error(message);
    } finally {
      setIsAdding(false);
    }
  };

  return (
    <ListPageState
      eyebrow="Administración"
      title={organization ? `Miembros de ${organization.name}` : 'Miembros de la organización'}
      summary="Revisa quiénes pertenecen a la organización y con qué rol."
      isLoading={isLoading}
      loadingMessage="Cargando miembros..."
      error={error}
      isEmpty={false}
      emptyMessage="La organización no tiene miembros."
      onRetry={() => void fetchMembers()}
      isForbidden={isForbidden}
      forbiddenMessage="No tienes una membresía activa en esta organización."
    >
      <div style={{ display: 'grid', gap: '20px' }}>
        <div>
          <Link className="btn btn-secondary btn-sm" to="/organizations">
            ← Volver a Administración
          </Link>
        </div>

        {isOrgAdmin && (
          <form onSubmit={(event) => void addMember(event)} className="card">
            <div className="card-head">
              <div>
                <h2>Agregar miembro</h2>
                <p className="card-note">
                  Elige un perfil registrado y el rol que tendrá en la organización.
                </p>
              </div>
            </div>

            <div className="card-body" style={{ display: 'grid', gap: '16px' }}>
              {addError && (
                <div className="status-banner danger" role="alert">
                  <span>
                    <span aria-hidden="true">⚠️</span> {addError}
                  </span>
                </div>
              )}
              {profilesError ? (
                <p className="card-note" role="status">
                  {profilesError}
                </p>
              ) : (
                <>
                  <div className="grid grid-2">
                    <label className="label" htmlFor="member-profile">
                      Perfil
                      <select
                        id="member-profile"
                        className="control"
                        value={profileId}
                        onChange={(event) => setProfileId(event.target.value)}
                        required
                      >
                        <option value="">Selecciona un perfil</option>
                        {availableProfiles.map((profile) => (
                          <option key={profile.id} value={profile.id}>
                            {profile.name ?? 'Sin nombre'}
                            {profile.email ? ` (${profile.email})` : ''}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label className="label" htmlFor="member-role">
                      Rol
                      <select
                        id="member-role"
                        className="control"
                        value={role}
                        onChange={(event) => setRole(event.target.value as MemberRole)}
                      >
                        <option value="member">Miembro</option>
                        <option value="admin">Administrador</option>
                      </select>
                    </label>
                  </div>

                  <div className="head-actions" style={{ justifyContent: 'flex-end' }}>
                    <button
                      className="btn btn-primary"
                      type="submit"
                      disabled={isAdding || !profileId}
                    >
                      {isAdding ? 'Agregando...' : 'Agregar miembro'}
                    </button>
                  </div>
                </>
              )}
            </div>
          </form>
        )}

        <section className="card" aria-label="Listado de miembros">
          <div className="card-head">
            <div>
              <h2>Miembros</h2>
              <p className="card-note">
                Incluye membresías activas e inactivas. Cambiar el rol o desactivar un
                miembro todavía no está disponible en la API.
              </p>
            </div>
            <span className="badge restricted">
              <span aria-hidden="true">👥</span> {members.length}{' '}
              {members.length === 1 ? 'miembro' : 'miembros'}
            </span>
          </div>

          {members.length === 0 ? (
            <div className="card-body">
              <p className="subtitle">La organización no tiene miembros.</p>
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Nombre</th>
                    <th>Correo</th>
                    <th>Rol</th>
                    <th>Estado</th>
                    <th>Miembro desde</th>
                  </tr>
                </thead>
                <tbody>
                  {members.map((member) => (
                    <tr key={member.user_id}>
                      <td className="cell-title">{member.full_name ?? 'Sin nombre'}</td>
                      <td>{member.email ?? '—'}</td>
                      <td>{roleLabel(member.role)}</td>
                      <td>{renderStatus(member.status)}</td>
                      <td>{formatDate(member.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </ListPageState>
  );
}
