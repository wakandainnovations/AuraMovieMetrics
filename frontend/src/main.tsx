import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import { App } from './app/App';
import './styles/index.css';

async function enableMocks() {
  // Dev-only mock API for the endpoints P03 has not built yet (docs/API.md). Disable with
  // VITE_API_MOCKS=off once the backend serves /api/movies and /api/jobs.
  if (!import.meta.env.DEV || import.meta.env.VITE_API_MOCKS === 'off') return;
  const { startMockApi } = await import('./mocks/browser');
  await startMockApi();
}

const root = document.getElementById('root');
if (!root) throw new Error('#root missing');

void enableMocks().then(() =>
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  ),
);
