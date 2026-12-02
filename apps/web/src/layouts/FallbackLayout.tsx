import { useAuth } from '../contexts/useAuth';
import { PrivateLayout } from './PrivateLayout';
import { PublicLayout } from './PublicLayout';

// Layout de las rutas que no existen: con sesión iniciada se muestran dentro del
// layout privado (barra lateral y sesión intactas); sin sesión, en el público.
export function FallbackLayout() {
  const { user } = useAuth();
  return user ? <PrivateLayout /> : <PublicLayout />;
}
