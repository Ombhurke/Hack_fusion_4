'use client'
import { useCallback, useEffect, useReducer } from 'react'

/** Replay only moves an index over events already loaded. It never calls the backend. */
export const REPLAY_SPEEDS = [0.5, 1, 2, 4] as const
export type ReplaySpeed = (typeof REPLAY_SPEEDS)[number]
const STEP_MS = 1500

export interface ReplayState {
  active: boolean
  playing: boolean
  index: number
  speed: ReplaySpeed
}

export type ReplayAction =
  | { type: 'start'; count: number }
  | { type: 'toggle'; count: number }
  | { type: 'step'; by: number; count: number }
  | { type: 'seek'; index: number; count: number }
  | { type: 'speed'; speed: ReplaySpeed }
  | { type: 'exit' }

export const REPLAY_OFF: ReplayState = { active: false, playing: false, index: 0, speed: 1 }

const clamp = (index: number, count: number) => Math.max(0, Math.min(index, count - 1))

export function replayReducer(state: ReplayState, action: ReplayAction): ReplayState {
  if ('count' in action && action.count === 0) return { ...REPLAY_OFF, speed: state.speed }
  switch (action.type) {
    case 'start':
      return { ...state, active: true, playing: true, index: 0 }
    case 'toggle': {
      const atEnd = state.index >= action.count - 1
      return { ...state, active: true, playing: !state.playing, index: !state.playing && atEnd ? 0 : state.index }
    }
    case 'step': {
      const index = clamp(state.index + action.by, action.count)
      // Automatic playback stops at the last event; a manual step always pauses.
      return { ...state, active: true, index, playing: false }
    }
    case 'seek':
      return { ...state, active: true, playing: false, index: clamp(action.index, action.count) }
    case 'speed':
      return { ...state, speed: action.speed }
    case 'exit':
      return { ...REPLAY_OFF, speed: state.speed }
  }
}

function tick(state: ReplayState, count: number): ReplayState {
  if (!state.playing) return state
  const index = clamp(state.index + 1, count)
  return { ...state, index, playing: index < count - 1 }
}

export function useReplay(count: number) {
  const [state, dispatch] = useReducer(
    (s: ReplayState, a: ReplayAction | { type: 'tick'; count: number }) =>
      a.type === 'tick' ? tick(s, a.count) : replayReducer(s, a),
    REPLAY_OFF,
  )
  const { playing, speed } = state
  useEffect(() => {
    if (!playing) return
    const timer = window.setInterval(() => dispatch({ type: 'tick', count }), STEP_MS / speed)
    return () => window.clearInterval(timer)
  }, [playing, speed, count])

  return {
    ...state,
    start: useCallback(() => dispatch({ type: 'start', count }), [count]),
    toggle: useCallback(() => dispatch({ type: 'toggle', count }), [count]),
    step: useCallback((by: number) => dispatch({ type: 'step', by, count }), [count]),
    seek: useCallback((index: number) => dispatch({ type: 'seek', index, count }), [count]),
    setSpeed: useCallback((value: ReplaySpeed) => dispatch({ type: 'speed', speed: value }), []),
    exit: useCallback(() => dispatch({ type: 'exit' }), []),
  }
}
