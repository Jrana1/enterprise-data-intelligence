import { NavLink, Outlet, useLocation } from 'react-router'
import type { AuthMode } from '../config'
import { NAV_GROUPS, NAV_ITEMS, visibleNavItems } from '../navigation'
import type { CurrentUser } from '../types/api'
import { BrandMark } from './BrandMark'
import { NavIcon } from './NavIcon'

interface Props {
  user: CurrentUser
  authMode: AuthMode
  onSignOut?: () => void
}

function initials(name: string): string {
  const parts = name.split(/[\s._-]+/).filter(Boolean)
  return (parts[0]?.[0] ?? '?').concat(parts[1]?.[0] ?? '').toUpperCase()
}

export function AppLayout({ user, authMode, onSignOut }: Props) {
  const items = visibleNavItems(user.permissions)
  const location = useLocation()
  const current = NAV_ITEMS.find((item) => item.path === location.pathname)
  const displayName = user.username ?? user.subject

  return (
    <div className="flex min-h-screen flex-col bg-slate-100 md:flex-row">
      <aside className="flex flex-col bg-slate-950 text-slate-300 md:sticky md:top-0 md:h-screen md:w-64 md:shrink-0">
        <div className="flex items-center gap-3 px-5 py-4 md:py-5">
          <BrandMark />
          <div className="leading-tight">
            <p className="text-sm font-semibold text-white">Data Intelligence</p>
            <p className="text-[11px] tracking-wide text-slate-400">AdventureWorks Cycles</p>
          </div>
        </div>
        <nav
          aria-label="Main"
          className="flex gap-1 overflow-x-auto px-3 pb-3 md:block md:flex-1 md:overflow-y-auto md:pb-4"
        >
          {NAV_GROUPS.map((group) => {
            const groupItems = items.filter((item) => item.group === group)
            if (groupItems.length === 0) return null
            return (
              <div key={group} className="md:mt-4 md:first:mt-1">
                <p className="hidden px-3 pb-1.5 text-[11px] font-semibold tracking-[0.14em] text-slate-500 uppercase md:block">
                  {group}
                </p>
                <ul className="flex gap-1 md:block md:space-y-0.5">
                  {groupItems.map((item) => (
                    <li key={item.path} className="shrink-0">
                      <NavLink
                        to={item.path}
                        end={item.path === '/'}
                        className={({ isActive }) =>
                          `flex items-center gap-3 rounded-md border-b-2 px-3 py-2 text-sm whitespace-nowrap transition-colors md:border-b-0 md:border-l-2 ${
                            isActive
                              ? 'border-blue-400 bg-white/10 font-medium text-white'
                              : 'border-transparent hover:bg-white/5 hover:text-white'
                          }`
                        }
                      >
                        <NavIcon name={item.icon} />
                        {item.label}
                      </NavLink>
                    </li>
                  ))}
                </ul>
              </div>
            )
          })}
        </nav>
        <p className="hidden border-t border-white/10 px-5 py-3 text-[11px] text-slate-500 md:block">
          Sample data: AdventureWorks (fictional)
        </p>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {authMode === 'dev' && (
          <div
            role="note"
            className="bg-amber-400 px-6 py-1.5 text-center text-xs font-semibold text-amber-950"
          >
            Local development sign-in — identity provider bypassed. Never use this mode outside your machine.
          </div>
        )}
        <header className="flex items-center justify-between gap-4 border-b border-slate-200 bg-white px-6 py-3">
          <p className="text-sm text-slate-500">
            {current ? (
              <>
                <span>{current.group}</span>
                <span className="mx-2 text-slate-300">/</span>
                <span className="font-medium text-slate-800">{current.label}</span>
              </>
            ) : null}
          </p>
          <div className="flex items-center gap-3">
            <div className="hidden text-right leading-tight sm:block">
              <p className="text-sm font-medium text-slate-800">{displayName}</p>
              <p className="text-xs text-slate-500">{user.roles.join(', ') || 'No roles'}</p>
            </div>
            <span
              aria-hidden="true"
              className="flex h-9 w-9 items-center justify-center rounded-full bg-blue-700 text-xs font-semibold text-white"
            >
              {initials(displayName)}
            </span>
            {onSignOut && (
              <button
                type="button"
                onClick={onSignOut}
                className="rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50"
              >
                Sign out
              </button>
            )}
          </div>
        </header>
        <main className="flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
