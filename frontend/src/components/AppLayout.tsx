import { NavLink, Outlet } from 'react-router'
import { visibleNavItems } from '../navigation'
import type { CurrentUser } from '../types/api'

interface Props {
  user: CurrentUser
  onSignOut: () => void
}

export function AppLayout({ user, onSignOut }: Props) {
  const items = visibleNavItems(user.permissions)
  return (
    <div className="flex min-h-screen flex-col bg-slate-50 md:flex-row">
      <aside className="border-b border-slate-200 bg-slate-900 text-slate-100 md:w-64 md:border-r md:border-b-0">
        <div className="px-4 py-5 text-lg font-semibold">Data Intelligence</div>
        <nav aria-label="Main">
          <ul className="flex flex-wrap gap-1 px-2 pb-3 md:flex-col">
            {items.map((item) => (
              <li key={item.path}>
                <NavLink
                  to={item.path}
                  end={item.path === '/'}
                  className={({ isActive }) =>
                    `block rounded px-3 py-2 text-sm ${isActive ? 'bg-slate-700 font-medium' : 'hover:bg-slate-800'}`
                  }
                >
                  {item.label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
      </aside>
      <div className="flex flex-1 flex-col">
        <header className="flex items-center justify-end gap-3 border-b border-slate-200 bg-white px-6 py-3 text-sm">
          <span className="text-slate-700">{user.username ?? user.subject}</span>
          <button
            type="button"
            onClick={onSignOut}
            className="rounded border border-slate-300 px-3 py-1 hover:bg-slate-100"
          >
            Sign out
          </button>
        </header>
        <main className="flex-1 p-6">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
