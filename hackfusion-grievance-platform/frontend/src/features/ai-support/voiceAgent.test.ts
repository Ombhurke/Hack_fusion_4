import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createHandsFreeVoiceAgent } from './voiceAgent'

interface MockAudioEnv {
  processorCallback: ((ev: { inputBuffer: { getChannelData: (ch: number) => Float32Array } }) => void) | null
  biquads: Array<{ type: string; frequency: { value: number } }>
  trackStop: ReturnType<typeof vi.fn>
  closeCtx: ReturnType<typeof vi.fn>
  disconnectProcessor: ReturnType<typeof vi.fn>
  disconnectGain: ReturnType<typeof vi.fn>
  getUserMedia: ReturnType<typeof vi.fn>
  advanceMs: (ms: number) => void
  pushRms: (rms: number, frames?: number, frameStepMs?: number) => void
}

function installMockAudioEnv(): MockAudioEnv {
  let nowMs = 1000
  vi.spyOn(performance, 'now').mockImplementation(() => nowMs)

  const env: MockAudioEnv = {
    processorCallback: null,
    biquads: [],
    trackStop: vi.fn(),
    closeCtx: vi.fn().mockResolvedValue(undefined),
    disconnectProcessor: vi.fn(),
    disconnectGain: vi.fn(),
    getUserMedia: vi.fn(),
    advanceMs: (ms: number) => {
      nowMs += ms
    },
    pushRms: (rms: number, frames = 1, frameStepMs = 42.6) => {
      for (let f = 0; f < frames; f += 1) {
        const samples = new Float32Array(2048).fill(rms)
        env.processorCallback?.({
          inputBuffer: {
            getChannelData: () => samples,
          },
        })
        nowMs += frameStepMs
      }
    },
  }

  const fakeStream = {
    getTracks: () => [{ stop: env.trackStop }],
  } as unknown as MediaStream

  env.getUserMedia.mockResolvedValue(fakeStream)

  Object.defineProperty(globalThis.navigator, 'mediaDevices', {
    configurable: true,
    value: {
      getUserMedia: env.getUserMedia,
    },
  })

  class MockAudioContext {
    sampleRate = 48000
    destination = {}

    createMediaStreamSource() {
      return { connect: vi.fn() }
    }

    createBiquadFilter() {
      const node = {
        type: '',
        frequency: { value: 0 },
        connect: vi.fn(),
      }
      env.biquads.push(node)
      return node
    }

    createScriptProcessor() {
      const node = {
        connect: vi.fn(),
        disconnect: env.disconnectProcessor,
        set onaudioprocess(
          fn: ((ev: { inputBuffer: { getChannelData: (ch: number) => Float32Array } }) => void) | null,
        ) {
          env.processorCallback = fn
        },
        get onaudioprocess() {
          return env.processorCallback
        },
      }
      return node
    }

    createGain() {
      return {
        gain: { value: 1 },
        connect: vi.fn(),
        disconnect: env.disconnectGain,
      }
    }

    close = env.closeCtx
  }

  Object.defineProperty(globalThis.window, 'AudioContext', {
    configurable: true,
    value: MockAudioContext,
  })

  return env
}

const flushMicrotasks = () => new Promise<void>((resolve) => setTimeout(resolve, 0))

describe('createHandsFreeVoiceAgent', () => {
  let env: MockAudioEnv

  beforeEach(() => {
    env = installMockAudioEnv()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('configures hardware DSP and 180-3800 Hz vocal bandpass filter', async () => {
    const handle = await createHandsFreeVoiceAgent({ onUserUtterance: vi.fn() })
    expect(env.getUserMedia).toHaveBeenCalledWith({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1,
      },
      video: false,
    })
    const highPass = env.biquads.find((b) => b.type === 'highpass')
    const lowPass = env.biquads.find((b) => b.type === 'lowpass')
    expect(highPass?.frequency.value).toBe(180)
    expect(lowPass?.frequency.value).toBe(3800)
    await handle.destroy()
  })

  it('rejects ambient noise and micro-bursts without uploading', async () => {
    const onUserUtterance = vi.fn()
    const handle = await createHandsFreeVoiceAgent({ onUserUtterance })

    // Calibrate quiet floor
    env.pushRms(0.005, 10)
    // Impulse long enough to trigger speech start (> 220ms) but too short for valid utterance (< 480ms)
    env.pushRms(0.08, 7)
    env.pushRms(0.002, 26)

    expect(onUserUtterance).not.toHaveBeenCalled()
    expect(handle.getMetrics().rejectedNoiseCount).toBeGreaterThanOrEqual(1)
    expect(handle.getMetrics().uploadedBytes).toBe(0)
    await handle.destroy()
  })

  it('supports 3 sequential spoken turns and prevents duplicate concurrent upload', async () => {
    const resolvers: Array<() => void> = []
    const onUserUtterance = vi.fn<(wavBlob: Blob) => Promise<void>>(
      () =>
        new Promise<void>((resolve) => {
          resolvers.push(resolve)
        }),
    )
    const onUserSpeechStart = vi.fn()
    const handle = await createHandsFreeVoiceAgent({ onUserUtterance, onUserSpeechStart })

    env.pushRms(0.005, 10)

    // Turn 1: sustained speech (> 600ms) + trailing silence (>= 900ms)
    env.pushRms(0.12, 18)
    env.pushRms(0.002, 24)
    expect(onUserUtterance).toHaveBeenCalledTimes(1)
    expect(onUserSpeechStart).toHaveBeenCalledTimes(1)
    const firstBlob = onUserUtterance.mock.calls[0]?.[0]
    expect(firstBlob?.type).toBe('audio/wav')

    // While turn 1 upload is still in flight, a second burst must NOT trigger a duplicate upload
    env.pushRms(0.12, 18)
    env.pushRms(0.002, 24)
    expect(onUserUtterance).toHaveBeenCalledTimes(1)

    resolvers.shift()?.()
    await flushMicrotasks()

    // Turn 2
    env.pushRms(0.12, 18)
    env.pushRms(0.002, 24)
    expect(onUserUtterance).toHaveBeenCalledTimes(2)
    resolvers.shift()?.()
    await flushMicrotasks()

    // Turn 3
    env.pushRms(0.12, 18)
    env.pushRms(0.002, 24)
    expect(onUserUtterance).toHaveBeenCalledTimes(3)
    resolvers.shift()?.()
    await flushMicrotasks()

    const metrics = handle.getMetrics()
    expect(metrics.utteranceCount).toBe(3)
    expect(metrics.uploadedBytes).toBeGreaterThan(0)
    expect(metrics.lastUtteranceDurationMs).toBeGreaterThanOrEqual(480)
    await handle.destroy()
  })

  it('pause drops active buffers and resume restores listening; destroy releases mic', async () => {
    const onUserUtterance = vi.fn()
    const onStatusChange = vi.fn()
    const handle = await createHandsFreeVoiceAgent({ onUserUtterance, onStatusChange })

    env.pushRms(0.005, 10)
    env.pushRms(0.12, 10)
    await handle.pause()
    // Frames arriving while paused must never trigger upload
    env.pushRms(0.12, 18)
    env.pushRms(0.002, 24)
    expect(onUserUtterance).not.toHaveBeenCalled()

    await handle.resume()
    expect(onStatusChange).toHaveBeenLastCalledWith('listening')
    env.pushRms(0.12, 18)
    env.pushRms(0.002, 24)
    expect(onUserUtterance).toHaveBeenCalledTimes(1)

    await handle.destroy()
    expect(env.trackStop).toHaveBeenCalledTimes(1)
    expect(env.disconnectProcessor).toHaveBeenCalledTimes(1)
    expect(env.disconnectGain).toHaveBeenCalledTimes(1)
    expect(env.closeCtx).toHaveBeenCalledTimes(1)

    // After destroy (e.g. route navigation), frames are ignored
    env.pushRms(0.12, 18)
    env.pushRms(0.002, 24)
    expect(onUserUtterance).toHaveBeenCalledTimes(1)
  })

  it('finalizes promptly after ~650ms silence even with isolated single-frame noise spikes', async () => {
    const onUserUtterance = vi.fn()
    const handle = await createHandsFreeVoiceAgent({ onUserUtterance })

    env.pushRms(0.005, 10)
    // Spoken utterance (~760ms)
    env.pushRms(0.12, 18)
    // Trailing silence interrupted by isolated single-frame clicks/bumps
    env.pushRms(0.002, 5)
    env.pushRms(0.09, 1)
    env.pushRms(0.002, 5)
    env.pushRms(0.09, 1)
    env.pushRms(0.002, 5) // Total elapsed since last real voiced frame > 650ms

    expect(onUserUtterance).toHaveBeenCalledTimes(1)
    await handle.destroy()
  })

  it('propagates microphone permission denial cleanly', async () => {
    const denied = Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' })
    env.getUserMedia.mockRejectedValueOnce(denied)
    await expect(createHandsFreeVoiceAgent({ onUserUtterance: vi.fn() })).rejects.toMatchObject({
      name: 'NotAllowedError',
    })
  })
})
