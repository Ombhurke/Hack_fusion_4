import React, { useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { BoundingBox, EvidenceRedactionResponse, RedactionStyle } from './types'

interface RedactionEditorProps {
  attachmentId: string
  imageBase64: string
  onRedacted?: (res: EvidenceRedactionResponse) => void
  onClose?: () => void
}

export const RedactionEditor: React.FC<RedactionEditorProps> = ({
  attachmentId,
  imageBase64,
  onRedacted,
  onClose,
}) => {
  const { t } = useLocale()
  const [style, setStyle] = useState<RedactionStyle>('SOLID_BLACK')
  const [reason, setReason] = useState('')
  const [boxes, setBoxes] = useState<BoundingBox[]>([
    { x: 50, y: 50, width: 120, height: 80 },
  ])
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [redactedResult, setRedactedResult] = useState<EvidenceRedactionResponse | null>(null)

  const handleAddBox = () => {
    setBoxes((prev) => [...prev, { x: 80, y: 80, width: 100, height: 60 }])
  }

  const handleRemoveBox = (idx: number) => {
    setBoxes((prev) => prev.filter((_, i) => i !== idx))
  }

  const handleUpdateBox = (idx: number, field: keyof BoundingBox, val: number) => {
    setBoxes((prev) =>
      prev.map((b, i) => (i === idx ? { ...b, [field]: Math.max(0, val) } : b))
    )
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!reason.trim() || reason.trim().length < 3) {
      setErrorMsg(t('redaction.reasonRequired'))
      return
    }
    if (boxes.length === 0) {
      setErrorMsg(t('redaction.boxRequired'))
      return
    }

    setIsSubmitting(true)
    setErrorMsg(null)

    try {
      const { submitEvidenceRedaction } = await import('./api')
      const res = await submitEvidenceRedaction({
        attachment_id: attachmentId,
        reason: reason.trim(),
        redaction_style: style,
        bounding_boxes: boxes,
        image_base64: imageBase64,
      })
      setRedactedResult(res)
      if (onRedacted) {
        onRedacted(res)
      }
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <div
      data-testid="evidence-redaction-editor"
      className="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800 rounded-lg p-5 shadow-sm space-y-4 max-w-2xl"
    >
      <div className="flex items-center justify-between border-b pb-3 border-gray-100 dark:border-gray-800">
        <div>
          <h3 className="font-semibold text-gray-900 dark:text-gray-100">
            {t('redaction.editorTitle')}
          </h3>
          <p className="text-xs text-gray-500">{t('redaction.editorSubtitle')}</p>
        </div>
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

      {errorMsg && (
        <div className="p-3 text-xs bg-red-50 text-red-700 dark:bg-red-950 dark:text-red-300 rounded-lg">
          {errorMsg}
        </div>
      )}

      {/* Mode selection & Reason */}
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label htmlFor="redaction-style-select" className="block text-xs font-medium text-gray-700 dark:text-gray-300 mb-1">
              {t('redaction.styleLabel')}
            </label>
            <select
              id="redaction-style-select"
              value={style}
              onChange={(e) => setStyle(e.target.value as RedactionStyle)}
              className="w-full text-xs p-2 border border-gray-200 dark:border-gray-700 rounded-lg bg-gray-50 dark:bg-gray-800 text-gray-800 dark:text-gray-200"
            >
              <option value="SOLID_BLACK">{t('redaction.styleSolidBlack')}</option>
              <option value="BLUR">{t('redaction.styleBlur')}</option>
              <option value="PIXELATE">{t('redaction.stylePixelate')}</option>
            </select>
          </div>

          <div>
            <label htmlFor="redaction-reason-input" className="block text-xs font-medium text-gray-700 dark:text-gray-300 mb-1">
              {t('redaction.reasonLabel')}
            </label>
            <input
              id="redaction-reason-input"
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={t('redaction.reasonPlaceholder')}
              className="w-full text-xs p-2 border border-gray-200 dark:border-gray-700 rounded-lg bg-gray-50 dark:bg-gray-800 text-gray-800 dark:text-gray-200"
            />
          </div>
        </div>

        {/* Region coordinate controls */}
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-gray-700 dark:text-gray-300">
              {t('redaction.regionsTitle')} ({boxes.length})
            </span>
            <button
              type="button"
              onClick={handleAddBox}
              className="text-xs px-2.5 py-1 bg-gray-100 hover:bg-gray-200 dark:bg-gray-800 text-gray-700 dark:text-gray-200 rounded-md font-medium"
            >
              + {t('redaction.addRegion')}
            </button>
          </div>

          <div className="space-y-2 max-h-40 overflow-y-auto pr-1">
            {boxes.map((b, i) => (
              <div
                key={i}
                className="flex items-center gap-2 text-xs bg-gray-50 dark:bg-gray-950 p-2 rounded border border-gray-100 dark:border-gray-800"
              >
                <span className="text-gray-400 font-mono w-4">#{i + 1}</span>
                <label className="text-[10px] text-gray-500">X:</label>
                <input
                  type="number"
                  aria-label={`Region ${i + 1} X`}
                  value={b.x}
                  onChange={(e) => handleUpdateBox(i, 'x', Number(e.target.value))}
                  className="w-16 p-1 border rounded text-xs dark:bg-gray-800 text-gray-800 dark:text-gray-200"
                />
                <label className="text-[10px] text-gray-500">Y:</label>
                <input
                  type="number"
                  aria-label={`Region ${i + 1} Y`}
                  value={b.y}
                  onChange={(e) => handleUpdateBox(i, 'y', Number(e.target.value))}
                  className="w-16 p-1 border rounded text-xs dark:bg-gray-800 text-gray-800 dark:text-gray-200"
                />
                <label className="text-[10px] text-gray-500">W:</label>
                <input
                  type="number"
                  aria-label={`Region ${i + 1} Width`}
                  value={b.width}
                  onChange={(e) => handleUpdateBox(i, 'width', Number(e.target.value))}
                  className="w-16 p-1 border rounded text-xs dark:bg-gray-800 text-gray-800 dark:text-gray-200"
                />
                <label className="text-[10px] text-gray-500">H:</label>
                <input
                  type="number"
                  aria-label={`Region ${i + 1} Height`}
                  value={b.height}
                  onChange={(e) => handleUpdateBox(i, 'height', Number(e.target.value))}
                  className="w-16 p-1 border rounded text-xs dark:bg-gray-800 text-gray-800 dark:text-gray-200"
                />
                <button
                  type="button"
                  onClick={() => handleRemoveBox(i)}
                  className="ml-auto text-red-500 hover:text-red-700 px-1 font-bold"
                  title="Remove"
                >
                  ×
                </button>
              </div>
            ))}
          </div>
        </div>

        <button
          type="submit"
          disabled={isSubmitting}
          className="w-full py-2 px-4 bg-[var(--ls-brand-800)] hover:bg-[var(--ls-brand-800)] text-white text-xs font-semibold rounded-lg shadow-sm disabled:opacity-50"
        >
          {isSubmitting ? t('redaction.applying') : t('redaction.applyButton')}
        </button>
      </form>

      {/* Redacted Preview */}
      {redactedResult && (
        <div className="mt-4 pt-4 border-t border-gray-100 dark:border-gray-800 space-y-2">
          <h4 className="text-xs font-semibold text-gray-800 dark:text-gray-200">
            {t('redaction.previewTitle')}
          </h4>
          <div className="flex justify-center p-3 bg-gray-50 dark:bg-gray-950 rounded-lg">
            <img
              src={`data:image/webp;base64,${redactedResult.redacted_image_base64}`}
              alt="Redacted Result"
              className="max-h-60 rounded border shadow-sm"
            />
          </div>
          <p className="text-[10px] text-gray-400 font-mono text-center">
            SHA256: {redactedResult.redacted_sha256}
          </p>
        </div>
      )}
    </div>
  )
}
