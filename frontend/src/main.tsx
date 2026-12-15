import './index.css';

import { QueryClientProvider } from '@tanstack/react-query';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { createBrowserRouter } from 'react-router';
import { RouterProvider } from 'react-router/dom';
import { registerSW } from 'virtual:pwa-register';

import { createQueryClient } from './queryClient';
import { routes } from './routes';

const rootElement = document.getElementById('root');
if (!rootElement) throw new Error('Root element #root not found');

const router = createBrowserRouter(routes);
const queryClient = createQueryClient();

createRoot(rootElement).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);

// Cache the app shell for faster loads; new deployments activate automatically.
registerSW({ immediate: true });
