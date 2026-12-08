import type { ReactNode } from 'react'

export function Metric({ title, children }: { title: string; children: ReactNode }) {
  return <div className="flex justify-between gap-3 border-b border-border py-2 last:border-0">
    <dt className="text-text/75">{title}</dt><dd className="text-right tabular-nums">{children}</dd>
  </div>
}
