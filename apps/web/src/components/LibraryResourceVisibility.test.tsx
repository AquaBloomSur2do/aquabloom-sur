import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  LibraryResourceCard,
  LibraryResourceSheet,
  type LibraryResourceSummary,
} from './LibraryResourceVisibility';

afterEach(() => {
  cleanup();
});

describe('LibraryResourceVisibility', () => {
  it('muestra visibilidad privada y estado Borrador en la tarjeta', () => {
    const resource: LibraryResourceSummary = {
      id: 'resource-draft',
      title: 'Recurso en preparación',
      resource_type: 'dataset',
      visibility: 'private',
      status: 'draft',
    };

    render(<LibraryResourceCard resource={resource} />);

    expect(screen.getByRole('heading', { name: resource.title })).toBeInTheDocument();
    expect(screen.getByText('Privado')).toBeInTheDocument();
    expect(screen.getByText('Borrador')).toBeInTheDocument();
    expect(screen.queryByText('Publicada')).not.toBeInTheDocument();
  });

  it('muestra visibilidad pública y estado Publicada en la ficha', () => {
    const resource: LibraryResourceSummary = {
      id: 'resource-published',
      title: 'Recurso publicado',
      resource_type: 'dataset',
      visibility: 'public',
      status: 'published',
    };

    render(<LibraryResourceSheet resource={resource} />);

    expect(screen.getByRole('heading', { name: resource.title })).toBeInTheDocument();
    expect(screen.getByText('Público')).toBeInTheDocument();
    expect(screen.getByText('Publicada')).toBeInTheDocument();
    expect(screen.queryByText('Borrador')).not.toBeInTheDocument();
  });

  it('degrada con etiquetas explícitas si faltan visibilidad o estado', () => {
    const resource: LibraryResourceSummary = {
      id: 'resource-incomplete',
      title: 'Recurso sin metadatos de publicación',
      resource_type: 'dataset',
    };

    render(<LibraryResourceCard resource={resource} />);

    expect(screen.getByText('Visibilidad no informada')).toBeInTheDocument();
    expect(screen.getByText('Estado no informado')).toBeInTheDocument();
  });

  it('normaliza mayúsculas y permite abrir y cerrar la ficha', () => {
    const resource = {
      id: 'resource-normalized',
      title: 'Recurso normalizado',
      resource_type: 'dataset',
      visibility: 'PUBLIC',
      status: 'DRAFT',
    } satisfies LibraryResourceSummary;
    const onOpen = vi.fn();
    const onClose = vi.fn();

    const { rerender } = render(
      <LibraryResourceCard resource={resource} onOpen={onOpen} />,
    );
    screen.getByRole('button', { name: 'Ver ficha de Recurso normalizado' }).click();
    expect(onOpen).toHaveBeenCalledWith(resource);

    rerender(<LibraryResourceSheet resource={resource} onClose={onClose} />);
    screen.getByRole('button', { name: 'Cerrar ficha de Recurso normalizado' }).click();
    expect(onClose).toHaveBeenCalledOnce();
    expect(screen.getByText('Público')).toBeInTheDocument();
    expect(screen.getByText('Borrador')).toBeInTheDocument();
  });

  it('muestra la visibilidad de organización y los estados del contrato', () => {
    const resource: LibraryResourceSummary = {
      id: 'version-org',
      title: 'Recurso de la organización',
      resource_type: 'protocol',
      visibility: 'organization',
      status: 'in_review',
    };

    const { rerender } = render(<LibraryResourceCard resource={resource} />);
    expect(screen.getByText('Organización')).toBeInTheDocument();
    expect(screen.getByText('En revisión')).toBeInTheDocument();

    rerender(<LibraryResourceCard resource={{ ...resource, status: 'rejected' }} />);
    expect(screen.getByText('Rechazada')).toBeInTheDocument();
  });
});
