interface Props {
  className?: string
}

/** Product mark: abstract data bars in a rounded square. */
export function BrandMark({ className = 'h-9 w-9' }: Props) {
  return (
    <svg viewBox="0 0 40 40" className={className} aria-hidden="true">
      <rect width="40" height="40" rx="9" fill="#1d4ed8" />
      <rect x="9" y="21" width="5" height="10" rx="1.5" fill="#bfdbfe" />
      <rect x="17.5" y="15" width="5" height="16" rx="1.5" fill="#dbeafe" />
      <rect x="26" y="9" width="5" height="22" rx="1.5" fill="#ffffff" />
    </svg>
  )
}
