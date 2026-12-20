const env = import.meta.env

export const config = {
  apiUrl: (env.VITE_API_URL || '/api/v1').replace(/\/$/, ''),
  authMode: (env.VITE_AUTH_MODE || (env.DEV ? 'dev' : 'cognito')) as 'dev' | 'cognito',
  userPoolId: env.VITE_COGNITO_USER_POOL_ID || '',
  clientId: env.VITE_COGNITO_CLIENT_ID || '',
  basemap: env.VITE_BASEMAP_STYLE || 'https://tiles.openfreemap.org/styles/positron',
}
