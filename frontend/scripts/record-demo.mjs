/* global process, window, document, addEventListener, Buffer, console, getComputedStyle */
/** Records the demo as JPEG frames plus a caption list. Needs the isolated stack and its two stored plans:
 *    python scripts/e2e_stack.py --port 4180        python scripts/prepare_demo.py --url http://127.0.0.1:4180
 *    node scripts/record-demo.mjs OUT_DIR           python scripts/make_video.py OUT_DIR
 * Waiting times are cut out; the captions say so. */
import { chromium } from '@playwright/test'
import { mkdirSync, rmSync, writeFileSync } from 'node:fs'

const out = process.argv[2], url = process.env.DEMO_URL ?? 'http://127.0.0.1:4180', live = 'https://main.d2sm4vl9um2xtu.amplifyapp.com'
rmSync(`${out}/frames`, { recursive: true, force: true }); mkdirSync(`${out}/frames`, { recursive: true })
const b = await chromium.launch({ channel: 'chrome', args: ['--use-angle=metal', '--hide-scrollbars'] })
const c = await b.newContext({ viewport: { width: 1600, height: 810 }, deviceScaleFactor: 1.2 })
await c.addInitScript(() => {
  if (window.top !== window) return
  const add = () => {
    const d = document.createElement('div')
    d.style.cssText = 'position:fixed;z-index:2147483647;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;background:rgba(245,158,11,.45);border:2px solid rgb(180,83,9);pointer-events:none;left:-50px;top:-50px'
    document.documentElement.append(d)
    addEventListener('mousemove', (e) => { d.style.left = `${e.clientX}px`; d.style.top = `${e.clientY}px` }, true)
    addEventListener('mousedown', () => { d.style.background = 'rgba(180,83,9,.85)' }, true)
    addEventListener('mouseup', () => { d.style.background = 'rgba(245,158,11,.45)' }, true)
  }
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', add)
  else add()
})
const p = await c.newPage(), cdp = await c.newCDPSession(p)
const frames = [], captions = []
let on = true, lost = 0, off = 0, last = null
const t0 = Date.now(), now = () => (on ? Date.now() : off) - t0 - lost
const keep = (data) => { const f = `${String(frames.length).padStart(5, '0')}.jpg`; writeFileSync(`${out}/frames/${f}`, Buffer.from(data, 'base64')); frames.push({ f, t: now() }) }
cdp.on('Page.screencastFrame', ({ data, sessionId }) => { last = data; if (on) keep(data); cdp.send('Page.screencastFrameAck', { sessionId }).catch(() => {}) })
await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 92, maxWidth: 1920, maxHeight: 972 })
const pause = () => { off = Date.now(); on = false }
const go = () => { lost += Date.now() - off; on = true; if (last) keep(last) }
const wait = (s) => p.waitForTimeout(s * 1000)
const say = (text) => { captions.push({ t: now(), text }); console.log((now() / 1000).toFixed(1), text) }
const hold = (s) => { const left = s * 1000 - (now() - captions.at(-1).t); return left > 0 ? p.waitForTimeout(left) : undefined }
const click = async (l) => { await l.scrollIntoViewIfNeeded(); const q = await l.boundingBox(); await p.mouse.move(q.x + q.width / 2, q.y + q.height / 2, { steps: 22 }); await wait(0.35); await l.click() }
const scrollTo = (l, at = 90) => l.evaluate((e, at) => { const y = e.getBoundingClientRect().top - at; let x = e.parentElement; while (x && !(x.scrollHeight > x.clientHeight + 5 && /auto|scroll/.test(getComputedStyle(x).overflowY))) x = x.parentElement; (x ?? window).scrollBy({ top: y, behavior: 'smooth' }) }, at)
const open = (n) => click(p.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: n }))
const card = (html) => p.goto('about:blank').then(() => p.setContent(`<body style="margin:0;height:100vh;display:grid;place-items:center;background:#eaf1fb;color:#1b2a41;font-family:-apple-system,Helvetica,sans-serif">${html}</body>`))
const box = (n, x) => `<div style="background:#fff;border:2px solid #b9cdea;border-radius:16px;padding:20px 24px;width:270px"><div style="font-size:25px;font-weight:700">${n}</div><div style="font-size:19px;margin-top:6px;color:#4a5b75">${x}</div></div>`
const row = (title, ...x) => `<div style="margin:0 0 34px"><div style="font-size:21px;font-weight:600;margin-bottom:12px;color:#2f5fb3">${title}</div><div style="display:flex;align-items:center;gap:14px;font-size:30px;color:#6b7d99">${x.join('→')}</div></div>`
const AWS = `<div>${row('Every request', box('Amplify', 'Website'), box('API Gateway', 'with Cognito sign-in'), box('Lambda', 'API'), box('DynamoDB', 'Stock transactions'))}${row('After a change', box('DynamoDB Streams', 'No event is lost'), box('EventBridge', 'Sorts events'), box('SQS', 'Queues and retries'), box('Lambda', 'Notifications'))}${row('New plans', box('SQS', 'Job queue'), box('Lambda', 'Models and optimiser'), box('S3', 'Plans and maps'))}</div>`
const tok = (await (await c.request.post(`${url}/api/v1/dev/token`, { data: { user: 'dev-coordinator-1' } })).json()).access_token
const api = async (path) => (await c.request.get(`${url}/api/v1${path}`, { headers: { Authorization: `Bearer ${tok}` } })).json()
const plans = (await api('/plans?status=pending_approval&limit=100')).items
const severe = plans.find((x) => x.hypothetical), today = plans.find((x) => !x.hypothetical && x.kind === 'optimization')
if (!severe || !today) throw new Error('Run prepare_demo.py first')
const pc = (x) => `${Math.round(x * 100)}%`

try {
  pause(); await p.goto(url); await wait(2.5); go()
  say('When a cold wave hits, help often goes to whoever asks first. WinterGrid plans relief before the cold arrives.')
  await hold(7)
  pause(); await p.goto(`${url}/login`); await p.getByRole('button', { name: 'Sign in as NGO coordinator' }).click(); await p.waitForURL(/app/); await p.getByText('Needs your decision').waitFor(); await wait(2.5); go()
  say('The command centre for Prayagraj, India. Weather and roads are real. Stock, shelters and demand are synthetic.')
  await p.mouse.move(800, 400, { steps: 20 }); await hold(7)
  pause(); await p.goto(`${url}/app/digital-twin?zone=Z12`); await p.getByText('Expected need, next 72 hours').waitFor(); await wait(2); go()
  say('The digital twin shows which of the 30 demonstration zones are most at risk, and explains why.')
  await hold(6)
  await click(p.getByLabel('Shortage', { exact: true }))
  say('One click shows where blankets will be missing nearby in the next 72 hours.')
  await hold(6)
  await open('Scenario simulator')
  say('What if it gets 6 °C colder for five days? The forecast models calculate the new need.')
  await click(p.getByRole('button', { name: /Severe cold wave/ })); await wait(0.6)
  await click(p.getByRole('button', { name: 'Run simulation' }))
  pause(); await p.getByText('Severe cold wave. Hypothetical, compared with the demo day.').waitFor({ timeout: 60000 }); await wait(1.5); go()
  await hold(10)
  pause(); await p.goto(`${url}/app/plans/${severe.plan_id}`); await p.getByText('Compared with simple methods').waitFor(); await wait(2); go()
  say(`In that cold wave there is not enough for everyone. This stored plan meets ${pc(severe.summary.coverage)} of the need, and at least ${Math.floor(severe.summary.min_zone_coverage * 100)}% in every zone.`)
  await hold(7)
  await scrollTo(p.getByText('Compared with simple methods'))
  say('First come, first served leaves a zone with nothing. Proportional sharing is about as fair, and WinterGrid shows that openly.')
  await hold(8)
  await scrollTo(p.getByText('Who is reached'))
  say('Left: what nearby stock can reach. Right: what the plan reaches.')
  await wait(1.5); await hold(6)
  pause(); await p.goto(`${url}/app/plans/${today.plan_id}`); await p.getByRole('button', { name: 'Review and approve' }).waitFor(); await wait(2); go()
  say('This is the plan for today’s need. A person always decides.')
  await wait(2); await click(p.getByRole('button', { name: 'Review and approve' })); await wait(2.5)
  say('Only after approval is the stock reserved.')
  await click(p.getByRole('button', { name: 'Approve and reserve stock' }))
  await p.getByText('Approved', { exact: true }).first().waitFor({ timeout: 60000 }); await hold(5)
  await click(p.getByRole('link', { name: 'Show on map' })); await p.getByText('Active routes').waitFor()
  say('Volunteers get routes on real roads. Travel times are estimates, not live traffic.')
  await wait(1.5); await click(p.getByLabel('Coverage with the plan')); await hold(7)
  await open('Stock safety demo')
  say('Two teams ask for 70 and 50 of the same 100 blankets at the same moment.')
  await wait(3); await click(p.getByRole('button', { name: 'Send both requests' })); await p.getByText('Nothing was promised twice.').waitFor(); await wait(0.8)
  say('One request succeeds, the other is refused. Nothing is promised twice.')
  await hold(6)
  await open('Shelters'); const change = p.getByRole('button', { name: 'Change request for Blankets' }); await change.waitFor()
  say('Then the situation changes: a shelter needs 60 more blankets.')
  await wait(1.5); await click(change); const need = p.getByLabel('Total needed'), v = Number(await need.inputValue()); await wait(0.5)
  await need.fill(String(v + 60)); await wait(1); await click(p.getByRole('dialog').getByRole('button', { name: 'Save' })); await hold(6); await wait(1)
  await open('Plan changes'); await wait(1)
  pause(); const review = p.getByRole('button', { name: 'Review and approve' }); await review.waitFor({ timeout: 400000 }); await wait(1.5); go()
  say('WinterGrid proposes a revised plan and leaves loads on the road alone. Again, a person approves. (Waiting time cut.)')
  await hold(8)
  await open('Copilot'); const q = 'Where is the greatest shortage?', box = p.getByLabel('Your question'); await box.waitFor()
  say('The assistant answers from WinterGrid’s own data and shows its sources. Here it uses fixed rules, not a language model.')
  await wait(1.5); await click(box); await box.pressSequentially(q, { delay: 45 }); await box.press('Enter')
  await p.getByRole('article', { name: q }).waitFor(); await wait(1); await scrollTo(p.getByRole('article', { name: q }), 120); await hold(10)
  pause(); await card(AWS); await wait(1); go()
  say('Built on AWS: DynamoDB transactions protect the stock, queues run the optimiser, and there are no servers to manage.')
  await hold(8)
  pause(); await p.goto(live); await wait(3); go()
  say('This is the live site on AWS, where 49 of 49 checks passed. The scenes before were recorded on a local copy of the same app.')
  await hold(8)
  say('WinterGrid. Because warmth shouldn’t be a matter of luck.')
  await hold(5)
} catch (e) { await p.screenshot({ path: `${out}/error.png` }); console.error(String(e).slice(0, 900)); process.exitCode = 1 }
pause()
writeFileSync(`${out}/timeline.json`, JSON.stringify({ end: now(), frames, captions }))
console.log(`${frames.length} frames, ${(now() / 1000).toFixed(0)} s`)
await b.close()
