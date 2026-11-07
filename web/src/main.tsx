/**
 * @fileoverview Browser entry point.
 */
import {StrictMode} from 'react';
import {createRoot} from 'react-dom/client';

import {App} from './App';
import './index.css';
import {registerServiceWorker} from './push';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

registerServiceWorker();
