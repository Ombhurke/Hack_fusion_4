import React, { Suspense, lazy, useState } from 'react'

const MiniBot3DCanvas = lazy(() => import('./MiniBot3DCanvas'))

interface MiniBotLauncherProps {
  isOpen: boolean
  onClick: () => void
}

const FallbackChatIcon: React.FC = () => (
  <svg
    viewBox="0 0 20 20"
    className="h-5 w-5 shrink-0"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.75"
    aria-hidden="true"
  >
    <path
      d="M10 3a6.5 6.5 0 0 1 6.5 6.5v3a2.5 2.5 0 0 1-2.5 2.5H11l-2.5 2.5L6 15H6a2.5 2.5 0 0 1-2.5-2.5v-3A6.5 6.5 0 0 1 10 3Z"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
)

/**
 * Floating 3D Sahayak bot launcher using /mini_bot.glb.
 * Clicking anywhere on the bot or label opens/minimises Sahayak.
 */
export const MiniBotLauncher: React.FC<MiniBotLauncherProps> = ({ isOpen, onClick }) => {
  const [hovered, setHovered] = useState(false)
  const [botFailed, setBotFailed] = useState(false)

  return (
    <button
      type="button"
      onClick={onClick}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      aria-label={isOpen ? 'Close LokSuno Support Assistant' : 'Open LokSuno Support Assistant'}
      title={isOpen ? 'Minimise Sahayak' : 'Ask Sahayak'}
      className="group relative inline-flex items-center gap-2 rounded-full focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ls-brand)] focus-visible:ring-offset-2"
    >
      {/* Compact floating label pill */}
      <span className="inline-flex h-8 items-center rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)]/95 px-3 text-xs font-semibold text-[var(--ls-brand)] shadow-sm backdrop-blur-md transition-all group-hover:border-[var(--ls-brand)] group-hover:bg-[var(--ls-surface)]">
        {isOpen ? 'Close Sahayak' : 'Ask Sahayak'}
      </span>

      {/* Frameless floating 3D mini_bot.glb avatar (zero circular background) */}
      <span className="relative inline-flex h-[82px] w-[82px] shrink-0 items-center justify-center drop-shadow-[0_10px_18px_rgba(18,38,58,0.28)] transition-transform duration-200 group-hover:scale-105 group-active:scale-95">
        {!botFailed ? (
          <Suspense fallback={<FallbackChatIcon />}>
            <MiniBot3DCanvas
              hovered={hovered}
              onError={() => setBotFailed(true)}
              className="h-[82px] w-[82px]"
            />
          </Suspense>
        ) : (
          <span className="text-[var(--ls-brand)]">
            <FallbackChatIcon />
          </span>
        )}
        <span
          aria-hidden="true"
          className={`absolute bottom-2 right-2.5 h-2.5 w-2.5 rounded-full ring-2 ring-[var(--ls-surface)] ${
            isOpen ? 'bg-[var(--ls-state-warning-icon)]' : 'bg-emerald-500'
          }`}
        />
      </span>
    </button>
  )
}
