/** Cognito sign-in with SRP: the password never leaves the browser. Loaded only when VITE_AUTH_MODE=cognito. */
import { CognitoAuth, sessionStorageAdapter } from 'amazon-cognito-identity-js'
import { config } from '@/config'

let client: CognitoAuth | null = null
const auth = () => {
  if (!config.userPoolId || !config.clientId) throw new Error('Cognito is not configured. Set VITE_COGNITO_USER_POOL_ID and VITE_COGNITO_CLIENT_ID.')
  return (client ??= new CognitoAuth({ userPoolId: config.userPoolId, clientId: config.clientId, tokenStorage: sessionStorageAdapter }))
}

export interface Challenge { kind: 'new_password' | 'code' | 'totp_setup'; secret?: string }
export type Result = { token: string } | { challenge: Challenge }
type Out = Awaited<ReturnType<CognitoAuth['signIn']>>

async function next(out: Out): Promise<Result> {
  const s = out.nextStep
  switch (s.signInStep) {
    case 'DONE': {
      const token = await freshToken()
      if (!token) throw new Error('Sign-in did not return a session. Please try again.')
      return { token }
    }
    case 'CONFIRM_SIGN_IN_WITH_NEW_PASSWORD_REQUIRED': return { challenge: { kind: 'new_password' } }
    case 'CONFIRM_SIGN_IN_WITH_TOTP_CODE': return { challenge: { kind: 'code' } }
    case 'CONTINUE_SIGN_IN_WITH_TOTP_SETUP': return { challenge: { kind: 'totp_setup', secret: s.totpSetupDetails.sharedSecret } }
    default: throw new Error(`This account needs a sign-in step that is not supported here (${s.signInStep}).`)
  }
}
export const signIn = async (email: string, password: string) => next(await auth().signIn({ username: email, password }))
export const answer = async (value: string) => next(await auth().confirmSignIn({ challengeResponse: value }))

/** A valid access token, refreshed by the library when it is about to expire, or null without a session. */
export async function freshToken(): Promise<string | null> {
  if (!config.userPoolId) return null
  try {
    return (await auth().fetchAuthSession()).tokens?.accessToken.toString() ?? null
  } catch {
    return null
  }
}
export const signOut = async () => { if (config.userPoolId) await auth().signOut() }
