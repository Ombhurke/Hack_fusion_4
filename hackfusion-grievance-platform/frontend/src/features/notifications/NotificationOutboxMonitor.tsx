import React, { useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { OutboxDispatchResponse, OutboxListResponse } from './types'

interface NotificationOutboxMonitorProps {
  initialOutbox: OutboxListResponse | null
  onClose?: () => void
}

export const NotificationOutboxMonitor: React.FC<NotificationOutboxMonitorProps> = ({
  initialOutbox,
  onClose,
}) => {
  const { t } = useLocale()
  const [dispatchResult, setDispatchResult] = useState<OutboxDispatchResponse | null>(null)
  const [isDispatching, setIsDispatching] = useState(false)

  const handleRunDispatch = async () => {
    setIsDispatching(true)
    try {
      const { triggerOutboxDispatch } = await import('./api')
      const res = await triggerOutboxDispatch()
      setDispatchResult(res)
    } catch {
      setDispatchResult({
        dispatched_count: 0,
        failed_count: 0,
        suppressed_count: 0,
        storage_mode: 'migration_pending',
      })
    } finally {
      setIsDispatching(false)
    }
  }

  if (!initialOutbox) {
    return (
      <div className="p-4 bg-gray-50 dark:bg-gray-800 rounded-lg text-sm text-gray-500">
        {t('notifications.noOutbox')}
      </div>
    )
  }

  return (
    <div
      data-testid="notification-outbox-monitor"
      className="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800 rounded-lg p-5 shadow-sm space-y-4 max-w-2xl"
    >
      <div className="flex items-center justify-between border-b pb-3 border-gray-100 dark:border-gray-800">
        <div>
          <h3 className="font-semibold text-gray-900 dark:text-gray-100">
            {t('notifications.outboxTitle')}
          </h3>
          <p className="text-xs text-gray-500">{t('notifications.outboxSubtitle')}</p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={isDispatching}
            onClick={handleRunDispatch}
            className="px-3 py-1 bg-[var(--ls-brand-800)] hover:bg-[var(--ls-brand-800)] text-white rounded-lg text-xs font-medium disabled:opacity-50"
          >
            {isDispatching ? '…' : t('notifications.dispatchButton')}
          </button>
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="text-xs px-2.5 py-1 text-gray-500 hover:text-gray-700 dark:text-gray-400"
            >
              {t('common.close')}
            </button>
          )}
        </div>
      </div>

      {dispatchResult && (
        <div className="p-3 bg-[var(--ls-brand-100)] dark:bg-blue-950 rounded-lg border border-[var(--ls-brand-800)]/30 dark:border-blue-900 text-xs text-[var(--ls-brand-900)] dark:text-blue-100 flex items-center justify-between">
          <span>
            {t('notifications.dispatchSummary')}: {dispatchResult.dispatched_count} sent,{' '}
            {dispatchResult.failed_count} retrying, {dispatchResult.suppressed_count} suppressed.
          </span>
          <span className="font-mono text-[10px] uppercase font-bold text-blue-500">
            {dispatchResult.storage_mode}
          </span>
        </div>
      )}

      {/* Outbox Items Table */}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs border border-gray-100 dark:border-gray-800 rounded-lg overflow-hidden">
          <thead className="bg-gray-50 dark:bg-gray-800 text-gray-500 font-medium">
            <tr>
              <th className="p-2.5">Recipient</th>
              <th className="p-2.5">Subject</th>
              <th className="p-2.5">Status</th>
              <th className="p-2.5">Retries</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
            {initialOutbox.items.map((item) => (
              <tr key={item.id} className="hover:bg-gray-50/50 dark:hover:bg-gray-800/50">
                <td className="p-2.5 font-mono text-[11px] text-gray-700 dark:text-gray-300">
                  {item.recipient_email}
                </td>
                <td className="p-2.5 font-medium text-gray-800 dark:text-gray-200 truncate max-w-xs">
                  {item.subject}
                </td>
                <td className="p-2.5">
                  <span
                    className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                      item.status === 'SENT'
                        ? 'bg-emerald-50 text-[var(--ls-brand-800)] dark:bg-emerald-950 dark:text-emerald-300'
                        : item.status === 'PENDING'
                          ? 'bg-[var(--ls-brand-100)] text-[var(--ls-brand-800)] dark:bg-blue-950 dark:text-blue-300'
                          : item.status === 'SUPPRESSED'
                            ? 'bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400'
                            : 'bg-red-50 text-red-700 dark:bg-red-950 dark:text-red-300'
                    }`}
                  >
                    {item.status}
                  </span>
                </td>
                <td className="p-2.5 text-gray-500 text-[11px] font-mono">
                  {item.retry_count}/{item.max_retries}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
