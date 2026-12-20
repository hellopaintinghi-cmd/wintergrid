import { QueryClientProvider } from '@tanstack/react-query'
import { MotionConfig } from 'framer-motion'
import { lazy, Suspense, useEffect } from 'react'
import { BrowserRouter, Link, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { queryClient } from '@/api/hooks'
import { onSessionChange, useSession } from '@/auth/session'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { HOME, NAV } from '@/components/layout/nav'
import { Shell } from '@/components/layout/Shell'
import { btn, Empty, Loading, Toasts } from '@/components/ui'
import Landing from '@/pages/Landing'
import Login from '@/pages/Login'

// Nothing a previous user loaded may be shown to the next one.
onSessionChange(() => { void queryClient.cancelQueries(); queryClient.clear() })

const Overview = lazy(() => import('@/pages/Overview'))
const Copilot = lazy(() => import('@/pages/CopilotPage'))
const DigitalTwin = lazy(() => import('@/pages/DigitalTwin'))
const Forecasts = lazy(() => import('@/pages/Forecasts'))
const Simulator = lazy(() => import('@/pages/Simulator'))
const Optimization = lazy(() => import('@/pages/Optimization'))
const Plans = lazy(() => import('@/pages/Plans'))
const PlanPage = lazy(() => import('@/pages/Plan'))
const Reallocation = lazy(() => import('@/pages/Reallocation'))
const Donations = lazy(() => import('@/pages/Donations'))
const Shelters = lazy(() => import('@/pages/Shelters'))
const Assignments = lazy(() => import('@/pages/Assignments'))
const Volunteers = lazy(() => import('@/pages/Volunteers'))
const Notifications = lazy(() => import('@/pages/Notifications'))
const Audit = lazy(() => import('@/pages/Audit'))
const Concurrency = lazy(() => import('@/pages/Concurrency'))

/** Signed-out visitors go to the sign-in page; a role without access sees a clear message and no request is sent. */
function Protected() {
  const { status, user } = useSession()
  const loc = useLocation()
  if (status === 'restoring') return <div className="p-8"><Loading rows={5} label="Restoring your session" /></div>
  if (!user) return <Navigate to="/login" replace state={{ from: loc.pathname }} />
  return <Outlet />
}
export function Gate() {
  const user = useSession((s) => s.user)!
  const path = useLocation().pathname
  const item = NAV.find((n) => path === n.to || path.startsWith(`${n.to}/`))
  if (item && !item.roles.includes(user.role))
    return <Empty title="This page is not part of your role" action={<Link to={HOME[user.role]} className={btn('secondary')}>Go to my page</Link>}>Your account can only open the pages in the menu.</Empty>
  return <Outlet />
}
const Home = () => <Navigate to={HOME[useSession((s) => s.user)!.role]} replace />
const Missing = () => <Empty title="This page does not exist" action={<Link to="/app" className={btn('secondary')}>Go to the start page</Link>} />

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route path="/login" element={<Login />} />
      <Route path="/app" element={<Protected />}>
        <Route element={<Shell />}>
          <Route index element={<Home />} />
          <Route element={<Gate />}>
            <Route path="overview" element={<Overview />} />
            <Route path="copilot" element={<Copilot />} />
            <Route path="digital-twin" element={<DigitalTwin />} />
            <Route path="forecasts" element={<Forecasts />} />
            <Route path="simulator" element={<Simulator />} />
            <Route path="optimization" element={<Optimization />} />
            <Route path="plans" element={<Plans />} />
            <Route path="plans/:planId" element={<PlanPage />} />
            <Route path="reallocation" element={<Reallocation />} />
            <Route path="donations" element={<Donations />} />
            <Route path="shelters" element={<Shelters />} />
            <Route path="assignments" element={<Assignments />} />
            <Route path="volunteers" element={<Volunteers />} />
            <Route path="notifications" element={<Notifications />} />
            <Route path="audit" element={<Audit />} />
            <Route path="concurrency" element={<Concurrency />} />
            <Route path="*" element={<Missing />} />
          </Route>
        </Route>
      </Route>
      <Route path="*" element={<Missing />} />
    </Routes>
  )
}

export function App() {
  const restore = useSession((s) => s.restore)
  useEffect(() => { void restore() }, [restore])
  return (
    <ErrorBoundary name="WinterGrid">
      <QueryClientProvider client={queryClient}>
        <MotionConfig reducedMotion="user">
          <BrowserRouter><Suspense fallback={null}><AppRoutes /></Suspense></BrowserRouter>
          <Toasts />
        </MotionConfig>
      </QueryClientProvider>
    </ErrorBoundary>
  )
}
