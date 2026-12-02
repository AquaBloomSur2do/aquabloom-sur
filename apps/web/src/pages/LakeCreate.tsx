import { useEffect, useMemo, useState } from 'react';
import { useNavigate, Link, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import apiClient from '../services/apiClient';
import BaseMap from '../components/Map/BaseMap';
import './LakeDetail.css';

interface LakeFormData {
  name?: string;
  region?: string;
  description?: string | null;
  geom?: unknown;
}

export default function LakeCreate() {
  const navigate = useNavigate();
  const { id } = useParams<{ id: string }>();
  const isEditMode = Boolean(id);

  const [name, setName] = useState('');
  const [region, setRegion] = useState('');
  const [description, setDescription] = useState('');
  const [geoJsonStr, setGeoJsonStr] = useState('');
  const [initialData, setInitialData] = useState<LakeFormData | null>(null);

  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<'name' | 'region' | 'geometry', string>>>({});
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isLoading, setIsLoading] = useState(isEditMode);

  useEffect(() => {
    if (!isEditMode) return;
    let isMounted = true;
    const fetchLake = async () => {
      try {
        const data = await apiClient.get<LakeFormData>(`lakes/${id}`);
        if (isMounted) {
          setName(data.name || '');
          setRegion(data.region || '');
          setDescription(data.description || '');
          if (data.geom) setGeoJsonStr(JSON.stringify(data.geom, null, 2));
          setInitialData(data);
        }
      } catch {
        if (isMounted) {
          setError('No se pudo cargar la información del lago.');
          toast.error('Error de red al cargar el lago.');
        }
      } finally {
        if (isMounted) setIsLoading(false);
      }
    };
    void fetchLake();
    return () => {
      isMounted = false;
    };
  }, [id, isEditMode]);

  const handleFileUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (event) => {
      const content = event.target?.result;
      if (typeof content === 'string') {
        setGeoJsonStr(content);
        toast.success('Archivo cargado correctamente.');
      }
    };
    reader.readAsText(file);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setFieldErrors({});

    const requiredErrors: Partial<Record<'name' | 'region', string>> = {};
    if (!name.trim()) requiredErrors.name = 'El nombre del lago es obligatorio.';
    if (!region.trim()) requiredErrors.region = 'La región es obligatoria.';
    if (Object.keys(requiredErrors).length > 0) {
      setFieldErrors(requiredErrors);
      toast.warning('Datos incompletos');
      return;
    }

    if (!geoJsonStr.trim()) {
      setFieldErrors({ geometry: 'Debes proporcionar la geometría del lago (GeoJSON).' });
      toast.warning('Falta la geometría');
      return;
    }

    let geom;
    try {
      geom = JSON.parse(geoJsonStr);
      if (geom.type !== 'Polygon') {
        setFieldErrors({ geometry: 'El GeoJSON es inválido. El tipo debe ser estrictamente "Polygon".' });
        toast.error('GeoJSON inválido');
        return;
      }
      if (!geom.coordinates || !Array.isArray(geom.coordinates)) {
        setFieldErrors({ geometry: 'El GeoJSON carece de un arreglo de coordenadas válido.' });
        toast.error('Coordenadas inválidas en GeoJSON');
        return;
      }
    } catch {
      setFieldErrors({ geometry: 'Error de sintaxis: El texto proporcionado no es un JSON válido.' });
      toast.error('Error de sintaxis JSON');
      return;
    }

    setIsSubmitting(true);
    try {
      if (isEditMode && initialData) {
        const payload: Record<string, unknown> = {};
        if (name.trim() !== initialData.name) payload.name = name.trim();
        if (region.trim() !== initialData.region)
          payload.region = region.trim();
        if (description.trim() !== (initialData.description || ''))
          payload.description = description.trim() || null;
        if (JSON.stringify(geom) !== JSON.stringify(initialData.geom))
          payload.geom = geom;

        if (Object.keys(payload).length === 0) {
          toast.warning('No hay cambios para guardar.');
          setIsSubmitting(false);
          return;
        }

        await apiClient.patch(`lakes/${id}`, payload);
        toast.success('Lago actualizado correctamente.');
        navigate(`/lakes/${id}`);
      } else {
        await apiClient.post('lakes', {
          name: name.trim(),
          region: region.trim(),
          description: description.trim() || null,
          geom,
        });
        toast.success('Lago registrado exitosamente.');
        navigate('/lakes');
      }
    } catch {
      setError('El servidor rechazó la solicitud.');
      toast.error('Operación rechazada.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const previewFeature = useMemo(() => {
    try {
      const parsed = JSON.parse(geoJsonStr);
      if (parsed?.type !== 'Polygon' || !Array.isArray(parsed.coordinates)) {
        return undefined;
      }
      return {
        type: 'Feature' as const,
        geometry: parsed,
        properties: { id: id ?? 'nuevo', nombre: name || 'Nuevo lago' },
      };
    } catch {
      return undefined;
    }
  }, [geoJsonStr, id, name]);

  const backTo = isEditMode ? `/lakes/${id}` : '/lakes';

  if (isLoading) {
    return (
      <div className="state-panel state-panel--loading" role="status">
        Cargando datos del formulario...
      </div>
    );
  }

  return (
    <div className="lake-form-page">
      <header className="page-head">
        <div>
          <Link to={backTo} className="lake-back-link">
            ← {isEditMode ? 'Volver al detalle' : 'Volver al catálogo'}
          </Link>
          <span className="eyebrow">Catálogo de lagos</span>
          <h1>{isEditMode ? 'Editar Lago' : 'Registrar Nuevo Lago'}</h1>
          <p className="subtitle">
            {isEditMode
              ? 'Actualiza los datos del lago. Solo se envían los campos que cambien.'
              : 'Registra un lago con su nombre, región y polígono GeoJSON.'}
          </p>
        </div>
      </header>

      <form onSubmit={handleSubmit} noValidate className="lake-form-layout">
        <div className="lake-form-main">
          {error && (
            <div role="alert" className="status-banner danger">
              <span>{error}</span>
            </div>
          )}

          <section className="card">
            <div className="card-head">
              <h2 className="lake-step-title">
                <span className="lake-step-number" aria-hidden="true">1</span>
                Datos del lago
              </h2>
            </div>
            <div className="card-body lake-form-fields">
              <div className="grid grid-2">
                <div className="lake-form-field">
                  <label htmlFor="lake-name" className="label">
                    Nombre del Lago *
                  </label>
                  <input
                    id="lake-name"
                    type="text"
                    value={name}
                    onChange={(e) => {
                      setName(e.target.value);
                      setFieldErrors((current) => ({ ...current, name: undefined }));
                    }}
                    aria-invalid={Boolean(fieldErrors.name)}
                    aria-describedby={fieldErrors.name ? 'lake-name-error' : undefined}
                    required
                    className="control"
                    placeholder="Ej. Lago Llanquihue"
                    disabled={isSubmitting}
                  />
                  {fieldErrors.name && <p id="lake-name-error" className="lake-form-error">{fieldErrors.name}</p>}
                </div>
                <div className="lake-form-field">
                  <label htmlFor="lake-region" className="label">
                    Región *
                  </label>
                  <input
                    id="lake-region"
                    type="text"
                    value={region}
                    onChange={(e) => {
                      setRegion(e.target.value);
                      setFieldErrors((current) => ({ ...current, region: undefined }));
                    }}
                    aria-invalid={Boolean(fieldErrors.region)}
                    aria-describedby={fieldErrors.region ? 'lake-region-error' : undefined}
                    required
                    className="control"
                    placeholder="Ej. Los Lagos"
                    disabled={isSubmitting}
                  />
                  {fieldErrors.region && <p id="lake-region-error" className="lake-form-error">{fieldErrors.region}</p>}
                </div>
              </div>

              <div className="lake-form-field">
                <label htmlFor="lake-description" className="label">
                  Descripción (Opcional)
                </label>
                <textarea
                  id="lake-description"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="control"
                  rows={3}
                  placeholder="Añade detalles sobre el cuerpo de agua..."
                  disabled={isSubmitting}
                />
              </div>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2 className="lake-step-title">
                <span className="lake-step-number" aria-hidden="true">2</span>
                <label htmlFor="lake-geojson">Geometría (GeoJSON Polygon) *</label>
              </h2>
              <label htmlFor="lake-geojson-file" className="btn btn-secondary btn-sm lake-file-button">
                Subir Archivo .json
                <input
                  id="lake-geojson-file"
                  type="file"
                  accept=".json,application/json"
                  className="sr-only"
                  onChange={handleFileUpload}
                  disabled={isSubmitting}
                />
              </label>
            </div>
            <div className="card-body lake-form-fields">
              <textarea
                id="lake-geojson"
                value={geoJsonStr}
                onChange={(e) => {
                  setGeoJsonStr(e.target.value);
                  setFieldErrors((current) => ({ ...current, geometry: undefined }));
                }}
                aria-invalid={Boolean(fieldErrors.geometry)}
                aria-describedby={fieldErrors.geometry ? 'lake-geojson-error' : undefined}
                required
                className="control lake-geojson-input"
                rows={12}
                placeholder='{"type": "Polygon", "coordinates": [[[...]]]}'
                disabled={isSubmitting}
              />
              {fieldErrors.geometry && <p id="lake-geojson-error" className="lake-form-error">{fieldErrors.geometry}</p>}
            </div>
          </section>

          <div className="lake-form-actions">
            <Link to={backTo} className="btn btn-secondary">
              Cancelar
            </Link>
            <button type="submit" disabled={isSubmitting} className="btn btn-primary">
              {isSubmitting
                ? 'Procesando...'
                : isEditMode
                  ? 'Guardar Cambios'
                  : 'Registrar Lago'}
            </button>
          </div>
        </div>

        <aside className="card lake-workspace__viewer" aria-label="Vista previa del polígono">
          <div className="lake-viewer-toolbar">
            <div>
              <h2>Vista previa</h2>
              <p className="card-note">El polígono se dibuja al ser un GeoJSON válido.</p>
            </div>
            <span className={`badge ${previewFeature ? 'validated' : 'draft'}`}>
              {previewFeature ? 'Polygon válido' : 'Sin geometría válida'}
            </span>
          </div>
          <div className="lake-viewer-map">
            <BaseMap geometries={previewFeature} interactive={false} />
          </div>
        </aside>
      </form>
    </div>
  );
}
