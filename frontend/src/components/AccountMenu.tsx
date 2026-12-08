import { useEffect, useId, useRef, useState } from 'react'
import type { Profile } from '../api/paper'

function Avatar({ profile, size }: { profile: Profile; size: string }) {
  const [failedPhoto, setFailedPhoto] = useState<string | null>(null)
  const initials = profile.display_name.trim().split(/\s+/u).slice(0, 2)
    .map(word => Array.from(word)[0] ?? '').join('').toLocaleUpperCase()

  return <span aria-hidden="true" className={`grid ${size} shrink-0 place-items-center overflow-hidden rounded-full bg-blue-200 text-sm font-semibold text-blue-950`}>
    {profile.photo_url && failedPhoto !== profile.photo_url
      ? <img src={profile.photo_url} alt="" referrerPolicy="no-referrer"
          className="size-full object-cover" onError={() => setFailedPhoto(profile.photo_url)} />
      : initials || '?'}
  </span>
}

export function AccountMenu({ profile, busy, onSignOut }: {
  profile: Profile
  busy: boolean
  onSignOut: () => void
}) {
  const [open, setOpen] = useState(false)
  const menuId = useId()
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const action = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    action.current?.focus()
    function dismiss(event: PointerEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [open])

  return <div ref={root} className="relative min-w-0 shrink-0 max-w-[50%]"
    onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false) }}
    onKeyDown={event => {
      if (event.key === 'Escape' && open) {
        event.preventDefault()
        setOpen(false)
        trigger.current?.focus()
      } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault()
        if (open) action.current?.focus()
        else setOpen(true)
      }
    }}>
    <button ref={trigger} type="button" aria-label="Account menu" aria-expanded={open}
      aria-controls={open ? menuId : undefined} onClick={() => setOpen(!open)}
      className="flex max-w-full items-center gap-2 rounded-full border border-border bg-panel p-1.5 text-text hover:border-accent/65 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-accent sm:pr-3">
      <Avatar profile={profile} size="size-9" />
      <span className="hidden truncate text-sm sm:block">{profile.display_name}</span>
      <svg aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor"
        className={`size-4 shrink-0 motion-safe:transition-transform ${open ? 'rotate-180' : ''}`}>
        <path d="m5 8 5 5 5-5" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>
    {open && <div id={menuId} className="account-popover absolute right-0 z-20 mt-3 w-72 max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-border bg-panel shadow-xl shadow-slate-950/40">
      <div className="flex items-center gap-3 border-b border-border p-4">
        <Avatar profile={profile} size="size-11" />
        <div className="min-w-0">
          <p className="break-words font-semibold">{profile.display_name}</p>
          <p className="mt-0.5 break-all text-sm text-text/75">{profile.email}</p>
        </div>
      </div>
      <div className="p-2">
        <button ref={action} type="button" aria-disabled={busy} onClick={() => { if (!busy) onSignOut() }}
          className="w-full rounded-lg bg-transparent text-left text-sm text-text hover:bg-background focus-visible:outline-2 focus-visible:outline-accent aria-disabled:opacity-60">
          Sign out
        </button>
      </div>
    </div>}
  </div>
}
