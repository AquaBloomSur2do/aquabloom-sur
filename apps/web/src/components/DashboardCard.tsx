import React from 'react';
import { Link } from 'react-router-dom';

type DashboardCardTone = 'sky' | 'cyan' | 'violet' | 'amber';

interface DashboardCardProps {
  title: string;
  count: number | null;
  isLoading: boolean;
  error: string | Error | null;
  /** Sin destino, la tarjeta solo informa (por ejemplo, para roles sin acceso). */
  linkTo?: string;
  linkLabel?: string;
  icon?: React.ReactNode;
  tone?: DashboardCardTone;
}

export const DashboardCard: React.FC<DashboardCardProps> = ({
  title,
  count,
  isLoading,
  error,
  linkTo,
  linkLabel,
  icon = '📊',
  tone = 'sky',
}) => {
  return (
    <div className="dashboard-card">
      <div className="dashboard-card-header">
        <span
          aria-hidden="true"
          className={`dashboard-card-icon dashboard-card-icon--${tone}`}
        >
          {icon}
        </span>
        <div className="dashboard-card-body">
          {isLoading ? (
            <div className="skeleton-loader dashboard-card-skeleton">
              {/* Oculto visualmente para cumplir diseño, visible para Vitest */}
              <span className="visually-hidden">Cargando datos... ⏳</span>
            </div>
          ) : error ? (
            <span className="dashboard-card-error">⚠️ Error al cargar</span>
          ) : (
            <span className="dashboard-card-value">
              {count !== null ? count.toLocaleString('es-CL') : 0}
            </span>
          )}
          <h3 className="dashboard-card-title">{title}</h3>
        </div>
      </div>

      {linkTo && linkLabel && (
        <Link to={linkTo} className="dashboard-card-link">
          {linkLabel} <span aria-hidden="true">→</span>
        </Link>
      )}
    </div>
  );
};
