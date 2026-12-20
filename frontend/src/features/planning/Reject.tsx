import { useState } from 'react'
import { useWrite } from '@/api/hooks'
import { Button, Dialog, Field, Input } from '@/components/ui'

export function Reject({ path, open, close }: { path: string; open: boolean; close: () => void }) {
  const [reason, setReason] = useState('')
  const w = useWrite({ done: 'Rejected. Nothing was reserved.', onDone: close })
  return (
    <Dialog open={open} onClose={close} title="Reject this proposal?" footer={<><Button variant="secondary" onClick={close}>Keep it</Button><Button variant="danger" busy={w.isPending} disabled={reason.trim().length < 3} onClick={() => w.mutate({ path, body: { reason: reason.trim() } })}>Reject</Button></>}>
      <Field label="Reason" hint="Saved in the audit trail."><Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} /></Field>
    </Dialog>
  )
}
