import { fireEvent, render, screen } from '@testing-library/react'
import React from 'react'
import { describe, expect, it, vi } from 'vitest'
import { SupportMessageBubbleList } from './SupportMessageBubbleList'
import { INITIAL_DRAFT_FLOW } from './supportCompanionTypes'
import { attemptAssistantAudioPlay, describeVoiceStatusText } from './voicePlayback'

describe('attemptAssistantAudioPlay', () => {
  it('resolves to playing and invokes onStarted when browser permits playback', async () => {
    const onStarted = vi.fn()
    const onAutoplayBlocked = vi.fn()
    const onPlaybackError = vi.fn()
    const res = await attemptAssistantAudioPlay({
      element: { play: vi.fn().mockResolvedValue(undefined) },
      onStarted,
      onAutoplayBlocked,
      onPlaybackError,
    })
    expect(res).toBe('playing')
    expect(onStarted).toHaveBeenCalledTimes(1)
    expect(onAutoplayBlocked).not.toHaveBeenCalled()
    expect(onPlaybackError).not.toHaveBeenCalled()
  })

  it('surfaces NotAllowedError autoplay blocking instead of silently swallowing it', async () => {
    const onStarted = vi.fn()
    const onAutoplayBlocked = vi.fn()
    const onPlaybackError = vi.fn()
    const blockedErr = Object.assign(new Error('Autoplay prevented'), { name: 'NotAllowedError' })
    const res = await attemptAssistantAudioPlay({
      element: { play: vi.fn().mockRejectedValue(blockedErr) },
      onStarted,
      onAutoplayBlocked,
      onPlaybackError,
    })
    expect(res).toBe('autoplay_blocked')
    expect(onAutoplayBlocked).toHaveBeenCalledWith(blockedErr)
    expect(onStarted).not.toHaveBeenCalled()
    expect(onPlaybackError).not.toHaveBeenCalled()
  })

  it('routes non-autoplay decode errors to onPlaybackError for speechSynthesis fallback', async () => {
    const onStarted = vi.fn()
    const onAutoplayBlocked = vi.fn()
    const onPlaybackError = vi.fn()
    const decodeErr = Object.assign(new Error('Unsupported media'), { name: 'NotSupportedError' })
    const res = await attemptAssistantAudioPlay({
      element: { play: vi.fn().mockRejectedValue(decodeErr) },
      onStarted,
      onAutoplayBlocked,
      onPlaybackError,
    })
    expect(res).toBe('error')
    expect(onPlaybackError).toHaveBeenCalledWith(decodeErr)
    expect(onAutoplayBlocked).not.toHaveBeenCalled()
    expect(onStarted).not.toHaveBeenCalled()
  })
})

describe('describeVoiceStatusText', () => {
  it('never pretends a paused mic is listening while assistant is speaking', () => {
    const text = describeVoiceStatusText({
      voiceStatus: 'listening',
      assistantSpeaking: true,
      autoplayBlocked: false,
    })
    expect(text).toContain('mic paused')
    expect(text).not.toContain('listening for human voice')
  })

  it('surfaces explicit enable-playback instruction when autoplay is blocked', () => {
    const text = describeVoiceStatusText({
      voiceStatus: 'listening',
      assistantSpeaking: false,
      autoplayBlocked: true,
    })
    expect(text).toContain('Enable voice playback')
  })
})

describe('SupportMessageBubbleList voice playback controls', () => {
  function renderList(overrides: Partial<React.ComponentProps<typeof SupportMessageBubbleList>> = {}) {
    const audioRef = React.createRef<HTMLAudioElement>()
    const fileRef = React.createRef<HTMLInputElement>()
    return render(
      <SupportMessageBubbleList
        messages={[{ id: 'm1', role: 'assistant', content: 'Please confirm your locality.' }]}
        draftFlow={INITIAL_DRAFT_FLOW}
        setDraftFlow={vi.fn()}
        draftFileInputRef={fileRef}
        loading={false}
        audioUrl="data:audio/mpeg;base64,AAAA"
        audioPlayerRef={audioRef}
        voiceStatus="listening"
        onNavigateSafe={vi.fn()}
        onTriggerDraftWorkflow={vi.fn()}
        onSelectTaluka={vi.fn()}
        onRetryLocationForAddress={vi.fn().mockResolvedValue(undefined)}
        onPhotoChoice={vi.fn().mockResolvedValue(undefined)}
        onDraftPhotoSelected={vi.fn()}
        onFinalizeAndFillRaiseGrievance={vi.fn().mockResolvedValue(undefined)}
        onSendMessage={vi.fn().mockResolvedValue(undefined)}
        {...overrides}
      />,
    )
  }

  it('renders explicit Enable voice playback unlock button when autoplay is blocked', () => {
    const onEnable = vi.fn()
    renderList({ autoplayBlocked: true, onEnableAudioPlayback: onEnable })
    const btn = screen.getByRole('button', { name: 'Enable voice playback' })
    fireEvent.click(btn)
    expect(onEnable).toHaveBeenCalledTimes(1)
  })

  it('renders truthful speaking status and Stop speaking interrupt button', () => {
    const onInterrupt = vi.fn()
    renderList({ assistantSpeaking: true, onInterruptSpeech: onInterrupt })
    expect(screen.getByText(/mic paused to avoid echo/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Stop speaking' }))
    expect(onInterrupt).toHaveBeenCalledTimes(1)
  })

  it('renders default Pause button when auto-speak is on and toggles to Play when paused', () => {
    const onToggle = vi.fn()
    const { rerender } = renderList({
      autoSpeakEnabled: true,
      onToggleAutoSpeak: onToggle,
    })
    const pauseBtn = screen.getByRole('button', { name: /Pause/i })
    expect(pauseBtn).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(pauseBtn)
    expect(onToggle).toHaveBeenCalledTimes(1)

    rerender(
      <SupportMessageBubbleList
        messages={[{ id: 'm1', role: 'assistant', content: 'Please confirm your locality.' }]}
        draftFlow={INITIAL_DRAFT_FLOW}
        setDraftFlow={vi.fn()}
        draftFileInputRef={React.createRef<HTMLInputElement>()}
        loading={false}
        audioUrl="data:audio/mpeg;base64,AAAA"
        audioPlayerRef={React.createRef<HTMLAudioElement>()}
        voiceStatus="listening"
        autoSpeakEnabled={false}
        onToggleAutoSpeak={onToggle}
        onNavigateSafe={vi.fn()}
        onTriggerDraftWorkflow={vi.fn()}
        onSelectTaluka={vi.fn()}
        onRetryLocationForAddress={vi.fn().mockResolvedValue(undefined)}
        onPhotoChoice={vi.fn().mockResolvedValue(undefined)}
        onDraftPhotoSelected={vi.fn()}
        onFinalizeAndFillRaiseGrievance={vi.fn().mockResolvedValue(undefined)}
        onSendMessage={vi.fn().mockResolvedValue(undefined)}
      />,
    )
    const playBtn = screen.getByRole('button', { name: /Play/i })
    expect(playBtn).toHaveAttribute('aria-pressed', 'false')
  })

  it('forwards audio element error event to onAudioError handler', () => {
    const onAudioError = vi.fn()
    const { container } = renderList({ onAudioError })
    const audio = container.querySelector('audio')
    expect(audio).not.toBeNull()
    fireEvent.error(audio!)
    expect(onAudioError).toHaveBeenCalledTimes(1)
  })
})
