import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../services/apiClient';
import { OrganizationMembers } from './OrganizationMembers';

const { mockGet, mockPost } = vi.hoisted(() => ({ mockGet: vi.fn(), mockPost: vi.fn() }));

vi.mock('../services/apiClient', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../services/apiClient')>()),
  apiClient: { get: mockGet, post: mockPost },
}));

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const MEMBERS = [
  {
    user_id: 'u-1',
    profile_id: 'u-1',
    full_name: 'Ana Pérez',
    email: 'ana@aquabloom.cl',
    role: 'admin',
    status: 'active',
    created_at: '2026-11-20T10:00:00Z',
    updated_at: '2026-11-20T10:00:00Z',
  },
  {
    user_id: 'u-2',
    profile_id: 'u-2',
    full_name: 'Luis Soto',
    email: 'luis@aquabloom.cl',
    role: 'member',
    status: 'inactive',
    created_at: '2026-11-21T10:00:00Z',
    updated_at: '2026-11-21T10:00:00Z',
  },
];

function mockApi(myRole: string, profiles: unknown = null) {
  mockGet.mockImplementation((path: string) => {
    if (path === 'organizations/') {
      return Promise.resolve([{ id: 'org-1', name: 'Centro Limnológico', role: myRole }]);
    }
    if (path === 'organizations/org-1/members') return Promise.resolve(MEMBERS);
    if (path === 'organizations/profiles') {
      return profiles instanceof Error ? Promise.reject(profiles) : Promise.resolve(profiles);
    }
    return Promise.reject(new Error(`ruta inesperada ${path}`));
  });
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/organizations/org-1/members']}>
      <Routes>
        <Route path="/organizations/:organizationId/members" element={<OrganizationMembers />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('OrganizationMembers', () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(cleanup);

  it('lista los miembros activos e inactivos con su rol', async () => {
    mockApi('member');
    renderPage();

    expect(await screen.findByText('Ana Pérez')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Miembros de Centro Limnológico' })).toBeInTheDocument();
    expect(screen.getByText('Luis Soto')).toBeInTheDocument();
    expect(screen.getByText('Administrador')).toBeInTheDocument();
    expect(screen.getByText('Miembro')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Volver a Administración/ })).toHaveAttribute(
      'href',
      '/organizations',
    );
    // Un miembro sin rol admin no ve el formulario ni pide perfiles.
    expect(screen.queryByRole('heading', { name: 'Agregar miembro' })).not.toBeInTheDocument();
    expect(mockGet).not.toHaveBeenCalledWith('organizations/profiles');
  });

  it('un admin agrega un perfil que aún no es miembro', async () => {
    mockApi('admin', [
      { id: 'u-1', name: 'Ana Pérez', email: 'ana@aquabloom.cl' },
      { id: 'u-3', name: 'Carla Ruiz', email: 'carla@aquabloom.cl' },
    ]);
    mockPost.mockResolvedValue({});
    renderPage();

    const select = await screen.findByLabelText('Perfil');
    await waitFor(() =>
      expect(screen.getByRole('option', { name: 'Carla Ruiz (carla@aquabloom.cl)' })).toBeInTheDocument(),
    );
    // Ana ya es miembro: no se ofrece.
    expect(screen.queryByRole('option', { name: /Ana Pérez/ })).not.toBeInTheDocument();

    fireEvent.change(select, { target: { value: 'u-3' } });
    fireEvent.change(screen.getByLabelText('Rol'), { target: { value: 'admin' } });
    fireEvent.click(screen.getByRole('button', { name: 'Agregar miembro' }));

    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith('organizations/org-1/members', {
        profile_id: 'u-3',
        role: 'admin',
      }),
    );
  });

  it('muestra el error de la API al agregar (por ejemplo, admin de otra organización)', async () => {
    mockApi('admin', [{ id: 'u-3', name: 'Carla Ruiz', email: null }]);
    mockPost.mockRejectedValue(
      new ApiError({ message: 'El usuario ya es administrador de otra organización.', status: 400 }),
    );
    renderPage();

    await screen.findByRole('option', { name: 'Carla Ruiz' });
    fireEvent.change(screen.getByLabelText('Perfil'), { target: { value: 'u-3' } });
    fireEvent.click(screen.getByRole('button', { name: 'Agregar miembro' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'El usuario ya es administrador de otra organización.',
    );
  });

  it('si la API no entrega perfiles (403) lo explica en vez del formulario', async () => {
    mockApi('admin', new ApiError({ message: 'Solo administradores', status: 403 }));
    renderPage();

    expect(
      await screen.findByText(/Solo un administrador de la plataforma puede ver el listado/),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Perfil')).not.toBeInTheDocument();
  });

  it('sin membresía en la organización muestra el estado de acceso denegado', async () => {
    mockGet.mockImplementation((path: string) =>
      path === 'organizations/'
        ? Promise.resolve([])
        : Promise.reject(
            new ApiError({ message: 'No tienes una membresía activa en esta organización.', status: 403 }),
          ),
    );
    renderPage();

    expect(
      await screen.findByText('No tienes una membresía activa en esta organización.'),
    ).toBeInTheDocument();
  });
});
