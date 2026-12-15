import type { RouteObject } from 'react-router';

import { Layout } from './components/Layout';
import { HomePage } from './pages/HomePage';
import { LocatePage } from './pages/LocatePage';
import { NotFoundPage } from './pages/NotFoundPage';
import { VillagesPage } from './pages/VillagesPage';

export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      { index: true, element: <HomePage /> },
      { path: 'locate', element: <LocatePage /> },
      { path: 'villages', element: <VillagesPage /> },
      {
        path: 'villages/:villageId/map',
        // Code-split: MapLibre (~1 MB) is only downloaded when a map is opened.
        lazy: async () => ({ Component: (await import('./pages/VillageMapPage')).VillageMapPage }),
      },
      {
        path: 'admin/login',
        lazy: async () => ({ Component: (await import('./pages/admin/AdminLayout')).LoginPage }),
      },
      {
        path: 'admin',
        // Admin code (and its map editor) is only downloaded by administrators.
        lazy: async () => ({ Component: (await import('./pages/admin/AdminLayout')).AdminLayout }),
        children: [
          { index: true, lazy: async () => ({ Component: (await import('./pages/admin/AdminVillagesPage')).AdminVillagesPage }) },
          { path: 'villages/:villageId', lazy: async () => ({ Component: (await import('./pages/admin/AdminVillagesPage')).AdminVillagePage }) },
          { path: 'maps/:mapId', lazy: async () => ({ Component: (await import('./pages/admin/MapVersionPage')).MapVersionPage }) },
          { path: 'bhunaksha', lazy: async () => ({ Component: (await import('./pages/admin/BhunakshaPage')).BhunakshaPage }) },
          { path: 'audit', lazy: async () => ({ Component: (await import('./pages/admin/AuditUsersPages')).AuditPage }) },
          { path: 'users', lazy: async () => ({ Component: (await import('./pages/admin/AuditUsersPages')).UsersPage }) },
        ],
      },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
];
