import { Link } from 'react-router-dom';
import { useAuth } from '../contexts/useAuth';

const FEATURES = [
  {
    tag: 'Catálogo',
    title: 'Lagos y estaciones',
    text: 'Polígonos de cada lago, estaciones de muestreo y su estado en un catálogo común.',
    icon: (
      <>
        <path d="M2 15c2.5-2.5 4.5 2.5 7.5 0s5 2.5 7.5 0 3.5-1 5-1" />
        <path d="M12 3c-2 3-4 5.2-4 7.5a4 4 0 0 0 8 0C16 8.2 14 6 12 3Z" />
      </>
    ),
  },
  {
    tag: 'Satélite',
    title: 'Escenas Sentinel-2',
    text: 'Consulta escenas por fecha y nubosidad para estimar clorofila-a en cada lago.',
    icon: (
      <>
        <rect x="9" y="9" width="6" height="6" rx="1" />
        <path d="M3 6l6 3M21 18l-6-3M12 3v6M12 15v6" />
      </>
    ),
  },
  {
    tag: 'Colaboración',
    title: 'Biblioteca y revisión',
    text: 'Comparte datasets e informes con licencia, versiones y revisión antes del dataset oficial.',
    icon: (
      <>
        <path d="M4 4.5A1.5 1.5 0 0 1 5.5 3H11v18H5.5A1.5 1.5 0 0 1 4 19.5Z" />
        <path d="M13 3h5.5A1.5 1.5 0 0 1 20 4.5v15a1.5 1.5 0 0 1-1.5 1.5H13Z" />
      </>
    ),
  },
];

const WORKFLOW = [
  ['Aporte comunitario', 'Dataset o informe'],
  ['Revisión segura', 'Metadatos y licencia'],
  ['Biblioteca', 'Recurso compartido'],
  ['Evaluación científica', 'Calidad para modelar'],
  ['Dataset oficial', 'Incorporación curada'],
] as const;

export function Home() {
  const { user } = useAuth();

  return (
    <div className="home-page">
      <section className="home-hero">
        <div className="home-hero__copy">
          <span className="home-eyebrow">Ciencia colaborativa de lagos</span>
          <h1>Bienvenido a AquaBloom Sur</h1>
          <p>
            Plataforma de monitoreo de floraciones algales en lagos del sur de
            Chile: catálogo de lagos, estaciones de muestreo, escenas
            satelitales y un dataset científico curado por la comunidad.
          </p>
          <div className="home-actions">
            {user ? (
              <Link to="/dashboard" className="home-btn home-btn--primary">
                Ir al dashboard
              </Link>
            ) : (
              <>
                <Link to="/login" className="home-btn home-btn--primary">
                  Iniciar Sesión
                </Link>
                <Link to="/register" className="home-btn home-btn--ghost">
                  Crear cuenta
                </Link>
              </>
            )}
          </div>
        </div>

        <div className="home-hero__panel" aria-hidden="true">
          <div className="home-preview">
            <div className="home-preview__head">
              <span />
              <span />
              <span />
            </div>
            <div className="home-preview__map">
              <svg viewBox="0 0 320 180">
                <defs>
                  <linearGradient id="home-lake" x1="0" x2="1">
                    <stop offset="0" stopColor="#1d4ed8" />
                    <stop offset="0.5" stopColor="#0891b2" />
                    <stop offset="1" stopColor="#67e8f9" />
                  </linearGradient>
                </defs>
                <path
                  d="M40 104c0-38 46-62 98-60 40 1 62 20 98 18 34-2 52 14 50 40-2 30-38 44-92 40-40-3-58 12-100 8-38-4-54-20-54-46Z"
                  fill="url(#home-lake)"
                  opacity="0.85"
                />
                <circle cx="110" cy="96" r="5" fill="#fff" />
                <circle cx="190" cy="78" r="5" fill="#fff" />
                <circle cx="240" cy="112" r="5" fill="#fff" />
              </svg>
            </div>
            <div className="home-preview__stats">
              <div>
                <strong>Sentinel-2</strong>
                <small>Escenas L2A</small>
              </div>
              <div>
                <strong>Clorofila-a</strong>
                <small>µg/L estimado</small>
              </div>
              <div>
                <strong>Curado</strong>
                <small>Dataset oficial</small>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="home-features" aria-labelledby="home-features-title">
        <span className="home-eyebrow">Qué ofrece</span>
        <h2 id="home-features-title">Características Principales</h2>
        <div className="features-grid">
          {FEATURES.map((feature) => (
            <article className="feature-card" key={feature.title}>
              <span className="feature-icon" aria-hidden="true">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  {feature.icon}
                </svg>
              </span>
              <small>{feature.tag}</small>
              <h3>{feature.title}</h3>
              <p>{feature.text}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="home-workflow" aria-labelledby="home-workflow-title">
        <h2 id="home-workflow-title">Del aporte al dataset oficial</h2>
        <ol>
          {WORKFLOW.map(([title, detail], index) => (
            <li key={title}>
              <span>{index + 1}</span>
              <strong>{title}</strong>
              <small>{detail}</small>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}
