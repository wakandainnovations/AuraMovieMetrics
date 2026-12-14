import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import { App } from './app/App';
import './styles/index.css';

async function enableMocks() {
  // The real backend serves the whole API since P03. The MSW mock (docs/API.md contract, an
  // in-memory fictional library) is still available for offline UI work: VITE_API_MOCKS=on.
  if (!import.meta.env.DEV || import.meta.env.VITE_API_MOCKS !== 'on') return;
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
