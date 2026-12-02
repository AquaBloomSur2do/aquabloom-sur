import { BrowserRouter, Navigate, Routes, Route } from 'react-router-dom';
import { Toaster } from 'sonner';

import { PublicLayout } from './layouts/PublicLayout';
import { PrivateLayout } from './layouts/PrivateLayout';
import { FallbackLayout } from './layouts/FallbackLayout';
import { Home } from './pages/Home';
import { Login } from './pages/Login';
import { Register } from './pages/Register';
import { Dashboard } from './pages/Dashboard';
import { LakesList } from './pages/LakesList';
import { StationsList } from './pages/StationsList';
import { OrganizationsList } from './pages/OrganizationsList';
import { OrganizationMembers } from './pages/OrganizationMembers';
import { StationForm } from './pages/StationForm';
import { LakeDetail } from './pages/LakeDetail';
import { DatasetReview } from './pages/DatasetReview';
import { LibraryPage, LibraryResourceDetail } from './pages/Library';
import { NotFound } from './pages/NotFound';
import { ScientificJobDetail } from './pages/ScientificJobDetail';
import { ProtectedRoute } from './components/ProtectedRoute';
import LakeCreate from './pages/LakeCreate';
import Profile from './pages/Profile';

import Error401 from './pages/Error401';
import Error403 from './pages/Error403';

function App() {
  return (
    <>
      <Toaster position="top-right" richColors closeButton expand={false} />
      <BrowserRouter>
        <Routes>
          <Route element={<PublicLayout />}>
            <Route path="/" element={<Home />} />
            <Route path="/login" element={<Login />} />
            <Route path="/register" element={<Register />} />
            <Route path="/401" element={<Error401 />} />
            <Route path="/403" element={<Error403 />} />
          </Route>

          <Route element={<ProtectedRoute />}>
            <Route element={<PrivateLayout />}>
              <Route path="/dashboard" element={<Dashboard />} />
              <Route path="/profile" element={<Profile />} />
              <Route path="/lakes" element={<LakesList />} />
              <Route path="/stations" element={<StationsList />} />
              <Route path="/organizations" element={<OrganizationsList />} />
              <Route
                path="/organizations/:organizationId/members"
                element={<OrganizationMembers />}
              />
              {/* Enlace antiguo sin organización: vuelve a Administración. */}
              <Route path="/members" element={<Navigate to="/organizations" replace />} />
              <Route path="/datasets/review" element={<DatasetReview />} />
              <Route path="/datasets" element={<Navigate to="/datasets/review" replace />} />
              <Route path="/library" element={<LibraryPage />} />
              <Route
                path="/library/:resourceId"
                element={<LibraryResourceDetail />}
              />
              <Route
                path="/scientific/jobs/:jobId"
                element={<ScientificJobDetail />}
              />
              <Route
                path="/estimations/:jobId"
                element={<ScientificJobDetail />}
              />
              <Route path="/admin" element={<OrganizationsList />} />
              <Route
                path="/lakes/:lakeId/stations/new"
                element={<StationForm />}
              />
              <Route
                path="/lakes/:lakeId/stations/:stationId/edit"
                element={<StationForm />}
              />

              {/* INYECCIÓN ESTRATÉGICA: /new debe ir antes de /:id */}
              <Route path="/lakes/new" element={<LakeCreate />} />
              <Route path="/lakes/:id/edit" element={<LakeCreate />} />
              <Route path="/lakes/:id" element={<LakeDetail />} />
            </Route>
          </Route>

          {/* Con sesión, el 404 se muestra dentro del layout privado. */}
          <Route element={<FallbackLayout />}>
            <Route path="*" element={<NotFound />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </>
  );
}

export default App;
