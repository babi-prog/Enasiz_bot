import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { WebApp } from './lib/telegram'
import './index.css'
import App from './App'

function initialTheme(): 'dark' | 'light' {
  try {
    if (WebApp.platform !== 'unknown') {
      return WebApp.colorScheme === 'dark' ? 'dark' : 'light'
    }
  } catch {
    // Outside Telegram, fall back to the browser preference.
  }

  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

document.documentElement.dataset.theme = initialTheme()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
