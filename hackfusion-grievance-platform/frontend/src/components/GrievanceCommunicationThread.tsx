import React, { useCallback, useEffect, useId, useState } from 'react'
import { useLocale } from '../i18n/localeContextState'
import {
  fetchGrievanceMessages,
  LokSunoApiError,
  markCitizenMessageRead,
  postCitizenGrievanceMessage,
} from '../services/loksunoApi'
import type {
  CitizenMessageKind,
  ConversationPageResponse,
  GrievanceMessageItem,
  MessageSenderType,
} from '../types/citizen'

const MAX_MESSAGE_LENGTH = 2000
const PAGE_SIZE = 20

export interface GrievanceCommunicationThreadProps {
  grievanceRefOrId: string
  departmentName: string
  initialPage?: ConversationPageResponse | null
}

function senderBadgeClasses(senderType: MessageSenderType): string {
  if (senderType === 'DEPARTMENT_OFFICER') {
    return 'border-blue-200 bg-blue-50 text-blue-900'
  }
  if (senderType === 'SYSTEM') {
    return 'border-slate-300 bg-slate-100 text-slate-800'
  }
  return 'border-emerald-200 bg-emerald-50 text-emerald-900'
}

function itemContainerClasses(senderType: MessageSenderType): string {
  if (senderType === 'CITIZEN') {
    return 'border-emerald-200 bg-emerald-50/40'
  }
  if (senderType === 'DEPARTMENT_OFFICER') {
    return 'border-blue-200 bg-blue-50/40'
  }
  return 'border-slate-200 bg-slate-50'
}

export const GrievanceCommunicationThread: React.FC<GrievanceCommunicationThreadProps> = ({
  grievanceRefOrId,
  departmentName,
  initialPage = null,
}) => {
  const { t, formatDateTime } = useLocale()
  const composerId = useId()
  const kindSelectId = useId()

  const [messages, setMessages] = useState<GrievanceMessageItem[]>(() => initialPage?.items ?? [])
  const [totalCount, setTotalCount] = useState<number>(() => initialPage?.total_count ?? 0)
  const [unreadCount, setUnreadCount] = useState<number>(
    () => initialPage?.unread_for_citizen_count ?? 0,
  )
  const [hasMore, setHasMore] = useState<boolean>(() => initialPage?.has_more ?? false)
  const [isLoading, setIsLoading] = useState<boolean>(() => initialPage === null)
  const [isLoadingMore, setIsLoadingMore] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  const [messageBody, setMessageBody] = useState<string>('')
  const [messageKind, setMessageKind] = useState<CitizenMessageKind>('REPLY')
  const [isSending, setIsSending] = useState<boolean>(false)
  const [composerError, setComposerError] = useState<string | null>(null)
  const [markingMessageId, setMarkingMessageId] = useState<string | null>(null)

  const loadPage = useCallback(
    async (offset: number, append: boolean) => {
      if (append) {
        setIsLoadingMore(true)
      } else {
        setIsLoading(true)
      }
      setLoadError(null)

      try {
        const page = await fetchGrievanceMessages(grievanceRefOrId, {
          limit: PAGE_SIZE,
          offset,
        })
        setTotalCount(page.total_count)
        setUnreadCount(page.unread_for_citizen_count)
        setHasMore(page.has_more)
        setMessages((prev) => {
          if (!append) return page.items
          const existingIds = new Set(prev.map((m) => m.id))
          const next = page.items.filter((m) => !existingIds.has(m.id))
          return [...prev, ...next]
        })
      } catch (err) {
        if (err instanceof LokSunoApiError && err.message) {
          setLoadError(err.message)
        } else {
          setLoadError(t('communication.loadError'))
        }
      } finally {
        setIsLoading(false)
        setIsLoadingMore(false)
      }
    },
    [grievanceRefOrId, t],
  )

  useEffect(() => {
    if (initialPage) {
      return
    }
    const timer = window.setTimeout(() => {
      void loadPage(0, false)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [grievanceRefOrId, initialPage, loadPage])

  const resolveSenderName = (item: GrievanceMessageItem): string => {
    if (item.sender_type === 'CITIZEN') {
      return t('communication.senderCitizen')
    }
    if (item.sender_type === 'SYSTEM') {
      return t('communication.senderSystem')
    }
    return item.sender_label || departmentName || t('communication.senderDepartment')
  }

  const resolveKindLabel = (kind: GrievanceMessageItem['message_kind']): string => {
    return t(`communication.kind.${kind}`)
  }

  const handleMarkRead = async (messageId: string) => {
    setMarkingMessageId(messageId)
    try {
      const updated = await markCitizenMessageRead(grievanceRefOrId, messageId)
      setMessages((prev) =>
        prev.map((item) =>
          item.id === messageId
            ? { ...item, read_by_citizen_at: updated.read_by_citizen_at }
            : item,
        ),
      )
      setUnreadCount((prev) => Math.max(0, prev - 1))
    } catch {
      setLoadError(t('communication.loadError'))
    } finally {
      setMarkingMessageId(null)
    }
  }

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const trimmed = messageBody.trim()
    if (!trimmed) {
      setComposerError(t('communication.emptyValidationError'))
      return
    }
    if (trimmed.length > MAX_MESSAGE_LENGTH) {
      setComposerError(
        t('communication.maxLengthValidationError', { max: MAX_MESSAGE_LENGTH }),
      )
      return
    }

    setComposerError(null)
    setIsSending(true)
    try {
      const created = await postCitizenGrievanceMessage(grievanceRefOrId, {
        message_body: trimmed,
        message_kind: messageKind,
      })
      setMessages((prev) => [...prev, created])
      setTotalCount((prev) => prev + 1)
      setMessageBody('')
      setMessageKind('REPLY')
    } catch (err) {
      if (err instanceof LokSunoApiError && err.message) {
        setComposerError(err.message)
      } else {
        setComposerError(t('communication.sendError'))
      }
    } finally {
      setIsSending(false)
    }
  }

  const remainingCount = Math.max(0, totalCount - messages.length)
  const trimmedLength = messageBody.trim().length

  return (
    <section
      aria-labelledby={`${composerId}-heading`}
      className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
        <div>
          <h2 id={`${composerId}-heading`} className="text-sm font-semibold text-slate-900">
            {t('communication.heading')}
          </h2>
          <p className="mt-1 text-xs text-slate-600">
            {t('communication.subheading', { department: departmentName })}
          </p>
        </div>
        {unreadCount > 0 ? (
          <span className="inline-flex items-center rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-xs font-medium text-blue-900">
            {t('communication.unreadBadge', { count: unreadCount })}
          </span>
        ) : null}
      </div>

      {isLoading ? (
        <div
          role="status"
          aria-live="polite"
          className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs text-slate-600"
        >
          {t('communication.loading')}
        </div>
      ) : null}

      {loadError ? (
        <div
          role="alert"
          className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 p-4 text-xs text-red-900"
        >
          <span>{loadError}</span>
          <button
            type="button"
            onClick={() => void loadPage(0, false)}
            className="rounded-md border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-900"
          >
            {t('common.retry')}
          </button>
        </div>
      ) : null}

      {!isLoading && !loadError && messages.length === 0 ? (
        <div className="mt-4 rounded-lg border border-dashed border-slate-300 bg-slate-50/70 p-4">
          <p className="text-sm font-medium text-slate-800">{t('communication.emptyTitle')}</p>
          <p className="mt-1 text-xs text-slate-600">{t('communication.emptyBody')}</p>
        </div>
      ) : null}

      {messages.length > 0 ? (
        <ol aria-label={t('communication.threadAriaLabel')} className="mt-4 space-y-3">
          {messages.map((item) => {
            const canMarkRead =
              item.sender_type !== 'CITIZEN' && item.read_by_citizen_at === null
            return (
              <li
                key={item.id}
                className={`rounded-lg border p-4 ${itemContainerClasses(item.sender_type)}`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      translate={item.sender_type === 'DEPARTMENT_OFFICER' ? 'no' : undefined}
                      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${senderBadgeClasses(item.sender_type)} ${item.sender_type === 'DEPARTMENT_OFFICER' ? 'notranslate' : ''}`}
                    >
                      {resolveSenderName(item)}
                    </span>
                    <span className="rounded bg-white/80 px-2 py-0.5 text-[11px] font-medium text-slate-700 ring-1 ring-slate-200">
                      {resolveKindLabel(item.message_kind)}
                    </span>
                  </div>
                  <time
                    dateTime={item.created_at}
                    className="font-mono text-xs text-slate-500"
                  >
                    {formatDateTime(item.created_at)}
                  </time>
                </div>

                <p
                  translate="no"
                  className="notranslate mt-2 whitespace-pre-wrap text-sm leading-relaxed text-slate-900"
                >
                  {item.message_body}
                </p>

                {item.read_by_citizen_at ? (
                  <p className="mt-2 text-[11px] text-slate-500">
                    {t('communication.readAt', {
                      date: formatDateTime(item.read_by_citizen_at),
                    })}
                  </p>
                ) : null}

                {canMarkRead ? (
                  <div className="mt-2">
                    <button
                      type="button"
                      disabled={markingMessageId === item.id}
                      onClick={() => void handleMarkRead(item.id)}
                      className="rounded border border-blue-300 bg-white px-2.5 py-1 text-xs font-medium text-blue-900 hover:bg-blue-50 disabled:opacity-60"
                    >
                      {markingMessageId === item.id
                        ? t('communication.markingRead')
                        : t('communication.markRead')}
                    </button>
                  </div>
                ) : null}
              </li>
            )
          })}
        </ol>
      ) : null}

      {hasMore && remainingCount > 0 ? (
        <div className="mt-4">
          <button
            type="button"
            disabled={isLoadingMore}
            onClick={() => void loadPage(messages.length, true)}
            className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-60"
          >
            {isLoadingMore
              ? t('communication.loadingMore')
              : t('communication.loadMore', { count: remainingCount })}
          </button>
        </div>
      ) : null}

      <form onSubmit={(e) => void handleSubmit(e)} className="mt-6 space-y-3 border-t border-slate-100 pt-5" noValidate>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label htmlFor={composerId} className="text-xs font-semibold text-slate-800">
            {t('communication.replyLabel')}
          </label>
          <div className="flex items-center gap-2">
            <label htmlFor={kindSelectId} className="text-xs text-slate-600">
              {t('communication.messageKindLabel')}
            </label>
            <select
              id={kindSelectId}
              value={messageKind}
              onChange={(e) => setMessageKind(e.target.value as CitizenMessageKind)}
              className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-900"
            >
              <option value="REPLY">{t('communication.kind.REPLY')}</option>
              <option value="CLARIFICATION">{t('communication.kind.CLARIFICATION')}</option>
            </select>
          </div>
        </div>

        <textarea
          id={composerId}
          rows={3}
          value={messageBody}
          onChange={(e) => {
            setMessageBody(e.target.value)
            if (composerError) setComposerError(null)
          }}
          placeholder={t('communication.replyPlaceholder')}
          aria-invalid={composerError ? 'true' : 'false'}
          className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-blue-700 focus:outline-none"
        />

        {composerError ? (
          <p role="alert" className="text-xs font-medium text-red-900">
            {composerError}
          </p>
        ) : null}

        <div className="flex flex-wrap items-center justify-between gap-3">
          <span
            className={`font-mono text-xs ${
              trimmedLength > MAX_MESSAGE_LENGTH ? 'font-semibold text-red-900' : 'text-slate-500'
            }`}
          >
            {t('communication.charCount', {
              count: trimmedLength,
              max: MAX_MESSAGE_LENGTH,
            })}
          </span>
          <button
            type="submit"
            disabled={isSending}
            aria-busy={isSending ? 'true' : 'false'}
            className="rounded-md bg-blue-700 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-800 disabled:opacity-60"
          >
            {isSending ? t('communication.sendingButton') : t('communication.sendButton')}
          </button>
        </div>
      </form>
    </section>
  )
}
