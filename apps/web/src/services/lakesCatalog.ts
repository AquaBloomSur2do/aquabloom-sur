// Catálogo de lagos activos completo (GET /api/v1/lakes, paginado).
import { apiClient } from './apiClient';
import type { LakeSummary } from '../types/lake';

interface LakesPage {
  items: LakeSummary[];
  // `null` cuando la respuesta no trae `total` (arreglo plano): se toma como completa.
  total: number | null;
}

const normalizeLakesResponse = (payload: unknown): LakesPage => {
  if (Array.isArray(payload)) {
    return { items: payload as LakeSummary[], total: null };
  }

  if (payload && typeof payload === 'object') {
    const candidate = payload as { items?: unknown; data?: unknown; total?: unknown };
    const total = typeof candidate.total === 'number' ? candidate.total : null;

    if (Array.isArray(candidate.items)) {
      return { items: candidate.items as LakeSummary[], total };
    }

    if (Array.isArray(candidate.data)) {
      return { items: candidate.data as LakeSummary[], total };
    }
  }

  return { items: [], total: null };
};

// GET /api/v1/lakes pagina con `limit` ≤ 100 (por defecto 10). El catálogo pide
// TODAS las páginas: el buscador y el resumen trabajan sobre el catálogo completo.
export const LAKES_PAGE_SIZE = 100;
// Tope de seguridad (10.000 lagos) por si la API devolviera un `total` inconsistente.
const MAX_LAKE_PAGES = 100;

export const fetchAllLakes = async (): Promise<{ lakes: LakeSummary[]; total: number }> => {
  const lakes: LakeSummary[] = [];
  let total: number | null = null;

  for (let page = 1; page <= MAX_LAKE_PAGES; page += 1) {
    const response = normalizeLakesResponse(
      await apiClient.get<unknown>(`lakes?page=${page}&limit=${LAKES_PAGE_SIZE}`),
    );
    lakes.push(...response.items);
    total = response.total;

    const isLastPage =
      total === null ||
      response.items.length < LAKES_PAGE_SIZE ||
      lakes.length >= total;
    if (isLastPage) break;
  }

  return { lakes, total: total ?? lakes.length };
};
