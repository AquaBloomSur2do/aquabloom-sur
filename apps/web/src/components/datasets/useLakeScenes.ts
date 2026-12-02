import { useCallback, useEffect, useState } from 'react';
import { apiClient } from '../../services/apiClient';
import { fetchAllLakes } from '../../services/lakesCatalog';
import { describeDatasetError } from '../../services/datasets';
import { localDateIso } from '../../services/localDate';
import type { LakeSummary } from '../../types/lake';

export interface LakeScene {
  id: string;
  lake_id: string;
  scene_identifier: string;
  acquisition_date: string;
}

interface ScenePage {
  items: LakeScene[];
  total: number;
}

export const SCENE_SEARCH_START = '2020-01-01';
export const todayIso = (): string => localDateIso();

/**
 * Lagos del catálogo y escenas registradas de un lago en un rango de fechas
 * (`GET /lakes/{id}/scenes`, hasta 100 por búsqueda).
 */
export function useLakeScenes() {
  const [lakes, setLakes] = useState<LakeSummary[]>([]);
  const [lakesError, setLakesError] = useState<string | null>(null);
  const [lakeId, setLakeId] = useState('');
  const [startDate, setStartDate] = useState(SCENE_SEARCH_START);
  const [endDate, setEndDate] = useState(todayIso);
  const [scenes, setScenes] = useState<LakeScene[]>([]);
  const [totalScenes, setTotalScenes] = useState(0);
  const [hasSearched, setHasSearched] = useState(false);
  const [isSearching, setIsSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    fetchAllLakes()
      .then(({ lakes: loaded }) => {
        if (active) setLakes(loaded);
      })
      .catch((error: unknown) => {
        if (active) setLakesError(describeDatasetError(error, 'No se pudieron cargar los lagos.'));
      });
    return () => {
      active = false;
    };
  }, []);

  const selectLake = useCallback((nextLakeId: string) => {
    setLakeId(nextLakeId);
    setScenes([]);
    setTotalScenes(0);
    setHasSearched(false);
    setSearchError(null);
  }, []);

  const search = useCallback(async () => {
    if (!lakeId) return;
    if (startDate > endDate) {
      setSearchError('La fecha inicial debe ser anterior o igual a la final.');
      return;
    }
    setIsSearching(true);
    setSearchError(null);
    try {
      const params = new URLSearchParams({
        start_date: startDate,
        end_date: endDate,
        page: '1',
        page_size: '100',
      });
      const result = await apiClient.get<ScenePage>(`lakes/${lakeId}/scenes?${params}`);
      setScenes(result.items ?? []);
      setTotalScenes(result.total ?? result.items?.length ?? 0);
      setHasSearched(true);
    } catch (error) {
      setScenes([]);
      setSearchError(describeDatasetError(error, 'No se pudieron buscar las escenas.'));
    } finally {
      setIsSearching(false);
    }
  }, [endDate, lakeId, startDate]);

  return {
    lakes,
    lakesError,
    lakeId,
    selectLake,
    startDate,
    setStartDate,
    endDate,
    setEndDate,
    scenes,
    totalScenes,
    hasSearched,
    isSearching,
    searchError,
    search,
  };
}

export type LakeScenesState = ReturnType<typeof useLakeScenes>;
