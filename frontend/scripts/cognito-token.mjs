// Signs in with the same library and SRP flow as the website and prints the tokens as JSON. Used by scripts/verify_deployment.py.
// The input arrives on stdin, so the password never appears in the process list: {userPoolId, clientId, username, password, endpoint?}
import process from 'node:process'
import { CognitoAuth, inMemoryStorageAdapter } from 'amazon-cognito-identity-js'

let text = ''
for await (const part of process.stdin) text += part
const { userPoolId, clientId, username, password, endpoint } = JSON.parse(text)
const auth = new CognitoAuth({ userPoolId, clientId, endpoint, tokenStorage: inMemoryStorageAdapter }, undefined, false)
const step = (await auth.signIn({ username, password })).nextStep.signInStep
if (step !== 'DONE') throw new Error(`unexpected sign-in step ${step}`)
const { tokens } = await auth.fetchAuthSession()
process.stdout.write(JSON.stringify({ access: tokens.accessToken.toString(), id: tokens.idToken?.toString() ?? null }))
