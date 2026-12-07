import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { Auth0Provider } from '@auth0/auth0-react'
import './index.css'
import App from './App.jsx'
import { AUTH0_AUDIENCE, AUTH0_CLIENT_ID, AUTH0_DOMAIN } from './config.js'


createRoot(document.getElementById('root')).render(
  <StrictMode>
  <Auth0Provider
    domain={AUTH0_DOMAIN}
    clientId={AUTH0_CLIENT_ID}

    authorizationParams={{
      redirect_uri: window.location.origin,
      audience: AUTH0_AUDIENCE,
      // ask for every scope the app's API calls use, so consent happens once at login
      // (on localhost Auth0 can't skip consent, so a scope not granted here fails silent token calls)
      scope: "openid profile email read:current_user",
    }}
  >
    <App />
  </Auth0Provider>
  </StrictMode>
)