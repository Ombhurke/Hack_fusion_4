type Hints = Navigator & { deviceMemory?: number; connection?: { saveData?: boolean } }

/** The 3D city runs only where it can run well. Everyone else gets still pictures of the same scenes. */
export function canRunCity(): boolean {
  if (typeof window === 'undefined' || typeof window.WebGL2RenderingContext === 'undefined') return false
  const { deviceMemory = 8, hardwareConcurrency = 8, connection } = navigator as Hints
  return !connection?.saveData && deviceMemory >= 4 && hardwareConcurrency >= 4
}
