import React, { useEffect, useState } from 'react'
import { LanguageSelector } from '../../components/LanguageSelector'
import { Button, InlineNotice } from '../../components/ui'
import { getCurrentAccessToken, getCurrentCitizenSession, subscribeCitizenAuthState } from '../../services/authService'
import { CitizenLoginPage } from '../public/AuthPages'

// Fixed by "key" in extension/manifest.json. A store release gets its own ID, set in the environment.
const EXTENSION_ID = (import.meta.env.VITE_EXTENSION_ID as string | undefined)?.trim() || 'pndlgcedhndpojencbbliielgkiemilo'

type Reply = { ok?: boolean; error?: string } | undefined
type Runtime = { lastError?: unknown; sendMessage(id: string, message: unknown, reply: (r: Reply) => void): void }

function send(token: string): Promise<Reply | null> {
  const runtime = (window as { chrome?: { runtime?: Runtime } }).chrome?.runtime
  if (!runtime?.sendMessage) return Promise.resolve(null)
  return new Promise((resolve) => {
    try {
      runtime.sendMessage(EXTENSION_ID, { type: 'LOKSUNO_CONNECT', access_token: token }, (reply) => resolve(runtime.lastError ? null : reply))
    } catch {
      resolve(null)
    }
  })
}

const PROBLEMS: Record<string, string> = {
  not_requested: 'Start from the extension: open its panel, choose Connect account, then return here.',
  expired: 'Your sign-in has ended. Sign in again, then connect.',
}

/** Gives the extension the current short-lived access token, and only on a click. */
export const ExtensionConnectPage: React.FC = () => {
  const [signedIn, setSignedIn] = useState<boolean | null>(null)
  const [state, setState] = useState<'idle' | 'busy' | 'done'>('idle')
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    let active = true
    void getCurrentCitizenSession().then((s) => { if (active) setSignedIn(Boolean(s?.isAuthenticated)) })
    const unsubscribe = subscribeCitizenAuthState((s) => { if (active) setSignedIn(Boolean(s?.isAuthenticated)) })
    return () => { active = false; unsubscribe() }
  }, [])
  const connect = async () => {
    setState('busy')
    setProblem(null)
    const token = await getCurrentAccessToken()
    const reply = token ? await send(token) : { error: 'expired' }
    if (reply?.ok) return setState('done')
    setState('idle')
    setProblem(reply === null
      ? 'The LokSuno extension did not answer. Check that it is installed and turned on in this browser.'
      : PROBLEMS[reply?.error ?? ''] ?? 'The extension refused the connection. Try again from its panel.')
  }
  if (signedIn === null) return <p role="status" className="p-6 text-sm text-[var(--ls-muted)]">Checking your sign-in…</p>
  if (!signedIn) return <CitizenLoginPage returnTo="/extension/connect" />
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] p-4">
      <div className="fixed right-4 top-4 z-20">
        <LanguageSelector compact />
      </div>
      <section className="w-full max-w-md space-y-4 rounded-[var(--ls-radius-dialog)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6">
        <h1 className="text-xl font-semibold text-[var(--ls-ink)]">Connect the LokSuno extension</h1>
        {state === 'done' ? (
          <InlineNotice tone="success" description="Connected. You can close this tab and return to the extension panel." />
        ) : (
          <>
            <p className="text-sm text-[var(--ls-ink-secondary)]">
              The extension can then send documents you choose to LokSuno, as you. The connection ends within about an hour or when you close the browser. Your password is not shared.
            </p>
            {problem ? <InlineNotice tone="warning" description={problem} /> : null}
            <Button variant="primary" fullWidth loading={state === 'busy'} onClick={() => void connect()}>Connect</Button>
          </>
        )}
      </section>
    </main>
  )
}
