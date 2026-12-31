import { useId } from 'react'
import { cn } from '../lib/utils'

export function TibebStrip({ className }: { className?: string }) {
  const rawId = useId()
  const patternId = `tibeb-${rawId.replace(/:/g, '')}`

  return (
    <svg
      aria-hidden="true"
      focusable="false"
      width="100%"
      height="10"
      className={cn('block h-2.5 w-full shrink-0', className)}
    >
      <defs>
        <pattern id={patternId} width="32" height="10" patternUnits="userSpaceOnUse">
          <rect width="32" height="10" fill="var(--color-night)" />
          <path
            d="M0 5 L4 2 L8 5 L12 2 L16 5 L20 2 L24 5 L28 2 L32 5"
            fill="none"
            stroke="var(--color-gold)"
            strokeWidth="1"
          />
          <path
            d="M0 5 L4 8 L8 5 L12 8 L16 5 L20 8 L24 5 L28 8 L32 5"
            fill="none"
            stroke="var(--color-gold)"
            strokeWidth="1"
            opacity="0.65"
          />
          <g>
            <polygon points="8,0.5 12.5,5 8,9.5 3.5,5" fill="var(--color-gold)" />
            <polygon points="8,2 10.5,5 8,8 5.5,5" fill="var(--color-violet)" />
            <polygon points="8,3.8 9.2,5 8,6.2 6.8,5" fill="var(--color-gold)" />
          </g>
          <g>
            <polygon points="24,0.5 28.5,5 24,9.5 19.5,5" fill="var(--color-gold)" />
            <polygon points="24,2 26.5,5 24,8 21.5,5" fill="var(--color-violet)" />
            <polygon points="24,3.8 25.2,5 24,6.2 22.8,5" fill="var(--color-gold)" />
          </g>
        </pattern>
      </defs>
      <rect width="100%" height="10" fill={`url(#${patternId})`} />
    </svg>
  )
}
