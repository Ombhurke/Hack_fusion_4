import { useEffect, useRef, useState } from 'react'
import indianMonumentSky from '../../assets/indian-monument-sky.jpg'
import loksunoCivicReveal from '../../assets/loksuno-civic-reveal.jpg'
import './halden-landing.css'
import { HALDEN_ASSETS, mountSkyTearShader } from './skyTearShader'

interface FeatureTab {
  id: string
  label: string
  heading: string
  paragraph: string
  items: [string, string, string, string]
  chartTag: string
  bars: [number, number, number, number, number, number, number]
  activeDayIndex: number
  dashedHeightPct: number
}

const FEATURE_TABS: FeatureTab[] = [
  {
    id: 'intake',
    label: 'Intake',
    heading: 'Multilingual voice & text intake',
    paragraph:
      'Citizens report issues naturally in Marathi, Hindi, or English—converted into a confirmed structured draft.',
    items: ['Voice-to-Text', 'Structured Draft', 'Consent GPS', 'Photo & PDF'],
    chartTag: 'Grievances',
    bars: [14, 56, 74, 100, 74, 56, 56],
    activeDayIndex: 2,
    dashedHeightPct: 60,
  },
  {
    id: 'policy',
    label: 'Policy',
    heading: 'Deterministic safety guardrails',
    paragraph:
      'Category-master rules enforce sensitivity, identity hiding, and human review—AI never auto-closes sensitive cases.',
    items: ['Category Master', 'Human Review', 'Identity Hiding', 'No Auto-Reject'],
    chartTag: 'Policy Checks',
    bars: [40, 48, 62, 70, 96, 30, 22],
    activeDayIndex: 4,
    dashedHeightPct: 38,
  },
  {
    id: 'intelligence',
    label: 'Intelligence',
    heading: 'Case memory & duplicate radar',
    paragraph:
      'Retrieves past cases as supporting evidence and groups nearby duplicates while preserving every citizen ID.',
    items: ['RAG Evidence', 'Geo Grouping', 'SLA Calendar', 'Breach Alerts'],
    chartTag: 'Resolved',
    bars: [30, 44, 58, 88, 72, 90, 64],
    activeDayIndex: 3,
    dashedHeightPct: 50,
  },
  {
    id: 'operations',
    label: 'Operations',
    heading: 'Real actions & live audit trail',
    paragraph:
      'Officers assign cases, issue work orders, and track every agent step through real-time backend events.',
    items: ['Work Orders', 'Escalations', 'Dispute / Reopen', 'Live SSE Trace'],
    chartTag: 'Actions',
    bars: [52, 92, 66, 60, 78, 36, 44],
    activeDayIndex: 1,
    dashedHeightPct: 30,
  },
]

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

const AVATAR_POSITIONS = ['0% 0%', '100% 0%', '0% 100%', '100% 100%']

function FeatureIcon({ index }: { index: number }) {
  if (index === 0) {
    return (
      <svg className="halden-feature-icon" width="18" height="18" viewBox="0 0 18 18" fill="none" aria-hidden="true">
        <path d="M3 14V9M9 14V4M15 14V7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="square" />
      </svg>
    )
  }
  if (index === 1) {
    return (
      <svg className="halden-feature-icon" width="18" height="18" viewBox="0 0 18 18" fill="none" aria-hidden="true">
        <circle cx="9" cy="9" r="6" stroke="currentColor" strokeWidth="1.5" />
        <path d="M9 6V9L11.5 10.5" stroke="currentColor" strokeWidth="1.5" />
      </svg>
    )
  }
  if (index === 2) {
    return (
      <svg className="halden-feature-icon" width="18" height="18" viewBox="0 0 18 18" fill="none" aria-hidden="true">
        <path d="M3 12L7 8L10.5 11.5L15 5" stroke="currentColor" strokeWidth="1.5" />
      </svg>
    )
  }
  return (
    <svg className="halden-feature-icon" width="18" height="18" viewBox="0 0 18 18" fill="none" aria-hidden="true">
      <rect x="3" y="3" width="5" height="5" stroke="currentColor" strokeWidth="1.5" />
      <rect x="10" y="10" width="5" height="5" stroke="currentColor" strokeWidth="1.5" />
      <path d="M8 5.5H12.5V10" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  )
}

function LogoRow({ copyKey }: { copyKey: string }) {
  return (
    <>
      <div className="halden-logo-cell" key={`${copyKey}-multilingual`}>
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="1.2" />
          <circle cx="8" cy="8" r="2" fill="currentColor" />
        </svg>
        <span style={{ fontWeight: 400, fontSize: 16 }}>Multilingual</span>
      </div>
      <div className="halden-logo-cell" key={`${copyKey}-policy`}>
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <circle cx="8" cy="8" r="6.2" stroke="currentColor" strokeWidth="1.4" />
          <path d="M5.5 10.5L9.5 6.5L10.5 10.5L6.5 9.5Z" fill="currentColor" />
        </svg>
        <span style={{ fontWeight: 600, fontSize: 16 }}>PolicyGuard</span>
      </div>
      <div className="halden-logo-cell" key={`${copyKey}-rag`}>
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="1.3" />
          <path d="M4.5 10.5L11.5 5.5" stroke="currentColor" strokeWidth="1.3" />
        </svg>
        <span style={{ fontWeight: 500, fontSize: 16 }}>CaseMemory</span>
      </div>
      <div className="halden-logo-cell" key={`${copyKey}-sla`}>
        <span className="halden-serif" style={{ fontSize: 19, letterSpacing: '-0.02em' }}>
          civic-sla
        </span>
      </div>
      <div className="halden-logo-cell" key={`${copyKey}-postgis`}>
        <span style={{ fontWeight: 600, fontSize: 13.5, letterSpacing: '0.08em' }}>GEO-GROUP</span>
      </div>
      <div className="halden-logo-cell" key={`${copyKey}-audit`}>
        <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
          <rect x="1" y="1" width="12" height="12" stroke="currentColor" strokeWidth="1.2" />
          <path d="M4 3.5V10.5M7 3.5V10.5M10 3.5V10.5" stroke="currentColor" strokeWidth="1.1" />
        </svg>
        <span style={{ fontWeight: 500, fontSize: 11.5, letterSpacing: '0.16em' }}>AUDIT TRACE</span>
      </div>
      <div className="halden-logo-cell" key={`${copyKey}-loksuno`}>
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <rect x="2.5" y="5.5" width="6.5" height="5" rx="2.5" stroke="currentColor" strokeWidth="1.3" />
          <rect x="7" y="5.5" width="6.5" height="5" rx="2.5" stroke="currentColor" strokeWidth="1.3" />
        </svg>
        <span style={{ fontWeight: 500, fontSize: 16 }}>loksuno</span>
      </div>
    </>
  )
}

export function HaldenLandingPage() {
  const heroCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const nightCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const featuresRef = useRef<HTMLElement | null>(null)
  const collageRef = useRef<HTMLDivElement | null>(null)

  const [hintHidden, setHintHidden] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const [activeTab, setActiveTab] = useState(0)
  const [displayTab, setDisplayTab] = useState(0)
  const [autoAdvance, setAutoAdvance] = useState(true)
  const [barHovered, setBarHovered] = useState(false)
  const [progressKey, setProgressKey] = useState(0)
  const [featuresVisible, setFeaturesVisible] = useState(false)
  const [cardTilt, setCardTilt] = useState({ imgX: 0, imgY: 0, cardX: 0, cardY: 0, rx: 0, ry: 0 })

  const reducedMotion =
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false

  useEffect(() => {
    const heroCanvas = heroCanvasRef.current
    if (!heroCanvas) return
    return mountSkyTearShader({
      canvas: heroCanvas,
      mode: 'hero',
      skyUrl: HALDEN_ASSETS.skyFull,
      underUrl: loksunoCivicReveal,
      reducedMotion,
      onFirstPointerMove: () => setHintHidden(true),
    })
  }, [reducedMotion])

  useEffect(() => {
    const nightCanvas = nightCanvasRef.current
    if (!nightCanvas) return
    return mountSkyTearShader({
      canvas: nightCanvas,
      mode: 'night',
      skyUrl: HALDEN_ASSETS.skyFull,
      underUrl: HALDEN_ASSETS.nightSky,
      reducedMotion,
    })
  }, [reducedMotion])

  useEffect(() => {
    const el = featuresRef.current
    if (!el || typeof IntersectionObserver === 'undefined') {
      setFeaturesVisible(true)
      return
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          setFeaturesVisible(true)
          observer.disconnect()
        }
      },
      { threshold: 0.14 },
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const isSwapping = activeTab !== displayTab

  useEffect(() => {
    if (activeTab === displayTab) return
    const t = window.setTimeout(() => {
      setDisplayTab(activeTab)
    }, 220)
    return () => window.clearTimeout(t)
  }, [activeTab, displayTab])

  useEffect(() => {
    if (!autoAdvance || barHovered || reducedMotion) return
    const timer = window.setInterval(() => {
      setActiveTab((prev) => (prev + 1) % FEATURE_TABS.length)
      setProgressKey((k) => k + 1)
    }, 4200)
    return () => window.clearInterval(timer)
  }, [autoAdvance, barHovered, reducedMotion])

  const currentTab = FEATURE_TABS[displayTab]

  const handleTabClick = (idx: number) => {
    setAutoAdvance(false)
    setActiveTab(idx)
    setProgressKey((k) => k + 1)
  }

  const handleCollageMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    const nx = ((e.clientX - rect.left) / Math.max(rect.width, 1) - 0.5) * 2
    const ny = ((e.clientY - rect.top) / Math.max(rect.height, 1) - 0.5) * 2
    setCardTilt({
      imgX: -nx * 10,
      imgY: -ny * 10,
      cardX: nx * 14,
      cardY: ny * 14,
      rx: -ny * 4,
      ry: nx * 4,
    })
  }

  const handleCollageLeave = () => {
    setCardTilt({ imgX: 0, imgY: 0, cardX: 0, cardY: 0, rx: 0, ry: 0 })
  }

  return (
    <div className="halden-backdrop">
      <div className="halden-sheet">
        {/* 1. Hero */}
        <header
          className="halden-hero"
          style={{ backgroundImage: `url("${HALDEN_ASSETS.skyPlaceholder}")` }}
        >
          <canvas ref={heroCanvasRef} className="halden-canvas" aria-label="Interactive torn paper sky" />

          <nav className="halden-nav" aria-label="Primary">
            <div className="halden-brand-box">
              <a href="/" className="halden-brand-link">
                <svg width="20" height="20" viewBox="0 0 20 20" fill="none" aria-hidden="true">
                  <path d="M4 16A12 12 0 0 1 16 4" stroke="#14161c" strokeWidth="2.4" strokeLinecap="square" />
                  <circle cx="15.5" cy="15.5" r="2" fill="#2b8bf2" />
                </svg>
                <span className="halden-brand-name">LokSuno</span>
              </a>
              <button
                type="button"
                className="halden-menu-btn"
                aria-label="Toggle navigation menu"
                aria-expanded={menuOpen}
                onClick={() => setMenuOpen((o) => !o)}
              >
                <span className="halden-menu-line" />
                <span className="halden-menu-line" />
              </button>
            </div>

            <div className="halden-nav-actions">
              <a href="/login" className="halden-signin">
                Sign In
              </a>
              <a href="/login" className="halden-cta-blue">
                Submit Grievance
              </a>
            </div>
          </nav>

          {menuOpen && (
            <div className="halden-drawer" role="menu">
              <a href="#features" onClick={() => setMenuOpen(false)}>
                Platform Capabilities
              </a>
              <a href="#night-cta" onClick={() => setMenuOpen(false)}>
                Accountable Redressal
              </a>
              <a href="/login">Citizen Portal</a>
              <a href="/track">Track Grievance</a>
              <a href="/officer">Officer Workspace</a>
            </div>
          )}

          <div className={`halden-hint${hintHidden ? ' is-hidden' : ''}`}>Move to tear the sky</div>
        </header>

        {/* 2. Intro & Logo Strip */}
        <section className="halden-intro">
          <div className="halden-proof-row">
            <span className="halden-proof-line" aria-hidden="true" />
            <div className="halden-proof-pill">
              <div className="halden-avatars" aria-hidden="true">
                {AVATAR_POSITIONS.map((pos, idx) => (
                  <span
                    key={pos}
                    className="halden-avatar"
                    style={{
                      backgroundImage: `url("${HALDEN_ASSETS.avatars}")`,
                      backgroundPosition: pos,
                      animationDelay: `${idx * 90}ms`,
                    }}
                  />
                ))}
              </div>
              <span className="halden-proof-divider" aria-hidden="true" />
              <span className="halden-proof-text">Marathi · Hindi · English Intake</span>
            </div>
            <span className="halden-proof-line is-right" aria-hidden="true" />
          </div>

          <h1 className="halden-hero-title halden-serif">
            <span className="halden-line-mask">
              <span className="halden-line-inner">Agentic Redressal</span>
            </span>
            <span className="halden-line-mask is-second">
              <span className="halden-line-inner">for Every Citizen</span>
            </span>
          </h1>
        </section>

        <div className="halden-logos-wrap" aria-label="Platform capabilities">
          <div className="halden-logos-track">
            <LogoRow copyKey="a" />
            <LogoRow copyKey="b" />
            <LogoRow copyKey="c" />
          </div>
        </div>

        {/* 3. Features */}
        <section id="features" ref={featuresRef} className="halden-features">
          <div className="halden-features-left">
            <div>
              <div
                className={`halden-tab-bar halden-reveal${featuresVisible ? ' is-visible' : ''}`}
                role="tablist"
                aria-label="Platform capabilities"
                onMouseEnter={() => setBarHovered(true)}
                onMouseLeave={() => setBarHovered(false)}
              >
                <div
                  className="halden-tab-slab"
                  style={{ transform: `translateX(${activeTab * 100}%)` }}
                  aria-hidden="true"
                />
                {FEATURE_TABS.map((tab, idx) => (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={activeTab === idx}
                    className={`halden-tab-btn${activeTab === idx ? ' is-active' : ''}`}
                    onClick={() => handleTabClick(idx)}
                  >
                    {tab.label}
                  </button>
                ))}
                {autoAdvance && !reducedMotion && (
                  <div
                    key={progressKey}
                    className="halden-tab-progress"
                    style={{
                      left: `calc(6px + ${activeTab} * (100% - 12px) / 4)`,
                      animation: barHovered ? 'none' : 'haldenTabFill 4.2s linear forwards',
                    }}
                  />
                )}
              </div>

              <div
                className={`halden-feature-copy halden-reveal${featuresVisible ? ' is-visible' : ''}${
                  isSwapping ? ' is-swapping' : ''
                }`}
                style={{ transitionDelay: '70ms' }}
              >
                <h2 className="halden-feature-heading halden-serif">{currentTab.heading}</h2>
                <p className="halden-feature-desc">{currentTab.paragraph}</p>
              </div>
            </div>

            <div
              className={`halden-feature-grid halden-reveal${featuresVisible ? ' is-visible' : ''}`}
              style={{ transitionDelay: '140ms' }}
            >
              {currentTab.items.map((item, idx) => (
                <div key={item} className="halden-feature-item">
                  <FeatureIcon index={idx} />
                  <div>
                    <div className="halden-feature-label">{item}</div>
                    <div className="halden-feature-sub">Policy-checked & auditable</div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div
            ref={collageRef}
            className={`halden-features-right halden-reveal${featuresVisible ? ' is-visible' : ''}`}
            style={{ transitionDelay: '210ms' }}
            onPointerMove={handleCollageMove}
            onPointerLeave={handleCollageLeave}
          >
            <img
              src={indianMonumentSky}
              alt="Sunlit Indian sandstone heritage monument beneath cloudy sky"
              loading="lazy"
              decoding="async"
              className="halden-collage-img"
              style={{
                transform: `translate3d(${cardTilt.imgX}px, ${cardTilt.imgY}px, 0)`,
              }}
            />

            <div
              className="halden-chart-glass"
              style={{
                transform: `perspective(700px) translate3d(${cardTilt.cardX}px, ${cardTilt.cardY}px, 0) rotateX(${cardTilt.rx}deg) rotateY(${cardTilt.ry}deg)`,
              }}
            >
              <div className="halden-chart-panel">
                <div
                  className="halden-chart-guide"
                  style={{ bottom: `calc(32px + ${currentTab.dashedHeightPct * 1.35}px)` }}
                >
                  <span className="halden-chart-tag">{currentTab.chartTag}</span>
                </div>

                <div className="halden-chart-bars">
                  {currentTab.bars.map((heightPct, idx) => {
                    const isActive = idx === currentTab.activeDayIndex
                    return (
                      <div key={DAYS[idx]} className="halden-bar-col">
                        <div
                          className={`halden-bar${isActive ? ' is-active' : ''}`}
                          style={{
                            height: `${heightPct}%`,
                            transitionDelay: `${idx * 45}ms`,
                          }}
                        >
                          {isActive && (
                            <>
                              <span className="halden-bar-dot" />
                              <span className="halden-bar-dash" />
                            </>
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>

                <div className="halden-chart-days">
                  {DAYS.map((day, idx) => (
                    <span key={day} className={idx === currentTab.activeDayIndex ? 'is-active' : ''}>
                      {day}
                    </span>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 4. Night Band */}
        <section
          id="night-cta"
          className="halden-night-band"
          style={{ backgroundImage: `url("${HALDEN_ASSETS.skyPlaceholder}")` }}
        >
          <canvas ref={nightCanvasRef} className="halden-canvas" aria-label="Interactive day to night torn sky" />

          <div className="halden-night-overlay">
            <h2 className="halden-night-title halden-serif">
              <span className="halden-line-mask">
                <span className="halden-line-inner">Turn Complaints Into</span>
              </span>
              <span className="halden-line-mask is-second">
                <span className="halden-line-inner">Accountable Action</span>
              </span>
            </h2>

            <div className="halden-night-bottom">
              <p className="halden-night-sub">
                Every intake, policy gate and officer action in one place, so nothing falls through the cracks.
              </p>
              <a href="/login" className="halden-night-cta">
                Open Citizen Portal
              </a>
            </div>
          </div>
        </section>

        {/* 5. Footer */}
        <footer className="halden-footer">
          <span>© 2026 LokSuno — HackFusion 4</span>
          <div className="halden-footer-links">
            <a href="/policies/privacy">Privacy</a>
            <span>·</span>
            <a href="/policies/terms">Terms</a>
            <span>·</span>
            <a href="/track">Track Case</a>
          </div>
        </footer>
      </div>
    </div>
  )
}
