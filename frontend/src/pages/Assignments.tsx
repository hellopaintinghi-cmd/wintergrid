import { useSession } from '@/auth/session'
import { AllDeliveries } from '@/features/operations/AllDeliveries'
import { VolunteerHome } from '@/features/operations/VolunteerHome'

export default function Assignments() {
  return useSession((s) => s.user?.role) === 'volunteer' ? <VolunteerHome /> : <AllDeliveries />
}
